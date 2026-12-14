"""冷节点压缩的纯图算法（S3-01）。

本文件把 ARTEX ``agent/coldgraph.go``（330 行，只读参照，未改动其中任何一行）的
"判定 → 分组 → 成块 → 压缩视图"整条纯计算链移植到 Python，落在
``app.runtime.coldgraph``。落库、提示词拼装、LLM 调用都由调用方负责：本文件只吃
调用方手里已经有的结构——任务树 ``tree["hypotheses"]`` / ``tree["attempts"]`` /
``tree["stats"]`` / ``tree["digest"]``，或通用 ``{"nodes": [...], "edges": [...]}``。

对齐清单（ARTEX 函数 → 本文件函数）
    cgNode / cgEdge                 → _normal() 归一出的节点 dict / (from, rel, to) 三元组
    coldParams{R,K}                 → ColdParams(cold_after_s, min_hits, min_block_size)
    defaultColdParams()             → ColdParams()
    newColdGraph()                  → build_view() / _GraphView
    isLiveIntent()                  → is_live_intent()
    foldableKind()                  → is_foldable()
    hotSet()                        → hot_set()
    structuralCold()                → structural_cold()
    stampOp / computeStampOps()     → stamp_ops()
    eligibleCold()                  → eligible_cold()
    block{Members,Anchors}          → build_blocks() 返回项的 members / anchors
    group()                         → group()（语义键版）+ connected_components()（§3 边连通版）
    blockSignature()                → block_signature()
    unionFind                       → _UnionFind（含 §3② 同父单点救援）
    —（ARTEX 无对应层）             → is_cold() / cold_nodes() / compress()

Python 侧的有意差异（不是漏项）
1. **零 I/O**：Go 侧从 db 取节点与边、把 digest 写回库；Python 侧全部经参数进出。
   本文件不碰文件、不发网络调用、不读环境变量、不 import 存储层与提示词层。
2. **显式时钟**：Go 用 planner 轮次 ``roundNo`` 做 debounce（§2.3 / §7 R=6）；Python
   用调用方传入的 ``now_ts``（秒）。本文件不读墙上时钟，"多久没动"只由 ``now_ts``
   与节点自带的活跃时间戳决定，所以同输入必得同输出（可重复断言）。
3. **冷判定多一维 ``hits``**：除了"结构性变冷 + 静默够久"，还要求 ``hits >= min_hits``。
   只碰过一次就静默的节点先留在热区——ARTEX 用块粒度 K=2 达到类似保守效果，这里
   给"命中次数"一个显式阈值，避免把刚试过的方向过早折叠。
4. **ID 是字符串**：AIAS 的节点 id 是 ``H1`` / ``A3`` 这类文本，排序用 ``_id_key``
   的自然序（H1 < H2 < H10），代替 Go 侧的 int64 排序。
5. **派生视图层只过滤不参与**：``kind=digest`` 节点与 ``rel=covers`` 边在构建
   邻接视图时被丢掉（与 ARTEX §2/§3 一致），永不参与可达性、连通分量或分组。
6. **规则 1 只作用于非意图子节点**：ARTEX ``hotSet`` 把活意图的**全部**直系子节点
   留热（注释写的是"它刚产出的事实"）。AIAS 树里直系子节点还有"派生出的子假设"
   （spawns），若同样留热，一个长期 open 的根假设就会把整棵子树永久钉在热区，
   压缩永远不生效。所以这里只给非意图子节点套用规则 1；子假设冷不冷由它自己的
   状态/静默时间/命中次数决定。

数据形状（本文件接受的全部输入，缺字段一律按保守语义兜底）
    树：``{"hypotheses": [{"id","parent_id","claim","status","attempts",...}],
          "attempts": [{"id","tool","hypothesis_id","status","failure_count",...}],
          "stats": {...}, "digest": {"frontier": n, ...}}``
    通用图：``{"nodes": [{"id","kind","state","parent","tool","hits","text",...}],
             "edges": [{"from","rel","to"}]}``
    也接受 ``{id: node}`` 映射，或直接一个节点 dict 的列表。

边界与错误（"判不了就当热的"）
    · 没有活跃时间戳的节点不算冷（无法证明它静默了）；
    · 没有 state / state 未知的节点不算冷（无法证明它已结算）；
    · ``now_ts`` 非数值 → ``TypeError``；NaN/inf → ``ValueError``；
    · 负预算、非正字符上限、负阈值 → ``ValueError``。
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Mapping

__all__ = [
    "ColdParams",
    "DEFAULT_COLD_AFTER_S",
    "DEFAULT_MIN_HITS",
    "DEFAULT_MIN_BLOCK_SIZE",
    "DEFAULT_MAX_BLOCK_CHARS",
    "DEFAULT_BUDGET_CHARS",
    "LIVE_STATES",
    "FOLDABLE_KINDS",
    "INTENT_KINDS",
    "TOOL_FAMILIES",
    "GROUP_FIELDS",
    "is_live_intent",
    "is_foldable",
    "is_cold",
    "cold_scan",
    "cold_nodes",
    "hot_set",
    "structural_cold",
    "stamp_ops",
    "eligible_cold",
    "connected_components",
    "block_signature",
    "group",
    "group_key",
    "build_blocks",
    "compress",
    "tool_family",
    "attack_stage",
    "render_node",
    "estimate_tokens",
    "build_view",
]

# --------------------------------------------------------------------------- #
# 常量：阈值与词表（对齐 ARTEX cold-digest §2/§3/§7）
# --------------------------------------------------------------------------- #

#: 连续静默多久算冷。Go 侧是 6 个 planner 轮次（§7 R=6），秒制写法取 15 分钟。
DEFAULT_COLD_AFTER_S = 900.0
#: 命中下限：至少被碰过 2 次；一次性的噪声不算"死路"。
DEFAULT_MIN_HITS = 2
#: 最小可折叠块大小（§3① K=2：只跳过退化的单点）。
DEFAULT_MIN_BLOCK_SIZE = 2
#: 单块摘要的字符上限（块要进上下文，必须有界）。
DEFAULT_MAX_BLOCK_CHARS = 480
#: 默认压缩预算（字符）：热节点 + 块摘要 + 未成块的冷单点。
DEFAULT_BUDGET_CHARS = 4000

#: 未结算状态（ARTEX isLiveIntent：open/running/paused 都算活；这里补 verifying）。
LIVE_STATES = ("open", "verifying", "running", "paused")
#: 可折叠类型（§2：fact 与已结算 intent 才折；finding/goal/hint/digest 永不折）。
FOLDABLE_KINDS = ("hypothesis", "intent", "fact", "attempt", "observation")
#: "意图"类节点（AIAS 里就是假设）。
INTENT_KINDS = ("hypothesis", "intent")
#: 派生视图层的边与节点：只过滤，不参与因果可达性（§2/§3）。
DERIVED_RELS = ("covers", "digest", "derived_view")
DERIVED_KINDS = ("digest",)

#: 工具族词表（与 acceptance 侧的族名同构，便于跨模块对齐；本文件不 import 它）。
TOOL_FAMILIES = ("recon", "auth", "authz", "input", "state", "infra", "oob",
                 "analysis", "tool", "report")
#: 工具名前缀 → 工具族。最长前缀优先，保证同一工具永远落到同一族（确定性）。
TOOL_FAMILY_PREFIXES: tuple[tuple[str, str], ...] = (
    ("recon", "recon"), ("subdomain", "recon"), ("asset", "recon"),
    ("dir", "recon"), ("fingerprint", "recon"), ("whatweb", "recon"),
    ("gau", "recon"), ("probe", "recon"), ("url", "recon"),
    ("auth", "auth"), ("login", "auth"), ("token", "auth"), ("session", "auth"),
    ("authz", "authz"), ("idor", "authz"), ("role", "authz"), ("compare", "authz"),
    ("sql", "input"), ("xss", "input"), ("ssrf", "input"), ("xxe", "input"),
    ("upload", "input"), ("inject", "input"), ("phar", "input"), ("mutate", "input"),
    ("state", "state"), ("workflow", "state"), ("business", "state"), ("logic", "state"),
    ("pivot", "infra"), ("sandbox", "infra"), ("kernel", "infra"), ("egress", "infra"),
    ("proxy", "infra"), ("scan", "infra"), ("nuclei", "infra"),
    ("oob", "oob"), ("dns", "oob"), ("callback", "oob"),
    ("code", "analysis"), ("python", "analysis"), ("analyze", "analysis"),
    ("critic", "analysis"), ("semantic", "analysis"), ("crypto", "analysis"),
    ("report", "report"), ("finding", "report"), ("doc", "report"),
)
#: 工具族 → 攻击面阶段（"这组冷节点属于杀伤链的哪一段"）。
STAGE_BY_FAMILY: dict[str, str] = {
    "recon": "recon", "auth": "exploit", "authz": "exploit", "input": "exploit",
    "state": "exploit", "infra": "exploit", "oob": "exploit",
    "analysis": "verify", "tool": "verify", "report": "report",
}
#: 分组语义键别名 → 节点字段名。
GROUP_FIELDS: dict[str, str] = {
    "family": "family", "tool_family": "family", "family_key": "family",
    "stage": "stage", "attack_stage": "stage", "phase": "stage",
    "parent": "parent", "parent_id": "parent", "parent_hypothesis": "parent",
    "component": "component", "tool": "tool", "kind": "kind",
    "dimension": "dimension", "state": "state",
}

_INF = float("inf")
_HIT_FIELDS = ("hits", "hit_count", "hits_total", "occurrences", "repeat_count")
_TIME_FIELDS = ("last_active_ts", "last_active", "updated_at", "last_seen_ts",
                "ts", "created_at")
_ID_RE = re.compile(r"^(.*?)(\d+)$")


# --------------------------------------------------------------------------- #
# 参数与数值校验
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class ColdParams:
    """冷判定的三个阈值（ARTEX ``coldParams{R,K}`` 的扩展版）。

    ``cold_after_s`` 是 debounce（多久没动才算冷）；``min_hits`` 是命中下限；
    ``min_block_size`` 是最小可折叠块大小（K）。三者都是显式参数，没有隐式默认
    时钟、没有环境变量。
    """

    cold_after_s: float = DEFAULT_COLD_AFTER_S
    min_hits: int = DEFAULT_MIN_HITS
    min_block_size: int = DEFAULT_MIN_BLOCK_SIZE

    def __post_init__(self) -> None:
        for name in ("cold_after_s",):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise TypeError(f"{name} 必须是数值，收到 {type(value).__name__}")
            if value != value or value in (_INF, -_INF):
                raise ValueError(f"{name} 必须是有限数值")
            if float(value) < 0:
                raise ValueError(f"{name} 不能为负：{value!r}")
        for name in ("min_hits", "min_block_size"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int):
                raise TypeError(f"{name} 必须是整数，收到 {type(value).__name__}")
            if value < 0:
                raise ValueError(f"{name} 不能为负：{value!r}")
        if self.min_block_size < 1:
            raise ValueError("min_block_size 至少为 1")


def _check_now_ts(now_ts: Any) -> float:
    """``now_ts`` 必须是有限数值：类型错 → TypeError，NaN/inf → ValueError。"""
    if isinstance(now_ts, bool) or not isinstance(now_ts, (int, float)):
        raise TypeError(f"now_ts 必须是数值，收到 {type(now_ts).__name__}")
    value = float(now_ts)
    if value != value or value in (_INF, -_INF):
        raise ValueError(f"now_ts 必须是有限数值，收到 {now_ts!r}")
    return value


def _check_positive(value: Any, name: str) -> int:
    """字符类上限/预算：必须是有限正数（``<= 0`` → ValueError）。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{name} 必须是数值，收到 {type(value).__name__}")
    number = float(value)
    if number != number or number in (_INF, -_INF) or number <= 0:
        raise ValueError(f"{name} 必须是有限正数，收到 {value!r}")
    return int(number)


