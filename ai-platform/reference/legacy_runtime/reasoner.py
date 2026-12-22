"""Reasoner: one structured DecisionFrame at a time.

The LLM is asked for a compact auditable frame, never for hidden reasoning, and
it never receives the full tool catalogue (P3-09). When no provider is
configured, a deterministic frame keeps the runtime usable and testable (the
Executor still has to produce real evidence).
"""
from __future__ import annotations

import json
import logging
import time
from typing import Any

from reference.legacy_runtime import coldgraph
from app.runtime.engine_control import EMPTY_TURN_NUDGE, get_engine_control
from reference.legacy_runtime.prompt_registry import get_prompt_registry
from reference.legacy_runtime.task_constraints import get_task_constraint_store
from reference.legacy_runtime.task_goals import get_task_goal_store
# 门禁 #60 WIRING 的 import 文本扫描是 `(from|import)\s+[\w.]*\bMOD\b`：
# `from . import coldgraph, compaction` 的逗号名字列表不匹配（逗号后既不是 import 也不是
# 模块路径），于是 compaction 在门禁眼里仍是孤儿。这里单独一行显式 import，文本可见；
# 同时保证下面全部走 `compaction.<name>` 的模块属性查找 —— monkeypatch 换桩能被真实调用命中。
from reference.legacy_runtime import compaction
from app.runtime.models import REASONING_FIELDS, DecisionFrame, DecisionOption, TaskContext
from reference.legacy_runtime.projection import projection_enabled
from app.runtime.scope import scope_summary

logger = logging.getLogger(__name__)

# P3-09: the payload is a whitelist. Nothing else from the context is forwarded.
# exhausted_summary is included because P3-07 makes it a Reasoner input; the previous
# next_action is visible through recent_decisions[-1] (and kept in the context
# for the repeat check, not duplicated into the prompt).
PAYLOAD_KEYS: tuple[str, ...] = (
    "task_id",
    "target",
    "user_intent",
    "scope",
    "frontier",
    "evidence_digest",
    "recent_decisions",
    "tree_digest",
    "target_model",
    "asset_digest",
    "exhausted_summary",
    # P4.5：投影（有界摘要，env 可关）/ 停滞提示 / critic 拒绝理由
    "projection",
    "stagnation",
    "critic_note",
    # 2A/T1：被熔断的工具（含原因与恢复办法），只在非空时出现
    "disabled_tools",
    # L6 ⑦ 改动 1：结构化动作记忆（一行一条：步号 + 动作 + 结果），只在非空时出现
    "tried_actions",
    # S2-03：intent 记忆（最近 N 次 intent 及其结果）与负记忆（已证伪/已耗尽的方向）
    "recent_intents",
    "negative",
    # S3-03：决策前的上下文预算产物 —— 视图（超预算才折）与压实 digest / saved_tokens
    "context_view",
    "context_digest",
)
# Hard caps so one long task cannot blow the prompt budget.
PAYLOAD_LIMITS = {
    "frontier": 5,
    "evidence_digest": 10,
    "recent_decisions": 8,
    "exhausted_summary": 10,
    "model_list": 12,
    # S2-03：intent 记忆与负记忆的条数上限（recent_intents 的 N 另受 env 覆盖）
    "recent_intents": 8,
    "negative": 8,
}
PAYLOAD_MAX_BYTES = 12 * 1024
# P4.5：投影段最多占这么多字符（投影自身已有 4000 字符预算，这里只是二次护栏）。
PROJECTION_MAX_CHARS = 4400
# Schema keywords that must never appear in a reasoning payload.
FORBIDDEN_PAYLOAD_MARKERS: tuple[str, ...] = (
    "input_schema",
    "output_schema",
    "properties",
    "additionalProperties",
)

SYSTEM_PROMPT = """You are the reasoning phase of a security testing runtime.
Return ONE JSON object only. Do not include chain-of-thought, markdown or prose.

Schema:
{
  "current_hypothesis": "H1",
  "claim": "one falsifiable claim",
  "evidence": ["evidence id"],
  "gap": "missing evidence",
  "required_capability": "recon.http|recon.browser|recon.js|auth.login|auth.jwt|auth.oauth|authz.idor|authz.bfla|web.sqli|web.xss|web.ssrf|web.upload|web.lfi|web.deserialization|web.command_injection|business.logic|business.race|network.pivot|internal.ad|oob.dns|oob.http|cloud.aws|cloud.k8s|ics.ot|web3.chain|ctf.flag|crypto.attack|binary.exploit|forensics.evidence|endpoint.host|privacy.scan|tool.discover|code.exec|report.poc",
  "options": [{"action": "...", "expected": "..."}],
  "next_action": "one concrete next action",
  "args_hint": {"url": "http://host/path", "method": "GET", "body": "..."},
  "expected_result": "observable result",
  "risk": "low|medium|high|critical",
  "stop_condition": "when to stop this hypothesis",
  "decision": "continue|need_more_evidence|need_new_hypothesis|ready_to_report|blocked"
}

Rules:
- exactly one current_hypothesis
- next_action must differ from the previous frame's next_action and from recent actions
- next_action must name the concrete target of this step: a full URL or at least the path
  (for example "/api/v1/orders/7?user_id=8"), plus the method when it is not GET.
  The runtime compiles tool arguments from this text; an abstract plan such as
  "verify the authorization boundary" produces an unusable call.
- args_hint carries the tool arguments for this next_action (url/method/body/headers...).
  Only include keys you are sure about; omit anything uncertain.
- if a required argument has never been observed (a channel_id, a sessionId, a captcha
  code), say so in gap instead of inventing a value
- if user_intent explicitly names a capability (for example authz.idor), required_capability must be that capability
- respect read_only and max_risk
- do not claim a vulnerability without evidence
- use `tool.discover` when you need a tool you have not seen yet (it routes to tool_search)
- use `code.exec` only when a dedicated tool cannot produce the evidence
- payload.disabled_tools lists tools that were disabled for THIS task after 3 invalid_args.
  They still exist; they come back automatically once their prerequisite exists
  (see rearm_hint). Prefer doing the prerequisite step over inventing another tool.
- payload.tried_actions lists actions this task already executed (step, action, result).
  An action that already failed must not be repeated: change the attack surface, the
  method or the identity instead of appending a parameter to the same request.
"""

# A1-03：内置默认登记到全局版本库；运营可保存新版本/恢复默认，render_current 每次走当前版本。
_PROMPT_REGISTRY = get_prompt_registry()
_PROMPT_REGISTRY.register_agent("reasoner", SYSTEM_PROMPT, wrapup_max_turns=2, task_timeout_wrapup_max_turns=1)

RETRY_NOTE = (
    "\nIMPORTANT RETRY: your previous next_action duplicated the previous frame. "
    "Return a materially different next_action."
)
# P4.5：停滞提示与 critic 拒绝理由（都是「提示」，不改任务状态、不终止任务）。
STAGNATION_NOTE = (
    "\nSTAGNATION: recent steps produced no new evidence (see payload.stagnation). "
    "Change the hypothesis, the mechanism or the tool family; do not repeat the last action. "
    "Do NOT stop the task."
)
CRITIC_NOTE = (
    "\nCRITIC REJECTED a confirmed/verified claim for missing evidence (see payload.critic_note). "
    "Cite evidence ids that already exist in this task, or keep the claim as candidate."
)
# S2-03：intent 记忆 / 负记忆（都是「提示」，只在真的有记忆时出现，空上下文保持原 prompt）
RECENT_INTENTS_NOTE = (
    "\nRECENT INTENTS: payload.recent_intents is this task's own intent memory "
    "(intent id | goal | result | summary). result says how the attempt ended: "
    "confirmed|refuted|exhausted|duplicate. Do NOT schedule again an intent whose result is "
    "refuted or exhausted: change the mechanism, the identity or the attack surface instead."
)
NEGATIVE_NOTE = (
    "\nNEGATIVE MEMORY: payload.negative lists directions already disproved "
    "(goal + reason + source). Treat them as closed: retry one only with NEW evidence that "
    "contradicts the recorded reason, and state in gap which evidence is still missing."
)


def _text(value: Any, limit: int) -> str:
    return str(value or "")[:limit]


def _bounded_list(values: Any, limit: int, item_limit: int = 200) -> list[str]:
    out: list[str] = []
    for item in values or []:
        text = _text(item, item_limit).strip()
        if text:
            out.append(text)
    return out[:limit]


