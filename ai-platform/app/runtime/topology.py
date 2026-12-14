"""planner 拓扑扩展策略：一次扩**多宽**、能挖**多深**、预算不够时退成几条。

为什么需要这一层
================
B2 把一轮推理从「1 次 ``step``」变成「N 个意图并行」，并行轮只取**前沿上限 N**
（``intent_parallel.build_plan`` 的 ``limit``）。于是"扩多宽"直接决定预算利用率：

* 一次扩 10 条，而轮次只取 3 条 → 剩下 7 条占着前沿、把 B 摊成没人花的小份额，
  还让"这轮到底在测什么"变得不可读；
* 一次扩 1 条 → 并行轮永远只有一条意图，等于没并行（这正是 B2 最后一块要补的洞）。

所以宽度 = ``min(max_width, 并发度)``：并行轮能同时吞下几条，就扩几条。四条策略
（项目口径，照做，顺序即降级顺序）：

1. **宽度上限**：每轮最多新增 ``width = min(max_width, 并发度)`` 条，
   ``max_width`` 读 ``AIAS_PLANNER_MAX_WIDTH``（默认 3，clamp 1..8）。
2. **深度衰减**：节点层级 ``d``（**血缘**算出来的层数，根 = 1，用 ``payload["parent_id"]``
   链回推，不加新字段）**超过** ``AIAS_PLANNER_MAX_DEPTH``（默认 6）时不再长新子节点，
   改为在**该节点上**追加**一次**验证意图（:data:`DEEPEN_PROBE`）—— 到顶该做的是
   "把最深的那个结论再验一遍"，不是继续往下挖。口径是严格大于：7 层链的第 7 层
   （``7 > 6``）到顶，第 6 层还能再扩一层。
3. **预算感知**：剩余预算 B 与每条意图的估计成本 c（``intent_parallel.budget_shares``
   的同一口径：``B // width``；调用方也可显式给 ``cost``）比较。**装不下整宽**
   （``B < c × width``）或 B 本身已经耗尽时，只产出 **1 条**（最可能收敛的那条），
   并在计划里标 ``budget_throttled=True`` —— 只扩 1 条不是"放弃"，是把预算集中到
   一个还能跑完的意图上。
4. **指纹去重**：扩展前对该任务的**已有意图**做指纹去重（``fingerprint_intent`` 的
   动作口径；纯文本候选没有动作语义时退回「摘要 + 父节点」的内容口径），
   重复的不新增，计入 ``skipped_dup``。

降级顺序（**写死在这里，调用方不要再各写一份**）
================================================

1. ``AIAS_PLANNER_TOPOLOGY=0`` → 完全走旧策略（旧策略在调用方自己手里，
   本模块**一条意图都不会写**，返回 ``added=0, reason="topology_disabled"``）；
2. 宽度不够（槽位已满 ``slots<=0``）→ 不扩（``frontier_full``）；深度到顶 → 1 条
   ``deepen_probe``；预算不足 → 1 条（``budget_throttled``）；
3. 图不可用（``graph is None`` / 前沿读不到 / ``add_intent`` 抛）→ **不做任何扩展**，
   返回 ``added=0`` + ``degraded`` 原因，**不抛**（扩展失败只是"这轮不扩"，
   不是"任务不能跑"）。

``slots`` 参数专门用来表达"并行轮还剩几个空位"：给了它就 ``width = min(width, slots)``，
``slots<=0`` 直接不扩。这是 worker 侧唯一需要的语义 —— 前沿已经够 N 条时再扩就是
平白多出没人取的意图。

与既有模块的关系
================
* ``intent_parallel``：预算份额口径（``budget_shares``）与指纹口径（``fingerprint_intent``）
  的**唯一来源**，本模块只调用、不重写；
* ``exploration``：写意图走 ``graph.add_intent(payload, priority, origin)``（结构类写，
  串行语义由 ``intent_parallel.IntentWriter`` / per-task 锁负责，本模块不加锁）；
* ``worker._intent_plan``：``build_plan`` **之前**调一次 :func:`expand`（补空位）；
* ``agent.planner``：「下一步扩展策略」那一段调 :func:`expand_tree`（开关关闭时
  逐字走旧路径，本模块零调用）。

观测：每次**真的尝试**扩展都返回 :class:`TopologyDecision`，并落一条
``planner_topology`` 事件（``client.append_event`` 可用就调，不可用/写失败只记 debug，
绝不抛）。
"""