def _params(cold_after_s: Any, min_hits: Any,
            min_block_size: Any = DEFAULT_MIN_BLOCK_SIZE) -> ColdParams:
    return ColdParams(cold_after_s=cold_after_s, min_hits=min_hits,
                      min_block_size=min_block_size)


def _as_float(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if number != number or number in (_INF, -_INF):
        return None
    return number


def _as_int(value: Any, default: int = 0) -> int:
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if value == value and value not in (_INF, -_INF) else default
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


def _clip(text: Any, limit: int) -> str:
    """把多行文本压成单行并截断到 ``limit`` 字符（确定性，无随机）。"""
    flat = " ".join(str(text or "").split())
    if limit <= 0 or len(flat) <= limit:
        return flat
    return flat[: max(0, limit - 1)] + "…"


def _id_key(value: Any) -> tuple:
    """节点 id 的自然序：``H2`` < ``H10``，纯文本 id 排在带数字的 id 之后。"""
    text = str(value or "")
    match = _ID_RE.match(text)
    if match:
        return (0, match.group(1), int(match.group(2)), text)
    return (1, text, 0, text)


def _sorted_ids(items: Iterable[Any]) -> list[str]:
    return sorted({str(item) for item in items if str(item or "")}, key=_id_key)


# --------------------------------------------------------------------------- #
# 节点归一化与语义派生
# --------------------------------------------------------------------------- #
def tool_family(tool: Any) -> str:
    """工具名 → 工具族（最长前缀优先；无法识别归 ``tool``）。"""
    name = str(tool or "").strip().lower()
    if not name:
        return "tool"
    best_prefix = ""
    family = "tool"
    for prefix, candidate in TOOL_FAMILY_PREFIXES:
        if name.startswith(prefix) and len(prefix) > len(best_prefix):
            best_prefix, family = prefix, candidate
    return family


def _stage_of(kind: str, family: str) -> str:
    if kind in INTENT_KINDS:
        return "plan"
    return STAGE_BY_FAMILY.get(family, "other")


def attack_stage(node: Mapping[str, Any]) -> str:
    """节点在杀伤链上的阶段：假设=plan，动作按工具族折算 recon/exploit/verify/report。"""
    item = _normal(node)
    return item["stage"]


def _node_text(node: Mapping[str, Any]) -> str:
    for field in ("text", "claim", "summary", "title", "goal", "label", "tool"):
        value = node.get(field)
        if value not in (None, ""):
            return str(value)
    return ""


def _hits_of(node: Mapping[str, Any], kind: str) -> int:
    """命中次数：显式字段优先，否则用树的既有记账（尝试数 / 失败数）兜底。"""
    for field in _HIT_FIELDS:
        if field in node:
            value = _as_int(node.get(field), -1)
            if value >= 0:
                return value
    if kind in INTENT_KINDS:
        attempts = node.get("attempts")
        return len(attempts) if isinstance(attempts, (list, tuple)) else 0
    return 1 + max(0, _as_int(node.get("failure_count"), 0))


def _last_active_of(node: Mapping[str, Any]) -> float | None:
    for field in _TIME_FIELDS:
        if field in node:
            value = _as_float(node.get(field))
            if value is not None:
                return value
    return None


def _normal(node: Mapping[str, Any], *, default_kind: str = "fact") -> dict[str, Any]:
    """把树里的假设/尝试或通用节点压成统一视图（对本文件输出再调一次是幂等的）。"""
    if not isinstance(node, Mapping):
        raise TypeError(f"节点必须是 mapping，收到 {type(node).__name__}")
    nid = str(node.get("id") or node.get("node_id") or "").strip()
    if not nid:
        raise ValueError("节点缺少 id")
    kind = str(node.get("kind") or node.get("type") or default_kind).strip().lower()
    state = str(node.get("state") or node.get("status") or "").strip().lower()
    tool = str(node.get("tool") or node.get("tool_name") or "").strip()
    family = str(node.get("family") or "").strip().lower() or tool_family(tool)
    parent = str(node.get("parent") or node.get("parent_id") or "").strip()
    if not parent:
        parents = node.get("parents")
        if isinstance(parents, (list, tuple)) and parents:
            parent = str(parents[0] or "").strip()
    text = _node_text(node)
    return {
        "id": nid,
        "kind": kind,
        "state": state,
        "tool": tool,
        "family": family,
        "stage": str(node.get("stage") or "").strip().lower() or _stage_of(kind, family),
        "dimension": str(node.get("dimension") or "").strip().lower(),
        "component": str(node.get("component") or "").strip(),
        "parent": parent,
        "hits": _hits_of(node, kind),
        "last_active_ts": _last_active_of(node),
        "text": text,
        "chars": len(text),
    }


def render_node(node: Mapping[str, Any]) -> str:
    """节点的完整渲染（压缩前的"原样"字符量口径，也是成员成本的度量）。"""
    item = _normal(node)
    parts = [f"{item['id']} {item['kind']}/{item['state'] or '?'}"]
    if item["tool"]:
        parts.append(item["tool"])
    if item["parent"]:
        parts.append(f"@{item['parent']}")
    head = " ".join(parts)
    return f"{head}\n{item['text']}" if item["text"] else head


def estimate_tokens(text: Any) -> int:
    """确定性 token 估算：CJK 记 1 token/字，其余按 4 字符/token 上取整。"""
    raw = str(text or "")
    if not raw:
        return 0
    cjk = sum(1 for ch in raw if "\u4e00" <= ch <= "\u9fff")
    others = len(raw) - cjk
    return cjk + (others + 3) // 4


# --------------------------------------------------------------------------- #
# 邻接视图（ARTEX newColdGraph）
# --------------------------------------------------------------------------- #
class _GraphView:
    """只读邻接视图：``children`` 是 From→To（下游），``parents`` 是 To→From（上游）。"""

    __slots__ = ("nodes", "children", "parents", "order")

    def __init__(self, nodes: Iterable[Mapping[str, Any]],
                 edges: Iterable[tuple[str, str, str]]) -> None:
        self.nodes: dict[str, dict[str, Any]] = {}
        self.order: list[str] = []
        self.children: dict[str, list[str]] = {}
        self.parents: dict[str, list[str]] = {}
        for node in nodes:
            nid = str(node["id"])
            if nid in self.nodes:
                continue
            self.nodes[nid] = dict(node)
            self.order.append(nid)
        for src, rel, dst in edges:
            if str(rel) in DERIVED_RELS:          # 派生视图层：不参与因果可达性（§2）
                continue
            if src not in self.nodes or dst not in self.nodes or src == dst:
                continue
            self.children.setdefault(src, []).append(dst)
            self.parents.setdefault(dst, []).append(src)
        for key, value in list(self.children.items()):
            self.children[key] = _sorted_ids(value)
        for key, value in list(self.parents.items()):
            self.parents[key] = _sorted_ids(value)

    def sorted_ids(self) -> list[str]:
        return [nid for nid in sorted(self.nodes, key=_id_key)]


def _collect_tree(tree: Mapping[str, Any]) -> tuple[list[dict[str, Any]], list[tuple[str, str, str]]]:
    """AIAS 任务树 → (节点, 边)。假设的活跃时间被抬到"它最晚的尝试"。"""
    nodes: list[dict[str, Any]] = []
    for hyp in tree.get("hypotheses") or []:
        if isinstance(hyp, Mapping):
            nodes.append(_normal(hyp, default_kind="hypothesis"))
    for attempt in tree.get("attempts") or []:
        if isinstance(attempt, Mapping):
            nodes.append(_normal(attempt, default_kind="attempt"))
    by_id: dict[str, dict[str, Any]] = {}
    for node in nodes:
        by_id.setdefault(node["id"], node)
    pairs: list[tuple[str, str, str]] = []
    for nid, node in by_id.items():
        if node["parent"] and node["parent"] in by_id:
            rel = "spawns" if node["kind"] in INTENT_KINDS else "derived_from"
            pairs.append((node["parent"], rel, nid))
    for attempt in tree.get("attempts") or []:
        if not isinstance(attempt, Mapping):
            continue
        aid = str(attempt.get("id") or "").strip()
        hid = str(attempt.get("hypothesis_id") or "").strip()
        if aid and hid and aid in by_id and hid in by_id:
            pairs.append((hid, "yields", aid))    # yields: intent → fact
    for src, rel, dst in pairs:
        if rel != "yields":
            continue
        own = by_id[src]["last_active_ts"]
        child = by_id[dst]["last_active_ts"]
        if child is not None and (own is None or child > own):
            by_id[src]["last_active_ts"] = child
    return list(by_id.values()), pairs


def _collect_generic(nodes: Any, edges: Any) -> tuple[list[dict[str, Any]], list[tuple[str, str, str]]]:
    raw: list[Mapping[str, Any]] = []
    if isinstance(nodes, Mapping):
        for key, value in nodes.items():
            if isinstance(value, Mapping):
                item = dict(value)
                item.setdefault("id", str(key))
                raw.append(item)
    elif isinstance(nodes, (list, tuple)):
        raw = [item for item in nodes if isinstance(item, Mapping)]
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw:
        node = _normal(item)
        if node["id"] in seen:
            continue
        seen.add(node["id"])
        out.append(node)
    pairs: list[tuple[str, str, str]] = []
    for edge in edges or []:
        if isinstance(edge, Mapping):
            pairs.append((
                str(edge.get("from") or edge.get("parent") or ""),
                str(edge.get("rel") or edge.get("relation") or "edge"),
                str(edge.get("to") or edge.get("child") or ""),
            ))
        elif isinstance(edge, (list, tuple)):
            seq = [str(part) for part in edge]
            if len(seq) == 2:
                pairs.append((seq[0], "edge", seq[1]))
            elif len(seq) >= 3:
                pairs.append((seq[0], seq[1], seq[2]))
    for node in out:
        if node["parent"]:
            pairs.append((node["parent"], "spawns", node["id"]))
    return out, pairs


def _collect(graph: Any) -> tuple[list[dict[str, Any]], list[tuple[str, str, str]]]:
    if graph is None:
        return [], []
    if isinstance(graph, Mapping):
        if "hypotheses" in graph or "attempts" in graph:
            return _collect_tree(graph)
        if "nodes" in graph:
            return _collect_generic(graph.get("nodes"), graph.get("edges"))
        if graph and all(isinstance(value, Mapping) for value in graph.values()):
            return _collect_generic(graph, None)
        return [], []
    if isinstance(graph, (list, tuple)):
        return _collect_generic(graph, None)
    raise TypeError(f"graph 必须是 mapping 或节点列表，收到 {type(graph).__name__}")


def build_view(graph: Any) -> _GraphView:
    """任意受支持的输入 → 只读邻接视图（幂等：传 _GraphView 直接返回）。"""
    if isinstance(graph, _GraphView):
        return graph
    nodes, edges = _collect(graph)
    return _GraphView(nodes, edges)


def _frontier_hint(graph: Any) -> int | None:
    """读树里已有的 ``digest`` / ``stats``，只当提示用（None = 无法判定）。"""
    if not isinstance(graph, Mapping):
        return None
    digest = graph.get("digest")
    if isinstance(digest, Mapping):
        value = digest.get("frontier")
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return int(value)
    stats = graph.get("stats")
    if isinstance(stats, Mapping):
        try:
            return int(stats.get("open") or 0) + int(stats.get("verifying") or 0)
        except (TypeError, ValueError):
            return None
    return None


# --------------------------------------------------------------------------- #
# 连接性：union-find + §3① 边连通 + §3② 同父单点救援
# --------------------------------------------------------------------------- #
class _UnionFind:
    """ARTEX unionFind 的移植：路径压缩、按集合合并。"""

    __slots__ = ("parent",)

    def __init__(self, ids: Iterable[str]) -> None:
        self.parent: dict[str, str] = {str(nid): str(nid) for nid in ids}

    def find(self, item: str) -> str:
        root = item
        while self.parent[root] != root:
            self.parent[root] = self.parent[self.parent[root]]
            root = self.parent[root]
        return root

    def union(self, left: str, right: str) -> None:
        root_left, root_right = self.find(left), self.find(right)
        if root_left != root_right:
            self.parent[root_left] = root_right

    def components(self) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for nid in self.parent:
            out.setdefault(self.find(nid), []).append(nid)
        return {root: _sorted_ids(ids) for root, ids in out.items()}


def connected_components(view: Any, ids: Iterable[str],
                         *, rescue_singletons: bool = True) -> dict[str, list[str]]:
    """把 ``ids`` 按真实探索边切成连通分量（§3①），可选同父单点救援（§3②）。

    返回值：``{分量代表 id: [成员 id...]}``。代表 id 取分量里自然序最小的成员，
    所以同一张图永远得到同一份划分。
    """
    graph = build_view(view)
    pool = [nid for nid in _sorted_ids(ids) if nid in graph.nodes]
    union = _UnionFind(pool)
    members = set(pool)
    for src in pool:
        for dst in graph.children.get(src, ()):
            if dst in members:
                union.union(src, dst)          # 规则①：冷↔冷的真实边
    if rescue_singletons:
        by_parent: dict[str, list[str]] = {}
        for root, ids_in in union.components().items():
            if len(ids_in) != 1:
                continue                        # 只救援单点，不重排 ≥2 的块
            single = ids_in[0]
            for parent in graph.parents.get(single, ()):
                if parent in members or parent not in graph.nodes:
                    continue                    # 父也在冷集里：已被规则①处理
                if graph.nodes[parent]["kind"] in DERIVED_KINDS:
                    continue                    # 锚点必须是真节点，不能是 digest
                by_parent.setdefault(parent, []).append(single)
        for siblings in by_parent.values():
            for other in siblings[1:]:
                union.union(siblings[0], other)  # 规则②：同一父下的兄弟单点
    # 代表 id 统一取分量内自然序最小的成员（不依赖 union 的配对顺序，保证稳定）
    out: dict[str, list[str]] = {}
    for members in union.components().values():
        ordered = _sorted_ids(members)
        out[ordered[0]] = ordered
    return out


def _component_map(view: _GraphView, cold_ids: Iterable[str]) -> dict[str, str]:
    """成员 → 分量代表 id。"""
    out: dict[str, str] = {}
    for root, members in connected_components(view, cold_ids).items():
        for member in members:
            out[member] = root
    return out


# --------------------------------------------------------------------------- #
# 冷判定（is_cold / 结构冷 / debounce / cold_nodes）
# --------------------------------------------------------------------------- #
def is_live_intent(node: Mapping[str, Any]) -> bool:
    """未结算的意图：它和它的祖先、直系子节点都得留在热区（§2 规则 1+2）。"""
    if str(node.get("kind") or "") not in INTENT_KINDS:
        return False
    return str(node.get("state") or "") in LIVE_STATES


def is_foldable(node: Mapping[str, Any]) -> bool:
    """只有 fact 与已结算 intent 可折；finding/goal/hint/digest 永不折（§2）。"""
    return str(node.get("kind") or "") in FOLDABLE_KINDS


def _cold_state(node: Mapping[str, Any], now: float,
                params: ColdParams) -> tuple[bool, str]:
    """单节点四条件判定，返回 ``(是否冷, 原因)``；``is_cold`` 与 ``cold_nodes`` 共用。"""
    if node["kind"] not in FOLDABLE_KINDS:
        return False, "not_foldable"
    if node["state"] in LIVE_STATES:
        return False, "live"
    if not node["state"]:
        return False, "unknown_state"
    if node["hits"] < params.min_hits:
        return False, "few_hits"
    last = node["last_active_ts"]
    if last is None:
        return False, "no_timestamp"
    if (now - last) < params.cold_after_s:
        return False, "too_fresh"
    return True, "idle+hits"


def is_cold(node: Mapping[str, Any], now_ts: float, *,
            cold_after_s: float = DEFAULT_COLD_AFTER_S,
            min_hits: int = DEFAULT_MIN_HITS) -> bool:
    """按"最后活跃时间 + 命中次数"判定单个节点冷不冷。

    冷 = 可折叠类型 ∧ 已结算 ∧ ``hits >= min_hits`` ∧
    ``now_ts - last_active_ts >= cold_after_s``（阈值本身算冷，与 Go 侧 ``>=`` 一致）。
    """
    now = _check_now_ts(now_ts)
    params = _params(cold_after_s, min_hits)
    verdict, _ = _cold_state(_normal(node), now, params)
    return verdict


def hot_set(view: Any, live_ids: Iterable[str] | None = None) -> set[str]:
    """热集合（§2 规则 1+2）：活意图 + 全部祖先 + 活意图刚产出的事实（非意图子节点）。

    迭代式上游回溯（不递归），因此深链和环都不会爆栈。规则 1 只对**非意图**的直系
    子节点生效：AIAS 的直系子节点既可能是活假设刚产出的**事实**（yields，必须留热，
    下一步要用），也可能是它**派生出的子假设**（spawns，冷不冷由它自己的状态/时间/
    命中决定）——见模块 docstring「差异」第 6 条。
    """
    graph = build_view(view)
    if live_ids is None:
        seeds = [nid for nid in graph.sorted_ids() if is_live_intent(graph.nodes[nid])]
    else:
        seeds = [str(nid) for nid in live_ids if str(nid) in graph.nodes]
    hot: set[str] = set()
    stack = list(seeds)
    while stack:
        nid = stack.pop()
        if nid in hot:
            continue
        hot.add(nid)
        stack.extend(graph.parents.get(nid, ()))
    for nid in seeds:
        for child in graph.children.get(nid, ()):
            if graph.nodes[child]["kind"] not in INTENT_KINDS:
                hot.add(child)
    return hot


def structural_cold(view: Any, hot: Iterable[str] | None = None) -> dict[str, dict[str, Any]]:
    """结构性冷：可折叠 ∧ 不在热集合里（还没做 debounce 与命中判定）。"""
    graph = build_view(view)
    hot_ids = set(hot) if hot is not None else hot_set(graph)
    out: dict[str, dict[str, Any]] = {}
    for nid in graph.sorted_ids():
        node = graph.nodes[nid]
        if node["kind"] in FOLDABLE_KINDS and nid not in hot_ids:
            out[nid] = dict(node)
    return out


def stamp_ops(struct_cold: Mapping[str, Any], cold_since: Mapping[str, Any] | None,
              now_ts: float) -> list[dict[str, Any]]:
    """``cold_since`` 记账（§2.3）：首次变冷时打卡，不再冷时清卡，从不重复打卡。"""
    now = _check_now_ts(now_ts)
    marks = dict(cold_since or {})
    ops: list[dict[str, Any]] = []
    seen: set[str] = set()
    for nid in _sorted_ids(struct_cold or {}):
        seen.add(nid)
        if marks.get(nid) is None:
            ops.append({"id": nid, "set": True, "since": now})
    for nid in _sorted_ids(marks):
        if marks.get(nid) is not None and nid not in seen:
            ops.append({"id": nid, "set": False, "since": None})
    return ops


def eligible_cold(struct_cold: Mapping[str, Any], cold_since: Mapping[str, Any] | None,
                  now_ts: float, *, cold_after_s: float = DEFAULT_COLD_AFTER_S,
                  min_hits: int = DEFAULT_MIN_HITS) -> dict[str, dict[str, Any]]:
    """debounce：从"第一次变冷"起静默 ≥ ``cold_after_s`` 才真正可折。

    没有戳时退化为节点的 ``cold_since_ts`` / ``last_active_ts``——即"最后动过的
    那一刻"就是它变冷的起点，这样无状态调用方也能得到确定答案。
    """
    now = _check_now_ts(now_ts)
    params = _params(cold_after_s, min_hits)
    marks = dict(cold_since or {})
    out: dict[str, dict[str, Any]] = {}
    for nid in _sorted_ids(struct_cold or {}):
        node = struct_cold[nid]
        since = marks.get(nid)
        if since is None:
            since = node.get("cold_since_ts") or node.get("last_active_ts")
        stamp = _as_float(since)
        if stamp is not None and (now - stamp) >= params.cold_after_s:
            out[nid] = dict(node)
    return out


def cold_scan(graph: Any, *, now_ts: float,
              cold_after_s: float = DEFAULT_COLD_AFTER_S,
              min_hits: int = DEFAULT_MIN_HITS,
              min_block_size: int = DEFAULT_MIN_BLOCK_SIZE,
              cold_since: Mapping[str, Any] | None = None,
              require_structural: bool = True) -> dict[str, Any]:
    """完整扫描：返回 ``{"cold": [...], "held": [...], "hot": [...], ...}``。

    ``cold`` 是四条判定全过的节点；``held`` 是其余全部节点，各自带 ``reason``
    （``not_foldable`` / ``live`` / ``unknown_state`` / ``few_hits`` / ``no_timestamp``
    / ``too_fresh`` / ``hot`` / ``cold_too_young``），便于定位"为什么没折"。
    ``min_block_size`` 这里只做阈值校验并随 ``params`` 透传——成块粒度在
    ``build_blocks`` / ``compress`` 生效，挑选冷节点本身不丢节点。
    """
    now = _check_now_ts(now_ts)
    params = _params(cold_after_s, min_hits, min_block_size)
    view = build_view(graph)
    live = [nid for nid in view.sorted_ids() if is_live_intent(view.nodes[nid])]
    hint = _frontier_hint(graph)
    # digest/stats 只是提示：说 0 前沿且假设里确实没有活节点时才跳过祖先回溯；
    # 说 >0 但假设都结算了，以假设为准（陈旧计数不能把节点钉在热区）。
    hot_ids = set() if (hint == 0 and not live) else hot_set(view, live)
    structural = structural_cold(view, hot_ids) if require_structural else {
        nid: dict(node) for nid, node in view.nodes.items()
        if node["kind"] in FOLDABLE_KINDS
    }
    eligible = eligible_cold(structural, cold_since, now,
                             cold_after_s=cold_after_s, min_hits=min_hits)
    comps = _component_map(view, structural) if structural else {}
    cold: list[dict[str, Any]] = []
    held: list[dict[str, Any]] = []
    for nid in view.sorted_ids():
        node = dict(view.nodes[nid])
        last = node["last_active_ts"]
        node["idle_s"] = None if last is None else max(0.0, now - last)
        node["component"] = comps.get(nid, nid)
        node["cold_since"] = (_as_float((cold_since or {}).get(nid))
                              if isinstance(cold_since, Mapping) else None)
        ok, reason = _cold_state(node, now, params)
        if ok and nid in hot_ids:
            ok, reason = False, "hot"
        if not ok:
            node["reason"] = reason
            held.append(node)
            continue
        if require_structural and nid not in structural:
            node["reason"] = "hot"
            held.append(node)
            continue
        if nid not in eligible:
            node["reason"] = "cold_too_young"
            held.append(node)
            continue
        node["reason"] = reason
        cold.append(node)
    return {
        "cold": cold,
        "held": held,
        "hot": _sorted_ids(hot_ids),
        "structure": _sorted_ids(structural),
        "eligible": _sorted_ids(eligible),
        "params": params,
        "view": view,
    }


def cold_nodes(graph: Any, *, now_ts: float,
               cold_after_s: float = DEFAULT_COLD_AFTER_S,
               min_hits: int = DEFAULT_MIN_HITS,
               min_block_size: int = DEFAULT_MIN_BLOCK_SIZE,
               cold_since: Mapping[str, Any] | None = None,
               require_structural: bool = True) -> list[dict[str, Any]]:
    """从树/图里挑出冷节点（按 id 自然序，带 ``idle_s`` / ``component`` / ``reason``）。"""
    return cold_scan(graph, now_ts=now_ts, cold_after_s=cold_after_s,
                     min_hits=min_hits, min_block_size=min_block_size,
                     cold_since=cold_since,
                     require_structural=require_structural)["cold"]


# --------------------------------------------------------------------------- #
# 分组与成块
# --------------------------------------------------------------------------- #
def group_key(key: Any = "family") -> tuple[Callable[[Mapping[str, Any]], Any], str]:
    """把语义键解析成 ``(取值函数, 空值桶名)``；未知字符串按字段名直取。"""
    if callable(key):
        return key, "other"
    name = str(key or "family").strip().lower()
    field = GROUP_FIELDS.get(name, name)

    def pick(node: Mapping[str, Any], _field: str = field) -> Any:
        return node.get(_field)

    if field == "parent":
        return pick, "root"
    if field == "family":
        return pick, "tool"
    return pick, "other"


def group(nodes: Iterable[Mapping[str, Any]], *,
          key: Any = "family") -> dict[str, list[dict[str, Any]]]:
    """按语义键分组：工具族（默认）/ 攻击面阶段 / 父假设 / 连通分量 / 任意字段。

    返回 ``{桶名: [节点...]}``：桶按名字排序，桶内按 id 自然序，绝不同族混桶。
    """
    pick, empty_label = group_key(key)
    buckets: dict[str, list[dict[str, Any]]] = {}
    for raw in nodes or []:
        item = _normal(raw)
        value = pick(item)
        name = str(value or "").strip()
        if not name:
            name = empty_label
        buckets.setdefault(name, []).append(item)
    out: dict[str, list[dict[str, Any]]] = {}
    for name in sorted(buckets):
        members = sorted(buckets[name], key=lambda n: _id_key(n["id"]))
        out[name] = members
    return out


def _member_line(member: Mapping[str, Any], *, width: int) -> str:
    head = f"{member['id']} {member['kind']}/{member['state'] or '?'}"
    if member["tool"]:
        head += f"·{member['tool']}"
    text = _clip(member["text"], width)
    return f"- {head}: {text}" if text else f"- {head}"


def _render_summary(key: str, members: list[dict[str, Any]], *, label: str,
                    limit: int, width: int) -> tuple[str, int]:
    """块摘要文本 + 被省略的成员数（截断按字符预算做，确定性）。"""
    lines = [f"[{label}] {key} 组：{len(members)} 个冷节点"]
    used = len(lines[0])
    shown = 0
    for member in members:
        line = _member_line(member, width=width)
        if used + 1 + len(line) > limit:
            break
        lines.append(line)
        used += 1 + len(line)
        shown += 1
    rest = len(members) - shown
    if rest > 0:
        lines.append(f"（另 {rest} 个成员已折叠进本块）")
    return "\n".join(lines), rest


def block_signature(members: Iterable[str], anchors: Iterable[str] | None = None,
                    content_version: Mapping[str, int] | None = None) -> str:
    """块的变更检测键（§5.3）：成员 id+版本 与 锚点 id+版本 的 sha256。"""
    versions = content_version or {}
    digest = hashlib.sha256()
    for mid in _sorted_ids(members or ()):
        digest.update(f"m:{mid}:{_as_int(versions.get(mid), 0)};".encode("utf-8"))
    for aid in _sorted_ids(anchors or ()):
        digest.update(f"a:{aid}:{_as_int(versions.get(aid), 0)};".encode("utf-8"))
    return digest.hexdigest()


def build_blocks(groups: Mapping[str, Iterable[Mapping[str, Any]]], *,
                 max_block_chars: int = DEFAULT_MAX_BLOCK_CHARS,
                 id_prefix: str = "B",
                 min_block_size: int = DEFAULT_MIN_BLOCK_SIZE,
                 view: Any = None,
                 line_width: int = 96) -> list[dict[str, Any]]:
    """把冷组压成"摘要块"：每块带 id / members / anchors / 摘要文本 / token 估算。

    ``saved_chars = 成员完整渲染字符 - 块摘要字符``：只有为正且成员数 ≥ K 的块才是
    ``blockable``（compress 只折这些块），所以压缩永远真的变小，不会出现"越折越大"。
    """
    limit = _check_positive(max_block_chars, "max_block_chars")
    params = _params(DEFAULT_COLD_AFTER_S, DEFAULT_MIN_HITS, min_block_size)
    graph = build_view(view) if view is not None else None
    source = {str(key): value for key, value in (groups or {}).items()}
    blocks: list[dict[str, Any]] = []
    for index, key in enumerate(sorted(source), start=1):
        members = sorted((_normal(item) for item in source[key]),
                         key=lambda n: _id_key(n["id"]))
        if not members:
            continue
        label = f"{id_prefix}{index}"
        summary, rest = _render_summary(key, members, label=label,
                                        limit=limit, width=line_width)
        member_ids = [member["id"] for member in members]
        anchor_ids: list[str] = []
        if graph is not None:
            member_set = set(member_ids)
            anchor_pool: set[str] = set()
            for mid in member_ids:
                for parent in graph.parents.get(mid, ()):
                    if parent in member_set or parent not in graph.nodes:
                        continue
                    if graph.nodes[parent]["kind"] in DERIVED_KINDS:
                        continue
                    anchor_pool.add(parent)
            anchor_ids = _sorted_ids(anchor_pool)
        member_chars = sum(len(render_node(member)) for member in members)
        chars = len(summary)
        blocks.append({
            "id": label,
            "key": key,
            "members": member_ids,
            "member_count": len(member_ids),
            "anchors": anchor_ids,
            "summary": summary,
            "chars": chars,
            "est_tokens": estimate_tokens(summary),
            "member_chars": member_chars,
            "saved_chars": member_chars - chars,
            "blockable": (len(member_ids) >= params.min_block_size
                          and (member_chars - chars) > 0),
            "truncated": rest > 0,
            "signature": block_signature(member_ids, anchor_ids,
                                         {member["id"]: member["chars"]
                                          for member in members}),
        })
    return blocks


# --------------------------------------------------------------------------- #
# 压缩视图（ARTEX 无对应层：把"热保留 + 冷成块"一次算完）
# --------------------------------------------------------------------------- #
def _shrink_blocks(blocks: list[dict[str, Any]], by_id: Mapping[str, dict[str, Any]],
                   target_chars: int) -> tuple[list[dict[str, Any]], int]:
    """预算不够时只压块摘要（热节点一个字节都不动），直到装下或压到最小。"""
    limits: list[int] = [max(80, int(block["chars"])) for block in blocks]
    for _ in range(8):
        total = sum(limits)
        if total <= target_chars:
            break
        limits = [max(80, limit // 2) for limit in limits]
    out: list[dict[str, Any]] = []
    for block, limit in zip(blocks, limits):
        members = [by_id[mid] for mid in block["members"] if mid in by_id]
        summary, rest = _render_summary(block["key"], members,
                                        label=block["id"], limit=limit,
                                        width=max(12, min(96, limit // 3)))
        item = dict(block)
        item["summary"] = summary
        item["chars"] = len(summary)
        item["est_tokens"] = estimate_tokens(summary)
        item["truncated"] = rest > 0
        out.append(item)
    return out, sum(item["chars"] for item in out)


def compress(graph: Any, *, now_ts: float,
             budget_chars: int = DEFAULT_BUDGET_CHARS,
             cold_after_s: float = DEFAULT_COLD_AFTER_S,
             min_hits: int = DEFAULT_MIN_HITS,
             min_block_size: int = DEFAULT_MIN_BLOCK_SIZE,
             group_by: Any = "family",
             max_block_chars: int = DEFAULT_MAX_BLOCK_CHARS,
             cold_since: Mapping[str, Any] | None = None,
             require_structural: bool = True) -> dict[str, Any]:
    """压缩视图：热节点原样保留，冷节点换成摘要块。

    返回 ``{"view", "blocks", "dropped", "ratio", ...}``：
    ``dropped`` 是真正折叠进块的节点数（未成块的冷单点原样留在 ``view["kept"]``），
    ``ratio = chars_after / chars_before``（无节点时为 1.0，四舍五入到 4 位）。
    """
    budget = _check_positive(budget_chars, "budget_chars")
    scan = cold_scan(graph, now_ts=now_ts, cold_after_s=cold_after_s,
                     min_hits=min_hits, min_block_size=min_block_size,
                     cold_since=cold_since,
                     require_structural=require_structural)
    view = scan["view"]
    order = view.sorted_ids()
    cold_ids = {node["id"] for node in scan["cold"]}
    by_id = {node["id"]: node for node in scan["cold"]}
    hot_items = [dict(view.nodes[nid]) for nid in order if nid not in cold_ids]
    groups = group(scan["cold"], key=group_by)
    blocks = build_blocks(groups, max_block_chars=max_block_chars,
                          min_block_size=min_block_size, view=view)
    folded = [block for block in blocks if block["blockable"]]
    kept_ids = cold_ids - {mid for block in folded for mid in block["members"]}
    kept_items = [dict(view.nodes[nid]) for nid in order if nid in kept_ids]
    chars_before = sum(len(render_node(view.nodes[nid])) for nid in order)
    hot_chars = sum(len(render_node(item)) for item in hot_items)
    kept_chars = sum(len(render_node(item)) for item in kept_items)
    folded, block_chars = _shrink_blocks(folded, by_id,
                                         max(80, budget - hot_chars - kept_chars))
    chars_after = hot_chars + kept_chars + block_chars
    dropped = sum(block["member_count"] for block in folded)
    ratio = 1.0 if chars_before <= 0 else round(chars_after / chars_before, 4)
    public_blocks = [{"id": block["id"], "key": block["key"],
                      "members": list(block["members"]),
                      "summary": block["summary"],
                      "est_tokens": block["est_tokens"]}
                     for block in folded]
    return {
        "view": {
            "hot": hot_items,
            "blocks": public_blocks,
            "kept": kept_items,
            "counts": {
                "nodes": len(order),
                "hot": len(hot_items),
                "cold": len(cold_ids),
                "folded": dropped,
                "kept": len(kept_items),
                "blocks": len(folded),
            },
            "summary": (f"热 {len(hot_items)} 个 / 冷 {len(cold_ids)} 个"
                        f"（折叠 {dropped} → {len(folded)} 块，保留 {len(kept_items)}）"),
        },
        "blocks": folded,
        "dropped": dropped,
        "ratio": ratio,
        "chars_before": chars_before,
        "chars_after": chars_after,
        "est_tokens_before": estimate_tokens(
            "\n".join(render_node(view.nodes[nid]) for nid in order)),
        "est_tokens_after": estimate_tokens(
            "\n".join([render_node(item) for item in hot_items]
                      + [render_node(item) for item in kept_items]
                      + [block["summary"] for block in folded])),
        "budget": {
            "budget_chars": budget,
            "chars_after": chars_after,
            "fit": chars_after <= budget,
            "hot_chars": hot_chars,
            "kept_chars": kept_chars,
            "block_chars": block_chars,
        },
    }