def _frontier_item(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": _text(item.get("id"), 80),
        "dimension": _text(item.get("dimension"), 40),
        "claim": _text(item.get("claim"), 240),
        "status": _text(item.get("status"), 20),
        "confidence": item.get("confidence"),
        "impact": item.get("impact"),
        "cost": item.get("cost"),
    }


def _evidence_item(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": _text(item.get("id"), 80),
        "type": _text(item.get("type"), 40),
        "tool": _text(item.get("tool"), 60),
        "summary": _text(item.get("summary"), 240),
    }


def _decision_item(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "next_action": _text(item.get("next_action"), 240),
        "required_capability": _text(item.get("required_capability"), 60),
        "decision": _text(item.get("decision"), 30),
        "hypothesis": _text(item.get("hypothesis"), 80),
    }


def _bound_value(value: Any, *, depth: int = 0, item_limit: int = 12,
                 text_limit: int = 240) -> Any:
    """二次护栏：外部构造的上下文也不能把投影撑爆。"""
    if isinstance(value, str):
        return value[:text_limit]
    if value is None or isinstance(value, (int, float, bool)):
        return value
    if depth >= 4:
        return {} if isinstance(value, dict) else []
    if isinstance(value, dict):
        return {
            str(key)[:60]: _bound_value(child, depth=depth + 1,
                                        item_limit=item_limit, text_limit=text_limit)
            for key, child in list(value.items())[:item_limit]
        }
    if isinstance(value, (list, tuple)):
        return [
            _bound_value(child, depth=depth + 1, item_limit=item_limit, text_limit=text_limit)
            for child in list(value)[:item_limit]
        ]
    return _text(value, text_limit)


def _projection_item(projection: dict[str, Any] | None) -> dict[str, Any]:
    """P4.5 上下文投影段；关闭开关时整段不出现（不注入）。"""
    if not projection_enabled():
        return {}
    if not isinstance(projection, dict) or not projection:
        return {}
    bounded = _bound_value(projection)
    if len(json.dumps(bounded, ensure_ascii=False, default=str)) > PROJECTION_MAX_CHARS:
        return {"truncated": True}
    return bounded


def _stagnation_item(stagnation: dict[str, Any] | None) -> dict[str, Any]:
    """停滞段：只在真的连续无新证据时出现（计数与提示）。"""
    if not isinstance(stagnation, dict):
        return {}
    try:
        consecutive = int(stagnation.get("consecutive_steps") or 0)
    except (TypeError, ValueError):
        consecutive = 0
    if consecutive <= 0:
        return {}
    item: dict[str, Any] = {"consecutive_steps": consecutive}
    hint = _text(stagnation.get("hint"), 400)
    if hint:
        item["hint"] = hint
    try:
        item["limit"] = int(stagnation.get("limit") or 0) or None
    except (TypeError, ValueError):
        pass
    return {key: value for key, value in item.items() if value is not None}


def _critic_item(note: dict[str, Any] | None) -> dict[str, Any]:
    """critic 拒绝理由段：让模型下一步看得到为什么被降级。"""
    if not isinstance(note, dict) or not note:
        return {}
    out: dict[str, Any] = {}
    for key, limit in (("tool", 60), ("claimed_status", 30), ("reason", 400),
                       ("downgraded_to", 30), ("advice", 300)):
        text = _text(note.get(key), limit)
        if text:
            out[key] = text
    missing = _bounded_list(note.get("missing"), 6, 80)
    if missing:
        out["missing"] = missing
    return out