from __future__ import annotations

import hashlib
import inspect
import logging
import os
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence

from .intent_parallel import budget_shares

# 指纹口径只允许有一个来源：优先取 ``intent_parallel``（B2 并行语义层），
# 现阶段它复用了 ``fanout_merge`` 的实现，所以两条路径都接住。
try:  # pragma: no cover - 取决于 intent_parallel 是否转出该名字
    from .intent_parallel import fingerprint_intent  # type: ignore[attr-defined]
except ImportError:  # 现状：定义在 fanout_merge（fanout 也从那里取）
    from .fanout_merge import fingerprint_intent

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------- 常量/口径

ENV_TOPOLOGY = "AIAS_PLANNER_TOPOLOGY"
ENV_MAX_WIDTH = "AIAS_PLANNER_MAX_WIDTH"
ENV_MAX_DEPTH = "AIAS_PLANNER_MAX_DEPTH"

#: 每轮最多新增几条意图（= 并行轮一次能吞下的条数上限）。
DEFAULT_MAX_WIDTH = 3
WIDTH_FLOOR = 1
WIDTH_CEIL = 8

#: 血缘层级上限（根 = 1）；到顶改追加一次验证意图。
DEFAULT_MAX_DEPTH = 6
DEPTH_FLOOR = 1
DEPTH_CEIL = 32

#: 事件名（审计/测试共用一处字面量，别在调用方各写一遍）。
EVENT_NAME = "planner_topology"

#: 到顶时追加的「验证意图」标记（落在 payload 里，worker 侧可据此挑不同 prompt）。
DEEPEN_PROBE = "deepen_probe"

REASON_DISABLED = "topology_disabled"
REASON_GRAPH_UNAVAILABLE = "graph_unavailable"
REASON_FRONTIER_FULL = "frontier_full"
REASON_NO_CANDIDATES = "no_candidates"
REASON_EXPANDED = "expanded"
REASON_DEPTH_LIMITED = "depth_limited"
REASON_BUDGET_THROTTLED = "budget_throttled"
REASON_DUPLICATES_ONLY = "duplicates_only"
REASON_READY = "frontier_ready"


def _env_flag(name: str, default: bool) -> bool:
    """``0/false/off/no/disable/disabled`` 视为关；其余非空值为开（空值取默认）。"""
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return default
    return str(raw).strip().lower() not in ("0", "false", "off", "no", "disable", "disabled")


def _clamp_int(value: Any, low: int, high: int, default: int) -> int:
    """整数 clamp；转不动就用 default（配置写错不该把 planner 打瘸）。"""
    if isinstance(value, bool):
        return default
    try:
        out = int(value)
    except (TypeError, ValueError):
        logger.warning("planner topology bad int %r, fall back to %s", value, default)
        return default
    return max(int(low), min(int(high), out))


def _env_int(name: str, default: int, *, low: int, high: int) -> int:
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return int(default)
    return _clamp_int(raw, low, high, int(default))


async def _maybe_await(value: Any) -> Any:
    """鸭子类型调用：同步实现原样返回，awaitable 才 await。"""
    if inspect.isawaitable(value):
        return await value
    return value


# ---------------------------------------------------------------- 配置


@dataclass(frozen=True)
class TopologyConfig:
    """拓扑扩展的三个旋钮（宽度/深度/开关）；全部 clamp 到合法区间，不静默越界。

    * ``enabled``：``AIAS_PLANNER_TOPOLOGY``（默认开）—— 关掉等于"回到旧策略"，
      调用方的旧路径必须仍然存在（本模块不替它兜底）；
    * ``max_width``：``AIAS_PLANNER_MAX_WIDTH``，默认 3，clamp 1..8；
    * ``max_depth``：``AIAS_PLANNER_MAX_DEPTH``，默认 6，clamp 1..32；节点层级**超过**
      它就"到顶"（不再扩子节点，改追加 1 条验证意图，见 :func:`node_depth`）。
    """

    enabled: bool = True
    max_width: int = DEFAULT_MAX_WIDTH
    max_depth: int = DEFAULT_MAX_DEPTH

    def __post_init__(self) -> None:
        object.__setattr__(self, "enabled", bool(self.enabled))
        object.__setattr__(self, "max_width",
                           _clamp_int(self.max_width, WIDTH_FLOOR, WIDTH_CEIL,
                                      DEFAULT_MAX_WIDTH))
        object.__setattr__(self, "max_depth",
                           _clamp_int(self.max_depth, DEPTH_FLOOR, DEPTH_CEIL,
                                      DEFAULT_MAX_DEPTH))

    @classmethod
    def from_env(cls) -> "TopologyConfig":
        """环境变量 → 配置（每次现读，测试里 monkeypatch 立刻生效）。"""
        return cls(
            enabled=_env_flag(ENV_TOPOLOGY, True),
            max_width=_env_int(ENV_MAX_WIDTH, DEFAULT_MAX_WIDTH,
                               low=WIDTH_FLOOR, high=WIDTH_CEIL),
            max_depth=_env_int(ENV_MAX_DEPTH, DEFAULT_MAX_DEPTH,
                               low=DEPTH_FLOOR, high=DEPTH_CEIL),
        )


