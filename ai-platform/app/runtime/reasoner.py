"""Reasoner: one structured DecisionFrame at a time.

The LLM is asked for a compact auditable frame, never for hidden reasoning, and
it never receives the full tool catalogue (P3-09). When no provider is
configured, a deterministic frame keeps the runtime usable and testable (the
Executor still has to produce real evidence).
"""
from __future__ import annotations

import json
import logging
from typing import Any

from .models import REASONING_FIELDS, DecisionFrame, DecisionOption, TaskContext
from .projection import projection_enabled
from .scope import scope_summary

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
        self.last_call = {"retried": False, "stripped": [], "fallback": False}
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
            raw = await self.llm.chat_json(
                SYSTEM_PROMPT + guard_note(context) + note + extra, payload)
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