def _disabled_item(items: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """2A/T1：熔断段 —— 让模型知道"工具是暂时被禁，不是不存在"，以及怎么恢复。"""
    out: list[dict[str, Any]] = []
    for item in (items or [])[:8]:
        if not isinstance(item, dict):
            continue
        tool = _text(item.get("tool"), 60)
        if not tool:
            continue
        entry: dict[str, Any] = {"tool": tool}
        reason = _text(item.get("reason"), 200)
        if reason:
            entry["reason"] = reason
        try:
            entry["streak_at_disable"] = int(item.get("streak_at_disable") or 0)
        except (TypeError, ValueError):
            pass
        hint = _text(item.get("rearm_hint"), 200)
        if hint:
            entry["rearm_hint"] = hint
        out.append(entry)
    return out


def _tried_actions_item(items: list[dict[str, Any]] | None) -> list[str]:
    """L6 ⑦ 改动 1：动作记忆段 —— 一行一条（步号 + 动作 + 结果），最多 30 条。

    prompt 里要"能扫"，所以压成字符串列表；原始参数不进 prompt（只用于 diff 描述）。
    """
    out: list[str] = []
    for item in (items or [])[:30]:
        if not isinstance(item, dict):
            continue
        action = _text(item.get("action"), 160)
        if not action:
            continue
        step = item.get("step")
        result = _text(item.get("result"), 80) or "no-result"
        try:
            step_text = str(int(step or 0))
        except (TypeError, ValueError):
            step_text = "?"
        repeats = int(item.get("repeats") or 0) if str(item.get("repeats") or 0).isdigit() else 0
        suffix = "（已重复）" if repeats else ""
        out.append(f"{step_text}. {action} → {result}{suffix}")
    return out


# ---------------------------------------------------------------- S2-03：intent 记忆 / 负记忆
#
# 「最近尝试过什么、结果如何、别再重复」必须是**决策输入**，不是只存个字段：
#   * recent_intents → payload.recent_intents（白名单透传）+ SYSTEM prompt 的 RECENT_INTENTS 段；
#   * refuted/exhausted 的方向 → payload.negative（goal/reason/source）+ NEGATIVE 段；
#   * 回落帧也不再把已证伪的 capability 当默认方向（见 _fallback）。
# 生产里没有显式的 recent_intents 时，从真实的 recent_decisions / exhausted_summary /
# frontier 反推（models.py 是红线文件，所以不新增 TaskContext 字段；有字段时优先用字段）。

RECENT_INTENTS_ENV = "AIAS_RECENT_INTENTS_LIMIT"
RECENT_INTENTS_DEFAULT = PAYLOAD_LIMITS["recent_intents"]
RECENT_INTENTS_MAX = 64
NEGATIVE_REASON_LIMIT = 160
INTENT_BLOCKING_RESULTS: frozenset[str] = frozenset({"refuted", "exhausted"})
INTENT_RESULT_ALIASES: dict[str, str] = {
    "confirmed": "confirmed", "verified": "confirmed", "success": "confirmed",
    "refuted": "refuted", "rejected": "refuted", "failed": "refuted", "failure": "refuted",
    "exhausted": "exhausted", "dead": "exhausted", "blocked": "exhausted",
    "duplicate": "duplicate", "dup": "duplicate",
}
#: 回落帧可以互相替换的 capability（证伪一个就换下一个，而不是硬着头皮重试）。
CAPABILITY_ORDER: tuple[str, ...] = (
    "recon.http", "authz.idor", "auth.login", "web.sqli", "web.xss", "web.upload", "web.ssrf",
)


def recent_intents_limit() -> int:
    """最近 N 次 intent 的 N：默认 8，``AIAS_RECENT_INTENTS_LIMIT`` 可覆盖（1..64）。"""
    import os

    raw = (os.getenv(RECENT_INTENTS_ENV, "") or "").strip()
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return RECENT_INTENTS_DEFAULT
    if value <= 0:
        return RECENT_INTENTS_DEFAULT
    return min(value, RECENT_INTENTS_MAX)


def normalize_intent_result(value: Any) -> str:
    token = str(value or "").strip().lower()
    return INTENT_RESULT_ALIASES.get(token, "unknown")


def normalize_intent_record(item: Any, *, source: str = "recent_intents") -> dict[str, Any] | None:
    """一条 intent 记忆 → 稳定结构（intent_id/goal/result/summary[/reason/step]）。

    既没有 intent id 也没有目标文本的记录无法参与去重，返回 ``None`` 由调用方安全忽略。
    """
    if isinstance(item, str):
        goal = _text(item, 240).strip()
        if not goal:
            return None
        return {"intent_id": "", "goal": goal, "result": "unknown", "summary": "", "source": source}
    if not isinstance(item, dict):
        return None
    intent_id = _text(item.get("intent_id") or item.get("id") or item.get("hypothesis_id"), 64).strip()
    goal = _text(
        item.get("goal") or item.get("action") or item.get("intent")
        or item.get("claim") or item.get("next_action"), 240,
    ).strip()
    if not intent_id and not goal:
        return None
    record: dict[str, Any] = {
        "intent_id": intent_id,
        "goal": goal,
        "result": normalize_intent_result(
            item.get("result") or item.get("status") or item.get("decision") or item.get("outcome")
        ),
        "summary": _text(
            item.get("summary") or item.get("detail") or item.get("expected_result")
            or item.get("note") or "", 200,
        ).strip(),
        "source": source,
    }
    reason = _text(item.get("reason") or item.get("why"), NEGATIVE_REASON_LIMIT).strip()
    if reason:
        record["reason"] = reason
    step = item.get("step")
    try:
        if step is not None and not isinstance(step, bool):
            record["step"] = int(step)
    except (TypeError, ValueError):
        pass
    return record


def normalize_recent_intents(raw: Any, limit: int | None = None, *, strict: bool = False,
                             source: str = "recent_intents") -> list[dict[str, Any]]:
    """把任意输入收敛成 intent 记忆列表。

    * ``None`` → 空列表（没有记忆 = 老行为）；
    * 非 list（字符串/数字/……）→ ``strict`` 时抛可读 ``TypeError``，否则记日志后安全忽略；
    * 元素缺字段 → 逐条安全忽略（只保留能参与去重的记录），并记一条 warning。
    """
    if raw is None:
        return []
    if isinstance(raw, dict):
        raw = [raw]
    if not isinstance(raw, (list, tuple)):
        message = f"recent_intents 必须是 list，收到 {type(raw).__name__}"
        if strict:
            raise TypeError(message)
        logger.warning("reasoner ignores malformed memory: %s", message)
        return []
    records: list[dict[str, Any]] = []
    for item in raw:
        record = normalize_intent_record(item, source=source)
        if record is not None:
            records.append(record)
    dropped = len(raw) - len(records)
    if dropped:
        logger.warning("recent_intents: 安全忽略 %d 条缺字段记录（intent_id/goal 都为空）", dropped)
    cap = recent_intents_limit() if limit is None else max(0, int(limit))
    if cap <= 0:
        return []
    return records[-cap:]


def derive_intents_from_decisions(decisions: Any) -> list[dict[str, Any]]:
    """生产路径：真实 ``context.recent_decisions`` → intent 记忆。

    决策帧里 ``blocked`` = 这条路走不通（exhausted），``need_new_hypothesis`` = 该假设被证伪
    （refuted）；其余（continue/need_more_evidence/ready_to_report）只记「做过」，不算结论。
    """
    out: list[dict[str, Any]] = []
    for index, item in enumerate(decisions or [], start=1):
        if not isinstance(item, dict):
            continue
        decision = str(item.get("decision") or "").strip().lower()
        result = {"blocked": "exhausted", "need_new_hypothesis": "refuted"}.get(decision, "unknown")
        record = normalize_intent_record(
            {
                "intent_id": item.get("frame_id") or f"step-{index}",
                "goal": item.get("next_action"),
                "result": result,
                "summary": item.get("expected_result") or item.get("claim") or decision,
                "reason": decision,
                "step": item.get("step") or index,
            },
            source="recent_decisions",
        )
        if record is not None:
            out.append(record)
    return out


def recent_intents_from_context(context: Any) -> list[dict[str, Any]]:
    """读取 intent 记忆：显式字段 → session 摘要 → 从 recent_decisions 反推（生产活路径）。"""
    limit = recent_intents_limit()
    raw = getattr(context, "recent_intents", None)
    source = "recent_intents"
    if not isinstance(raw, (list, tuple)):
        session = getattr(context, "session", None)
        if isinstance(session, dict) and isinstance(session.get("recent_intents"), (list, tuple)):
            raw = session.get("recent_intents")
            source = "session.recent_intents"
        else:
            raw = derive_intents_from_decisions(getattr(context, "recent_decisions", None))
            source = "recent_decisions"
    return normalize_recent_intents(raw, limit, source=source)


def build_negative(context: Any = None, intents: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """负记忆：refuted/exhausted 的假设 + 理由 + 来源（同一条里既给 reason 也给 source）。"""
    records = list(intents) if intents is not None else recent_intents_from_context(context)
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()

    def _push(entry: dict[str, Any]) -> None:
        key = (str(entry.get("goal") or ""), str(entry.get("reason") or ""),
               str(entry.get("source") or ""))
        if key in seen:
            return
        seen.add(key)
        out.append(entry)

    for record in records:
        if record.get("result") not in INTENT_BLOCKING_RESULTS:
            continue
        reason = str(record.get("reason") or record.get("summary") or "").strip()
        if not reason:
            reason = "已证伪/已耗尽，但当时没有记录理由"
        _push({
            "intent_id": str(record.get("intent_id") or ""),
            "goal": str(record.get("goal") or ""),
            "reason": _text(reason, NEGATIVE_REASON_LIMIT),
            "source": str(record.get("source") or "recent_intents"),
        })
    if context is not None:
        for text in getattr(context, "exhausted_summary", None) or []:
            goal = _text(text, 160).strip()
            if not goal:
                continue
            _push({"intent_id": "", "goal": goal,
                   "reason": "该方向已被耗尽（exhausted_summary）", "source": "exhausted_summary"})
        for item in getattr(context, "frontier", None) or []:
            if not isinstance(item, dict):
                continue
            status = str(item.get("status") or "").strip().lower()
            if status not in INTENT_BLOCKING_RESULTS:
                continue
            goal = _text(item.get("claim") or item.get("id"), 160).strip()
            if not goal:
                continue
            _push({"intent_id": str(item.get("id") or ""), "goal": goal,
                   "reason": f"假设状态为 {status}", "source": "frontier"})
    return out[: PAYLOAD_LIMITS["negative"]]


def blocked_capabilities(intents: list[dict[str, Any]]) -> set[str]:
    """负记忆里被点名的 capability（回落帧据此换族，不再默认重试已证伪的方向）。"""
    blocked: set[str] = set()
    for record in intents or []:
        if record.get("result") not in INTENT_BLOCKING_RESULTS:
            continue
        blob = f"{record.get('goal') or ''} {record.get('summary') or ''} " \
               f"{record.get('reason') or ''}".lower()
        for capability in CAPABILITY_ORDER:
            if capability in blob:
                blocked.add(capability)
    return blocked


def guard_note(context: TaskContext) -> str:
    """停滞/critic/intent 记忆的系统提示补充（无提示时返回空串，保持原 prompt 结构）。"""
    parts: list[str] = []
    if (context.stagnation or {}).get("hint"):
        parts.append(STAGNATION_NOTE)
    if context.critic_note:
        parts.append(CRITIC_NOTE)
    intents = recent_intents_from_context(context)
    if intents:
        parts.append(RECENT_INTENTS_NOTE)
    if build_negative(context, intents):
        parts.append(NEGATIVE_NOTE)
    return "".join(parts)


def _target_model_summary(model: dict[str, Any] | None) -> dict[str, Any]:
    model = model or {}
    limit = PAYLOAD_LIMITS["model_list"]
    sources = model.get("sources") if isinstance(model.get("sources"), dict) else {}
    source_kinds: dict[str, list[str]] = {}
    for field, entries in sources.items():
        kinds: list[str] = []
        for entry in entries or []:
            if isinstance(entry, dict):
                kind = _text(entry.get("source"), 20)
                if kind and kind not in kinds:
                    kinds.append(kind)
        if kinds:
            source_kinds[str(field)] = kinds
    summary = {
        "tech_stack": _bounded_list(model.get("tech_stack"), limit, 60),
        "actors": _bounded_list(model.get("actors"), limit, 60),
        "objects": _bounded_list(model.get("objects"), limit, 120),
        "workflows": _bounded_list(model.get("workflows"), limit, 120),
        "attack_surface": _bounded_list(model.get("attack_surface"), limit, 160),
        "trust_boundaries": _bounded_list(model.get("trust_boundaries"), limit, 80),
        "needs_browser": bool(model.get("needs_browser")),
    }
    if source_kinds:
        summary["sources"] = source_kinds
    return summary


# ---------------------------------------------------------------- S3-03：上下文预算（compaction + coldgraph）
#
# 决策前先算一次「这一步要喂给模型多少上下文」，算完再组 prompt：
#   1. 把 TaskContext 的真实历史拼成 compaction 的 state（长任务自带的
#      ``session["events"]`` / ``session["history"]`` 事件流优先；没有就用手上的
#      recent_decisions + evidence_digest + exhausted_summary 合成，不凭空造数据）；
#   2. ``compaction.liveness(state, budget=...)`` 判 active / stalled / compactable；
#   3. ``compaction.should_compact(state, live=...)`` 决定这一轮到底压不压
#      （冷却 / 连压上限 / 材料量 / 冷热，四闸门）；
#   4. **只有超预算才折**：没超预算视图原样（mode=none，事件行一条不改、一条不丢）；
#      超预算时冷节点先走 ``coldgraph.compress(graph, budget_chars=...)`` 折成块，
#      再走 ``compaction.compress_view(state, budget=...)`` 出四段式摘要，块摘要装得下就
#      一起进 prompt；
#   5. 产出的 digest（四段式统计 + 冷块统计 + saved_tokens）进 payload 的
#      ``context_digest`` 段，并进 Reasoner 的决策审计 ``last_call["context"]`` ——
#      "到底压了多少"是被记录、可断言的，不是注释。
#
# 阈值与预算全部 env 可覆盖（默认值取自 compaction / coldgraph 的常量），不引新依赖。

CONTEXT_BUDGET_ENV = "AIAS_CONTEXT_BUDGET"
CONTEXT_BUDGET_DEFAULT = compaction.MAJOR_BUDGET            # 2400 token
CONTEXT_COMPACTION_ENV = "AIAS_CONTEXT_COMPACTION"          # "0" → 关压实（对照实验 / 排障）
COLD_AFTER_ENV = "AIAS_COLD_AFTER_S"
COLD_MIN_HITS_ENV = "AIAS_COLD_MIN_HITS"
COLD_BUDGET_ENV = "AIAS_COLD_BUDGET_CHARS"
CONTEXT_HISTORY_LIMIT = 512        # 参与预算的历史事件上限（病态长流也不拖死决策）
CONTEXT_VIEW_MAX_LINES = 400       # 进 prompt 的视图行上限（二次护栏）
CONTEXT_VIEW_MAX_TOKENS = 32000    # 视图自身的 token 上限（二次护栏，payload 另有硬顶）
CONTEXT_VIEW_KEY = "context_view"
CONTEXT_DIGEST_KEY = "context_digest"
#: digest 里透传的 compaction 统计键（可断言语义：折了多少 / 省了多少 / 第几代）。
CONTEXT_DIGEST_DETAIL_KEYS: tuple[str, ...] = (
    "mode", "events", "kept", "folded", "fold_lines", "archived", "duplicate", "heartbeat",
    "silent", "evidence", "generation", "signature", "total", "open", "verifying",
    "exhausted", "duplicate_events", "saved_tokens", "reduction",
)


def _env_int(name: str, default: int, *, minimum: int = 1,
             maximum: int | None = None) -> int:
    """读整数 env；空/非法/越界一律回落默认值（阈值不许被脏值带偏）。"""
    import os

    raw = (os.getenv(name, "") or "").strip()
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    if value < minimum:
        return default
    return min(value, maximum) if maximum is not None else value


def _env_float(name: str, default: float, *, minimum: float = 0.0) -> float:
    """读浮点 env；空/非法/NaN/越界一律回落默认值。"""
    import os

    raw = (os.getenv(name, "") or "").strip()
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return default
    if value != value or value < minimum:
        return default
    return value


def context_budget() -> int:
    """上下文预算（token）：默认对齐 ``compaction.MAJOR_BUDGET``，env 可覆盖。"""
    return _env_int(CONTEXT_BUDGET_ENV, CONTEXT_BUDGET_DEFAULT, minimum=1)


def context_compaction_enabled() -> bool:
    """``AIAS_CONTEXT_COMPACTION=0`` 时整条压实链路关闭（默认开）。"""
    import os

    raw = (os.getenv(CONTEXT_COMPACTION_ENV, "1") or "").strip().lower()
    return raw not in ("0", "false", "off", "no")


def cold_settings() -> dict[str, Any]:
    """冷判定的三个阈值 + 冷块预算（都来自 env，默认取 coldgraph 的常量）。"""
    return {
        "cold_after_s": _env_float(COLD_AFTER_ENV, coldgraph.DEFAULT_COLD_AFTER_S),
        "min_hits": _env_int(COLD_MIN_HITS_ENV, coldgraph.DEFAULT_MIN_HITS, minimum=0),
        "budget_chars": _env_int(COLD_BUDGET_ENV, coldgraph.DEFAULT_BUDGET_CHARS),
    }


def _as_ts(item: Any) -> float | None:
    """节点/事件的时间戳：真实 ts 优先，否则退到步号（纯函数不读时钟）。"""
    if not isinstance(item, dict):
        return None
    for key in ("last_active_ts", "ts", "updated_at", "last_seen_ts", "step"):
        value = item.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        return float(value)
    return None


def _synthetic_events(context: Any) -> list[dict[str, Any]]:
    """从 TaskContext 现成字段合成事件流（结构同真实事件：step/tool/args/text/evidence）。"""
    events: list[dict[str, Any]] = []
    step = 0
    for item in getattr(context, "evidence_digest", None) or []:
        if not isinstance(item, dict):
            continue
        step += 1
        summary = _text(item.get("summary"), 240)
        events.append({
            "step": step, "tool": _text(item.get("tool"), 60) or "evidence",
            "kind": "observation", "status": "ok",
            "text": f"{_text(item.get('type'), 40)} {summary}".strip(),
            "evidence": [str(item.get("id"))] if item.get("id") else [],
        })
    for item in getattr(context, "recent_decisions", None) or []:
        if not isinstance(item, dict):
            continue
        step += 1
        events.append({
            "step": step, "tool": "decision_frame", "kind": "decision", "status": "ok",
            "args": {"required_capability": _text(item.get("required_capability"), 60)},
            "text": f"{_text(item.get('next_action'), 240)} → {_text(item.get('decision'), 30)}",
            "evidence": [str(one) for one in (item.get("evidence") or [])],
        })
    for text in getattr(context, "exhausted_summary", None) or []:
        step += 1
        events.append({"step": step, "tool": "note", "kind": "note", "status": "exhausted",
                       "text": _text(text, 240), "evidence": []})
    return events


def context_events(context: Any) -> list[dict[str, Any]]:
    """本任务的历史事件流：session 携带的事件流优先，否则从上下文现有字段合成。"""
    session = getattr(context, "session", None)
    if isinstance(session, dict):
        for key in ("events", "history", "event_log"):
            raw = session.get(key)
            if not isinstance(raw, (list, tuple)):
                continue
            rows = [item for item in raw if isinstance(item, dict)]
            if rows:
                return rows[-CONTEXT_HISTORY_LIMIT:]
    return _synthetic_events(context)[-CONTEXT_HISTORY_LIMIT:]


def _context_bookkeeping(raw: Any) -> dict[str, Any]:
    """压实账本（last_step/runs/generation/...）：脏值一律回落 0，别让脏账本炸决策。"""
    source = raw if isinstance(raw, dict) else {}

    def _int(key: str) -> int:
        value = source.get(key)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            return 0
        return int(value)

    digest = source.get("digest")
    return {
        "last_step": _int("last_step"), "runs": _int("runs"),
        "total_runs": _int("total_runs"), "generation": _int("generation"),
        "last_mode": str(source.get("last_mode") or ""),
        "saved_tokens_total": _int("saved_tokens_total"),
        "digest": dict(digest) if isinstance(digest, dict) else {},
        "text": str(source.get("text") or ""),
    }


def context_state(context: Any, *, budget: int | None = None,
                  events: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """TaskContext → compaction 的 state（事件 / 尝试 / 事实 / 前沿 / 账本）。

    事实来自 evidence_digest（status=open）与 exhausted_summary（status=refuted），
    尝试来自 frontier（live 状态原样保留，结算过的按 exhausted/refuted 计）——
    都是上下文里真有的数据，没有一条是为了让曲线好看编出来的。
    """
    budget = context_budget() if budget is None else compaction.check_budget(budget)
    rows = context_events(context) if events is None else list(events)
    frontier = [item for item in (getattr(context, "frontier", None) or [])
                if isinstance(item, dict)]
    attempts: list[dict[str, Any]] = []
    for index, item in enumerate(frontier, start=1):
        status = str(item.get("status") or "open").strip().lower()
        raw_tries = item.get("attempts")
        attempts.append({
            "id": str(item.get("id") or f"H{index}"),
            "hypothesis": _text(item.get("claim") or item.get("dimension"), 240),
            "status": status if status in compaction.ATTEMPT_STATUSES else "open",
            "tries": max(1, len(raw_tries) if isinstance(raw_tries, (list, tuple)) else 1),
            "reason": _text(item.get("reason"), 120),
            "evidence": [str(one) for one in (item.get("evidence") or [])],
        })
    facts: list[dict[str, Any]] = []
    for index, item in enumerate(getattr(context, "evidence_digest", None) or [], start=1):
        if not isinstance(item, dict):
            continue
        facts.append({
            "id": str(item.get("id") or f"F{index}"),
            "claim": f"{_text(item.get('type'), 40)} {_text(item.get('summary'), 240)}".strip(),
            "status": "open",
            "evidence": [str(item.get("id"))] if item.get("id") else [],
        })
    for index, text in enumerate(getattr(context, "exhausted_summary", None) or [], start=1):
        facts.append({"id": f"X{index}", "claim": _text(text, 240), "status": "refuted",
                      "evidence": []})
    step = 0
    for event in rows:
        value = event.get("step")
        if isinstance(value, bool) or not isinstance(value, int):
            continue
        step = max(step, value)
    session = getattr(context, "session", None)
    return {
        "task_id": str(getattr(context, "task_id", "") or ""),
        "step": step, "budget": budget, "events": rows, "attempts": attempts, "facts": facts,
        "frontier": [_text(item.get("claim") or item.get("id"), 240) for item in frontier][:5],
        "compaction": _context_bookkeeping(session.get("compaction")
                                           if isinstance(session, dict) else None),
    }


def cold_graph(context: Any, *, events: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """TaskContext → coldgraph 的图：假设=意图节点，历史=观察节点，边只取真实关系。

    没有真实边表时不给假边（cf. coldgraph 支持纯节点输入）：冷热按"类型 + 结算状态 +
    命中次数 + 静默时长"判，和有没有边无关。
    """
    rows = context_events(context) if events is None else list(events)
    nodes: list[dict[str, Any]] = []
    seen: set[str] = set()

    def _push(node: dict[str, Any]) -> None:
        key = str(node.get("id") or "")
        if key and key not in seen:
            seen.add(key)
            nodes.append(node)

    for index, item in enumerate(getattr(context, "frontier", None) or [], start=1):
        if not isinstance(item, dict):
            continue
        _push({"id": str(item.get("id") or f"H{index}"), "kind": "hypothesis",
               "state": str(item.get("status") or "open").strip().lower(),
               "text": _text(item.get("claim"), 240),
               "dimension": _text(item.get("dimension"), 40),
               "last_active_ts": _as_ts(item)})
    hits: dict[str, int] = {}
    for index, event in enumerate(rows, start=1):
        args = event.get("args")
        try:
            signature = json.dumps(args, ensure_ascii=False, sort_keys=True, default=str)
        except (TypeError, ValueError):
            signature = str(args)
        key = f"{event.get('tool') or ''}|{signature}"
        hits[key] = hits.get(key, 0) + 1
        _push({"id": f"E{index}", "kind": "observation",
               "state": str(event.get("status") or "ok").strip().lower(),
               "tool": str(event.get("tool") or ""),
               "text": _text(event.get("text"), 200), "hits": hits[key],
               "last_active_ts": _as_ts(event)})
    edges: list[tuple[str, str, str]] = []
    session = getattr(context, "session", None)
    raw_edges = session.get("edges") if isinstance(session, dict) else None
    if isinstance(raw_edges, (list, tuple)):
        for edge in raw_edges:
            if isinstance(edge, (list, tuple)) and len(edge) == 3:
                edges.append((str(edge[0]), str(edge[1]), str(edge[2])))
    return {"nodes": nodes, "edges": edges}


def context_now(context: Any = None, now_ts: float | None = None) -> float:
    """冷判定的时钟：显式 now_ts → session["now_ts"]（逻辑时钟）→ 真实时间。"""
    if now_ts is not None:
        return float(now_ts)
    session = getattr(context, "session", None)
    if isinstance(session, dict):
        value = session.get("now_ts")
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
    return time.time()


def fold_cold_nodes(context: Any, *, events: list[dict[str, Any]] | None = None,
                    now_ts: float | None = None,
                    budget_chars: int | None = None) -> dict[str, Any]:
    """超预算分支：冷节点走 ``coldgraph.compress`` 折成块（热节点一个字节都不动）。"""
    settings = cold_settings()
    chars = settings["budget_chars"] if budget_chars is None else int(budget_chars)
    try:
        result = coldgraph.compress(
            cold_graph(context, events=events), now_ts=context_now(context, now_ts),
            budget_chars=chars, cold_after_s=settings["cold_after_s"],
            min_hits=settings["min_hits"])
    except (TypeError, ValueError) as exc:      # 冷图脏输入不炸决策：这一次不折冷块
        logger.warning("reasoner coldgraph skipped: %s", exc)
        return {"blocks": [], "lines": [], "cold": 0, "folded": 0, "dropped": 0,
                "ratio": 1.0, "saved_tokens": 0, "reason": f"error:{exc}"}
    view = result.get("view") or {}
    blocks = list(result.get("blocks") or [])
    lines = [coldgraph.render_node(node) for node in view.get("hot") or []]
    lines += [coldgraph.render_node(node) for node in view.get("kept") or []]
    lines += [str(block.get("summary") or "") for block in blocks]
    counts = view.get("counts") or {}
    saved = max(0, int(result.get("est_tokens_before") or 0)
                - int(result.get("est_tokens_after") or 0))
    return {
        "blocks": blocks, "lines": [line for line in lines if line.strip()],
        "cold": int(counts.get("cold") or 0), "folded": int(counts.get("folded") or 0),
        "dropped": int(result.get("dropped") or 0),
        "ratio": float(result.get("ratio") or 1.0), "saved_tokens": saved, "reason": "cold",
    }


def _lines_tokens(lines: list[str]) -> int:
    """视图行 → 估算 token（口径与 compaction 一致，同一函数，不另造一套）。"""
    return compaction.estimate_tokens("\n".join(str(line) for line in lines or []))


def _window_source_tokens(state: dict[str, Any]) -> int:
    """窗口的源体积（事件 + 事实行 + 尝试行）：直接借 compaction 的口径，不另造一套。

    与 ``compaction.compress_view`` 内部的 ``tokens_before`` **同源**（同一个度量函数），
    所以"是否超预算"与压实自己的判定永远一致，视图不会在预算线上抖。
    这样未超预算路径也不必先压一遍才能量体积 —— 不超预算 = 零压缩调用。
    """
    events = compaction.normalize_events(state.get("events") or [])
    measure = getattr(compaction, "_source_tokens", None)
    if measure is None:      # 度量函数改名时也不炸：退回纯事件体积（仍是 compaction 的估算）
        return sum(compaction.event_cost(event) for event in events)
    return int(measure(events,
                       compaction.normalize_attempts(state.get("attempts") or []),
                       compaction.normalize_facts(state.get("facts") or [])))


def _bounded_lines(lines: list[str]) -> list[str]:
    """视图行的二次护栏：只保留下限数量与 token 上限，绝不改行内容。"""
    out = [str(line) for line in lines or [] if str(line).strip()]
    if len(out) > CONTEXT_VIEW_MAX_LINES:
        out = out[-CONTEXT_VIEW_MAX_LINES:]
    guard = 0
    while out and _lines_tokens(out) > CONTEXT_VIEW_MAX_TOKENS and guard < 256:
        guard += 1
        out = out[1:]
    return out


def context_window(context: Any, *, budget: int | None = None,
                   now_ts: float | None = None) -> dict[str, Any]:
    """决策前的上下文预算：liveness → should_compact → **超预算才折**（冷块 + 四段式）。

    返回值就是"这一步要进 prompt 的历史段"：``lines`` + ``tokens_after``，以及
    ``digest`` / ``saved_tokens`` / ``compactions``（压实次数）/ 冷块统计，
    外加可断言的压实标记 ``compacted``（真压过才 True）与 ``compaction``（本次调用的账）。
    """
    budget = context_budget() if budget is None else compaction.check_budget(budget)
    events = context_events(context)
    state = context_state(context, budget=budget, events=events)
    live = compaction.liveness(state, budget=budget)
    enabled = context_compaction_enabled()
    allowed = bool(compaction.should_compact(state, live=live)) and enabled
    # 源体积（事件 + 事实行 + 尝试行）用 compaction 自己的口径，不另造一套。
    tokens_before = _window_source_tokens(state)
    over_budget = tokens_before > budget
    # 未超预算 / 闸门没开 → 视图原样：事件行一条不改，连压缩入口都不进（调用计数 = 0）。
    raw_lines = [compaction.event_line(event)
                 for event in compaction.normalize_events(state.get("events") or [])]
    mode = "none"
    digest: dict[str, Any] = {}
    lines = raw_lines
    saved_tokens = 0
    compactions = 0
    compacted_saved = 0        # compress_view 自己算的省量（真压过才有值）
    calls = 0                  # 真实压缩入口调用次数（0 = 没压过，1 = 进过一次）
    fallback = ""              # 非空 = 压缩抛异常，已回落到未压缩窗口
    cold: dict[str, Any] = {"blocks": [], "lines": [], "cold": 0, "folded": 0, "dropped": 0,
                            "ratio": 1.0, "saved_tokens": 0, "reason": "skipped"}
    if over_budget and allowed:
        calls += 1
        try:
            # 真调用 compaction 的视图压缩入口；结果（lines/digest/省量）下面直接用进窗口。
            compressed = compaction.compress_view(state, budget=budget)
            mode = str(compressed.get("mode") or "none")
            digest = dict(compressed.get("digest") or {})
            lines = [str(line) for line in (compressed.get("lines") or [])]
            # minor 只折低价值条目；可回源重写（major）时谁小用谁，视图才不会在预算线上抖。
            if mode == "minor" and (state.get("attempts") or state.get("facts")):
                major = compaction.major_compact(state, budget=budget)
                if int(major.get("tokens_after") or 0) < _lines_tokens(lines):
                    mode, lines, digest = "major", [str(line) for line in (major.get("lines") or [])], \
                        dict(major.get("digest") or {})
            cold = fold_cold_nodes(context, events=events, now_ts=now_ts)
            block_lines = [str(block.get("summary") or "") for block in cold["blocks"]
                           if str(block.get("summary") or "").strip()]
            if block_lines and _lines_tokens(lines + block_lines) <= budget:
                lines = lines + ["## 冷块"] + block_lines
            compactions = 0 if mode == "none" else 1
            compacted_saved = int(compressed.get("saved_tokens") or 0)
        except Exception as exc:      # 压实炸了不许把决策带走：回落未压缩窗口，不 500/不空
            logger.warning("context compaction failed, falling back to raw view: %s", exc)
            mode, digest, lines = "none", {}, raw_lines
            saved_tokens, compactions, compacted_saved = 0, 0, 0
            cold = {"blocks": [], "lines": [], "cold": 0, "folded": 0, "dropped": 0,
                    "ratio": 1.0, "saved_tokens": 0,
                    "reason": f"error:{type(exc).__name__}"}
            fallback = f"{type(exc).__name__}: {exc}"[:200]
    lines = _bounded_lines(lines)
    tokens_after = _lines_tokens(lines)
    if compactions:      # 省了多少只在真的压过时记账（没压 = 0，别把截断算成节省）
        saved_tokens = max(0, tokens_before - tokens_after)
    cold_blocks = [str(block.get("id") or "") for block in cold["blocks"]]
    return {
        "budget": budget, "mode": mode, "over_budget": over_budget,
        "should_compact": allowed, "events": len(events),
        "liveness": {key: live.get(key) for key in
                     ("state", "foldable", "duplicate_rate", "pressure", "tokens_total",
                      "trailing_no_progress", "reasons")},
        "tokens_before": tokens_before, "tokens_after": tokens_after,
        "saved_tokens": saved_tokens,
        "compaction_saved_tokens": compacted_saved if compactions else 0,
        "cold_saved_tokens": int(cold.get("saved_tokens") or 0),
        "compactions": compactions, "digest": digest,
        "cold": {"cold": int(cold.get("cold") or 0), "folded": int(cold.get("folded") or 0),
                 "dropped": int(cold.get("dropped") or 0),
                 "blocks": len(cold_blocks),
                 "ratio": float(cold.get("ratio") or 1.0),
                 "saved_tokens": int(cold.get("saved_tokens") or 0),
                 "reason": str(cold.get("reason") or "")},
        "cold_blocks": cold_blocks,
        # 压实标记：下游只看这两个键就能断言"真压进窗口了没有"（不是只 import 了模块）。
        "compacted": bool(compactions),
        "compaction": {"enabled": enabled, "should_compact": allowed,
                       "over_budget": over_budget, "applied": bool(compactions),
                       "mode": mode, "calls": calls,
                       "saved_tokens": saved_tokens, "fallback": fallback},
        "lines": lines,
    }


def context_digest_section(window: dict[str, Any] | None) -> dict[str, Any]:
    """窗口 → prompt 里的 ``context_digest`` 段（压了多少 / 省了多少 / 冷热如何）。"""
    window = window or {}
    live = window.get("liveness") or {}
    cold = window.get("cold") or {}
    digest = window.get("digest") or {}
    section: dict[str, Any] = {
        "mode": str(window.get("mode") or "none"),
        "budget": int(window.get("budget") or 0),
        "over_budget": bool(window.get("over_budget")),
        "should_compact": bool(window.get("should_compact")),
        "tokens_before": int(window.get("tokens_before") or 0),
        "tokens_after": int(window.get("tokens_after") or 0),
        "saved_tokens": int(window.get("saved_tokens") or 0),
        "compactions": int(window.get("compactions") or 0),
        "liveness": str(live.get("state") or "active"),
        "cold": {
            "nodes": int(cold.get("cold") or 0),
            "folded": int(cold.get("folded") or 0),
            "blocks": len(window.get("cold_blocks") or []),
            "ratio": float(cold.get("ratio") or 1.0),
            "saved_tokens": int(cold.get("saved_tokens") or 0),
        },
    }
    detail = {key: digest[key] for key in CONTEXT_DIGEST_DETAIL_KEYS if key in digest}
    if detail:
        section["digest"] = detail
    return section


def safe_context_window(context: Any, **kwargs: Any) -> dict[str, Any] | None:
    """脏上下文不许炸决策：预算算不出来就返回 None（payload 少一段，其余原样）。"""
    try:
        return context_window(context, **kwargs)
    except (TypeError, ValueError) as exc:
        logger.warning("reasoner context budget skipped: %s", exc)
        return None


def build_prompt_payload(context: TaskContext,
                         tried_actions: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Assemble the only thing the Reasoner is allowed to send (P3-09).

    Only frontier / evidence / recent decisions / tree digest / target model
    summaries are included. Tool schemas are never part of this payload.
    """
    frontier = [_frontier_item(item) for item in (context.frontier or [])[: PAYLOAD_LIMITS["frontier"]]]
    evidence = [
        _evidence_item(item) for item in (context.evidence_digest or [])[: PAYLOAD_LIMITS["evidence_digest"]]
    ]
    decisions = [
        _decision_item(item) for item in (context.recent_decisions or [])[: PAYLOAD_LIMITS["recent_decisions"]]
    ]
    digest = {
        key: context.tree_digest.get(key)
        for key in (
            "total", "open", "verifying", "verified", "exhausted", "candidate",
            "rejected", "attempts", "duplicates", "duplicate_rate",
            "unknown_attempts", "frontier_top1",
        )
        if key in (context.tree_digest or {})
    }
    payload: dict[str, Any] = {
        "task_id": context.task_id,
        "target": context.target,
        "user_intent": _text(context.user_intent, 600),
        "scope": scope_summary(context.scope or {
            "read_only": context.read_only,
            "allowed_capabilities": context.allowed_capabilities,
            "denied_domains": context.denied_domains,
            "max_risk": context.max_risk,
        }),
        "frontier": frontier,
        "evidence_digest": evidence,
        "recent_decisions": decisions,
        "tree_digest": digest,
        "target_model": _target_model_summary(context.target_model),
        "exhausted_summary": _bounded_list(
            context.exhausted_summary or [], PAYLOAD_LIMITS["exhausted_summary"], 240
        ),
    }
    raw_asset_digest = getattr(context, "asset_digest", {})
    asset_digest = raw_asset_digest if isinstance(raw_asset_digest, dict) else {}
    if asset_digest:
        payload["asset_digest"] = asset_digest
    # P4.5：三段都是「有数据才出现」，空上下文不会让 payload 变形。
    projection = _projection_item(context.projection)
    if projection:
        payload["projection"] = projection
    stagnation = _stagnation_item(context.stagnation)
    if stagnation:
        payload["stagnation"] = stagnation
    critic_note = _critic_item(context.critic_note)
    if critic_note:
        payload["critic_note"] = critic_note
    disabled = _disabled_item(getattr(context, "disabled_tools", None))
    if disabled:
        payload["disabled_tools"] = disabled
    # L6 ⑦ 改动 1：结构化动作记忆。由 service 从 task_context.context 读出后传入
    # （models.py 是红线文件，所以不新增 TaskContext 字段），这里只做有界化。
    tried = _tried_actions_item(tried_actions)
    if tried:
        payload["tried_actions"] = tried
    # S2-03：intent 记忆进决策输入（做过什么/结果如何），负记忆另起一段（已证伪 + 理由）。
    intents = recent_intents_from_context(context)
    if intents:
        payload["recent_intents"] = intents
    negative = build_negative(context, intents)
    if negative:
        payload["negative"] = negative
    # 有界化：记忆段不能把 payload 顶过上限；超了就**先丢记忆**，其余输入保持原样。
    if payload_bytes(payload) > PAYLOAD_MAX_BYTES:
        payload.pop("negative", None)
        if payload_bytes(payload) > PAYLOAD_MAX_BYTES:
            payload.pop("recent_intents", None)
    # S3-03：决策前的上下文预算产物进 prompt —— 历史视图（超预算才折成摘要/冷块）
    # 与 digest/saved_tokens 段。视图本身也有二次护栏（行数 / token 上限）。
    window = safe_context_window(context)
    if window is not None:
        view_lines = list(window.get("lines") or [])
        if view_lines:
            payload[CONTEXT_VIEW_KEY] = view_lines
        payload[CONTEXT_DIGEST_KEY] = context_digest_section(window)
        # 视图与 digest 同样不许把 payload 顶过上限：先丢视图，再丢 digest，其余不动。
        if payload_bytes(payload) > PAYLOAD_MAX_BYTES:
            payload.pop(CONTEXT_VIEW_KEY, None)
            if payload_bytes(payload) > PAYLOAD_MAX_BYTES:
                payload.pop(CONTEXT_DIGEST_KEY, None)
    return {key: payload[key] for key in PAYLOAD_KEYS if key in payload}


def payload_bytes(payload: dict[str, Any]) -> int:
    return len(json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8"))


def strip_reasoning_fields(raw: Any) -> tuple[dict[str, Any], list[str]]:
    """Drop chain-of-thought style keys from a provider response (P3 contract)."""
    if not isinstance(raw, dict):
        return {}, []
    stripped: list[str] = []
    clean: dict[str, Any] = {}
    lowered = {field.lower() for field in REASONING_FIELDS}
    compressed = {field.replace("_", "") for field in lowered}
    for key, value in raw.items():
        token = str(key).lower().replace(" ", "_")
        if token in lowered or token.replace("_", "") in compressed:
            stripped.append(str(key))
            continue
        clean[str(key)] = value
    return clean, stripped


def normalize_action(action: Any) -> str:
    return " ".join(str(action or "").split()).strip().lower()


# ---------------------------------------------------------------- L6 ⑦ 方案②：反重复（默认关）

# 运行时"换动作"的粒度：换**工具族**而不是换 URL —— 换 URL 只是同一类请求多打一次，
# 换族才会换到不同机制（例如从 recon.http 换到 authz.idor），才可能产生新证据。
ANTI_REPEAT_FAMILIES = ("recon.http", "authz.idor", "web.sqli", "web.xss", "web.upload", "web.ssrf")


def anti_repeat_enabled() -> bool:
    """REASONER_ANTI_REPEAT=1 时启用（默认关：不改产品既有行为）。"""
    import os

    return (os.getenv("REASONER_ANTI_REPEAT", "0") or "").strip().lower() in ("1", "true", "on", "yes")


def anti_repeat_note(context) -> str:
    """把"已经试过的动作"整段塞进 prompt，并明确要求换族。"""
    recent = [
        normalize_action(item.get("next_action"))
        for item in (context.recent_decisions or [])[-5:]
    ]
    recent = [item for item in recent if item]
    if not recent:
        return ""
    tried = " | ".join(recent)
    return (
        "\nANTI-REPEAT: the following actions were already tried and MUST NOT be repeated: "
        f"{tried}\nPick a DIFFERENT tool family (not merely a different URL or a variant suffix)."
    )


def anti_repeat_family(context) -> str:
    """回落时按 recent_decisions 条数轮换工具族。"""
    index = len(context.recent_decisions or []) % len(ANTI_REPEAT_FAMILIES)
    return ANTI_REPEAT_FAMILIES[index]


class Reasoner:
    def __init__(self, llm: Any | None = None):
        self.llm = llm
        # Audit trail of the last call: what the provider returned, what the
        # runtime stripped and whether a retry happened.
        self.last_call: dict[str, Any] = {}

    async def decide(self, context: TaskContext,
                     tried_actions: list[dict[str, Any]] | None = None) -> DecisionFrame:
        # S3-03：上下文预算的 digest 进决策审计（last_call["context"]），回落帧也带着，
        # 这样"这一步压了多少 / 省了多少 token"在决策事件里可查、可断言。
        self.last_call = {"retried": False, "stripped": [], "fallback": False,
                          "context": context_digest_section(safe_context_window(context))}
        self.last_usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
        self._tried_actions = list(tried_actions or [])
        frame = await self._from_provider(context)
        if frame is None:
            frame = self._fallback(context, avoid=context.previous_next_action)
            self.last_call["fallback"] = True
        if self.repeats(frame, context):
            logger.warning(
                "reasoner next_action repeated (%r); requesting a different action once",
                frame.next_action,
            )
            retry = await self._from_provider(context, note=RETRY_NOTE)
            self.last_call["retried"] = True
            if retry is not None and not self.repeats(retry, context):
                return retry
            logger.warning("reasoner retry still repeated; falling back to deterministic frame")
            self.last_call["fallback"] = True
            return self._fallback(context, avoid=context.previous_next_action)
        return frame

    def _accumulate_usage(self) -> None:
        """P4.5：把 LLM 的 usage 累计到本次 decide（token 预算靠它才有意义）。"""
        usage = getattr(self.llm, "last_usage", None) or {}
        try:
            prompt = int(usage.get("prompt_tokens") or 0)
            completion = int(usage.get("completion_tokens") or 0)
            total = int(usage.get("total_tokens") or (prompt + completion))
        except (TypeError, ValueError):
            return
        current = getattr(self, "last_usage", None) or {}
        self.last_usage = {
            "prompt_tokens": int(current.get("prompt_tokens") or 0) + prompt,
            "completion_tokens": int(current.get("completion_tokens") or 0) + completion,
            "total_tokens": int(current.get("total_tokens") or 0) + total,
        }

    async def _from_provider(self, context: TaskContext, *, note: str = "") -> DecisionFrame | None:
        if self.llm is None or not getattr(self.llm, "available", False):
            return None
        try:
            tried = getattr(self, "_tried_actions", None) or []
            # 没有动作记忆时保持旧的调用形态（一参），这样既有桩/单测里的
            # build_prompt_payload 替身不会被多出来的关键字打断。
            payload = (build_prompt_payload(context, tried_actions=tried) if tried
                       else build_prompt_payload(context))
            self.last_call["payload_bytes"] = payload_bytes(payload)
            extra = anti_repeat_note(context) if anti_repeat_enabled() else ""
            try:
                base_prompt = get_prompt_registry().render_current("reasoner", sample={"TaskId": context.task_id})
            except Exception as exc:  # noqa: BLE001 - 版本库坏不拖垮推理
                logger.warning("prompt registry render failed, keep builtin prompt: %s", exc)
                base_prompt = SYSTEM_PROMPT
            system_prompt = base_prompt + guard_note(context) + note + extra
            # A9-04：任务级 allow/deny 操作约束（受 constraints_inject_worker 开关控制）。
            try:
                constraint_block = get_task_constraint_store().render_for_task(
                    context.task_id, role="worker")
            except Exception as exc:  # noqa: BLE001 - 约束读取失败不影响推理
                logger.warning("task constraints unavailable: %s", exc)
                constraint_block = ""
            if constraint_block:
                system_prompt = system_prompt + "\n\n" + constraint_block
            try:
                goal_block = get_task_goal_store().render_for_task(context.task_id)
            except Exception as exc:  # noqa: BLE001 - 目标读取失败不阻断推理
                logger.warning("task goals unavailable: %s", exc)
                goal_block = ""
            if goal_block:
                system_prompt = system_prompt + "\n\n" + goal_block
            raw = await self.llm.chat_json(system_prompt, payload)
            self._accumulate_usage()
            # A1-01：模型只思考/返回空 JSON 时补一条"直接执行"的提醒再请求一次；
            # 续跑额度按 task 记在引擎控制面，真正有产出的下一轮自动刷新。
            control = get_engine_control()
            if control.observe_empty_turn(context.task_id, raw):
                self.last_call["empty_turn_nudged"] = True
                raw = await self.llm.chat_json(system_prompt + EMPTY_TURN_NUDGE, payload)
                self._accumulate_usage()
            clean, stripped = strip_reasoning_fields(raw)
            if stripped:
                self.last_call["stripped"] = stripped
                logger.warning("reasoner stripped non-contract fields: %s", ",".join(stripped))
            clean["task_id"] = context.task_id
            return DecisionFrame.model_validate(clean)
        except Exception as exc:  # provider failure is not a task failure
            # DEF-01：凭据类错误（401/403/错 key）**不许**回落成确定性推理 ——
            # 以前这里一律 return None，worker 看不到异常，任务就停在 running 且继续产出
            # evidence（用户以为在跑，其实每一步都用错 key）。这里抛给 worker 去交还用户；
            # 其余异常（网络抖动/5xx/超时）保持原行为：记日志 + 用确定性帧继续。
            from app.runtime.llm_errors import LLMCredentialsInvalid, is_credentials_error

            if is_credentials_error(exc):
                logger.warning("reasoner provider credentials rejected: %s", exc)
                raise LLMCredentialsInvalid(f"LLM 凭据被拒绝：{exc}") from exc
            logger.warning("reasoner provider failed, using deterministic frame: %s", exc)
            return None

    def repeats(self, frame: DecisionFrame, context: TaskContext) -> bool:
        """Any decision must not reuse the previous frame's next_action."""
        previous = normalize_action(context.previous_next_action)
        if not previous:
            recent = [
                normalize_action(item.get("next_action"))
                for item in (context.recent_decisions or [])[-1:]
            ]
            previous = next((item for item in recent if item), "")
        return bool(previous) and normalize_action(frame.next_action) == previous

    # L6 ⑦ 降方差：回落时不要"同一句话换个变体后缀"，那等于同一个请求再来一次 ——
    # 探测不到新证据（有效步占比就是这么掉到 0.3~0.5 的）。
    # 改成按 recent_decisions 的条数轮流探一个**不同路径**，每一步都打到新 URL。
    _PROBE_PATHS = (
        "/", "/healthz", "/login", "/robots.txt", "/api", "/admin",
        "/sitemap.xml", "/.well-known/security.txt", "/favicon.ico",
    )

    def _probe_action(self, context: TaskContext) -> str:
        base = str(context.target or "").rstrip("/")
        if not base:
            return ""
        index = len(context.recent_decisions or []) % len(self._PROBE_PATHS)
        path = self._PROBE_PATHS[index]
        # 既要"换个路径"（真能探到新证据），又要守住 P3 合同：回落动作必须带"变体"标记。
        return f"采集 {base}{path} 的响应（变体 {index + 1}）"

    def _fallback(self, context: TaskContext, *, avoid: str = "") -> DecisionFrame:
        steps = int(context.budget.get("steps", 0) or 0)
        max_steps = int(context.budget.get("max_steps", 0) or 0)
        if max_steps and steps >= max_steps:
            return self._report_frame(context, "预算已用尽，整理现有证据")

        forbidden = {
            normalize_action(item.get("next_action"))
            for item in context.recent_decisions or []
        }
        forbidden.add(normalize_action(avoid))
        forbidden.discard("")
        capability = (anti_repeat_family(context) if anti_repeat_enabled()
                      else self._infer_capability(context))
        # S2-03：负记忆里点名过的 capability 不再当默认方向（换下一个，而不是重试同一族）。
        capability = self._avoid_refuted_capability(capability, recent_intents_from_context(context))
        frontier = context.frontier[0] if context.frontier else None
        hypothesis = str((frontier or {}).get("id") or "H1")
        claim = str((frontier or {}).get("claim") or f"{context.target} 存在可验证的授权边界问题")
        probe = self._probe_action(context)
        action = self._distinct_action(probe or self._next_action(capability, context.target),
                                       forbidden)

        return DecisionFrame(
            task_id=context.task_id,
            current_hypothesis=hypothesis,
            claim=claim,
            evidence=[str(x.get("id")) for x in context.evidence_digest[:5] if x.get("id")],
            gap="缺少可复现的请求/响应差异",
            required_capability=capability,
            options=[
                DecisionOption(action=action, expected="得到状态码、长度或内容差异"),
                DecisionOption(action="补充对照请求", expected="区分基线行为与异常行为"),
            ],
            next_action=action,
            expected_result="存在可记录的差异或明确排除该假设",
            risk="medium" if capability.startswith(("web.", "authz.")) else "low",
            stop_condition="拿到证据或确认不可利用",
            decision="need_more_evidence",
        )

    @staticmethod
    def _distinct_action(action: str, forbidden: set[str]) -> str:
        base = str(action).strip()
        if normalize_action(base) not in forbidden:
            return base
        for index in range(1, 10):
            candidate = f"{base}（变体 {index}）"
            if normalize_action(candidate) not in forbidden:
                return candidate
        return f"{base}（换一个端点与参数）"

    def _report_frame(self, context: TaskContext, reason: str) -> DecisionFrame:
        return DecisionFrame(
            task_id=context.task_id,
            current_hypothesis="REPORT",
            claim="当前证据足以整理报告",
            evidence=[str(x.get("id")) for x in context.evidence_digest[:10] if x.get("id")],
            gap="",
            required_capability="report.poc",
            next_action="整理证据并生成报告",
            expected_result="报告包含发现与复现步骤",
            risk="low",
            stop_condition="报告完成",
            decision="ready_to_report",
        )

    @staticmethod
    def _avoid_refuted_capability(capability: str, intents: list[dict[str, Any]]) -> str:
        """已证伪的 capability 换下一个可用的；全被证伪时保持原值（不凭空发明能力）。"""
        blocked = blocked_capabilities(intents)
        if capability not in blocked:
            return capability
        for candidate in CAPABILITY_ORDER:
            if candidate not in blocked:
                return candidate
        return capability

    @staticmethod
    def _infer_capability(context: TaskContext) -> str:
        model = context.target_model or {}
        model_blob = " ".join([
            " ".join(map(str, model.get("tech_stack") or [])),
            " ".join(map(str, model.get("actors") or [])),
            " ".join(map(str, model.get("workflows") or [])),
            " ".join(map(str, model.get("attack_surface") or [])),
        ])
        blob = f"{context.target} {context.user_intent} {model_blob}".lower()
        if any(k in blob for k in ("jwt", "token", "oauth", "登录", "认证")):
            return "auth.login"
        if any(k in blob for k in ("idor", "越权", "用户", "profile", "account")):
            return "authz.idor"
        if any(k in blob for k in ("sql", "注入")):
            return "web.sqli"
        if any(k in blob for k in ("xss", "脚本")):
            return "web.xss"
        if "上传" in blob or "upload" in blob:
            return "web.upload"
        if "ssrf" in blob or "内网" in blob:
            return "web.ssrf"
        return "recon.http"

    @staticmethod
    def _next_action(capability: str, target: str) -> str:
        actions = {
            "auth.login": "检查登录响应与会话边界",
            "authz.idor": "用两个身份访问同一对象并对照响应",
            "web.sqli": "在参数上做布尔/报错基线对照",
            "web.xss": "在反射点注入无害标记并观察输出上下文",
            "web.upload": "检查上传类型与返回路径",
            "web.ssrf": "用回连地址验证服务端请求",
            "recon.http": f"采集 {target} 的响应头、路由和 JS 端点",
        }
        return actions.get(capability, f"采集 {target} 的基线响应")