def config_from_env() -> TopologyConfig:
    """:meth:`TopologyConfig.from_env` 的函数式别名（调用方少写一层）。"""
    return TopologyConfig.from_env()


def enabled(config: TopologyConfig | None = None) -> bool:
    """开关：``AIAS_PLANNER_TOPOLOGY=0`` → False（调用方据此走旧策略）。"""
    return bool((config or TopologyConfig.from_env()).enabled)


def max_width(config: TopologyConfig | None = None) -> int:
    """宽度上限（默认 3，clamp 1..8）。"""
    return int((config or TopologyConfig.from_env()).max_width)


def max_depth(config: TopologyConfig | None = None) -> int:
    """血缘层级上限（默认 6，clamp 1..32）。"""
    return int((config or TopologyConfig.from_env()).max_depth)


# ---------------------------------------------------------------- 宽度/成本


def plan_width(concurrency: Any, maximum: Any = None) -> int:
    """``width = min(max_width, 并发度)``，至少 1。

    并发度写坏（0/负数/乱码）按 1 算：宁可窄，不要因为配置把一轮扩成 8 条
    没人取的意图。
    """
    cap = _clamp_int(maximum, WIDTH_FLOOR, WIDTH_CEIL, DEFAULT_MAX_WIDTH) \
        if maximum is not None else max_width()
    try:
        limit = int(concurrency)
    except (TypeError, ValueError):
        limit = 1
    return max(1, min(int(cap), max(1, limit)))


def fanout_width(config: TopologyConfig | None = None) -> int:
    """planner 侧的扩展宽度：``min(max_width, 并行轮并发度)``。

    并发度取 ``fanout.FanOutConfig.from_env().limit``（``AIAS_FANOUT`` /
    ``AIAS_FANOUT_CONCURRENCY``）；取不到配置就按 1 算（窄总比乱扩安全）。
    """
    cfg = config or config_from_env()
    try:
        from .fanout import FanOutConfig

        concurrency = int(FanOutConfig.from_env().limit)
    except Exception as exc:  # noqa: BLE001 配置写坏 = 这轮扩窄一点，不是扩展失败
        logger.warning("planner topology cannot read fanout config, width=1: %s", exc)
        concurrency = 1
    return plan_width(concurrency, cfg.max_width)


def intent_cost(remaining: Any, width: Any) -> int:
    """单条意图的估计成本 c：与 ``intent_parallel.budget_shares`` **同一口径**。

    ``budget_shares(B, width)[0]`` = ``B // width``（余数给最后一个 worker，
    所以第一条就是整除商）。B 或 width 不可用时给 0（= 不做预算节流）。
    """
    try:
        count = max(1, int(width))
        total = max(0, int(remaining))
    except (TypeError, ValueError):
        return 0
    shares = budget_shares(total, count)
    return int(shares[0]) if shares else 0


def budget_allows(remaining: Any, cost: Any, width: Any) -> bool:
    """B 是否装得下「整宽」：``B >= c × width``。

    这是 :func:`intent_cost` 的逆判据，也是"预算节流"的唯一条件 ——
    装不下整宽就退成 1 条，而不是按 1 条的成本去比（那永远不会触发，
    :func:`intent_cost` 的默认值恰好就是 ``B // width``）。
    """
    try:
        unit = max(0, int(cost))
        count = max(1, int(width))
        total = int(remaining)
    except (TypeError, ValueError):
        return True
    return total >= unit * count


# ---------------------------------------------------------------- 节点/血缘


def _payload_of(node: Any) -> Dict[str, Any]:
    """节点 → payload（dict 本身就是 payload；对象读 ``payload``；找不到给空 dict）。"""
    if isinstance(node, Mapping):
        nested = node.get("payload")
        return dict(nested) if isinstance(nested, Mapping) else dict(node)
    payload = getattr(node, "payload", None)
    if isinstance(payload, Mapping):
        return dict(payload)
    return {}


