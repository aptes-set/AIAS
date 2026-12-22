"""S3-02 上下文压实：minor 折叠 / major 重压 / liveness 存活判定 / cooldown 冷却。

算法来源是**只读**参考实现 ``D:\\projects\\_artex\\ARTEX-main\\agent\\compaction.go``
（548 行，锚点行数精确冻结）。ARTEX 把"冷节点纯算法"（coldgraph）和 store/LLM
（db/digest + provider）焊在一起；本模块只保留纯算法那一半，重写成 Python 纯函数：
零网络 I/O、零随机、零时钟（"第几步"全部由参数传入）、零全局可变状态——连记账都是纯的
（``apply_compaction`` 返回新 state，不改入参）。

一、与 ARTEX ``compaction.go`` 的函数对齐清单
=============================================
- ``NewCompactor`` / ``Compactor`` → 顶部阈值常量 + ``empty_state``：§7 n=20 / m=8 / R=6 / K=2
- ``OnPlannerRound`` → ``should_compact``：每轮判一次，阈值命中且不在冷却才压
- ``maintain`` → ``liveness``：只统计冷热与未压实量，不调模型
- ``minor`` → ``minor_compact``：只折未覆盖的低价值步（tiered append）
- ``major`` → ``major_compact``：回源重写成四段式 + digest（§5.1/§5.2）
- ``foldBlock`` → ``_fold_item`` / ``_archive_item``：块 < K(=2) 不折，退化单例跳过
- ``generationFor`` → ``digest["generation"]``：major 代次 +1；签名没变沿用旧代次（§5.3）
- ``tryStart`` / ``finish`` → ``compaction_decision`` 的 cooldown 闸门：冷却 + 串行 + 连压上限
- ``digestPayload`` / ``digestSigGen`` → ``_build_digest`` / ``_content_signature``
- ``buildCompressionInput`` → ``event_line`` / ``_render_sections``：成员渲染（带 id / kind）
- ``compressionSystemPrompt`` / ``compress``（真 LLM）→ 四段式确定性模板（§4 约束落成模板）

二、Python 侧刻意不同的地方
===========================
1. **没有图**：ARTEX 的冷热走 ``coldGraph.hotSet``（沿血缘边向上标记活跃意图的祖先）。
   Python 侧的探索保存的是事件流（step/tool/args/evidence），没有边表，所以"冷"改按事件
   价值 + 停滞程度判定：``liveness`` 的 active 视为热（不压），stalled/compactable 视为冷
   （可压）。等价点是：还能长出新证据的链条不折，重复/心跳/无进展的才折。
2. **不落库**：全部 dict in / dict out；``apply_compaction`` 只给"压完该长什么样"。
3. **cooldown 的单位是步**：纯函数不读时钟，``COOLDOWN_STEPS = 60`` 保留 §7 数值，含义是
   60 步；需要秒级语义时由调用方把步号换成心跳计数。
4. **LLM 换成确定性模板**：§4 的 provider 调用产出不可断言；这里把 prompt 的约束落成模板
   （分段、带 id、正向陈述），同一输入永远同一输出，且"摘要一定来自输入"可直接断言（B-8）。
5. **有硬预算**：ARTEX 靠 ``MaxTokens=1500`` 软约束；这里超预算按「已证伪 → 已证实 → 截长行」
   的优先级裁剪，状态段与前沿段永远保留。

三、对外接口
============
``minor_compact(events, *, keep_last, budget)`` / ``major_compact(state, *, budget)`` /
``liveness(state, *, window, stall_steps, budget)`` /
``should_compact(state, *, min_steps, cooldown_steps, max_runs)`` /
``compress_view(state, *, budget, keep_last) -> {view, digest, saved_tokens, mode}``。
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from typing import Any

# ---------------------------------------------------------------- §7 阈值（对齐 ARTEX）
MINOR_THRESHOLD_N = 20      # §7 N=20：未压实的可折叠步数到 20 → 该 minor 了
MAJOR_THRESHOLD_M = 8       # §7 M=8：活动 digest 段数到 8 → 该 major 回源重压
COOLDOWN_STEPS = 60         # §7 cooldown 60s → 纯函数改成"步"（不读时钟）
COLD_DEBOUNCE_R = 6         # §7 R=6：连续 R 轮不动才算冷（对应 stalled 判定）
MIN_BLOCK_K = 2             # §7 K=2：只有 <2 的退化单例不折
MAX_CONSECUTIVE_RUNS = 3    # 连压上限：连压 3 次还没新证据就停手，别把上下文压成空壳
MINOR_KEEP_LAST = 8         # minor 永远逐字保留最近 8 步（hot 尾巴不入压实）
MINOR_BUDGET, MAJOR_BUDGET = 6000, 2400
MAJOR_ESCALATE_RATIO = 1.5  # 源体积超预算 1.5 倍 → 直接 major（minor 省不回预算）
PRESSURE_RATIO = 0.75       # 体积压力：token 总量 ≥ 预算的 75%
DUP_RATE_TRIGGER = 0.5      # 重复率：窗口内一半以上是重复调用
LIVENESS_WINDOW, STALL_STEPS = 8, COLD_DEBOUNCE_R   # 存活只看最近 8 步；停 6 步算停滞
MIN_FOLD_TRIGGER = 4        # 至少 4 条可折叠步才谈得上"可压实"
MIN_STEPS_TRIGGER = MINOR_THRESHOLD_N   # should_compact 的 min_steps 默认值
EVENT_TEXT_LIMIT, ARGS_LIMIT, TRUNC_TEXT = 180, 120, 96
FOLD_SAMPLE_LIMIT, ARCHIVE_EVIDENCE_LIMIT, EXCERPT_LIMIT, SIGNATURE_LEN = 60, 4, 48, 16

HEARTBEAT_TOOLS = frozenset({"heartbeat", "noop", "no-op", "ping", "keepalive", "wait", "sleep"})
HEARTBEAT_KINDS = frozenset({"heartbeat", "noop", "tick"})
PROVEN_STATUSES = frozenset({"proven", "confirmed", "true", "verified"})
REFUTED_STATUSES = frozenset({"refuted", "disproven", "false", "rejected"})
ATTEMPT_STATUSES = ("open", "verifying", "exhausted", "duplicate", "refuted")
LIVE_ATTEMPT_STATUSES, DEAD_ATTEMPT_STATUSES = ("open", "verifying"), ("exhausted", "duplicate", "refuted")
SECTION_ORDER = ("state", "proven", "refuted", "frontier")
SECTION_TITLES = {"state": "状态", "proven": "已证实", "refuted": "已证伪", "frontier": "前沿"}


# ---------------------------------------------------------------- 异常
class CompactionError(Exception):
    """压实参数/状态非法（B-8：宁可显式报错，也不要静默压出空壳）。"""


class InvalidBudgetError(CompactionError, ValueError):
    """预算非法：不是正整数。"""


class InvalidEventError(CompactionError, TypeError):
    """事件结构非法：不是 mapping / step 不是整数 / evidence 不是标量列表。"""


class InvalidStateError(CompactionError, TypeError):
    """state 非法：不是 mapping，或 compaction/facts/attempts 字段类型不对。"""


# ---------------------------------------------------------------- token 估算
def _is_wide(char: str) -> bool:
    """CJK / 全角 / 假名 / 谚文按 1 token 估；其余按 4 字符 1 token 估。"""
    code = ord(char)
    return (0x2E80 <= code <= 0x9FFF or 0xF900 <= code <= 0xFAFF
            or 0xFF00 <= code <= 0xFFEF or 0x3040 <= code <= 0x30FF
            or 0xAC00 <= code <= 0xD7AF)


def estimate_tokens(text: Any) -> int:
    """确定性 token 估算（不引 tokenizer，保证零依赖、零随机、零网络）。"""
    if text is None:
        return 0
    if not isinstance(text, str):
        text = str(text)
    if not text:
        return 0
    wide = sum(1 for char in text if _is_wide(char))
    return max(1, wide + (len(text) - wide + 3) // 4)


def check_budget(budget: Any) -> int:
    """预算必须是正整数：非法预算要炸，而不是按 0 预算把上下文压没。"""
    if isinstance(budget, bool) or not isinstance(budget, int):
        raise InvalidBudgetError(f"budget must be a positive int, got {budget!r}")
    if budget <= 0:
        raise InvalidBudgetError(f"budget must be > 0, got {budget}")
    return int(budget)


def _as_int(value: Any, *, name: str, default: int | None = None, minimum: int = 0) -> int:
    """把计数读成 int；bool / 字符串 / 负数一律拒绝（脏数据不许蒙混）。"""
    if value is None:
        if default is None:
            raise InvalidStateError(f"{name} is required")
        return int(default)
    if isinstance(value, bool) or not isinstance(value, int):
        raise InvalidStateError(f"{name} must be int, got {type(value).__name__}")
    if value < minimum:
        raise InvalidStateError(f"{name} must be >= {minimum}, got {value}")
    return int(value)


# ---------------------------------------------------------------- 归一化
def canonical_args(args: Any) -> str:
    """参数规范化成稳定字符串：同一调用 → 同一串 → 同一签名。"""
    if args is None:
        return ""
    if isinstance(args, str):
        return args.strip()
    if isinstance(args, Mapping):
        try:
            return json.dumps({str(k): args[k] for k in sorted(args, key=str)},
                              ensure_ascii=False, sort_keys=True, default=str)
        except (TypeError, ValueError):     # 不可序列化的怪参数：退化成 str
            return str(dict(args))
    if isinstance(args, (list, tuple)):
        try:
            return json.dumps(list(args), ensure_ascii=False, default=str)
        except (TypeError, ValueError):
            return str(list(args))
    return str(args)


def _signature(*parts: str) -> str:
    return hashlib.sha1("\x1f".join(parts).encode("utf-8", "replace")).hexdigest()[:SIGNATURE_LEN]


def _id_list(value: Any, *, name: str) -> list[str]:
    """证据 id 列表：标量列表 → 去重字符串列表；单个字符串当单元素列表。"""
    if value is None:
        return []
    if isinstance(value, str):
        return [value.strip()] if value.strip() else []
    if isinstance(value, Mapping):
        raise InvalidEventError(f"{name} must be a list of scalars, not a mapping")
    if not isinstance(value, Iterable):
        raise InvalidEventError(f"{name} must be a list of scalars, got {type(value).__name__}")
    out: list[str] = []
    for item in value:
        if isinstance(item, (Mapping, list, tuple, set)):
            raise InvalidEventError(f"{name} items must be scalars, got {type(item).__name__}")
        text = str(item).strip()
        if text and text not in out:
            out.append(text)
    return out


def normalize_event(raw: Any, index: int = 0) -> dict[str, Any]:
    """单条事件归一化。结构非法直接抛 InvalidEventError（不许兜底成空事件）。"""
    if not isinstance(raw, Mapping):
        raise InvalidEventError(f"event #{index} must be a mapping, got {type(raw).__name__}")
    step = raw.get("step")
    step = index + 1 if step is None else step
    if isinstance(step, bool) or not isinstance(step, int) or step < 0:
        raise InvalidEventError(f"event #{index} step must be a non-negative int, got {step!r}")
    tool = str(raw.get("tool") or raw.get("action") or "").strip()
    kind = str(raw.get("kind") or "").strip().lower()
    text = raw.get("text")
    if text is None:
        text = raw.get("summary") or raw.get("line") or ""
    if not isinstance(text, str):
        text = str(text)
    evidence_raw = raw.get("evidence_ids")
    evidence = _id_list(raw.get("evidence") if evidence_raw is None else evidence_raw,
                        name=f"event #{index} evidence_ids")
    tokens = raw.get("tokens")
    if tokens is not None:
        if isinstance(tokens, bool) or not isinstance(tokens, int) or tokens < 0:
            raise InvalidEventError(f"event #{index} tokens must be a non-negative int,"
                                    f" got {tokens!r}")
    heartbeat = bool(raw.get("heartbeat")) or kind in HEARTBEAT_KINDS \
        or tool.lower() in HEARTBEAT_TOOLS
    if heartbeat and evidence:      # 带证据的 ping 不是纯心跳，别当垃圾折掉
        heartbeat = False
    args_text = canonical_args(raw.get("args") if "args" in raw else raw.get("arguments"))
    return {
        "step": int(step), "tool": tool, "kind": kind, "text": text,
        "status": str(raw.get("status") or "ok").strip().lower(),
        "evidence": tuple(evidence), "tokens": tokens, "heartbeat": heartbeat,
        "args": args_text, "signature": _signature(tool.lower(), args_text),
    }


def _iterable_of(raw: Any, *, name: str) -> Iterable[Any]:
    if isinstance(raw, (str, bytes, Mapping)):
        raise InvalidStateError(f"{name} must be a list of mappings")
    if not isinstance(raw, Iterable):
        raise InvalidStateError(f"{name} must be iterable, got {type(raw).__name__}")
    return raw


def normalize_events(events: Any) -> list[dict[str, Any]]:
    """事件流归一化（接受任意可迭代，但拒绝 str/bytes/mapping 与非 mapping 元素）。"""
    if events is None:
        return []
    if isinstance(events, (str, bytes, Mapping)):
        raise InvalidEventError(
            f"events must be a sequence of mappings, got {type(events).__name__}")
    if not isinstance(events, Iterable):
        raise InvalidEventError(f"events must be iterable, got {type(events).__name__}")
    return [normalize_event(raw, index) for index, raw in enumerate(events)]


def normalize_attempts(raw: Any) -> list[dict[str, Any]]:
    """假设/尝试记录归一化：id / hypothesis / status / tries / reason / evidence。"""
    if raw is None:
        return []
    out: list[dict[str, Any]] = []
    for index, item in enumerate(_iterable_of(raw, name="attempts")):
        if not isinstance(item, Mapping):
            raise InvalidStateError(f"attempts[{index}] must be a mapping")
        evidence_raw = item.get("evidence_ids")
        out.append({
            "id": str(item.get("id") or f"H{index + 1}").strip(),
            "hypothesis": str(item.get("hypothesis") or item.get("claim") or "").strip(),
            "status": str(item.get("status") or "open").strip().lower(),
            "tries": _as_int(item.get("tries"), name=f"attempts[{index}].tries",
                             default=1, minimum=0),
            "reason": str(item.get("reason") or "").strip(),
            "evidence": _id_list(item.get("evidence") if evidence_raw is None else evidence_raw,
                                 name=f"attempts[{index}].evidence"),
        })
    return out


def normalize_facts(raw: Any) -> list[dict[str, Any]]:
    """事实归一化：id / claim / status / confidence / evidence。"""
    if raw is None:
        return []
    out: list[dict[str, Any]] = []
    for index, item in enumerate(_iterable_of(raw, name="facts")):
        if not isinstance(item, Mapping):
            raise InvalidStateError(f"facts[{index}] must be a mapping")
        claim = item.get("claim")
        if claim is None:
            claim = item.get("text") or item.get("summary") or ""
        evidence_raw = item.get("evidence_ids")
        out.append({
            "id": str(item.get("id") or f"F{index + 1}").strip(),
            "claim": str(claim).strip(),
            "status": str(item.get("status") or "open").strip().lower(),
            "confidence": str(item.get("confidence") or "").strip().lower(),
            "evidence": _id_list(item.get("evidence") if evidence_raw is None else evidence_raw,
                                 name=f"facts[{index}].evidence"),
        })
    return out


def normalize_frontier(raw: Any) -> list[str]:
    """前沿（未结算方向）归一化：字符串列表或 {text/action} 映射列表。"""
    if raw is None:
        return []
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", "replace")
    if isinstance(raw, str):
        return [raw.strip()] if raw.strip() else []
    if not isinstance(raw, Iterable) or isinstance(raw, Mapping):
        raise InvalidStateError("frontier must be a list")
    out: list[str] = []
    for item in raw:
        text = str(item.get("text") or item.get("action") or "").strip() \
            if isinstance(item, Mapping) else str(item).strip()
        if text and text not in out:
            out.append(text)
    return out


def check_state(state: Any) -> dict[str, Any]:
    """state 必须是 mapping（浅拷贝返回，绝不改入参）。"""
    if state is None:
        raise InvalidStateError("state is required")
    if not isinstance(state, Mapping):
        raise InvalidStateError(f"state must be a mapping, got {type(state).__name__}")
    return dict(state)


def empty_state(*, task_id: str = "", step: int = 0, budget: int = MAJOR_BUDGET) -> dict[str, Any]:
    """空 state 骨架：调用方与测试都用它起手，字段与 normalize_* 完全对齐。"""
    return {
        "task_id": str(task_id), "step": _as_int(step, name="step", default=0, minimum=0),
        "budget": check_budget(budget), "events": [], "attempts": [], "facts": [],
        "frontier": [],
        "compaction": {"last_step": 0, "runs": 0, "total_runs": 0, "generation": 0,
                       "last_mode": "", "saved_tokens_total": 0, "digest": {}, "text": ""},
    }


def _step_of(state: Mapping[str, Any]) -> int:
    return _as_int(state.get("step"), name="state.step", default=0, minimum=0)


def _compaction_of(state: Mapping[str, Any]) -> dict[str, Any]:
    comp = state.get("compaction")
    if comp is None:
        return {}
    if not isinstance(comp, Mapping):
        raise InvalidStateError("state.compaction must be a mapping")
    return dict(comp)


# ---------------------------------------------------------------- 事件价值
def event_cost(event: Mapping[str, Any]) -> int:
    """一条事件的 token 成本：显式 tokens 优先，否则按 tool + args + text 估。"""
    explicit = event.get("tokens")
    if explicit is not None:
        return max(0, int(explicit))
    return max(1, estimate_tokens(event.get("text") or "")
               + estimate_tokens(event.get("tool") or "")
               + estimate_tokens(event.get("args") or ""))


def event_line(event: Mapping[str, Any], *, limit: int = EVENT_TEXT_LIMIT) -> str:
    """一条事件在视图里的一行渲染（换行折掉、超长截断）。"""
    text = str(event.get("text") or "").replace("\r", " ").replace("\n", " ⏎ ").strip()
    if len(text) > limit:
        text = text[:limit] + "…"
    args_text = str(event.get("args") or "")
    if len(args_text) > ARGS_LIMIT:
        args_text = args_text[:ARGS_LIMIT] + "…"
    tool = str(event.get("tool") or "") or "-"
    status = str(event.get("status") or "")
    body = f" -> {status}" if status and status != "ok" else ""
    return f"[{event.get('step')}] {tool}({args_text}){body} {text}".strip()


def classify_event(event: Mapping[str, Any], seen_signatures: set[str],
                   seen_evidence: set[str]) -> dict[str, Any]:
    """事件价值判定：是否可折 + 折叠理由 + 折叠键。

    三类低价值（对应 §2「冷」的语义）：heartbeat（纯心跳且无证据）、duplicate（与之前某步
    同工具同参数且没带来新证据）、silent（首次出现但这一步没有任何新证据）。带新证据的步
    一律不可折（哪怕同工具）——这是 ARTEX「hot 不折」的等价物。
    """
    evidence = tuple(event.get("evidence") or ())
    fresh = [item for item in evidence if item not in seen_evidence]
    reasons: list[str] = []
    if event.get("heartbeat") and not evidence:
        reasons.append("heartbeat")
    elif not fresh:
        reasons.append("duplicate" if event.get("signature") in seen_signatures else "silent")
    if reasons == ["heartbeat"]:
        fold_key: tuple[str, ...] | None = ("heartbeat", str(event.get("tool") or ""))
    elif reasons == ["duplicate"]:
        fold_key = ("duplicate", str(event.get("signature") or ""))
    elif reasons == ["silent"]:
        fold_key = ("silent", str(event.get("tool") or ""))
    else:
        fold_key = None
    return {"foldable": bool(reasons), "reasons": reasons, "new_evidence": fresh,
            "fold_key": fold_key}


# ---------------------------------------------------------------- 视图块
def _raw_item(event: Mapping[str, Any], *, foldable: bool = False,
              reasons: list[str] | None = None) -> dict[str, Any]:
    return {"kind": "raw", "step": int(event.get("step") or 0),
            "tool": str(event.get("tool") or ""), "text": event_line(event),
            "tokens": event_cost(event), "evidence": list(event.get("evidence") or []),
            "foldable": bool(foldable), "reasons": list(reasons or []), "truncated": False}


def _fold_text(item: Mapping[str, Any]) -> str:
    first, last = item.get("first_step"), item.get("last_step")
    head = (f"[折叠 x{item.get('count')}] {first if first == last else f'{first}..{last}'}"
            f" {item.get('tool') or '-'} · {'/'.join(item.get('reasons') or ['fold'])}")
    sample = item.get("sample") or ""
    return f"{head} · {sample}" if sample else head


def _fold_item(members: list[Mapping[str, Any]], fold_key: tuple[str, ...],
               reasons: list[str]) -> dict[str, Any]:
    """把连续同键的低价值事件折成一行摘要（§5 tiered append 的单块产物）。"""
    lead = members[0]
    parts = [str(lead.get(key) or "").replace("\n", " ") for key in ("args", "text")]
    sample = " · ".join(part for part in parts if part)[:FOLD_SAMPLE_LIMIT]
    item: dict[str, Any] = {
        "kind": "fold", "step": int(members[0].get("step") or 0),
        "first_step": int(members[0].get("step") or 0),
        "last_step": int(members[-1].get("step") or 0),
        "tool": str(members[0].get("tool") or ""), "count": len(members),
        "reasons": list(reasons), "sample": sample, "evidence": [],
        "fold_key": list(fold_key), "truncated": False,
    }
    item["text"] = _fold_text(item)
    item["tokens"] = estimate_tokens(item["text"])
    return item


def _archive_item(archive: Mapping[str, Any]) -> dict[str, Any]:
    steps = list(archive.get("steps") or [])
    text = f"[归档 x{archive.get('count')}] {f'{min(steps)}..{max(steps)}' if steps else '-'} 旧条目已折叠"
    evidence = list(archive.get("evidence") or [])
    if evidence:
        text += " · 证据 " + ",".join(f"#{item}" for item in evidence[:ARCHIVE_EVIDENCE_LIMIT])
    return {"kind": "archive", "step": min(steps) if steps else 0, "tool": "", "text": text,
            "tokens": estimate_tokens(text), "evidence": evidence,
            "count": int(archive.get("count") or 0), "truncated": False}


def _archive_add(archive: dict[str, Any], item: Mapping[str, Any]) -> None:
    archive["count"] = int(archive.get("count") or 0) + 1
    archive["steps"] = list(archive.get("steps") or []) + [int(item.get("step") or 0)]
    bucket = list(archive.get("evidence") or [])
    for evidence_id in item.get("evidence") or []:
        if str(evidence_id) not in bucket:
            bucket.append(str(evidence_id))
    archive["evidence"] = bucket


def _view_tokens(items: Iterable[Mapping[str, Any]]) -> int:
    return sum(int(item.get("tokens") or 0) for item in items)


def _enforce_budget(items: list[dict[str, Any]],
                    budget: int) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """超预算时按「低价值 → 长行截断 → 老条目归档 → 摘要抽样」的次序降级。

    每轮必须真的降 token 或直接退出（guard 兜底，不可能死循环）；被归档的条目不会凭空
    消失：计数、步号区间、证据 id 都进归档行，来源可回溯。
    """
    archive: dict[str, Any] = {"count": 0, "steps": [], "evidence": []}
    guard = 4 * len(items) + 32
    while _view_tokens(items) > budget and guard > 0:
        guard -= 1
        progress = False
        for position, item in enumerate(items):        # 1) 残存的可折叠单例直接归档
            if item.get("kind") == "raw" and item.get("foldable"):
                _archive_add(archive, item)
                del items[position]
                progress = True
                break
        if progress:
            continue
        longest = -1                                   # 2) 最长的原样行截到 TRUNC_TEXT
        for position, item in enumerate(items):
            if item.get("kind") != "raw" or item.get("truncated"):
                continue
            if len(str(item.get("text") or "")) > TRUNC_TEXT and (
                    longest < 0 or len(str(item.get("text") or ""))
                    > len(str(items[longest].get("text") or ""))):
                longest = position
        if longest >= 0:
            item = items[longest]
            item["text"] = str(item.get("text") or "")[:TRUNC_TEXT] + "…"
            item["tokens"] = estimate_tokens(item["text"])
            item["truncated"] = True
            continue
        for position, item in enumerate(items):        # 3) 最老的原样行整体归档
            if item.get("kind") == "raw":
                _archive_add(archive, item)
                del items[position]
                progress = True
                break
        if progress:
            continue
        for item in items:                             # 4) 只剩折叠行：压短样本
            if item.get("kind") == "fold" and len(str(item.get("sample") or "")) > 16:
                item["sample"] = str(item.get("sample") or "")[:16] + "…"
                item["text"] = _fold_text(item)
                item["tokens"] = estimate_tokens(item["text"])
                progress = True
                break
        if not progress:
            break
    if int(archive.get("count") or 0) > 0:
        items.insert(0, _archive_item(archive))
    return items, archive


# ---------------------------------------------------------------- minor
def minor_compact(events: Any, *, keep_last: int = MINOR_KEEP_LAST,
                  budget: int = MINOR_BUDGET) -> dict[str, Any]:
    """minor 压实：把事件流里的**低价值条目就地折叠**，保留摘要行。

    与 ARTEX ``Compactor.minor`` 对齐：只折未覆盖的冷集合（这里 = 最近 ``keep_last`` 步
    逐字保留，更早的才参与折叠）；同键连续块 ≥ ``MIN_BLOCK_K``(=2) 才折，退化单例原样留着
    （只在超预算时降级）；折叠行必须带计数 + 步号区间 + 工具 + 采样，所以摘要来自输入。
    """
    budget, keep_last = check_budget(budget), _as_int(
        keep_last, name="keep_last", default=MINOR_KEEP_LAST, minimum=0)
    evs = normalize_events(events)
    tokens_before = sum(event_cost(event) for event in evs)
    counts = {"total": len(evs), "kept": 0, "folded": 0, "fold_lines": 0,
              "duplicate": 0, "heartbeat": 0, "silent": 0, "runs": 0}
    if not evs:
        digest = {"mode": "minor", "events": 0, "kept": 0, "folded": 0, "fold_lines": 0,
                  "archived": 0, "duplicate": 0, "heartbeat": 0, "silent": 0, "evidence": 0,
                  "tokens_before": 0, "tokens_after": 0, "saved_tokens": 0, "reduction": 0.0}
        return {"mode": "minor", "view": [], "lines": [], "text": "", "folds": [],
                "counts": counts, "digest": digest, "tokens_before": 0, "tokens_after": 0,
                "saved_tokens": 0, "reduction": 0.0, "budget": budget, "keep_last": keep_last,
                "budget_met": True, "truncated": False, "archive": {"count": 0}}

    keep = min(keep_last, len(evs))
    head = evs[: len(evs) - keep] if keep else list(evs)
    tail = evs[len(evs) - keep:] if keep else []
    seen_signatures: set[str] = set()
    seen_evidence: set[str] = set()
    classified: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for event in head:
        info = classify_event(event, seen_signatures, seen_evidence)
        seen_signatures.add(str(event.get("signature") or ""))
        seen_evidence.update(event.get("evidence") or ())
        for reason in info["reasons"]:
            counts[reason] = int(counts.get(reason) or 0) + 1
        classified.append((event, info))

    items: list[dict[str, Any]] = []
    folds: list[dict[str, Any]] = []
    position, total_head = 0, len(classified)
    while position < total_head:
        event, info = classified[position]
        if not info["foldable"]:
            items.append(_raw_item(event))
            position += 1
            continue
        cursor, members = position, []
        while (cursor < total_head and classified[cursor][1]["foldable"]
               and classified[cursor][1]["fold_key"] == info["fold_key"]):
            members.append(classified[cursor][0])
            cursor += 1
        if len(members) >= MIN_BLOCK_K:
            item = _fold_item(members, tuple(info["fold_key"] or ()), list(info["reasons"]))
            items.append(item)
            folds.append(item)
            counts["folded"] = int(counts["folded"]) + len(members)
            counts["fold_lines"] = int(counts["fold_lines"]) + 1
            counts["runs"] = int(counts["runs"]) + 1
        else:      # §7 K=2：退化单例不折，原样保留（仍标记可折叠，超预算时才降级）
            items.append(_raw_item(event, foldable=True, reasons=list(info["reasons"])))
        position = cursor
    for event in tail:
        items.append(_raw_item(event))

    items, archive = _enforce_budget(items, budget)
    counts["kept"] = sum(1 for item in items if item.get("kind") == "raw")
    lines = [str(item.get("text") or "") for item in items]
    tokens_after = _view_tokens(items)
    saved = max(0, tokens_before - tokens_after)
    reduction = round((saved / tokens_before) if tokens_before else 0.0, 4)
    evidence_ids: list[str] = []
    for event in evs:
        evidence_ids.extend(str(item) for item in (event.get("evidence") or ())
                            if str(item) not in evidence_ids)
    digest = {"mode": "minor", "events": len(evs), "kept": int(counts["kept"]),
              "folded": int(counts["folded"]), "fold_lines": int(counts["fold_lines"]),
              "archived": int(archive.get("count") or 0), "duplicate": int(counts["duplicate"]),
              "heartbeat": int(counts["heartbeat"]), "silent": int(counts["silent"]),
              "evidence": len(evidence_ids), "tokens_before": tokens_before,
              "tokens_after": tokens_after, "saved_tokens": saved, "reduction": reduction}
    return {"mode": "minor", "view": items, "lines": lines, "text": "\n".join(lines),
            "folds": folds, "counts": counts, "digest": digest, "tokens_before": tokens_before,
            "tokens_after": tokens_after, "saved_tokens": saved, "reduction": reduction,
            "budget": budget, "keep_last": keep_last, "budget_met": tokens_after <= budget,
            "truncated": any(bool(item.get("truncated")) for item in items),
            "archive": {"count": int(archive.get("count") or 0)}}


# ---------------------------------------------------------------- 四段式摘要
def _excerpt(text: str, limit: int = EXCERPT_LIMIT) -> str:
    body = str(text or "").replace("\n", " ").strip()
    return body if len(body) <= limit else body[:limit] + "…"


def _ids(items: Iterable[str], limit: int = 4) -> str:
    return ",".join(f"#{item}" for item in list(items)[:limit])


def _fact_line(fact: Mapping[str, Any]) -> str:
    evidence = _ids(fact.get("evidence") or ())
    confidence = f"[{fact.get('confidence')}]" if fact.get("confidence") else ""
    return (f"- {_excerpt(str(fact.get('claim') or fact.get('id') or ''))}{confidence}"
            + (f"（{evidence}）" if evidence else ""))


def _attempt_line(attempt: Mapping[str, Any]) -> str:
    reason = _excerpt(str(attempt.get("reason") or ""), 32)
    evidence = _ids(attempt.get("evidence") or (), 3)
    return (f"- {_excerpt(str(attempt.get('hypothesis') or attempt.get('id') or ''))}"
            + (f" ·{reason}" if reason else "") + (f"（{evidence}）" if evidence else ""))


def _frontier_lines(attempts: list[dict[str, Any]], frontier: list[str]) -> list[str]:
    lines = [f"- 继续：{_excerpt(item, EXCERPT_LIMIT * 2)}" for item in frontier]
    for attempt in attempts:
        if attempt.get("status") in LIVE_ATTEMPT_STATUSES:
            head = _excerpt(str(attempt.get("hypothesis") or attempt.get("id") or ""))
            line = f"- 待结（{attempt.get('status')}）：{head}（#{attempt.get('id')}）"
            if line not in lines:
                lines.append(line)
    return lines


def _content_signature(attempts: list[dict[str, Any]], facts: list[dict[str, Any]],
                       frontier: list[str], events: list[dict[str, Any]]) -> str:
    """变更检测签名（对齐 ``digestSigGen``/``blockSignature``）：内容一样 → 签名一样。"""
    payload = {
        "attempts": [[a.get("id"), a.get("status"), a.get("tries")] for a in attempts],
        "facts": [[f.get("id"), f.get("status"), _excerpt(str(f.get("claim") or ""), 40)]
                  for f in facts],
        "frontier": list(frontier),
        "events": [event.get("signature") for event in events],
    }
    blob = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha1(blob.encode("utf-8", "replace")).hexdigest()[:SIGNATURE_LEN]


def _build_digest(*, step: int, events: list[dict[str, Any]], attempts: list[dict[str, Any]],
                  facts: list[dict[str, Any]], frontier: list[str],
                  generation: int) -> dict[str, Any]:
    """digest 载荷：计数 / 前沿 / 证据 / 重复（+ 代次与变更签名）。"""
    counts = {status: 0 for status in ATTEMPT_STATUSES}
    for attempt in attempts:
        status = str(attempt.get("status") or "open")
        counts[status] = int(counts.get(status, 0)) + 1
    evidence: list[str] = []
    for record in list(attempts) + list(facts):
        evidence.extend(str(item) for item in (record.get("evidence") or [])
                        if str(item) not in evidence)
    for event in events:
        evidence.extend(str(item) for item in (event.get("evidence") or ())
                        if str(item) not in evidence)
    seen_signatures: set[str] = set()
    seen_evidence: set[str] = set()
    duplicate_events = 0
    for event in events:
        if classify_event(event, seen_signatures, seen_evidence)["reasons"] == ["duplicate"]:
            duplicate_events += 1
        seen_signatures.add(str(event.get("signature") or ""))
        seen_evidence.update(event.get("evidence") or ())
    return {"mode": "major", "total": len(attempts), "open": int(counts.get("open") or 0),
            "verifying": int(counts.get("verifying") or 0),
            "exhausted": int(counts.get("exhausted") or 0),
            "duplicate": int(counts.get("duplicate") or 0),
            "refuted": int(counts.get("refuted") or 0), "frontier": len(frontier),
            "attempts": sum(int(attempt.get("tries") or 0) for attempt in attempts),
            "evidence": len(evidence), "duplicate_events": duplicate_events,
            "events": len(events), "steps": int(step), "generation": int(generation),
            "signature": _content_signature(attempts, facts, frontier, events)}


def _render_sections(sections: Mapping[str, Any]) -> str:
    """四段式渲染：状态 / 已证实 / 已证伪 / 前沿（空段落写「无」，四段永远齐全）。"""
    parts: list[str] = []
    for key in SECTION_ORDER:
        parts.append(f"## {SECTION_TITLES[key]}")
        parts.extend(list(sections.get(key) or []) or ["- （无）"])
    return "\n".join(parts)


def _trim_sections(sections: Mapping[str, Any], budget: int) -> tuple[dict[str, list[str]], bool]:
    """超预算裁剪：先丢已证伪，再丢已证实；两段各保底 1 行 → 再截断最长行。"""
    out: dict[str, list[str]] = {key: list(sections.get(key) or []) for key in SECTION_ORDER}
    truncated = False
    guard = 4 * (sum(len(value) for value in out.values()) + 8)
    while estimate_tokens(_render_sections(out)) > budget and guard > 0:
        guard -= 1
        progress = False
        for key in ("refuted", "proven"):
            if len(out[key]) > 1:
                out[key].pop()
                truncated = progress = True
                break
        if progress:
            continue
        target: tuple[str, int] | None = None
        for key in ("proven", "refuted", "state", "frontier"):
            for position, line in enumerate(out[key]):
                if len(line) > TRUNC_TEXT and (
                        target is None or len(line) > len(out[target[0]][target[1]])):
                    target = (key, position)
        if target is None:
            break
        out[target[0]][target[1]] = out[target[0]][target[1]][:TRUNC_TEXT] + "…"
        truncated = True
    return out, truncated


def _source_tokens(events: list[dict[str, Any]], attempts: list[dict[str, Any]],
                   facts: list[dict[str, Any]]) -> int:
    """源体积：要压掉的东西按同一口径估一遍（事件 + 事实行 + 尝试行）。"""
    total = sum(event_cost(event) for event in events)
    total += sum(estimate_tokens(_fact_line(fact)) for fact in facts)
    return total + sum(estimate_tokens(_attempt_line(attempt)) for attempt in attempts)


# ---------------------------------------------------------------- major
def major_compact(state: Any, *, budget: int = MAJOR_BUDGET) -> dict[str, Any]:
    """major 压实：把整段历史**回源重写**成四段式摘要，并产出 digest。

    对齐 ARTEX ``Compactor.major``：不看"上次折到哪了"，直接拿源数据（events/facts/
    attempts/frontier）重新推导；内容签名没变 → 复用上一份 body 且代次不涨（§5.3）；
    内容变了 → 代次 +1（``generationFor``），旧摘要被新摘要覆盖（supersede）；摘要每行带
    来源 id（``#F1``/``#H2``），保证能回溯到原节点。
    """
    budget, st = check_budget(budget), check_state(state)
    events = normalize_events(st.get("events") or [])
    attempts = normalize_attempts(st.get("attempts") or [])
    facts = normalize_facts(st.get("facts") or [])
    frontier = normalize_frontier(st.get("frontier"))
    step, comp = _step_of(st), _compaction_of(st)
    previous_generation = _as_int(comp.get("generation"), name="compaction.generation",
                                 default=0, minimum=0)
    live = liveness(st, budget=budget)
    tokens_before = _source_tokens(events, attempts, facts)
    digest = _build_digest(step=step, events=events, attempts=attempts, facts=facts,
                           frontier=frontier, generation=previous_generation + 1)

    proven = [_fact_line(fact) for fact in facts if fact.get("status") in PROVEN_STATUSES]
    refuted = [_fact_line(fact) for fact in facts if fact.get("status") in REFUTED_STATUSES]
    refuted.extend(_attempt_line(attempt) for attempt in attempts
                   if attempt.get("status") in DEAD_ATTEMPT_STATUSES)
    state_lines = [
        f"- 步 {step} · 事件 {len(events)} · 假设 {digest['total']}"
        f"（open {digest['open']}/verifying {digest['verifying']}"
        f"/exhausted {digest['exhausted']}/duplicate {digest['duplicate']}）",
        f"- 执行 {digest['attempts']} 次 · 证据 {digest['evidence']} 条 · 存活 {live['state']}"
        f" · 重复事件 {digest['duplicate_events']}",
        f"- 预算 {tokens_before}/{budget} · 代次 {digest['generation']}"
        f" · 签名 {digest['signature']}",
    ]
    state_lines.extend(
        f"- 在验：{_excerpt(str(attempt.get('hypothesis') or ''))}"
        for attempt in attempts if attempt.get("status") in LIVE_ATTEMPT_STATUSES)
    sections = {"state": state_lines, "proven": proven, "refuted": refuted,
                "frontier": _frontier_lines(attempts, frontier)}
    sections, truncated = _trim_sections(sections, budget)
    text = _render_sections(sections)
    previous = comp.get("digest") if isinstance(comp.get("digest"), Mapping) else {}
    reused = bool(previous and str(previous.get("signature") or "") == digest["signature"]
                  and comp.get("text"))
    if reused:      # §5.3：内容没变 → 沿用旧 body 与旧代次，不重压
        digest["generation"] = previous_generation
        previous_sections = comp.get("sections")
        if isinstance(previous_sections, Mapping) and previous_sections:
            sections = {key: list(previous_sections.get(key) or []) for key in SECTION_ORDER}
            text = str(comp.get("text") or text)
    tokens_after = estimate_tokens(text)
    saved = max(0, tokens_before - tokens_after)
    return {"mode": "major", "reused": reused, "sections": sections,
            "lines": [str(line) for key in SECTION_ORDER for line in (sections.get(key) or [])],
            "text": text, "digest": digest, "tokens_before": tokens_before,
            "tokens_after": tokens_after, "saved_tokens": saved,
            "reduction": round((saved / tokens_before) if tokens_before else 0.0, 4),
            "budget": budget, "budget_met": tokens_after <= budget,
            "truncated": truncated, "liveness": live}


# ---------------------------------------------------------------- liveness
def liveness(state: Any, *, window: int = LIVENESS_WINDOW, stall_steps: int = STALL_STEPS,
             budget: int | None = None) -> dict[str, Any]:
    """存活判定：active（活跃）/ stalled（停滞）/ compactable（可压实）+ 判定依据。

    依据三项（对应 §2.3 的 cold_since 与 §7 的 debounce）：最近 ``window`` 步有没有新证据
    （evidence_steps / trailing_no_progress）、token 增速（``token_growth``：本窗口 vs 上
    窗口）、重复率（``duplicate_rate``）。判定顺序：空流→active；尾巴连续 ``stall_steps``
    步无进展→stalled；可折叠量够且（体积压力或重复率超阈值）→compactable；否则 active。
    """
    st = check_state(state)
    events = normalize_events(st.get("events") or [])
    raw_budget = budget if budget is not None else st.get("budget")
    budget = check_budget(MAJOR_BUDGET if raw_budget is None else raw_budget)
    window = _as_int(window, name="window", default=LIVENESS_WINDOW, minimum=1)
    stall_steps = _as_int(stall_steps, name="stall_steps", default=STALL_STEPS, minimum=1)

    seen_signatures: set[str] = set()
    seen_evidence: set[str] = set()
    marks: list[dict[str, Any]] = []
    for event in events:
        marks.append(classify_event(event, seen_signatures, seen_evidence))
        seen_signatures.add(str(event.get("signature") or ""))
        seen_evidence.update(event.get("evidence") or ())
    costs = [event_cost(event) for event in events]
    total_tokens = sum(costs)
    foldable_total = sum(1 for info in marks if info["foldable"])
    duplicates_total = sum(1 for info in marks if info["reasons"] == ["duplicate"])
    tail_marks = marks[-window:]
    evidence_steps = sum(1 for info in tail_marks if info["new_evidence"])
    duplicate_tail = sum(1 for info in tail_marks if info["reasons"] == ["duplicate"])
    duplicate_rate = (duplicate_tail / len(tail_marks)) if tail_marks else 0.0
    trailing_no_progress = 0
    for info in reversed(marks):
        if not info["foldable"]:
            break
        trailing_no_progress += 1
    window_tokens = sum(costs[-window:])
    previous_tokens = sum(costs[-2 * window:-window]) if len(costs) > window else 0
    token_growth = ((window_tokens - previous_tokens) / previous_tokens
                    if previous_tokens > 0 else window_tokens / budget)
    pressure = total_tokens / budget if budget else 0.0

    if not events:
        verdict, reasons = "active", ["no_events"]
    elif trailing_no_progress >= stall_steps:
        verdict, reasons = "stalled", [f"trailing_no_progress {trailing_no_progress} >= {stall_steps}"]
    elif foldable_total >= MIN_FOLD_TRIGGER and (
            pressure >= PRESSURE_RATIO or duplicate_rate >= DUP_RATE_TRIGGER):
        verdict, reasons = "compactable", [f"foldable {foldable_total} >= {MIN_FOLD_TRIGGER}",
                                           f"pressure {pressure:.2f} / dup_rate {duplicate_rate:.2f}"]
    else:
        verdict = "active"
        reasons = ([f"foldable {foldable_total} < {MIN_FOLD_TRIGGER}"]
                   if foldable_total < MIN_FOLD_TRIGGER
                   else [f"pressure {pressure:.2f} < {PRESSURE_RATIO}"
                         f" and dup_rate {duplicate_rate:.2f}"])
    return {"state": verdict, "verdict": verdict, "step": _step_of(st), "window": window,
            "events": len(events), "evidence_steps": evidence_steps,
            "foldable": foldable_total,
            "foldable_tail": sum(1 for info in tail_marks if info["foldable"]),
            "duplicates": duplicates_total, "duplicate_rate": round(duplicate_rate, 4),
            "trailing_no_progress": trailing_no_progress, "tokens_total": total_tokens,
            "token_growth": round(token_growth, 4),
            "token_growth_per_step": round(window_tokens / len(tail_marks), 2)
            if tail_marks else 0.0,
            "pressure": round(pressure, 4), "budget": budget,
            "cold": verdict != "active", "reasons": reasons}


# ---------------------------------------------------------------- cooldown
def compaction_decision(state: Any, *, min_steps: int = MIN_STEPS_TRIGGER,
                        cooldown_steps: int = COOLDOWN_STEPS,
                        max_runs: int = MAX_CONSECUTIVE_RUNS,
                        live: Mapping[str, Any] | None = None,
                        budget: int | None = None) -> dict[str, Any]:
    """完整的「要不要压」判定：冷却 / 连压上限 / 材料量 / 冷热，四个闸门全开才允许。

    ``cooldown``：距上次压实不足 ``cooldown_steps`` 步 → 不压（对齐 §7 的 60s）。
    ``run_cap``：连续压了 ``max_runs`` 次 → 不压（连压会一路把上下文压成一句话）。
    ``material``：可折叠步数 ≥ ``min_steps``，或体积压力已到 PRESSURE_RATIO。
    ``cold``：``liveness`` 说 active（还在长）→ 不压；stalled/compactable 才算冷。
    """
    st, live_info = check_state(state), live
    min_steps = _as_int(min_steps, name="min_steps", default=MIN_STEPS_TRIGGER, minimum=1)
    cooldown_steps = _as_int(cooldown_steps, name="cooldown_steps",
                             default=COOLDOWN_STEPS, minimum=0)
    max_runs = _as_int(max_runs, name="max_runs", default=MAX_CONSECUTIVE_RUNS, minimum=0)
    if not isinstance(live_info, Mapping):
        live_info = liveness(st, budget=budget)
    comp, step = _compaction_of(st), _step_of(st)
    last_step = _as_int(comp.get("last_step"), name="compaction.last_step", default=0, minimum=0)
    runs = _as_int(comp.get("runs"), name="compaction.runs", default=0, minimum=0)
    since = step - last_step
    checks = {
        "cooldown": since >= cooldown_steps,
        "run_cap": runs < max_runs,
        "material": int(live_info.get("foldable") or 0) >= min_steps
        or float(live_info.get("pressure") or 0.0) >= PRESSURE_RATIO,
        "cold": str(live_info.get("state") or "active") != "active",
    }
    return {"allowed": all(checks.values()), "checks": checks,
            "blocked_by": [name for name, ok in checks.items() if not ok],
            "step": step, "last_step": last_step, "steps_since_last": since,
            "cooldown_steps": cooldown_steps, "in_cooldown": since < cooldown_steps,
            "min_steps": min_steps, "runs": runs, "max_runs": max_runs,
            "foldable": int(live_info.get("foldable") or 0),
            "liveness": str(live_info.get("state") or "active")}


def should_compact(state: Any, *, min_steps: int = MIN_STEPS_TRIGGER,
                   cooldown_steps: int = COOLDOWN_STEPS,
                   max_runs: int = MAX_CONSECUTIVE_RUNS,
                   live: Mapping[str, Any] | None = None) -> bool:
    """``compaction_decision`` 的布尔外壳：这一轮到底压不压。"""
    return bool(compaction_decision(state, min_steps=min_steps, cooldown_steps=cooldown_steps,
                                    max_runs=max_runs, live=live)["allowed"])


# ---------------------------------------------------------------- 视图压缩入口
def compress_view(state: Any, *, budget: int = MAJOR_BUDGET,
                  keep_last: int = MINOR_KEEP_LAST) -> dict[str, Any]:
    """给 Reasoner 用的入口：返回压实后的视图 + digest + saved_tokens + mode。

    mode：``none`` 不该压（冷却中 / 还在长 / 材料不够，视图就是原样事件行）；``minor`` 只折
    低价值条目（没有 facts/attempts 可重压时默认这条）；``major`` 整段回源重写成四段式。
    minor 压完还超预算会自动升级成 major（对齐 ARTEX minor 里 "may have pushed the segment
    count over M → merge in the same run"）。
    """
    budget, st = check_budget(budget), check_state(state)
    events = normalize_events(st.get("events") or [])
    attempts = normalize_attempts(st.get("attempts") or [])
    facts = normalize_facts(st.get("facts") or [])
    live = liveness(st, budget=budget)
    decision = compaction_decision(st, live=live)
    tokens_before = _source_tokens(events, attempts, facts)
    base = {"budget": budget, "liveness": live, "cooldown": decision,
            "tokens_before": tokens_before, "step": _step_of(st)}
    if not decision["allowed"]:
        items = [_raw_item(event) for event in events]
        lines = [str(item.get("text") or "") for item in items]
        return {**base, "mode": "none", "view": items, "lines": lines, "text": "\n".join(lines),
                "digest": {}, "tokens_after": tokens_before, "saved_tokens": 0,
                "reduction": 0.0, "over_budget": tokens_before > budget,
                "reason": "blocked:" + ",".join(decision["blocked_by"])}

    comp = _compaction_of(st)
    generation = _as_int(comp.get("generation"), name="compaction.generation",
                         default=0, minimum=0)
    major_ready = bool(attempts) or bool(facts)
    if major_ready and (float(live.get("pressure") or 0.0) >= MAJOR_ESCALATE_RATIO
                        or generation >= MAJOR_THRESHOLD_M - 1):
        return _major_view(st, budget, live, decision, tokens_before)
    minor = minor_compact(events, keep_last=keep_last, budget=budget)
    if minor["tokens_after"] > budget and major_ready:
        return _major_view(st, budget, live, decision, tokens_before)
    saved = max(0, tokens_before - minor["tokens_after"])
    return {**base, "mode": "minor", "view": minor["view"], "lines": minor["lines"],
            "text": minor["text"], "counts": minor["counts"], "folds": minor["folds"],
            "digest": minor["digest"], "tokens_after": minor["tokens_after"],
            "saved_tokens": saved,
            "reduction": round((saved / tokens_before) if tokens_before else 0.0, 4),
            "budget_met": minor["tokens_after"] <= budget, "reason": "minor"}


def _major_view(state: Mapping[str, Any], budget: int, live: Mapping[str, Any],
                decision: Mapping[str, Any], tokens_before: int) -> dict[str, Any]:
    """major 分支的视图装配（与 minor/none 分支字段对齐，调用方不用分叉）。"""
    major = major_compact(state, budget=budget)
    saved = max(0, tokens_before - major["tokens_after"])
    return {
        "mode": "major", "budget": budget, "liveness": dict(live), "cooldown": dict(decision),
        "tokens_before": tokens_before, "step": _step_of(state),
        "view": [{"kind": "section", "step": 0, "tool": "", "text": line,
                  "tokens": estimate_tokens(line), "evidence": [], "truncated": False}
                 for line in major["lines"]],
        "lines": list(major["lines"]), "text": major["text"], "sections": major["sections"],
        "digest": major["digest"], "generation": major["digest"]["generation"],
        "reused": major["reused"], "tokens_after": major["tokens_after"],
        "saved_tokens": saved,
        "reduction": round((saved / tokens_before) if tokens_before else 0.0, 4),
        "budget_met": major["tokens_after"] <= budget, "truncated": major["truncated"],
        "reason": "major",
    }


def apply_compaction(state: Any, result: Mapping[str, Any], *,
                     step: int | None = None) -> dict[str, Any]:
    """把一次压实结果记进新 state（纯函数：不改入参，返回新 dict）。

    记账字段（对齐 ``tryStart``/``finish`` + ``generationFor``）：``runs`` +1、``last_step``
    置为本次步号（冷却从这里起算）；major 时 ``generation`` +1 并把 digest/text/sections 存
    进 compaction，下次内容没变可直接复用（§5.3）；``events`` 换成压实后的视图行（tokens
    显式带上，下一轮估算不漂移）。首次拿到新证据时应由调用方把 ``runs`` 清零。
    """
    st = check_state(state)
    if not isinstance(result, Mapping):
        raise InvalidStateError(f"result must be a mapping, got {type(result).__name__}")
    mode = str(result.get("mode") or "none")
    if mode not in ("none", "minor", "major"):
        raise InvalidStateError(f"result mode must be none|minor|major, got {mode!r}")
    comp = _compaction_of(st)
    step_value = _as_int(step if step is not None else st.get("step"),
                         name="step", default=0, minimum=0)
    generation = _as_int(comp.get("generation"), name="compaction.generation", default=0, minimum=0)
    runs = _as_int(comp.get("runs"), name="compaction.runs", default=0, minimum=0)
    total_runs = _as_int(comp.get("total_runs"), name="compaction.total_runs", default=0, minimum=0)
    saved_total = _as_int(comp.get("saved_tokens_total"), name="compaction.saved_tokens_total",
                          default=0, minimum=0)
    new_state, new_comp = dict(st), dict(comp)
    if mode != "none":
        new_comp.update({
            "runs": runs + 1, "total_runs": total_runs + 1, "last_step": step_value,
            "last_mode": mode,
            "saved_tokens_total": saved_total + int(result.get("saved_tokens") or 0),
        })
        if mode == "major":
            new_comp["generation"] = generation + 1
            new_comp["digest"] = dict(result.get("digest") or {})
            new_comp["sections"] = {key: list((result.get("sections") or {}).get(key) or [])
                                    for key in SECTION_ORDER}
            new_comp["text"] = str(result.get("text") or "")
        rows = result.get("view")
        if not isinstance(rows, (list, tuple)):     # major 分支只给 lines，没有 view
            rows = [{"text": str(line), "tokens": estimate_tokens(line)}
                    for line in (result.get("lines") or [])]
        new_state["events"] = [
            {"step": int(item.get("first_step") or item.get("step") or step_value), "tool": "",
             "kind": "summary", "text": str(item.get("text") or ""),
             "tokens": int(item.get("tokens") or 0), "evidence_ids": list(item.get("evidence") or [])}
            for item in rows if isinstance(item, Mapping)
        ]
    new_state["compaction"] = new_comp
    return new_state