def _id_of(node: Any) -> str:
    """节点/意图 id → 字符串（映射认 id/intent_id，对象认 id/intent_id）。"""
    if isinstance(node, Mapping):
        for key in ("intent_id", "id"):
            value = node.get(key)
            if value not in (None, ""):
                return str(value).strip()
        return ""
    for name in ("intent_id", "id"):
        value = getattr(node, name, None)
        if value not in (None, ""):
            return str(value).strip()
    return ""


def _parent_id(node: Any) -> str:
    """``payload["parent_id"]``（血缘的唯一来源；没有就给空串）。"""
    value = _payload_of(node).get("parent_id")
    if value in (None, ""):
        return ""
    return str(value).strip()


def _summary_of(node: Any) -> str:
    """人类摘要：summary → title → claim → goal（树/图两种 payload 都认）。"""
    payload = _payload_of(node)
    for key in ("summary", "title", "claim", "goal"):
        value = payload.get(key)
        if value not in (None, ""):
            return str(value).strip()
    if callable(getattr(node, "summary", None)):  # GraphNode.summary()
        try:
            return str(node.summary()).strip()
        except Exception:  # noqa: BLE001 摘要函数坏掉不影响扩展
            return ""
    return ""


def node_depth(node: Any, lookup: Callable[[Any], Any] | None = None,
               *, limit: int = 64) -> int:
    """节点层级（根 = 1），**只用血缘算**：``payload["parent_id"]`` 一条链回到根。

    三个刻意的取舍：

    * 不读 ``anchors``：锚点是资产，不是血缘，混进来会把"深度"算成"关联了多少资产"；
    * 不新增字段：图里的节点只有 ``payload``，加一个 ``depth`` 字段就得在
      ``add_intent`` 里维护两处真相；
    * 链断了（父节点不在图里）或成环 → 就地停，返回已走到的层数（不会死循环）。
    """
    seen: set[str] = set()
    depth = 1
    current = node
    while True:
        parent_id = _parent_id(current)
        if not parent_id:
            return depth
        current_id = _id_of(current)
        if current_id:
            seen.add(current_id)
        if parent_id in seen or depth >= max(1, int(limit)):
            return depth
        if lookup is None:
            return depth
        try:
            nxt = lookup(parent_id)
        except Exception:  # noqa: BLE001 父节点查不到 = 链断，就地停
            return depth
        if nxt is None:
            return depth
        depth += 1
        current = nxt


def _graph_lookup(graph: Any) -> Callable[[Any], Any] | None:
    """图的单节点读取函数（``get_intent`` / ``get_node`` 都认；都没有 → None）。"""
    for name in ("get_intent", "get_node"):
        method = getattr(graph, name, None)
        if callable(method):
            return method
    return None


# ---------------------------------------------------------------- 指纹


def fingerprint_of(intent: Any) -> str:
    """候选/意图的指纹，两种口径按顺序取：

    1. ``intent_parallel.fingerprint_intent``（= ``tool | args | target``）：有动作语义的
       意图用它 —— 这是"同一个动作"的唯一判据；
    2. 纯文本候选（只有 summary/parent_id，没有 tool/args）时退回「摘要 + 父节点」的
       内容口径：否则所有文本意图的指纹都是空串，去重等于没做。

    两种口径都判不出来（空摘要 + 无父节点）→ 空串 = 不参与去重（宁可多一条，
    也不要因为"都是空"把不同分支折成一条）。
    """
    try:
        value = fingerprint_intent(intent)
    except Exception as exc:  # noqa: BLE001 指纹算不出来只能退回内容口径
        logger.debug("fingerprint_intent failed: %s", exc)
        value = ""
    if value:
        return str(value)
    material = f"{_summary_of(intent)}|{_parent_id(intent)}"
    if not material.strip("|"):
        return ""
    return "content:" + hashlib.sha1(material.encode("utf-8")).hexdigest()[:32]


# ---------------------------------------------------------------- 结局


@dataclass
class TopologyDecision:
    """一轮扩展的结局（**唯一**观测面：测试与事件都读它）。

    七个核心字段的口径：

    * ``added``：真写进图的意图条数（= ``len(gained)``）；
    * ``skipped_dup``：被指纹去重挡掉的候选数；
    * ``width``：本轮允许新增的上限（``min(max_width, 并发度)``，再被槽位夹一次）；
      ``frontier_full`` / ``topology_disabled`` / ``graph_unavailable`` 时是 0
      （"这轮一条都不该扩"），其余情况保持不变 —— 所以"宽度 3 但只扩了 1 条"
      （预算节流）在事件里读得出来；
    * ``depth_limited``：因为层级到顶而没能长成子节点的候选数；
    * ``budget_throttled``：预算装不下整宽 → 只产出 1 条（本条为 True）；
    * ``reason``：见 :data:`REASON_*`（一个字符串，好写进事件/日志）；
    * ``depth_max``：本轮生效的层级上限（= 配置值）。
    """

    added: int = 0
    skipped_dup: int = 0
    width: int = 0
    depth_limited: int = 0
    budget_throttled: bool = False
    reason: str = ""
    depth_max: int = 0
    # 以下是观测细节：不改上面七个字段的语义，只让事件更容易读。
    enabled: bool = True
    deepen: int = 0
    candidates: int = 0
    cost: int = 0
    remaining: int = 0
    gained: List[str] = field(default_factory=list)
    changed: bool = False
    degraded: str = ""

    @property
    def expanded(self) -> bool:
        """本轮真的扩出了东西。"""
        return int(self.added) > 0

    def as_dict(self) -> Dict[str, Any]:
        """JSON 安全视图（事件 payload 用它，不含节点对象）。"""
        return {
            "added": int(self.added),
            "skipped_dup": int(self.skipped_dup),
            "width": int(self.width),
            "depth_limited": int(self.depth_limited),
            "budget_throttled": bool(self.budget_throttled),
            "reason": str(self.reason),
            "depth_max": int(self.depth_max),
            "enabled": bool(self.enabled),
            "deepen": int(self.deepen),
            "candidates": int(self.candidates),
            "cost": int(self.cost),
            "remaining": int(self.remaining),
            "gained": [str(item) for item in self.gained[:16]],
            "changed": bool(self.changed),
            "degraded": str(self.degraded),
        }


# ---------------------------------------------------------------- 候选生成


def _child_payload(parent: Any, *, index: int, level: int) -> Dict[str, Any]:
    """父节点 → 一条可并行子意图的 payload（**不带 tool/args**）。

    为什么不复制父节点的 tool/args：``service.step`` 会拿意图的 tool/args 直接执行，
    复制一份等于"把同一个请求再打一遍"（``fanout`` 那边还会把它判成
    ``skipped_dup``）。子意图只带目标与血缘，工具由帧决策自己选 ——
    与 ``service._exploration_begin`` 造的意图形状一致。
    """
    parent_id = _id_of(parent)
    summary = _summary_of(parent) or (f"intent#{parent_id}" if parent_id else "root")
    return {
        "summary": f"{summary} · 并行分支 {int(index) + 1}",
        "parent_id": parent_id,
        "branch": int(index),
        "depth": int(level) + 1,
        "origin": "planner_topology",
    }


def _deepen_payload(*, parent_id: Any, summary: Any, level: int) -> Dict[str, Any]:
    """层级到顶时的「再验一次」意图（:data:`DEEPEN_PROBE`）。

    刻意**不长新分支**：到顶的节点该做的是把已有结论再验一遍（拿到可复现证据），
    而不是继续往下挖 —— 后者只会把预算摊到一条谁也没时间回看的链上。
    """
    parent_text = str(parent_id or "").strip()
    label = str(summary or "").strip() or (f"intent#{parent_text}" if parent_text else "root")
    return {
        "summary": f"深度到顶（level={int(level)}）：在「{label}」上追加一次验证意图",
        "parent_id": parent_text,
        "probe": DEEPEN_PROBE,
        "verify": True,
        "depth": int(level),
        "origin": "planner_topology",
    }


# ---------------------------------------------------------------- 宿主读写


def _graph_intents(graph: Any) -> List[Any]:
    """图里的**已有意图**（去重的基线）；读不到 → 空列表（去重退化成只用调用方给的）。"""
    for name in ("list_intents", "intents"):
        method = getattr(graph, name, None)
        if callable(method):
            try:
                return list(method())
            except Exception as exc:  # noqa: BLE001 读不到不影响扩展，只影响去重粒度
                logger.debug("planner topology list_intents failed: %s", exc)
                return []
    pool = getattr(graph, "_intents", None)
    if isinstance(pool, Mapping):
        return list(pool.values())
    return []


def _parent_pool(graph: Any, want: int) -> List[Any]:
    """父节点池：先取**前沿**（真正等着干活的那些），空了再退回"最近的意图"。

    为什么要有第二种：前沿空了恰恰是"该扩"的时刻（worker 每步都会把意图 claim 掉），
    这时唯一合理的扩展起点是**最近做过的那些意图** —— 从它们身上长分支，
    比凭空造一个没有血缘的意图更可解释（深度/去重都还得靠血缘）。
    """
    count = max(1, int(want))
    pool: List[Any] = []
    frontier = getattr(graph, "frontier", None)
    if callable(frontier):
        try:
            pool = list(frontier(limit=count))
        except Exception as exc:  # noqa: BLE001 前沿读不到 → 下面退到最近意图
            logger.debug("planner topology frontier failed: %s", exc)
            pool = []
    if pool:
        return pool[:count]
    items = _graph_intents(graph)
    if not items:
        return []
    items.sort(key=lambda node: _sort_id(node), reverse=True)   # 最新的在前
    return items[:count]


def _sort_id(node: Any) -> int:
    try:
        return int(_id_of(node) or 0)
    except (TypeError, ValueError):
        return 0


async def _write_intent(graph: Any, add: Callable[[Mapping[str, Any]], Any] | None,
                        payload: Mapping[str, Any], *, origin: str) -> Any:
    """落一条意图：显式 ``add`` 优先，其次 ``graph.add_intent``（结构类写）。"""
    if callable(add):
        return await _maybe_await(add(payload))
    method = getattr(graph, "add_intent", None)
    if not callable(method):
        raise AttributeError("graph has no add_intent()")
    return await _maybe_await(method(dict(payload), 0, None, str(origin)))


# ---------------------------------------------------------------- 事件


async def report(task_id: Any, decision: TopologyDecision, *,
                 client: Any = None) -> bool:
    """落一条 ``planner_topology`` 事件（尽力而为；没有 client/写失败 → False，不抛）。"""
    append = getattr(client, "append_event", None)
    if not callable(append):
        return False
    try:
        await _maybe_await(append(str(task_id or ""), EVENT_NAME, decision.as_dict()))
        return True
    except Exception as exc:  # noqa: BLE001 审计写失败不能拖垮扩展/主循环
        logger.debug("planner_topology event failed (task=%s): %s", task_id or "-", exc)
        return False


# ---------------------------------------------------------------- 主入口


async def expand(*, graph: Any = None, task_id: Any = "", parents: Sequence[Any] | None = None,
                 candidates: Sequence[Any] | None = None,
                 existing: Sequence[Any] | None = None,
                 concurrency: Any = 1, width: Any = None, slots: Any = None,
                 remaining_budget: Any = None, cost: Any = None,
                 config: TopologyConfig | None = None, client: Any = None,
                 add: Callable[[Mapping[str, Any]], Any] | None = None,
                 origin: str = "planner") -> TopologyDecision:
    """扩一轮：宽度 → 深度 → 指纹去重 → 预算节流 → 落库 → 记事件。

    ``graph`` 是探索图（宿主）；只想要"按策略算 + 落一条"而不碰图时，传 ``add=callable``
    即可（planner 的假设树走 :func:`expand_tree` 就是这条路）。图不可用 → ``added=0``，
    绝不抛。
    """
    cfg = config or config_from_env()
    remaining = _clamp_remaining(remaining_budget)
    decision = TopologyDecision(enabled=bool(cfg.enabled), depth_max=int(cfg.max_depth),
                               remaining=int(remaining if remaining is not None else 0))
    if not cfg.enabled:
        decision.reason = REASON_DISABLED
        return decision
    if graph is None and not callable(add):
        decision.reason = REASON_GRAPH_UNAVAILABLE
        decision.degraded = "graph_unavailable: no exploration graph"
        return decision

    # 1) 宽度：max_width ∩ 并发度，再被"剩余槽位"夹一次。
    #    显式 width 也要过 clamp —— 传进来的可能是 "3"/99/bool 之类的脏值。
    raw_width = width if width is not None else plan_width(concurrency, cfg.max_width)
    limit = _clamp_int(raw_width, WIDTH_FLOOR, WIDTH_CEIL, int(cfg.max_width))
    if slots is not None:
        try:
            free = max(0, int(slots))
        except (TypeError, ValueError):
            free = 0
        if free <= 0:
            decision.width = 0
            decision.reason = REASON_FRONTIER_FULL
            await report(task_id, decision, client=client)
            return decision
        limit = min(limit, free)
    decision.width = limit

    # 2) 父节点池 + 已有意图（去重基线）。
    lookup = _graph_lookup(graph)
    pool = [item for item in (parents or ()) if item is not None]
    if not pool and graph is not None:
        pool = _parent_pool(graph, limit * 4)
    known: List[Any] = [item for item in (existing or ())]
    if graph is not None:
        known.extend(_graph_intents(graph))
    seen: List[str] = []
    for item in known:
        fp = fingerprint_of(item)
        if fp and fp not in seen:
            seen.append(fp)

    # 3) 候选：显式 candidates 优先；否则按父节点分叉（父多则分散、父少则多叉）。
    entries: List[tuple[Dict[str, Any], int]] = []
    if candidates:
        for item in candidates:
            payload = dict(item) if isinstance(item, Mapping) else {"summary": str(item)}
            parent_id = str(payload.get("parent_id") or "").strip()
            parent = _lookup_parent(parent_id, lookup, pool)
            level = node_depth(parent, lookup) if parent is not None else 1
            entries.append((payload, level))
    elif pool:
        per_parent = max(1, -(-limit // max(1, len(pool))))   # ceil(limit / len(pool))
        for parent in pool:
            level = node_depth(parent, lookup)
            for branch in range(per_parent):
                entries.append((_child_payload(parent, index=branch, level=level), level))
    decision.candidates = len(entries)
    if not entries:
        decision.reason = REASON_NO_CANDIDATES
        await report(task_id, decision, client=client)
        return decision

    # 4) 深度衰减：层级**超过** max_depth 的节点不再长新子节点，改成"在该节点上再验一次"。
    #    层级根 = 1，所以"7 层链的第 7 层（7 > 6）到顶"，6 层仍可再扩一层。
    allowed: List[Dict[str, Any]] = []
    limited: List[tuple[Dict[str, Any], int]] = []
    for payload, level in entries:
        if int(level) > int(cfg.max_depth):
            limited.append((payload, level))
            decision.depth_limited += 1
            continue
        allowed.append(payload)

    selected: List[Dict[str, Any]] = []
    if limited:
        deepest = max(limited, key=lambda item: int(item[1]))
        payload = _deepen_payload(parent_id=deepest[0].get("parent_id") or "",
                                  summary=str(deepest[0].get("summary") or ""),
                                  level=int(deepest[1]))
        fp = fingerprint_of(payload)
        if fp and fp in seen:
            decision.skipped_dup += 1
            decision.reason = REASON_DEPTH_LIMITED
        else:
            seen.append(fp)
            selected = [payload]
            decision.deepen = 1
            decision.reason = REASON_DEPTH_LIMITED
    else:
        for payload in allowed:
            fp = fingerprint_of(payload)
            if fp and fp in seen:
                decision.skipped_dup += 1
                continue
            if fp:
                seen.append(fp)
            selected.append(payload)
            if len(selected) >= limit:
                break
        if not selected and decision.skipped_dup:
            decision.reason = REASON_DUPLICATES_ONLY

    # 5) 预算感知：装不下整宽（或 B 已耗尽）→ 只留 1 条最可能收敛的。
    if selected:
        unit = cost if cost is not None else intent_cost(remaining, limit)
        try:
            decision.cost = max(0, int(unit))
        except (TypeError, ValueError):
            decision.cost = 0
        if remaining is not None and (
                int(remaining) <= 0
                or not budget_allows(remaining, decision.cost, limit)):
            decision.budget_throttled = True
            selected = selected[:1]
        if decision.budget_throttled:
            decision.reason = REASON_BUDGET_THROTTLED

    # 6) 落库：一条失败就停（图坏了再写只会刷一串同样的错），added 只数真写成的。
    for payload in selected:
        try:
            value = await _write_intent(graph, add, payload, origin=origin)
        except Exception as exc:  # noqa: BLE001 结构写失败 = 这轮不扩，不是任务失败
            decision.degraded = f"add_intent: {type(exc).__name__}: {exc}"[:300]
            logger.warning("planner topology add_intent failed (task=%s): %s",
                           task_id or "-", decision.degraded)
            break
        decision.added += 1
        if value not in (None, ""):
            decision.gained.append(str(value))

    if decision.added and not decision.budget_throttled and not decision.depth_limited:
        decision.reason = REASON_EXPANDED
    decision.changed = decision.added > 0
    await report(task_id, decision, client=client)
    return decision


def _clamp_remaining(value: Any) -> Optional[int]:
    """剩余预算 → int；未知（None / 转不动）→ None（= 不做预算节流）。"""
    if value is None:
        return None
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return None


def _lookup_parent(parent_id: str, lookup: Callable[[Any], Any] | None,
                   pool: Sequence[Any]) -> Any:
    """候选的父节点：先按 id 查（图/池里），查不到就当无父（层级 1）。"""
    if not parent_id:
        return None
    for item in pool:
        if _id_of(item) == parent_id:
            return item
    if lookup is None:
        return None
    try:
        return lookup(parent_id)
    except Exception:  # noqa: BLE001 父节点不在图里 = 链断
        return None


async def expand_tree(tree: Mapping[str, Any] | None, *, parent: Any = None,
                      concurrency: Any = 1, width: Any = None,
                      remaining_budget: Any = None, cost: Any = 1,
                      config: TopologyConfig | None = None, client: Any = None,
                      task_id: Any = "") -> TopologyDecision:
    """假设树（planner 控制面）上的同一套策略。

    宿主是 ``tree["hypotheses"]``：``parent_id`` 已有（``tree.add_hypothesis`` 就写它），
    所以血缘/深度/去重全部复用 :func:`expand`；新增假设走 ``add_hypothesis``，
    payload 的 ``summary`` 就是新假设的 ``claim``。``cost`` 默认 1（一条假设 ≈ 一步）。
    """
    cfg = config or config_from_env()
    if not cfg.enabled:
        return TopologyDecision(enabled=False, reason=REASON_DISABLED)
    if not isinstance(tree, Mapping):
        return TopologyDecision(enabled=bool(cfg.enabled), reason=REASON_GRAPH_UNAVAILABLE,
                                degraded="graph_unavailable: tree is not a mapping")
    hypotheses = [item for item in (tree.get("hypotheses") or []) if isinstance(item, Mapping)]
    active = parent if isinstance(parent, Mapping) else (hypotheses[-1] if hypotheses else None)
    pool: List[Any] = [active] if active else []
    wide = int(width) if width is not None else fanout_width(cfg)
    return await expand(
        graph=None, task_id=task_id, parents=pool, existing=hypotheses,
        width=wide, remaining_budget=remaining_budget, cost=cost, config=cfg,
        client=client, add=_tree_add(tree), origin="planner_topology",
    )


def _tree_add(tree: Mapping[str, Any]) -> Callable[[Mapping[str, Any]], Any]:
    """``add_hypothesis`` 适配器：payload → 一条新假设，返回它的 id。"""
    def _add(payload: Mapping[str, Any]) -> Any:
        from app.agent.tree import add_hypothesis

        probe = str(payload.get("probe") or "")
        item = add_hypothesis(
            tree,                                                # type: ignore[arg-type]
            str(payload.get("summary") or "拓扑扩展"),
            dimension=str(payload.get("dimension") or ("verify" if probe else "pivot")),  # tree 侧 pivot-hypothesis 分支
            parent_id=str(payload.get("parent_id") or ""),
        )
        return (item or {}).get("id") if isinstance(item, Mapping) else None
    return _add


__all__ = [
    "DEFAULT_MAX_DEPTH",
    "DEFAULT_MAX_WIDTH",
    "DEEPEN_PROBE",
    "DEPTH_CEIL",
    "DEPTH_FLOOR",
    "ENV_MAX_DEPTH",
    "ENV_MAX_WIDTH",
    "ENV_TOPOLOGY",
    "EVENT_NAME",
    "REASON_BUDGET_THROTTLED",
    "REASON_DEPTH_LIMITED",
    "REASON_DISABLED",
    "REASON_DUPLICATES_ONLY",
    "REASON_EXPANDED",
    "REASON_FRONTIER_FULL",
    "REASON_GRAPH_UNAVAILABLE",
    "REASON_NO_CANDIDATES",
    "REASON_READY",
    "TopologyConfig",
    "TopologyDecision",
    "WIDTH_CEIL",
    "WIDTH_FLOOR",
    "budget_allows",
    "config_from_env",
    "enabled",
    "expand",
    "expand_tree",
    "fanout_width",
    "fingerprint_of",
    "intent_cost",
    "max_depth",
    "max_width",
    "node_depth",
    "plan_width",
    "report",
]
