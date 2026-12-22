"""One auditable ReasoningRuntime step.

Reasoner -> DecisionFrame -> ToolRouter -> Executor -> Observation.
The backend remains the system of record: every frame and observation is
appended to task_event, and the state transition is explicit.
"""
from __future__ import annotations

import hashlib
import inspect
import json
import logging
from collections.abc import Mapping
from typing import Any

from app.runtime.client import TaskRuntimeClient
from reference.legacy_runtime.executor import Executor
from app.runtime.graph_registry import register_graph
from app.runtime.models import AttemptRecord, DecisionFrame, TaskContext
from reference.legacy_runtime.reasoner import Reasoner
from app.runtime.scope import normalize_scope
from reference.legacy_runtime.target_model import extract_target_model
from app.runtime import action_memory as action_memory_module
from app.runtime import compile_args as compile_module
from app.runtime import critic as critic_module
# WIRING(60)：这两个模块不是"被 import 就算接线"，它们由 step() 的**生产路径**真调用 ——
# exploration 每步写意图节点 + claim/CAS，payload_index 每次注入族取参先查库（见 step()）。
from app.runtime import exploration as exploration_module
from app.runtime import pause as pause_module
from app.runtime import payload_index as payload_index_module
from app.runtime import projection as projection_module
from app.runtime import stagnation as stagnation_module
from app.runtime import step_history as step_history_module
from app.agent.manifest import manifest_for
from app.intent import planner as planner_module
from app.payload import payload_dict as payload_dict_module
from app.security.egress import task_targets
from reference.legacy_runtime.tool_router import ToolRouter

logger = logging.getLogger(__name__)

FRONTIER_LIMIT = 5
EXHAUSTED_SUMMARY_LIMIT = 10
EVIDENCE_DIGEST_LIMIT = 10
RECENT_DECISION_LIMIT = 8
EXHAUSTED_STATUSES = ("exhausted", "rejected")
KNOWN_STATUSES = ("open", "verifying", "verified", "exhausted", "rejected")

# Evidence kind per tool family; used by routing preconditions and the LLM
# payload. Tool manifests carry richer evidence_types, but the runtime needs a
# deterministic answer even for an observation without a manifest.
_EVIDENCE_TYPES: dict[str, str] = {
    "http_request": "http_exchange",
    "sandbox_http": "http_exchange",
    "raw_http": "http_exchange",
    "mutate_compare": "http_exchange",
    "crawl_website": "http_exchange",
    "sqlmap_scan": "http_exchange",
    "browser_capture": "har",
    "session_create": "session",
    "session_switch": "session",
    "credential_use": "session",
    "finding_create": "finding",
    "attack_chain_build": "finding",
}

# ---------------------------------------------------------------------------
# WIRING(60)：意图图 + 弹药索引的生产接点
#
# 门禁第 60 项只查 import 文本，这里要求的是**调用真的发生**：
#   * `ExplorationGraph` 由 `ReasoningRuntime.step()` 在决策前 add_intent/claim，
#     执行期开 activity、结束时 CAS 到 done（见 `_exploration_begin` 等）；
#   * `PayloadIndex` 由 `_default_args()` / `step()` 的取参路径真查库（见
#     `_payload_from_index`），命中就把 payload + payload_ref 放进 args。
# 两处都可降级：图/索引不可用时 step 照常返回，但降级原因会落事件与返回值，
# 不许静默吞掉（门禁查不到，审查要看得见）。
# ---------------------------------------------------------------------------

#: 意图租约秒数：与 exploration.DEFAULT_LEASE_SECONDS 同值，显式写出来便于读代码。
EXPLORATION_LEASE_SECONDS = 60.0

#: 目标指纹缺失时的桶名 —— PayloadIndex.add() 拒收空 target_fp，所以永远给非空值。
PAYLOAD_FP_UNSET = "tp-unset"

#: 认证/授权族工具：payload_dict 的 17 类里没有独立"auth"类，只有 capability
#: 明说是注入类（如 web.sqli / auth.oauth→open_redirect）时才取弹药，其余不动参数。
AUTHZ_FAMILY_TOOLS = frozenset({
    "mutate_compare", "authz_compare", "session_create", "session_switch", "credential_use",
})

#: 工具名 → 冻结 payload 类别（payload_dict.PAYLOAD_CLASSES 的命名）。
PAYLOAD_TOOL_CLASSES: dict[str, str] = {
    "sqlmap_scan": "sqli",
    "open_redirect_check": "open_redirect",
}

#: 工具名/能力名里的语义提示 → 冻结 payload 类别（长词在前，避免 "lfi" 抢先）。
PAYLOAD_CLASS_HINTS: tuple[tuple[str, str], ...] = (
    ("sql_injection", "sqli"),
    ("sqlmap", "sqli"),
    ("sqli", "sqli"),
    ("nosql", "nosqli"),
    ("cross_site_scripting", "xss"),
    ("xss", "xss"),
    ("command_injection", "cmdi"),
    ("cmdi", "cmdi"),
    ("shell_injection", "cmdi"),
    ("template_injection", "ssti"),
    ("ssti", "ssti"),
    ("xxe", "xxe"),
    ("deserialization", "deserialization"),
    ("deserial", "deserialization"),
    ("path_traversal", "path_traversal"),
    ("traversal", "path_traversal"),
    ("local_file_inclusion", "lfi"),
    ("lfi", "lfi"),
    ("ssrf", "ssrf"),
    ("graphql", "graphql"),
    ("log4j", "log4j"),
    ("jndi", "log4j"),
    ("ldap", "ldap"),
    ("xpath", "xpath"),
    ("header_injection", "crlf"),
    ("crlf", "crlf"),
    ("redirect", "open_redirect"),
)

#: 工具名自带的注入语义（用于把 *_probe / *_scan 这类工具识别成注入族）。
PAYLOAD_NAME_HINTS: tuple[str, ...] = (
    "sqli", "sqlmap", "xss", "cmdi", "ssrf", "lfi", "ssti", "xxe",
    "injection", "deserial", "traversal", "nosql", "graphql", "ldap", "xpath",
    "crlf", "log4j",
)


def _target_fingerprint(target: Any) -> str:
    """目标指纹（PayloadIndex 的第四根轴）：同一目标永远得到同一个桶。

    归一（去空白、小写、去尾斜杠）+ sha1 前 12 位；空目标落 `PAYLOAD_FP_UNSET`，
    因为索引拒收空 target_fp（`TargetFpRequired`）。
    """
    text = str(target or "").strip().lower().rstrip("/")
    if not text:
        return PAYLOAD_FP_UNSET
    return "tp-" + hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]


def _class_from_hints(text: str) -> str:
    lowered = str(text or "").lower()
    for hint, cls in PAYLOAD_CLASS_HINTS:
        if hint in lowered:
            return cls
    return ""


def _payload_class_for(tool: str, capability: str = "") -> str:
    """工具 + 能力 → payload 类别；空串表示"这个工具不归弹药索引管"。

    只认三类信号，宁可不接也不乱接：显式工具表、认证/授权族、工具名自带注入语义。
    这样 http_request 这类通用工具永远不会被塞一个不知该放 query 还是 body 的 payload。
    """
    name = str(tool or "").strip()
    if name in PAYLOAD_TOOL_CLASSES:
        return PAYLOAD_TOOL_CLASSES[name]
    lowered = name.lower()
    injectish = name in AUTHZ_FAMILY_TOOLS or any(hint in lowered for hint in PAYLOAD_NAME_HINTS)
    if not injectish:
        return ""
    return _class_from_hints(f"{name} {capability}")


def _frontier(tree: dict[str, Any] | None) -> list[dict[str, Any]]:
    hypotheses = (tree or {}).get("hypotheses") or []
    candidates = [
        h for h in hypotheses
        if h.get("status") in ("open", "verifying")
    ]
    candidates.sort(
        key=lambda h: (-float(h.get("confidence") or 0), int(h.get("failure_count") or 0))
    )
    return candidates[:FRONTIER_LIMIT]


def _frontier_top1(tree: dict[str, Any] | None) -> dict[str, Any] | None:
    top = _frontier(tree)
    if not top:
        return None
    head = top[0]
    return {
        "id": str(head.get("id") or ""),
        "claim": str(head.get("claim") or ""),
        "dimension": str(head.get("dimension") or ""),
        "confidence": head.get("confidence"),
    }


def _pivot_reason(tree: dict[str, Any] | None) -> dict[str, str]:
    """Map an exhausted hypothesis id -> its replacement edge effect/precondition."""
    reasons: dict[str, str] = {}
    for edge in (tree or {}).get("edges") or []:
        if not isinstance(edge, dict) or str(edge.get("type")) != "pivot":
            continue
        source = str(edge.get("from") or "")
        if not source:
            continue
        reasons[source] = str(edge.get("effect") or edge.get("precondition") or "")
    return reasons


def _exhausted_reason(hypothesis: dict[str, Any], pivot: str) -> str:
    if pivot:
        return f"pivot: {pivot}"
    failures = int(hypothesis.get("failure_count") or 0)
    no_evidence = int(hypothesis.get("no_evidence_rounds") or 0)
    if no_evidence >= 3:
        return f"连续 {no_evidence} 轮无 evidence"
    if failures >= 3:
        return f"连续失败 {failures} 次"
    if no_evidence:
        return f"无新证据 {no_evidence} 轮"
    return "已排除"


def _exhausted_summary(tree: dict[str, Any] | None, limit: int = EXHAUSTED_SUMMARY_LIMIT) -> list[str]:
    """Exhausted/rejected claims plus why the branch was abandoned (P3-07)."""
    reasons = _pivot_reason(tree)
    out: list[str] = []
    for hypothesis in (tree or {}).get("hypotheses") or []:
        if not isinstance(hypothesis, dict):
            continue
        status = str(hypothesis.get("status") or "")
        if status not in EXHAUSTED_STATUSES:
            continue
        claim = str(hypothesis.get("claim") or "").strip()[:160]
        if not claim:
            continue
        reason = _exhausted_reason(hypothesis, reasons.get(str(hypothesis.get("id") or ""), ""))
        out.append(f"[{status}] {claim} — 原因: {reason}")
        if len(out) >= limit:
            break
    return out


def _tree_digest(tree: dict[str, Any] | None) -> dict[str, Any]:
    """Status counts + total + frontier_top1 for the Reasoner (P3-07).

    ``candidate`` counts hypotheses whose status is outside the five canonical
    states (unknown/custom status): the attack-chain view already treats
    open/verifying as candidate nodes, so counting them twice here would make the
    digest self-contradictory.
    """
    tree = tree or {}
    hypotheses = [h for h in (tree.get("hypotheses") or []) if isinstance(h, dict)]
    counts = {status: 0 for status in KNOWN_STATUSES}
    candidate = 0
    for hypothesis in hypotheses:
        status = str(hypothesis.get("status") or "")
        if status in counts:
            counts[status] += 1
        else:
            candidate += 1
    attempts = [a for a in (tree.get("attempts") or []) if isinstance(a, dict)]
    duplicates = sum(1 for a in attempts if str(a.get("status")) == "duplicate")
    unknown = sum(1 for a in attempts if str(a.get("status")) == "unknown")
    stats = tree.get("stats") if isinstance(tree.get("stats"), dict) else {}
    duplicate_rate = (
        stats["duplicate_rate"] if "duplicate_rate" in stats and attempts
        else (round(duplicates / len(attempts), 4) if attempts else 0.0)
    )
    return {
        "total": len(hypotheses),
        "open": counts["open"],
        "verifying": counts["verifying"],
        "verified": counts["verified"],
        "exhausted": counts["exhausted"],
        "rejected": counts["rejected"],
        "candidate": candidate,
        "attempts": len(attempts),
        "duplicates": duplicates,
        "duplicate_rate": duplicate_rate,
        "unknown_attempts": unknown,
        "frontier_top1": _frontier_top1(tree),
    }


def _payload_of(event: dict[str, Any]) -> dict[str, Any]:
    payload = event.get("payload")
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except Exception:
            payload = {"text": payload}
    return payload if isinstance(payload, dict) else {"value": payload}


def _evidence_type_for(tool: str) -> str:
    return _EVIDENCE_TYPES.get(tool, "tool_result")


def _evidence_digest(
    events: list[dict[str, Any]], limit: int = EVIDENCE_DIGEST_LIMIT
) -> list[dict[str, Any]]:
    """Bounded evidence view for the Reasoner (ids + type + tool + summary)."""
    digest: list[dict[str, Any]] = []
    for event in events:
        event_type = event.get("type")
        if event_type not in ("evidence", "observation"):
            continue
        payload = _payload_of(event)
        if event_type == "evidence":
            evidence_id = str(payload.get("id") or f"EV-{event.get('seq')}")
            digest.append({
                "id": evidence_id,
                "type": str(payload.get("type") or "tool_result"),
                "tool": str(payload.get("source") or ""),
                "summary": str(payload.get("summary") or "")[:240],
            })
            continue
        observation = payload.get("observation") if isinstance(payload.get("observation"), dict) else {}
        tool = str(payload.get("tool") or observation.get("tool") or "")
        summary = str(observation.get("summary") or "")[:240]
        if not summary and not observation:
            continue
        digest.append({
            "id": f"EV-{event.get('seq')}",
            "type": _evidence_type_for(tool),
            "tool": tool,
            "summary": summary,
        })
    return digest[-limit:]


def _decision_entry(event: dict[str, Any]) -> dict[str, Any]:
    payload = _payload_of(event)
    return {
        "frame_id": str(payload.get("frame_id") or ""),
        "next_action": str(payload.get("next_action") or ""),
        "required_capability": str(payload.get("required_capability") or ""),
        "decision": str(payload.get("decision") or ""),
        "hypothesis": str(payload.get("current_hypothesis") or ""),
        "seq": event.get("seq"),
    }


def _recent_decisions(
    events: list[dict[str, Any]], limit: int = RECENT_DECISION_LIMIT
) -> list[dict[str, Any]]:
    """Dedupe by (next_action, required_capability), keep the latest N (P3-07).

    A repeated key is moved to the end so the list stays ordered by the *last*
    occurrence: ``recent_decisions[-1]`` must be the latest frame.
    """
    latest: dict[tuple[str, str], dict[str, Any]] = {}
    order: list[tuple[str, str]] = []
    for event in events:
        if event.get("type") != "decision_frame":
            continue
        entry = _decision_entry(event)
        if not entry["next_action"]:
            continue
        key = (entry["next_action"], entry["required_capability"])
        if key in latest:
            order.remove(key)
        order.append(key)
        latest[key] = entry
    ordered = [latest[key] for key in order]
    return ordered[-limit:]


def _previous_next_action(events: list[dict[str, Any]]) -> str:
    previous = ""
    for event in events:
        if event.get("type") != "decision_frame":
            continue
        action = str(_payload_of(event).get("next_action") or "").strip()
        if action:
            previous = action
    return previous


def _last_observation(events: list[dict[str, Any]]) -> dict[str, Any]:
    """最近一次工具 observation（供参数编译复用 url/session/token）。"""
    for event in reversed(events or []):
        if event.get("type") != "observation":
            continue
        payload = _payload_of(event)
        observation = payload.get("observation")
        if isinstance(observation, dict):
            return observation
    return {}


def _session_digest(tree: dict[str, Any] | None, events: list[dict[str, Any]]) -> dict[str, Any]:
    """Session state used by manifest preconditions (requires_session)."""
    sessions: list[dict[str, str]] = []
    for attempt in (tree or {}).get("attempts") or []:
        if not isinstance(attempt, dict):
            continue
        if str(attempt.get("tool")) not in ("session_create", "session_switch", "credential_use"):
            continue
        if str(attempt.get("status")) != "success":
            continue
        sessions.append({
            "session_id": str(attempt.get("id") or attempt.get("fingerprint") or ""),
            "tool": str(attempt.get("tool")),
        })
    cookies = False
    for event in events[-40:]:
        if event.get("type") != "observation":
            continue
        blob = json.dumps(_payload_of(event), ensure_ascii=False, default=str).lower()
        if "set-cookie" in blob or "session_id" in blob:
            cookies = True
    return {
        "sessions": sessions[:8],
        "count": len(sessions),
        "active": bool(sessions),
        "cookies_seen": cookies,
    }


def _egress_targets(task: dict[str, Any]) -> list[str]:
    """任务级 egress 目标：task.target + scope 里显式允许的目标（去重、保序）。"""
    targets: list[str] = []
    target = str(task.get("target") or "").strip()
    if target:
        targets.append(target)
    scope = task.get("scope") if isinstance(task.get("scope"), dict) else {}
    for key in ("allowed_targets", "targets", "allowed_hosts"):
        value = scope.get(key)
        if isinstance(value, list):
            for item in value:
                text_value = str(item or "").strip()
                if text_value and text_value not in targets:
                    targets.append(text_value)
    return targets

def _fingerprint(tool: str, args: dict[str, Any], target: Any) -> str:
    canonical = json.dumps(
        {"tool": tool, "args": args or {}, "target": str(target or "")},
        ensure_ascii=False, sort_keys=True, default=str, separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _hash_json(value: Any) -> str:
    canonical = json.dumps(value, ensure_ascii=False, sort_keys=True,
                           default=str, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _history(tree: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    history: dict[str, dict[str, Any]] = {}
    for attempt in (tree or {}).get("attempts") or []:
        tool = str(attempt.get("tool") or "")
        if not tool:
            continue
        item = history.setdefault(tool, {"total": 0, "success": 0})
        item["total"] += 1
        if attempt.get("status") == "success":
            item["success"] += 1
    return history


# Timeouts and interrupted transports are undecidable, not "failed": an exhausted
# branch must be caused by evidence, never by the network (P3-05).
_FAILED_MARKERS = (
    "invalid_args",
    "output_schema_invalid",
    "approval_required",
    "blocked",
    "denied",
    "not in the routed",
)
_UNKNOWN_MARKERS = (
    "timeout",
    "timed out",
    "time-out",
    "connection reset",
    "connection aborted",
    "connection refused",
    "connection closed",
    "broken pipe",
    "no response",
    "temporarily unavailable",
    "temporarily_unavailable",
    "ambiguous",
    "inconclusive",
    "undetermined",
    "unknown result",
    "unexpected eof",
    "remotedisconnected",
)


# ---------------------------------------------------------------------------
# 2A/T1：熔断必须可恢复（re-arm）
#
# 1B 的三振熔断只看"同一工具连续 3 次 invalid_args"，不看**前置条件后来满足了没有**。
# 实测场景：pivot_exec 缺 channel_id → 连三次空参必然 invalid_args → 本任务内熔断；
# 但第 6 步 pivot_open 已经建好 channel，这时 pivot_exec 已经不是"用不对工具"，
# 而是"前置没到"，再熔断下去等于把任务判死（禁用是永久的，模型只看到工具消失）。
#
# 所以：新 channel_id / 新 sessionId 出现时，把**相关工具**的 streak 归零并解禁，
# 同时写 circuit_rearm 事件留痕（谁能恢复、为什么、清掉了几次）。
# ---------------------------------------------------------------------------
REARM_ON_SUCCESS: dict[str, tuple[str, tuple[str, ...]]] = {
    "pivot_open": ("new_channel", ("pivot_exec", "pivot_close")),
    "session_create": (
        "new_session",
        ("session_create", "session_switch", "http_request", "credential_use"),
    ),
}
REARM_HINTS: dict[str, str] = {
    "pivot_open": "pivot_open 成功拿到 channel_id 后自动恢复；先把 channel 建起来",
    "session_create": "session_create 成功拿到 sessionId 后自动恢复；先建会话再调用",
}
DEFAULT_REARM_HINT = "出现新的 channel/session 后自动恢复；先用前置工具建好它"


def rearm_hint(tool: str) -> str:
    """这个工具被熔断后，怎么才能恢复（投影给模型看）。"""
    for trigger, related in REARM_ON_SUCCESS.items():
        if tool in related:
            return REARM_HINTS.get(trigger, DEFAULT_REARM_HINT)
    return DEFAULT_REARM_HINT


def _new_capability_id(tool: str, observation: dict[str, Any]) -> str:
    """从工具返回里取"新出现的 channel_id / sessionId"。取不到返回空串。"""
    data = observation.get("data") if isinstance(observation.get("data"), dict) else {}
    keys = ("channel_id", "channelId") if tool == "pivot_open" else ("sessionId", "session_id", "current")
    for source in (data, observation):
        for key in keys:
            value = source.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return ""


def _attempt_status(observation: dict[str, Any]) -> str:
    if observation.get("ok"):
        return "success"
    if observation.get("undetermined") is True or observation.get("unknown") is True:
        return "unknown"
    error = str(observation.get("error") or "").lower()
    if any(token in error for token in _FAILED_MARKERS):
        return "failed"
    if any(token in error for token in _UNKNOWN_MARKERS):
        return "unknown"
    return "failed"


def _bounded_observation(observation: dict[str, Any]) -> dict[str, Any]:
    """Stable result shape for result_hash; large/raw fields stay bounded."""
    return {
        "tool": observation.get("tool"),
        "ok": observation.get("ok"),
        "error": observation.get("error"),
        "summary": str(observation.get("summary") or "")[:4000],
        "data": observation.get("data") or {},
        "artifacts": observation.get("artifacts") or [],
    }


def _coerce_intent_id(value: Any) -> int | None:
    """IntentGraph node ids are ints; anything else is not a reusable frontier intent."""
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _backend_finding_id(finding: Any) -> str:
    """Extract the backend finding id from a verify_hypothesis result."""
    if finding is None:
        return ""
    if isinstance(finding, Mapping):
        for key in ("finding_id", "findingId", "id"):
            value = finding.get(key)
            if value not in (None, ""):
                return str(value)
        nested = finding.get("finding")
        if isinstance(nested, Mapping):
            return _backend_finding_id(nested)
        return ""
    for key in ("finding_id", "findingId", "id"):
        value = getattr(finding, key, None)
        if value not in (None, ""):
            return str(value)
    return ""


def _observation_finding_id(observation: Mapping[str, Any]) -> str:
    """Extract a backend finding id reported by a tool observation."""
    if not isinstance(observation, Mapping):
        return ""
    sources: list[Any] = [observation]
    data = observation.get("data")
    if isinstance(data, Mapping):
        sources.append(data)
    nested = observation.get("finding")
    if isinstance(nested, Mapping):
        sources.append(nested)
    for source in sources:
        if not isinstance(source, Mapping):
            continue
        for key in ("finding_id", "findingId"):
            value = source.get(key)
            if value not in (None, ""):
                return str(value)
        inner = source.get("finding")
        if isinstance(inner, Mapping):
            value = inner.get("id") or inner.get("finding_id")
            if value not in (None, ""):
                return str(value)
    return ""


class _VerificationDowngraded(RuntimeError):
    """内部信号：带证明的自动确认已降级 candidate（不写 confirmed）。"""

    def __init__(self, verdict: str = "") -> None:
        super().__init__(verdict or "verification downgraded")
        self.verdict = verdict


class ReasoningRuntime:
    def __init__(
        self,
        *,
        reasoner: Reasoner | None = None,
        router: ToolRouter | None = None,
        executor: Executor | None = None,
        client: TaskRuntimeClient | None = None,
        matrix_runtime: Any = None,
    ):
        self.reasoner = reasoner or Reasoner()
        self.router = router or ToolRouter()
        self.executor = executor or Executor()
        self.client = client or TaskRuntimeClient()
        # S5-02 矩阵运行时（可选注入；None = 按需取进程单例）。无资产时完全不介入。
        self.matrix_runtime = matrix_runtime
        # 批 2：跨步骤占位符（{{stepN.field}} / {{last.body.x}}）要引用"前几步的 observation"。
        # B3（N-39）：这里是**内存缓存**（task_id → {step: 完整 observation}）——
        # 完整 observation 才有 body_preview，进程内跨步骤取 body 字段靠它；
        # 进程重启后缓存为空，由 step_history.load_state 从
        # task_context.context.step_history 回读摘要重建（落盘的是摘要，见
        # app/runtime/step_history.py 的 docstring：不落响应体全文）。
        self._step_history: dict[str, dict[int, dict[str, Any]]] = {}
        # WIRING(60)：每个任务一份探索图。内存图本身零 I/O；服务层在图每次变更后
        # 通过 on_change 钩子把快照落到 exploration_store（按 task_id），冷启动
        # （新进程/新 runtime）时先尝试从快照恢复，没有才调用 `_graph_factory`。
        # `_graph_factory` 是构造点：测试/上层可以替换它来验证降级路径。
        self._exploration_graphs: dict[str, Any] = {}
        self._graph_factory = exploration_module.ExplorationGraph
        # 每个任务在 ExplorationGraph 里的 ASSET 节点索引：asset_key -> 节点 id。
        # 只保存进程内映射；找不到时按权威资产视图重建，不伪造资产。
        self._exploration_asset_nodes: dict[str, dict[str, int]] = {}
        # WIRING(60)：弹药索引。默认按 payload_dict.SEED_ENTRIES 现建（每目标一个桶），
        # 也可以由上层/测试注入一份现成索引（`runtime.payload_index = idx`）。
        self.payload_index: Any = None
        self._payload_index_cache: Any = None
        self._payload_index_fp = ""

    async def step(
        self,
        task_id: str,
        *,
        tool_name: str | None = None,
        tool_args: dict[str, Any] | None = None,
        user_intent: str = "",
        budget: dict[str, Any] | None = None,
        read_only: bool = False,
        max_risk: str = "high",
        intent_id: int | None = None,
    ) -> dict[str, Any]:
        """S5-02：矩阵 cell 指派可见 + 步骤结论回写账本的唯一入口。

        若 ``intent_id`` 指向的意图 payload 带 ``matrix_cell``：
        1) 把有界指派行追加到**当步** ``user_intent``（reasoner payload 里可见；
           不写回全局/任务意图）；
        2) 正常完成由 ``_step_impl`` 在有 backend evidence id 时记 done，否则
           blocked；任何异常/取消由这里兜底记 blocked（可 requeue）。
        无矩阵意图时调用形状与旧行为逐字一致。
        """
        matrix_cell = self._matrix_cell_for_intent(task_id, intent_id)
        step_intent = (self._matrix_user_intent(user_intent, matrix_cell)
                       if matrix_cell is not None else user_intent)
        try:
            return await self._step_impl(
                task_id, tool_name=tool_name, tool_args=tool_args,
                user_intent=step_intent, budget=budget, read_only=read_only,
                max_risk=max_risk, intent_id=intent_id, _matrix_cell=matrix_cell,
            )
        except BaseException as exc:
            if matrix_cell is not None:
                await self._matrix_record_outcome(
                    task_id, matrix_cell, evidence_ids=(), ok=False,
                    reason=f"step_failed: {type(exc).__name__}: {exc}"[:280],
                )
            raise

    async def _step_impl(
        self,
        task_id: str,
        *,
        tool_name: str | None = None,
        tool_args: dict[str, Any] | None = None,
        user_intent: str = "",
        budget: dict[str, Any] | None = None,
        read_only: bool = False,
        max_risk: str = "high",
        intent_id: int | None = None,
        _matrix_cell: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        task = await self.client.get_task(task_id)
        event_page = await self.client.get_events(task_id, 0)
        events = event_page.get("events") or []
        tree = await self.client.get_tree(task_id)
        # P4.5：停滞计数落 task_context.context（重启后仍有效），这里先读回来。
        runtime_context = await self._load_runtime_context(task_id)
        # L6 ⑦ 改动 1：结构化动作记忆（同样落在 task_context.context，按 fingerprint 去重）。
        # 读回来的是一行一条的历史动作，进 payload 让模型看到"哪些动作已经试过、结果如何"，
        # 而不是只看到最近 20 条 observation（N-39 的根因）。
        tried_actions = action_memory_module.load_state(runtime_context)
        step_index = action_memory_module.next_step(tried_actions)
        # B3（N-39）：跨步骤占位符的落盘摘要（上限 20 条、单条 ≤2KB、按 step 覆盖）。
        # 与 tried_actions 是**两个不同的 key**，各写各的，互不覆盖。
        persisted_steps = step_history_module.load_state(runtime_context)
        stagnation_state = stagnation_module.load_state(runtime_context)
        limit = stagnation_module.stagnation_limit()
        context = self._build_context(
            task,
            events,
            tree=tree,
            user_intent=user_intent,
            budget=budget or {},
            read_only=read_only,
            max_risk=max_risk,
        )
        self._attach_p45(
            context,
            task=task,
            tree=tree,
            budget=budget or {},
            runtime_context=runtime_context,
            stagnation_state=stagnation_state,
            stagnation_limit=limit,
        )
        # WIRING(60)：决策**之前**先把本步的意图节点写进 ExplorationGraph 并 claim
        # （queued→running + owner/lease/fencing，与既有 intent 语义同一套状态机）。
        # 图不可用时只降级、不抛：事件 + 返回值里带 degraded 原因。
        exploration = self._exploration_begin(
            task_id, step_index, task=task, user_intent=user_intent,
            intent_id=intent_id,
        )
        if exploration.get("degraded"):
            try:
                await self.client.append_event(task_id, "exploration_degraded", {
                    "step": step_index,
                    "reason": str(exploration.get("degraded") or ""),
                })
            except Exception as exc:  # noqa: BLE001 - 审计写失败不能拖垮主循环
                logger.warning("record exploration_degraded failed: %s", exc)
        frame = await self._decide(context, tried_actions)
        # 1B（任务书 ⑤b）：连续 3 次 invalid_args 的工具在本任务内熔断，不再进路由。
        disabled_tools = {str(x) for x in (runtime_context.get("disabled_tools") or []) if x}
        outcome = self.router.route_detailed(frame, context, history=_history(tree),
                                             exclude=disabled_tools)
        routed = outcome.tools

        chosen = tool_name or (routed[0].name if routed else None)
        if chosen is None:
            reason = outcome.empty_reason or "no tool satisfies scope/risk/preconditions"
            # WIRING(60)：路由不出工具也要把意图收口，别在图里留一个永远 running 的意图。
            self._exploration_finish(exploration, outcome="no_tool", summary=reason)
            raise ValueError(f"no routed tool available: {reason}")
        manifest = manifest_for(chosen) or {}
        input_schema = manifest.get("input_schema") or {}
        last_observation = _last_observation(events)
        available = compile_module.build_available(task, last_observation, context.session)
        # WIRING(60)：注入/认证/授权族工具、且用户没显式给 payload → 先问 PayloadIndex
        # 要一条候选（真查库）。索引空/不可用时给 fallback_hint（P4-01：库不替代即兴），
        # 参数照旧由 compile_args / 即兴构造给出，step 不因查库失败而失败。
        payload_note = self._payload_from_index(
            chosen, frame, task,
            explicit=bool(tool_args and (tool_args.get("payload") or tool_args.get("payload_ref"))),
        )
        if tool_args:
            args, arg_sources, compiled = dict(tool_args), {"*": "explicit"}, False
        else:
            target_args = self._default_args(
                chosen, task, len(tree.get("attempts") or []),
                payload_args=dict(payload_note.get("args") or {}),
            )
            args, arg_sources = compile_module.compile_args(
                chosen, frame, schema=input_schema, target_args=target_args,
                observation=last_observation, session=context.session,
            )
            compiled = True
        # schema 不声明 payload 的工具（sqlmap_scan 之类）会在 compile_args 里被过滤掉，
        # 所以索引候选在这里二次补齐：显式参数优先（setdefault 语义），并留下来源标记。
        if payload_note.get("args"):
            for key, value in (payload_note.get("args") or {}).items():
                if key not in args or args[key] in (None, "", [], {}):
                    args[key] = value
                    arg_sources[key] = "from_payload_index"
        if payload_note.get("queried"):
            # 事件里固定留 payload_ref：弹药来自索引哪一行（空串=这一格还空着，走即兴）。
            await self.client.append_event(task_id, "payload_selection", {
                "frame_id": frame.frame_id,
                "tool": chosen,
                "payload_class": str(payload_note.get("payload_class") or ""),
                "payload_ref": str(payload_note.get("payload_ref") or ""),
                "candidates": int(payload_note.get("candidates") or 0),
                "target_fp": str(payload_note.get("target_fp") or ""),
                "hint": str(payload_note.get("fallback_hint") or ""),
                "degraded": str(payload_note.get("degraded") or ""),
            })
        missing_args = compile_module.missing_required(input_schema, args)
        # P4.5 critic：只在「准备 confirmed/verified」时审证据；不选工具、不改路线。
        # 证据不齐 → 降级 args（status=candidate/verifying）+ 写 critic_rejected 事件；
        # 证据齐全 → 原样放行且不写事件。
        critic_outcome = critic_module.review(
            chosen, args, index=self._known_evidence(context, runtime_context)
        )
        if critic_outcome.checked and not critic_outcome.allowed:
            args = critic_outcome.args
            try:
                await self.client.append_event(
                    task_id, "critic_rejected", critic_outcome.event_payload()
                )
            except Exception as exc:
                logger.warning("record critic_rejected failed: %s", exc)
        fingerprint = _fingerprint(chosen, args, task.get("target"))
        args_hash = _hash_json(args)
        result_hash = None

        # P4: the same action under the same target is rejected before execution.
        duplicate = next(
            (a for a in (tree.get("attempts") or [])
             if str(a.get("fingerprint")) == fingerprint),
            None,
        )
        if duplicate:
            duplicate_id = str(duplicate.get("id") or "")
            # L6 ⑦ 改动 2：拒绝重复时要回答"跟哪一步重复、为什么重复、差在哪"。
            # 历史动作来自结构化动作记忆（task_context.context.tried_actions），
            # 不在记忆里时退化成 None —— 这时仍然照旧拒绝，只是不给 closest。
            duplicate_note = action_memory_module.duplicate_note(
                tried_actions, fingerprint, args
            )
            attempt = AttemptRecord(
                task_id=task_id,
                hypothesis_id=frame.current_hypothesis,
                tool=chosen,
                fingerprint=fingerprint,
                status="duplicate",
                args_hash=args_hash,
                result_hash=None,
                duplicate_of=duplicate_id or "unknown-duplicate",
                evidence_ids=[],
            )
            try:
                await self.client.record_attempt(
                    task_id, frame.current_hypothesis, chosen, fingerprint,
                    "duplicate", [], args_hash, None, duplicate_of=duplicate_id or None,
                )
            except Exception as exc:
                logger.warning("record duplicate attempt failed: %s", exc)
            await self.client.append_event(
                task_id,
                "duplicate_attempt",
                {"frame_id": frame.frame_id, "tool": chosen,
                 "fingerprint": fingerprint, "attempt_id": duplicate.get("id"),
                 "duplicate_of": attempt.duplicate_of,
                 # L6 ⑦ 改动 2：事件里也带上"跟哪一步重复、差在哪"，UI/审计能直接读。
                 "closest": duplicate_note},
            )
            await self.client.append_event(task_id, "attempt", attempt.model_dump(mode="json"))
            # 重复动作没有新证据：推进停滞计数（只记事件 + 提示，不终止任务）。
            await self._record_progress(
                task_id, runtime_context, stagnation_state, limit=limit,
                evidence_ids=[], tool=chosen, observation={"ok": False},
                tree=tree, critic_outcome=critic_outcome,
                # 重复调用也要进记忆（累加 repeats），否则模型看不到"这一步又撞了一次"。
                action_entry={
                    "step": step_index,
                    "action": action_memory_module.action_text(chosen, args),
                    "result": (duplicate_note or {}).get("result") or "duplicate",
                    "fingerprint": fingerprint,
                    "ok": False,
                    "args": args,
                },
            )
            observation_out = {"ok": False, "error": "duplicate fingerprint",
                               "summary": "同一动作已执行过，已拒绝重复"}
            if duplicate_note:
                # 任务书 B3 改动 2：不再只给一句"已拒绝重复"，而是给出最接近的历史动作 + 差在哪 + 怎么换。
                observation_out["duplicate_of"] = {
                    "step": duplicate_note["step"],
                    "action": duplicate_note["action"],
                    "result": duplicate_note["result"],
                    "diff": duplicate_note["diff"],
                }
                observation_out["hint"] = duplicate_note["hint"]
            # WIRING(60)：重复分支也要收口 —— 意图节点 CAS 到 done，活动行关掉，
            # 否则图里会留下 perpetual running 的僵尸意图。
            exploration = self._exploration_finish(
                exploration, outcome="duplicate", summary="duplicate fingerprint")
            matrix_note = await self._matrix_record_outcome(
                task_id, _matrix_cell, evidence_ids=(), ok=False,
                reason="duplicate fingerprint: no new backend evidence",
            )
            result = {
                "task_id": task_id,
                "frame": frame.model_dump(mode="json"),
                "usage": getattr(self.reasoner, "last_usage", {}) or {},
                "routed": [item.model_dump(mode="json") for item in routed],
                "filtered_reasons": list(outcome.filtered_reasons),
                "tool": chosen,
                "attempt": attempt.model_dump(mode="json"),
                "observation": observation_out,
                "duplicate": True,
                # WIRING(60)：本步的意图/活动落点 + 弹药引用，供测试与审计直接断言。
                "exploration": self._exploration_view(exploration),
                "payload_ref": str(args.get("payload_ref") or ""),
            }
            if matrix_note is not None:
                result["matrix"] = matrix_note
            return result

        await self.client.append_event(task_id, "decision_frame", frame.model_dump(mode="json"))
        # Phase 1.2: tell the UI that this step probably needs a second account.
        # Emitted once per frame at most; the frontend dedupes and honours the
        # "don't ask again" flag (localStorage authz_hint_dismissed).
        try:
            from reference.legacy_runtime.authz_hint import detect_authz_need

            hint = detect_authz_need(frame)
            if hint:
                await self.client.append_event(task_id, "authz_need_detected", hint)
        except Exception as exc:  # noqa: BLE001 - a hint must never break the loop
            logger.debug("authz hint skipped: %s", exc)
        await self.client.append_event(
            task_id,
            "tool_route",
            {
                "frame_id": frame.frame_id,
                "capability": frame.required_capability,
                "candidates": [item.model_dump(mode="json") for item in routed],
                "filtered_reasons": list(outcome.filtered_reasons),
                "excluded_by_circuit": sorted(disabled_tools),
            },
        )
        if compiled:
            # 任务书 ④：每次编译都要能追责 —— 每个参数从哪来 + 缺什么。
            await self.client.append_event(
                task_id,
                "compiled_args",
                {
                    "frame_id": frame.frame_id,
                    "tool": chosen,
                    "args": args,
                    "sources": arg_sources,
                    "missing_required": missing_args,
                    "next_action": str(frame.next_action)[:400],
                    "args_hint_keys": sorted((frame.args_hint or {}).keys()),
                },
            )
        await self.client.append_event(
            task_id,
            "tool_call",
            {"frame_id": frame.frame_id, "tool": chosen, "args": args,
             "fingerprint": fingerprint},
        )

        # WIRING(60)：执行窗口 = 一条 activity 行（intent --(activity)--> 工具/结果），
        # 开在真正执行前、关在拿到 observation 后；失败/异常也只会留下 is_error 行。
        exploration_activity = self._exploration_activity_open(exploration, chosen, args)
        # Provenance：真正的执行尝试落 attempt 节点（intent --attempt--> attempt）。
        # 重复分支在上面已返回，不会执行工具，所以这里只在真执行前写。
        self._exploration_record_attempt(
            exploration, tool=chosen, step=step_index, fingerprint=fingerprint,
            args_hash=args_hash, hypothesis_id=str(frame.current_hypothesis or ""),
        )
        # P1-5：把 task.target（以及 scope 里显式声明的目标）登记进 egress 白名单。
        # 不登记的话 app/security/egress.py 会把内网/本地靶场判成越界，P4 的自测、
        # P6 的 OOB 回连、P7 的 pivot 全部会被自己的策略挡住。
        with task_targets(_egress_targets(task)):
            observation = await self.executor.execute(
                frame,
                routed,
                chosen,
                args,
                approved=set(context.approved),
                available=available,
                read_only=bool(context.read_only),
                # 2A 批 2：跨步骤占位符（{{stepN.field}} / {{last.body.x}}）需要"前几步的
                # observation"和"当前会话"；两者都从已有的树/上下文里取，不新增状态。
                # B3（N-39）：内存缓存 miss（进程重启/换 worker）时由
                # task_context.context.step_history 回读重建，重启后 {{step4.url}} 仍可解析。
                history=self._placeholder_history(task_id, persisted_steps),
                session=context.session or {},
            )
        self._exploration_activity_close(
            exploration, exploration_activity, chosen, observation, args
        )
        placeholders = observation.get("placeholders_resolved") or []
        if placeholders:
            # 任务书 2.1：每次替换都要留痕，便于追责（哪个值来自哪一步）。
            await self.client.append_event(
                task_id,
                "compiled_args",
                {
                    "frame_id": frame.frame_id,
                    "tool": chosen,
                    "args": args,
                    "sources": arg_sources,
                    "missing_required": missing_args,
                    "placeholders_resolved": placeholders[:50],
                    "next_action": str(frame.next_action)[:400],
                    "args_hint_keys": sorted((frame.args_hint or {}).keys()),
                },
            )
        # 批 2 + B3（N-39）：把这一步的 observation 记进"最近 20 步"（下一步的
        # {{stepN.x}} / {{last.x}} 用它）：内存缓存留**完整** observation（body 可取），
        # task_context.context.step_history 留**摘要**（重启后仍能解析 url/method/status）。
        if isinstance(observation, dict):
            cache = self._step_history.setdefault(task_id, {})
            cache[step_index] = observation
            # 缓存只留最近 20 步（步号最大的 20 个），与落盘窗口保持一致。
            for stale in sorted(cache)[:-step_history_module.MAX_ENTRIES]:
                del cache[stale]
            persisted_steps = step_history_module.record(
                persisted_steps,
                step_history_module.summarize(observation, step=step_index, args=args),
            )
        # 1B：连续 3 次 invalid_args → 本任务内熔断（写 tool_disabled_for_task）
        await self._track_invalid_args(task_id, chosen, observation, runtime_context)
        # 2A/T1：前置条件后来满足了（新 channel / 新会话）→ 解禁相关工具，写 circuit_rearm
        await self._maybe_rearm(task_id, chosen, observation, runtime_context)
        # 批 1（NEW-03）：验证码暂停 → captcha_required（不再是"成功但空"的假证据）。
        # 状态机推进在 worker._maybe_captcha_wait 里，这里只改 observation 语义。
        captcha_paused = pause_module.apply(observation)
        result_hash = _hash_json(_bounded_observation(observation))
        schema_warn = observation.get("output_schema_warn") or []
        if schema_warn:
            await self.client.append_event(
                task_id,
                "schema_warn",
                {"frame_id": frame.frame_id, "tool": chosen,
                 "output_schema_ok": False, "warn": list(schema_warn)[:20]},
            )

        # P4 evidence: a tool result becomes a real task evidence row before
        # it can be attached to a hypothesis or used by a confirmed chain.
        # P4.5 stagnation：这里先记下「工具自己报出来」的 evidence id —— 运行时为记账
        # 补写的 tool_result 行不算新证据，否则每步都"有产出"，停滞检测永远不触发。
        tool_evidence_ids = [str(item) for item in (observation.get("evidence_ids") or []) if item]
        evidence_ids = list(observation.get("evidence_ids") or [])
        created_ids: list[str] = []
        if not evidence_ids:
            try:
                evidence = await self.client.add_evidence(
                    task_id,
                    "tool_result",
                    chosen,
                    str(observation.get("summary") or "")[:1200],
                    _bounded_observation(observation),
                )
                evidence_ids = [str(evidence.get("id"))]
                created_ids = list(evidence_ids)
                observation["evidence_ids"] = evidence_ids
                await self.client.append_event(task_id, "evidence", evidence)
            except Exception as exc:
                logger.warning("record evidence failed: %s", exc)
        # 结论型工具的服务端 EvidenceProof 与实际 backend evidence id 绑定：
        # 后续 finding_create 只凭 evidenceIds 就能自动取证明，不需要 LLM 额外
        # 传 verify=true / proof_id，也堵住了调用方自报 evidence_group 的旁路。
        try:
            from app.runtime.evidence_proofs import bind_evidence_ids

            verification_meta = observation.get("verification")
            proof_id = (
                verification_meta.get("proof_id") if isinstance(verification_meta, dict) else ""
            )
            if proof_id and evidence_ids:
                bind_evidence_ids(task_id, proof_id, evidence_ids)
        except Exception as exc:  # noqa: BLE001 - proof 绑定失败不让普通步骤崩，但无自动验证
            logger.warning("evidence proof binding failed task=%s: %s", task_id, exc)

        # Provenance：backend evidence id（字符串）→ attempt --evidence--> evidence 节点。
        # 工具自己报的 evidence_ids 与运行时补写的 tool_result 都走同一张映射。
        self._exploration_record_evidence(
            exploration, evidence_ids, summary=str(observation.get("summary") or ""),
            tool=chosen,
        )
        self._exploration_anchor_assets(
            exploration, task_id=task_id, task=task, args=args, observation=observation,
        )
        # Provenance：工具直接返回 finding_id（如 finding_create）时也补一条 finding 节点。
        tool_finding_id = _observation_finding_id(observation)
        if tool_finding_id:
            self._exploration_record_finding(
                exploration, finding_id=tool_finding_id, evidence_ids=evidence_ids,
                tool=chosen,
                payload={
                    "source": "tool_observation",
                    "tool": chosen,
                    "title": str(observation.get("summary") or "")[:240],
                },
                title=str(observation.get("summary") or "")[:240],
            )

        # P4.5 critic：模型/工具自述 verified 时同样要审证据 id 是否真实存在。
        # 只有「本步刚由 backend 建出来的」id 能被直接信任；工具自己报的 id 必须
        # 在本任务证据里出现过，否则不升级（按 candidate 处理）。
        if observation.get("verified"):
            verified_outcome = critic_module.review_verified_claim(
                evidence_ids,
                index=self._known_evidence(context, runtime_context) | set(created_ids),
                tool=chosen,
            )
            if verified_outcome.checked and not verified_outcome.allowed:
                critic_outcome = verified_outcome
                try:
                    await self.client.append_event(
                        task_id, "critic_rejected", verified_outcome.event_payload()
                    )
                except Exception as exc:
                    logger.warning("record critic_rejected (verified) failed: %s", exc)
                observation["verified"] = False
                observation["critic"] = verified_outcome.note()

        try:
            patch = extract_target_model(observation, str(task.get("target") or ""))
            if evidence_ids:
                patch["evidence_ids"] = evidence_ids
            await self.client.update_target_model(task_id, patch)
            await self.client.append_event(task_id, "target_model", patch)
        except Exception as exc:
            logger.warning("update target model failed: %s", exc)

        # Grow the tree from evidence-derived target semantics. The first step
        # must not leave a permanent one-node tree.
        try:
            current_tree = await self.client.get_tree(task_id)
            if len(current_tree.get("hypotheses") or []) <= 1:
                from reference.legacy_runtime.hypotheses import seed_hypotheses
                root_id = str((current_tree.get("hypotheses") or [{}])[0].get("id") or "")
                seeded = []
                for candidate in seed_hypotheses(current_tree.get("target") or {}):
                    item = await self.client.add_hypothesis(
                        task_id, candidate["claim"],
                        dimension=candidate["dimension"],
                        parent_id=root_id,
                        confidence=0.5,
                        impact=candidate["impact"],
                        cost=candidate["cost"],
                        precondition=candidate["precondition"],
                        effect=candidate["effect"],
                    )
                    seeded.append(item)
                if seeded:
                    await self.client.append_event(task_id, "hypotheses_seeded", {
                        "count": len(seeded),
                        "dimensions": [item.get("dimension") for item in seeded],
                    })
        except Exception as exc:
            logger.warning("hypothesis seeding failed: %s", exc)

        await self.client.append_event(
            task_id,
            "observation",
            {"frame_id": frame.frame_id, "tool": chosen, "observation": observation},
        )

        status = _attempt_status(observation)
        attempt = AttemptRecord(
            task_id=task_id,
            hypothesis_id=frame.current_hypothesis,
            tool=chosen,
            fingerprint=fingerprint,
            status=status,
            args_hash=args_hash,
            result_hash=result_hash,
            duplicate_of=None,
            evidence_ids=evidence_ids,
        )
        try:
            await self.client.record_attempt(
                task_id,
                frame.current_hypothesis,
                chosen,
                fingerprint,
                status,
                evidence_ids,
                args_hash,
                result_hash,
            )
        except Exception as exc:
            logger.warning("record tree attempt failed: %s", exc)
        await self.client.append_event(task_id, "attempt", attempt.model_dump(mode="json"))

        # P4 evidence gate: a tool may explicitly assert a verified result.
        # Never promote a finding on "ok=true" alone; it needs evidence + an
        # explicit verification signal from the tool result.
        if observation.get("verified") and evidence_ids:
            try:
                verification = observation.get("verification") or {}
                finding_title = str(
                    verification.get("title") or observation.get("summary") or frame.claim
                )[:240]
                finding_severity = str(verification.get("severity") or "medium")
                raw_proof_id = (
                    verification.get("proof_id") if isinstance(verification, Mapping) else ""
                )
                proof_id = str(raw_proof_id or "").strip()
                if proof_id:
                    from app.runtime.verification_gate import verify_finding_claim

                    verification_outcome = await verify_finding_claim(
                        task_id=task_id,
                        user_id=int(getattr(self.executor, "user_id", 0) or 0),
                        title=finding_title,
                        claim=str(verification.get("claim") or finding_title),
                        proof_id=proof_id,
                        requested_status="confirmed",
                    )
                    # backend 记录优先写事实表；失败时不能继续 confirmed。
                    if verification_outcome.record is not None:
                        add_record = getattr(self.client, "add_verification", None)
                        if callable(add_record):
                            await add_record(task_id, verification_outcome.record)
                    if not verification_outcome.confirmed:
                        observation["verified"] = False
                        observation["verification"] = dict(verification_outcome.verification)
                        create_finding = getattr(self.client, "create_finding", None)
                        if callable(create_finding):
                            await create_finding(
                                task_id, title=finding_title, severity=finding_severity,
                                status="candidate", evidence_ids=evidence_ids,
                                verification_ref=str(
                                    (verification_outcome.record or {}).get("evidence_ref") or ""),
                                verification_level="candidate",
                                verification_verdict=verification_outcome.verdict,
                            )
                        await self.client.append_event(
                            task_id, "verification_downgraded",
                            {"verification": dict(verification_outcome.verification),
                             "evidence_ids": list(evidence_ids), "tool": chosen},
                        )
                        raise _VerificationDowngraded(verification_outcome.verdict)
                    verification_ref = str(
                        (verification_outcome.record or {}).get("evidence_ref") or "")
                    finding = await self.client.verify_hypothesis(
                        task_id,
                        frame.current_hypothesis,
                        evidence_ids,
                        title=finding_title,
                        severity=finding_severity,
                        verification_ref=verification_ref,
                    )
                    observation["verification"] = dict(verification_outcome.verification)
                    await self.client.append_event(
                        task_id, "verification_confirmed",
                        {"verification": dict(verification_outcome.verification),
                         "evidence_ids": list(evidence_ids), "tool": chosen},
                    )
                else:
                    # 兼容旧工具自述 verified 的路径；backend 对高风险 confirmed 的
                    # verification_ref 门禁仍会拒绝/降级没有独立记录的请求。
                    finding = await self.client.verify_hypothesis(
                        task_id,
                        frame.current_hypothesis,
                        evidence_ids,
                        title=finding_title,
                        severity=finding_severity,
                    )
                # Provenance：verify_hypothesis 返回的 backend finding → finding 节点，
                # 优先挂到本步 evidence 节点上（intent --finding--> finding）。
                backend_finding_id = _backend_finding_id(finding)
                if backend_finding_id:
                    self._exploration_record_finding(
                        exploration, finding_id=backend_finding_id,
                        evidence_ids=evidence_ids, tool=chosen,
                        payload={
                            "source": "verify_hypothesis",
                            "hypothesis_id": str(frame.current_hypothesis or ""),
                            "title": finding_title,
                            "severity": finding_severity,
                            "evidence_ids": [str(item) for item in evidence_ids if item],
                        },
                        title=finding_title, severity=finding_severity,
                    )
                else:
                    self._exploration_degrade(
                        exploration, "finding_write:verify_hypothesis_missing_id"
                    )
                await self.client.append_event(task_id, "verified", finding)
            except _VerificationDowngraded:
                pass
            except Exception as exc:
                logger.warning("auto verify failed: %s", exc)

        # P4.5：推进停滞计数并落 task_context.context（只写事件+提示，绝不 finalize/waiting_user）。
        await self._record_progress(
            task_id, runtime_context, stagnation_state, limit=limit,
            evidence_ids=tool_evidence_ids, tool=chosen, observation=observation,
            tree=tree, critic_outcome=critic_outcome,
            # L6 ⑦ 改动 1：本步动作进结构化记忆（按 fingerprint 去重、超 30 条按最近 20+失败 10 裁剪）。
            action_entry={
                "step": step_index,
                "action": action_memory_module.action_text(chosen, args),
                "result": action_memory_module.result_text(observation),
                "fingerprint": fingerprint,
                "ok": bool(observation.get("ok")),
                "args": args,
            },
            # B3（N-39）：跨步占位符摘要（另一个 key，和 tried_actions 并存），
            # 与停滞计数/动作记忆共用同一次 put_context，避免两次写互相覆盖。
            step_entries=persisted_steps,
        )

        if task.get("state") == "planning":
            try:
                await self.client.transition(
                    task_id,
                    "running",
                    actor="runtime",
                    reason="reasoning runtime step",
                    metadata={"frame_id": frame.frame_id},
                )
            except Exception as exc:  # a stale state is not a reason to lose the step
                logger.warning("task transition planning->running failed: %s", exc)

        # WIRING(60)：本步收口 —— activity 已在执行后关闭，这里把意图 CAS 到 done
        # （running→done，与 claim 拿到的 fencing/owner 同一条状态机）。
        exploration = self._exploration_finish(
            exploration,
            outcome=str(_attempt_status(observation)),
            summary=str(observation.get("summary") or "")[:200],
        )
        matrix_note = await self._matrix_record_outcome(
            task_id, _matrix_cell, evidence_ids=evidence_ids,
            ok=bool(observation.get("ok", True)) and not bool(captcha_paused),
            reason="", observation=observation,
        )
        result = {
            "task_id": task_id,
            "frame": frame.model_dump(mode="json"),
            "routed": [item.model_dump(mode="json") for item in routed],
            "filtered_reasons": list(outcome.filtered_reasons),
            "tool": chosen,
            "fingerprint": fingerprint,
            # P4.5 欠账补齐：把本次 decide 的 LLM 用量交给 worker 记进 task_context.tokens_spent，
            # 否则 token 预算永远是 0，continuous 模式下任务不会因额度耗尽而停。
            "usage": dict(getattr(self.reasoner, "last_usage", {}) or {}),
            "attempt": attempt.model_dump(mode="json"),
            "observation": observation,
            "captcha_paused": captcha_paused,
            "tree": tree,
            # WIRING(60)：本步的意图/活动落点 + 弹药引用，供测试与审计直接断言。
            "exploration": self._exploration_view(exploration),
            "payload_ref": str(args.get("payload_ref") or ""),
        }
        if matrix_note is not None:
            result["matrix"] = matrix_note
        return result

    # ------------------------------------------------- S5-02 矩阵 cell 接线
    def _matrix_cell_for_intent(self, task_id: str,
                                intent_id: Any) -> dict[str, Any] | None:
        """取意图节点 payload 上的 ``matrix_cell``（没有/图不可用返回 None）。"""
        if intent_id is None:
            return None
        try:
            node_id = _coerce_intent_id(intent_id)
            if node_id is None:
                return None
            graph = self._graph_for(str(task_id))
            node = graph.get_node(node_id)
        except Exception:  # noqa: BLE001 - 图不可用/未知节点=非矩阵步
            return None
        payload = getattr(node, "payload", None)
        if not isinstance(payload, Mapping):
            return None
        cell = payload.get("matrix_cell")
        if not isinstance(cell, Mapping) or cell.get("cell_id") is None:
            return None
        owner = cell.get("task_id")
        if owner not in (None, "") and str(owner) != str(task_id):
            return None
        return dict(cell)

    @staticmethod
    def _matrix_user_intent(user_intent: str, cell: Mapping[str, Any]) -> str:
        """当步 user_intent + 有界矩阵指派行（保证在 reasoner 600 字截断内可见）。"""
        line = (
            "[matrix_cell] "
            f"cell_id={cell.get('cell_id')} "
            f"asset={str(cell.get('asset_ref') or cell.get('asset_key') or '')[:100]} "
            f"test_kind={str(cell.get('test_kind') or '')[:24]} "
            f"payload_ref={str(cell.get('payload_ref') or '')[:64]} "
            f"summary={str(cell.get('summary') or '')[:150]}"
        )[:420]
        base = str(user_intent or "").strip()
        if not base:
            return line[:600]
        room = max(0, 600 - len(line) - 1)
        head = base[:room].rstrip()
        return f"{head}\n{line}" if head else line[:600]

    async def _matrix_record_outcome(self, task_id: str, cell: Mapping[str, Any] | None, *,
                                     evidence_ids: Any = (), ok: bool = True,
                                     reason: str = "",
                                     observation: Mapping[str, Any] | None = None) -> dict[str, Any] | None:
        """把一步结论写回任务矩阵账本（done 只在有 backend evidence id 时）。"""
        if not isinstance(cell, Mapping) or cell.get("cell_id") is None:
            return None
        try:
            from reference.legacy_runtime.matrix_runtime import get_matrix_runtime

            runtime = self.matrix_runtime if self.matrix_runtime is not None \
                else get_matrix_runtime()
            if runtime is None or not bool(getattr(runtime, "enabled", False)):
                return None
            refs = [str(item).strip() for item in (evidence_ids or ())
                    if item not in (None, "") and str(item).strip()
                    and str(item).strip().lower() not in ("none", "null")]
            step_ok = bool(ok)
            note = str(reason or "").strip()
            explicit_negative = False
            if isinstance(observation, Mapping):
                if observation.get("ok") is False:
                    step_ok = False
                verdict = str(observation.get("verdict") or observation.get("result") or "").lower()
                explicit_negative = bool(
                    observation.get("explicit_negative") is True
                    or observation.get("negative") is True
                    or verdict in ("negative", "not_vulnerable", "not-vulnerable",
                                   "false_positive", "false-positive")
                )
                if not note:
                    note = str(observation.get("summary") or "")[:200]
            if not note:
                if not step_ok:
                    note = "step reported failure"
                elif not refs:
                    note = "no backend evidence id for this step"
            return runtime.record_outcome(
                str(task_id), cell.get("cell_id"), evidence_ids=refs, ok=step_ok,
                explicit_negative=explicit_negative, reason=note[:300],
            )
        except Exception as exc:  # noqa: BLE001 - 账本写失败不能拖垮推理
            logger.warning("matrix outcome %s failed: %s", task_id, exc)
            return None

    # ------------------------------------------------- B2 并行 agent loop

    async def graph_for(self, task_id: str) -> Any:
        """本任务的探索图（**只读**取用点：worker 取前沿用，图坏了由调用方降级）。"""
        return self._graph_for(str(task_id))

    async def step_many(
        self,
        task_id: str,
        *,
        intents: list[Any] | None = None,
        concurrency: int | None = None,
        deadline_at: float | None = None,
        user_intent: str = "",
        budget: dict[str, Any] | None = None,
        budget_shares: list[int] | None = None,
        cancel: Any = None,
    ) -> dict[str, Any]:
        """一个 tick 里并发跑 N 个意图（bounded fan-out），返回结果 + 归并报告。

        为什么这么并发：单 tick 串行跑 N 个意图 = N 倍"等 LLM/等网络"。这些等待彼此
        独立（每个意图有自己的 hypothesis/工具/证据），所以把 N 个意图同时压到 ``await``
        上，只用 ``Semaphore`` 卡住同时在跑的上限。**``step`` 的语义一个字没改** ——
        本方法只是把同一个 ``step`` 并行调用 N 次（``fanout.FanOutRunner`` 负责限流、
        单意图超时、去重、抢执行权），跑完再由 ``fanout_merge.merge_results`` 归并。

        - ``intents`` 为空 → 取探索图前沿（``graph.frontier(limit=N)``，N = 本次并发度）；
        - 图不可用 → ``degraded`` 写明原因 + 落 ``fanout_degraded`` 事件，**不抛**：
          图取不到前沿只是"没法从图里挑意图"，不是"不能跑"；
        - 返回 ``{"task_id", "results", "merged", "degraded", "aggregate", "budget",
          "parallel"}``：``results`` 是 ``FanOutResult.as_dict()`` 列表（默认保序 =
          输入顺序），``merged`` 是 ``MergeReport.as_dict()``，``aggregate`` 是把 N 个
          子结果合成**一个** ``step`` 形态结果的视图（worker 的下游只认那一种形状），
          ``budget`` 是各 worker 的份额账。

        B2 意图级并行的三条写入语义（实现在 ``app/runtime/intent_parallel.py``）：

        1. **``user_intent`` 任务级共享**：``user_intent`` 非空时，**每个**子意图拿到的
           就是这一份（逐字相同、不按意图改写）；空串才退回旧口径（意图自己的 summary）。
        2. **预算固定份额**：``budget_shares`` 给每个 worker 一份 ``B/N``；每份只影响
           自己那一格（:class:`intent_parallel.BudgetBook`），超支不会牵连兄弟。
        3. **写入分两类**：结构类（``claim_intent`` / ``release_lease`` / ``add_intent``）
           走 ``intent_parallel.SerializedGraph`` → per-task 锁内串行；追加类
           （``token_spend`` / ``add_fact`` / 证据 / 事件）并发 + CAS 重试 ≤3 次。
        """
        from reference.legacy_runtime.fanout import FanOutConfig, FanOutRunner
        from reference.legacy_runtime.fanout_merge import intent_fields, intent_id_of, merge_results
        from reference.legacy_runtime.intent_parallel import (
            BudgetBook,
            IntentWriter,
            SerializedGraph,
            aggregate_step_result,
            child_budget,
            tokens_of,
        )

        tid = str(task_id)
        degraded = ""
        config = (FanOutConfig.from_env(max_concurrency=int(concurrency))
                  if concurrency is not None else FanOutConfig.from_env())
        graph: Any = None
        try:
            graph = self._graph_for(tid)
        except Exception as exc:  # noqa: BLE001 图不可用 = 降级，不是这一步失败
            graph = None
            degraded = f"graph_unavailable: {type(exc).__name__}: {exc}"

        items: list[Any] = list(intents or ())
        if not items and graph is not None:
            try:
                items = list(graph.frontier(limit=int(config.limit)))
            except Exception as exc:  # noqa: BLE001 前沿取不到 → 本轮空跑但看得见原因
                degraded = f"frontier_unavailable: {type(exc).__name__}: {exc}"
        if degraded:
            try:
                await self.client.append_event(tid, "fanout_degraded", {
                    "reason": degraded, "intents": len(items),
                    "concurrency": int(config.limit),
                })
            except Exception as exc:  # noqa: BLE001 审计写失败不能拖垮主循环
                logger.warning("record fanout_degraded failed: %s", exc)

        # 1) 任务级 user_intent：一份字符串，所有子意图逐字相同。
        shared_intent = str(user_intent or "")
        # 2) 每 worker 的固定份额 B/N（空列表 = 不分份额，退回"整份 budget"）。
        shares = [max(0, int(value or 0)) for value in (budget_shares or [])]
        share_by_id: dict[str, int] = {}
        for index, item in enumerate(items):
            if index < len(shares):
                # 按意图 id 对齐份额；没有 id 的意图（退化输入）不参与分账 → 拿整份
                # budget（宁可给足预算，也不要因为"分不出格"把它算成 0）。
                share_by_id[intent_id_of(item, fallback=f"#{index}")] = shares[index]
        book = BudgetBook(share_by_id) if share_by_id else None

        async def execute(intent: Any) -> dict[str, Any]:
            """意图 → ``step`` 参数：只翻 tool/args/summary，缺什么就不传什么。

            给 ``step`` 塞一个空 ``tool_name`` 会短路它自己的路由（等于把"并行"变成
            "乱跑"），所以空字段一律不传，让 step 按 frame 自己决定工具。
            """
            fields = intent_fields(intent)
            key = fields["intent_id"] or intent_id_of(intent)
            kwargs: dict[str, Any] = {}
            if fields["tool"]:
                kwargs["tool_name"] = fields["tool"]
            if fields["args"]:
                kwargs["tool_args"] = dict(fields["args"])
            if shared_intent:
                # 任务级共享：**不**用意图自己的 summary 覆盖（需求 1）。
                kwargs["user_intent"] = shared_intent
            elif fields["summary"]:
                kwargs["user_intent"] = fields["summary"][:400]
            if budget is not None:
                kwargs["budget"] = child_budget(budget, share_by_id.get(key))
            # B2 血缘：frontier 意图是真实节点；FanOutRunner 已在执行前 claim 它，
            # step 只复用（RUNNING + 同 owner）或 claim（QUEUED），不再新建孤立意图。
            frontier_intent_id = _coerce_intent_id(key)
            if frontier_intent_id is not None:
                kwargs["intent_id"] = frontier_intent_id
            value = await self.step(tid, **kwargs)
            if book is not None:
                # 各 worker 独立计数：超自己份额只影响这一格，不回收、不牵连兄弟。
                book.book(key, tokens_of(value))
            return value

        # 3) 写入分类：结构类（claim/release/add_intent）走 per-task 锁串行；
        #    追加类（token 记账/事实/证据/事件）并发 + CAS 重试。runner 与 merge
        #    都拿这个门面，而不是裸图 —— 否则"结构类串行"只写在文档里。
        writer = IntentWriter(graph, client=self.client)
        runner_graph = SerializedGraph(graph, writer, task_id=tid) if graph is not None else None
        runner = FanOutRunner(execute, graph=runner_graph, client=self.client,
                              config=config, name=f"fanout-{tid}",
                              owner=f"runtime:{tid}")
        results = await runner.run(items, task_id=tid, deadline_at=deadline_at,
                                   cancel=cancel)
        report = await merge_results(results, graph=runner_graph, client=self.client,
                                     task_id=tid)
        if graph is None and not degraded:
            degraded = "graph_unavailable: no exploration graph for task"
        writer_degraded = writer.degraded()
        if writer_degraded:
            degraded = "; ".join([item for item in [degraded] + writer_degraded if item])[:600]
            try:
                await self.client.append_event(tid, "intent_parallel_degraded", {
                    "reasons": writer_degraded[:5],
                    "intents": len(items),
                    "concurrency": int(config.limit),
                })
            except Exception as exc:  # noqa: BLE001
                logger.warning("record intent_parallel_degraded failed: %s", exc)
        stats = writer.stats()
        # 显式收口落盘（钩子已覆盖单次变更；这里再保一次归并后的最终状态）。
        self._persist_exploration(tid, graph)
        return {
            "task_id": tid,
            "results": [item.as_dict() for item in results],
            "merged": report.as_dict(),
            "degraded": degraded,
            "aggregate": aggregate_step_result(tid, results),
            "budget": book.report() if book is not None else {
                "workers": 0, "shares": {}, "spent": {}, "over": [],
                "total_share": 0, "total_spent": 0,
            },
            "parallel": {
                "concurrency": int(config.limit),
                "intents": len(items),
                "shares": shares,
                "user_intent_shared": bool(shared_intent),
                "appends": int(stats.get("appends") or 0),
                "structurals": int(stats.get("structurals") or 0),
                "requeues": int(stats.get("requeues") or 0),
            },
        }

    # ------------------------------------------------- WIRING(60) 探索图 / 弹药索引

    def _hydrate_exploration_graph(self, task_id: str) -> Any:
        """冷启动恢复：按 task_id 从快照库重建图；无快照/坏库返回 None。"""
        try:
            from app.runtime.exploration_store import get_exploration_store

            payload = get_exploration_store().load(str(task_id))
            if not payload:
                return None
            return exploration_module.ExplorationGraph.from_snapshot(payload)
        except Exception as exc:  # noqa: BLE001 - 坏快照/坏库退化为新建空图
            logger.warning("exploration graph hydrate %s failed; starting fresh: %s",
                           task_id, exc)
            return None

    def _attach_exploration_persistence(self, task_id: str, graph: Any) -> None:
        """给图装 best-effort 落盘钩子（worker 直接 add_intent 等写也会入库）。"""
        setter = getattr(graph, "set_on_change", None)
        if not callable(setter):
            return

        def _on_change(changed: Any = None) -> None:
            self._persist_exploration(str(task_id), changed)

        try:
            setter(_on_change)
        except Exception as exc:  # noqa: BLE001 - 钩子装不上不拖垮取图
            logger.warning("exploration persistence hook %s failed: %s", task_id, exc)

    def _persist_exploration(self, task_id: str, graph: Any = None) -> bool:
        """把当前图快照写入 SQLite；best-effort，失败只记日志不抛。"""
        key = str(task_id or "")
        if not key:
            return False
        target = graph if graph is not None else self._exploration_graphs.get(key)
        if target is None:
            return False
        snapshot = getattr(target, "to_snapshot", None)
        if not callable(snapshot):
            return False
        try:
            from app.runtime.exploration_store import get_exploration_store

            get_exploration_store().save(key, snapshot())
            return True
        except Exception as exc:  # noqa: BLE001 - 持久化旁路失败不能让图写/step 失败
            logger.warning("exploration graph persistence %s failed: %s", key, exc)
            return False

    def _graph_for(self, task_id: str) -> Any:
        """取本任务的探索图：内存 → SQLite 快照 → 新建；构造点可被测试替换。"""
        graph = self._exploration_graphs.get(task_id)
        if graph is None:
            graph = self._hydrate_exploration_graph(task_id)
            if graph is None:
                graph = self._graph_factory(
                    exploration_id=len(self._exploration_graphs) + 1, label=str(task_id)
                )
            self._exploration_graphs[task_id] = graph
            self._attach_exploration_persistence(task_id, graph)
        # A1-08：同一张图登记到进程级 registry，供 rerun/asset-refs HTTP 面取用。
        register_graph(str(task_id), graph)
        return graph

    def _exploration_reuse_intent(self, graph: Any, requested: int,
                                  owner: str) -> tuple[Any, Any, str, str]:
        """Try to reuse an existing frontier intent.

        Returns ``(node, claim, reason, fallback_reason)``.  ``node`` is only
        returned when the intent is ours to run: a queued intent is claimed
        (claim returned), while a RUNNING intent already claimed by the same
        owner (FanOutRunner) is reused without a second claim.
        """
        try:
            node = graph.get_intent(requested)
        except Exception as exc:  # noqa: BLE001 - 未知/已清理的 id → 回退新建
            return None, None, "", f"intent_not_found:{type(exc).__name__}"
        state = getattr(node, "state", None)
        if state is exploration_module.IntentState.QUEUED:
            try:
                claim = graph.claim_intent(
                    requested, owner=owner, lease_seconds=EXPLORATION_LEASE_SECONDS
                )
            except Exception as exc:  # noqa: BLE001
                return None, None, "", f"claim_failed:{type(exc).__name__}: {exc}"
            if bool(getattr(claim, "claimed", False)):
                return node, claim, "claimed_queued", ""
            return None, None, "", f"claim_lost:{getattr(claim, 'reason', '') or 'lease_held'}"
        if state is exploration_module.IntentState.RUNNING:
            if str(getattr(node, "owner", "") or "") == owner:
                return node, None, "running_same_owner", ""
            return None, None, "", f"running_other_owner:{getattr(node, 'owner', '') or '-'}"
        return None, None, "", f"state_{getattr(state, 'value', state)}"

    def _exploration_begin(self, task_id: str, step_index: int, *,
                          task: dict[str, Any], user_intent: str = "",
                          intent_id: int | None = None) -> dict[str, Any]:
        """决策前：复用/新建意图 → claim_intent（owner/lease/fencing）。

        ``intent_id`` 非空时优先复用真实 frontier 意图：QUEUED 现场 claim；
        RUNNING 且 owner 相同（FanOutRunner 已 claim）直接复用、不重复 claim；
        其他状态/租约冲突/未知 id 回退到新建意图并把原因写进 ``reuse_reason``
        与 ``degraded``。失败只降级，绝不抛：探索图不是任务主循环的前置条件，
        但它的失败必须可见 —— step 会把原因写进 ``exploration_degraded`` 事件与返回值。
        """
        state: dict[str, Any] = {
            "task_id": task_id, "intent_id": None, "activity_id": None,
            "state": "", "claimed": False, "fencing": 0, "degraded": "",
            "requested_intent_id": intent_id if intent_id is not None else None,
            "reused": False, "reuse_reason": "", "claimed_here": False,
            "attempt_node_id": None, "evidence_nodes": {}, "finding_nodes": {},
        }
        owner = f"runtime:{task_id}"
        fallback_reason = ""
        try:
            graph = self._graph_for(task_id)
            state["graph"] = graph
            if intent_id is not None:
                requested = _coerce_intent_id(intent_id)
                if requested is None:
                    fallback_reason = f"invalid_intent_id:{intent_id!r}"
                else:
                    node, claim, reason, fallback_reason = self._exploration_reuse_intent(
                        graph, requested, owner
                    )
                    if node is not None:
                        state.update({
                            "intent_id": int(node.id),
                            "claimed": True,
                            "claimed_here": claim is not None,
                            "fencing": int(
                                getattr(claim, "fencing_token", 0)
                                if claim is not None else getattr(node, "fencing_token", 0)
                            ),
                            "state": graph.get_intent(node.id).state.value,
                            "reused": True,
                            "reuse_reason": reason,
                        })
                        return state
            new_id = graph.add_intent({
                "summary": f"step {step_index}: "
                           f"{str(user_intent or task.get('target') or '')[:120]}",
                "task_id": task_id,
                "step": int(step_index),
                "target": str(task.get("target") or ""),
                "user_intent": str(user_intent or "")[:200],
            }, priority=0, origin="runtime")
            claim = graph.claim_intent(
                new_id, owner=owner, lease_seconds=EXPLORATION_LEASE_SECONDS
            )
            state.update({
                "intent_id": int(new_id),
                "claimed": bool(claim.claimed),
                "claimed_here": True,
                "fencing": int(claim.fencing_token),
                "state": graph.get_intent(new_id).state.value,
                "reused": False,
                "reuse_reason": ("fallback:" + fallback_reason) if fallback_reason else "created",
            })
            if fallback_reason:
                state["degraded"] = f"intent_reuse_fallback: {fallback_reason}"
        except Exception as exc:  # noqa: BLE001 - 图坏掉不能拖垮 step，但要说清楚
            state["degraded"] = f"{type(exc).__name__}: {exc}"
        return state

    @staticmethod
    def _exploration_degrade(exploration: dict[str, Any], reason: str) -> None:
        """Best-effort provenance write failure: keep the reason, never raise."""
        text = str(reason or "").strip()
        if not text:
            return
        current = str(exploration.get("degraded") or "")
        if text in current:
            return
        exploration["degraded"] = (f"{current}; {text}" if current else text)[:600]

    def _exploration_record_attempt(self, exploration: dict[str, Any], *, tool: str,
                                    step: int, fingerprint: str, args_hash: str,
                                    hypothesis_id: str = "") -> int | None:
        """Write ``intent --attempt--> attempt`` before the tool executes."""
        graph, intent_id = exploration.get("graph"), exploration.get("intent_id")
        if graph is None or intent_id is None:
            return None
        if exploration.get("attempt_node_id") is not None:
            return int(exploration["attempt_node_id"])
        try:
            node_id = graph.add_attempt(intent_id, {
                "tool": str(tool or ""),
                "stage": "execute",
                "fingerprint": str(fingerprint or ""),
                "args_hash": str(args_hash or ""),
                "step": int(step),
                "task_id": str(exploration.get("task_id") or ""),
                "hypothesis_id": str(hypothesis_id or ""),
            }, origin="worker")
            exploration["attempt_node_id"] = int(node_id)
            return int(node_id)
        except Exception as exc:  # noqa: BLE001 - provenance is best-effort
            self._exploration_degrade(
                exploration, f"attempt_write:{type(exc).__name__}: {exc}"
            )
            return None

    def _exploration_record_evidence(self, exploration: dict[str, Any],
                                     evidence_ids: Any, *, summary: str = "",
                                     tool: str = "") -> list[int]:
        """Map backend evidence ids (strings) to ``attempt --evidence-->`` nodes.

        Idempotent per step/retry: the same backend id reuses its node, and
        an id already present in the graph is linked rather than duplicated.
        Asset anchors stay empty until the authoritative asset ledger is wired.
        """
        graph = exploration.get("graph")
        attempt_id = exploration.get("attempt_node_id")
        if graph is None or attempt_id is None:
            return []
        nodes: dict[str, Any] = exploration.setdefault("evidence_nodes", {})
        out: list[int] = []
        for raw in evidence_ids or ():
            evidence_id = str(raw).strip() if raw is not None else ""
            if not evidence_id:
                continue
            if evidence_id in nodes:
                if nodes[evidence_id] is not None:
                    out.append(int(nodes[evidence_id]))
                continue
            existing = None
            finder = getattr(graph, "find_evidence_node", None)
            if callable(finder):
                try:
                    existing = finder(evidence_id)
                except Exception:  # noqa: BLE001
                    existing = None
            if existing is not None:
                node_id = int(existing.id)
                try:
                    graph.link(attempt_id, exploration_module.EdgeKind.EVIDENCE, node_id)
                except Exception as exc:  # noqa: BLE001
                    self._exploration_degrade(
                        exploration, f"evidence_link:{type(exc).__name__}: {exc}"
                    )
                nodes[evidence_id] = node_id
                out.append(node_id)
                continue
            try:
                node_id = int(graph.add_evidence(attempt_id, {
                    "evidence_id": evidence_id,
                    "summary": str(summary or "")[:1200],
                    "tool": str(tool or ""),
                }, origin="worker"))
                nodes[evidence_id] = node_id
                out.append(node_id)
            except Exception as exc:  # noqa: BLE001
                nodes[evidence_id] = None
                self._exploration_degrade(
                    exploration, f"evidence_write:{type(exc).__name__}: {exc}"
                )
        return out

    def _exploration_evidence_node_for(self, exploration: dict[str, Any],
                                       evidence_ids: Any) -> int | None:
        """First graph evidence node mapped from the given backend ids, if any."""
        graph = exploration.get("graph")
        if graph is None:
            return None
        nodes: dict[str, Any] = exploration.setdefault("evidence_nodes", {})
        for raw in evidence_ids or ():
            evidence_id = str(raw).strip() if raw is not None else ""
            if not evidence_id:
                continue
            node_id = nodes.get(evidence_id)
            if node_id is not None:
                return int(node_id)
            finder = getattr(graph, "find_evidence_node", None)
            if callable(finder):
                try:
                    node = finder(evidence_id)
                except Exception:  # noqa: BLE001
                    node = None
                if node is not None:
                    nodes[evidence_id] = int(node.id)
                    return int(node.id)
        return None

    def _exploration_anchor_assets(self, exploration: dict[str, Any], *, task_id: str,
                                   task: dict[str, Any], args: dict[str, Any],
                                   observation: dict[str, Any]) -> list[int]:
        """把本步涉及的任务资产挂到当前 intent 上。

        资产真源是共享 runtime AssetGraph（API/traffic/enrich/pivot 都写它），
        通过 ``get_task_asset_view`` 取任务别名隔离后的安全视图。只在参数或观测
        里出现该资产标识时建边；找不到资产就不建，避免伪造 provenance。
        """
        graph, intent_id = exploration.get("graph"), exploration.get("intent_id")
        if graph is None or intent_id is None:
            return []
        try:
            from app.runtime.asset_service import get_task_asset_view

            view = get_task_asset_view(task_id)
        except Exception as exc:  # noqa: BLE001
            self._exploration_degrade(
                exploration, f"asset_view:{type(exc).__name__}: {exc}"
            )
            return []
        assets = list(view.get("assets") or [])
        if not assets:
            return []
        data = observation.get("data") if isinstance(observation.get("data"), dict) else {}
        parts: list[str] = [str(task.get("target") or "")]
        for key in ("url", "host", "target", "domain"):
            if args.get(key):
                parts.append(str(args.get(key)))
        for key in ("url", "title", "body_preview"):
            if data.get(key):
                parts.append(str(data.get(key))[:4000])
        parts.append(str(observation.get("summary") or "")[:2000])
        blob = " ".join(parts).lower()
        cache = self._exploration_asset_nodes.setdefault(str(task_id), {})
        anchored: list[int] = []
        for asset in assets[:100]:
            tokens = [asset.get("ref"), asset.get("url"), asset.get("domain"), asset.get("ip"),
                      asset.get("service_name")]
            if not any(tok and len(str(tok)) >= 3 and str(tok).lower() in blob for tok in tokens):
                continue
            key = str(asset.get("natural_key") or asset.get("ref") or asset.get("asset_id") or "")
            if not key:
                continue
            node_id = cache.get(key)
            if node_id is None:
                payload = {
                    field: asset.get(field)
                    for field in ("asset_id", "ref", "type", "domain", "ip", "url", "method",
                                  "port", "service_name", "technologies", "last_seen")
                    if asset.get(field) not in (None, "", [], {})
                }
                payload["asset_key"] = key
                try:
                    node_id = int(graph.add_asset(payload, origin="runtime"))
                except Exception as exc:  # noqa: BLE001
                    self._exploration_degrade(
                        exploration, f"asset_node:{type(exc).__name__}: {exc}"
                    )
                    continue
                cache[key] = node_id
            try:
                graph.anchor(intent_id, node_id)
            except Exception as exc:  # noqa: BLE001
                self._exploration_degrade(
                    exploration, f"asset_anchor:{type(exc).__name__}: {exc}"
                )
                continue
            if int(node_id) not in anchored:
                anchored.append(int(node_id))
        if anchored:
            exploration["asset_node_ids"] = anchored
        return anchored

    def _exploration_record_finding(self, exploration: dict[str, Any], *,
                                    finding_id: str, evidence_ids: Any = (),
                                    payload: dict[str, Any] | None = None,
                                    tool: str = "", title: str = "",
                                    severity: str = "medium") -> int | None:
        """Write ``intent --finding--> finding`` for a backend finding id.

        Only anchors to evidence nodes already mapped in this graph; asset
        anchors are intentionally empty (root integrates the asset ledger).
        """
        graph, intent_id = exploration.get("graph"), exploration.get("intent_id")
        if graph is None or intent_id is None:
            return None
        backend_id = str(finding_id or "").strip()
        if not backend_id:
            self._exploration_degrade(exploration, "finding_write:missing_backend_id")
            return None
        nodes: dict[str, Any] = exploration.setdefault("finding_nodes", {})
        if backend_id in nodes:
            return int(nodes[backend_id]) if nodes[backend_id] is not None else None
        existing = None
        finder = getattr(graph, "find_finding_node", None)
        if callable(finder):
            try:
                existing = finder(backend_id)
            except Exception:  # noqa: BLE001
                existing = None
        if existing is not None:
            node_id = int(existing.id)
            try:
                graph.link(intent_id, exploration_module.EdgeKind.FINDING, node_id)
            except Exception as exc:  # noqa: BLE001
                self._exploration_degrade(
                    exploration, f"finding_link:{type(exc).__name__}: {exc}"
                )
            nodes[backend_id] = node_id
            return node_id
        body: dict[str, Any] = dict(payload or {}) if isinstance(payload, Mapping) else {}
        body["finding_id"] = backend_id
        body.setdefault("tool", str(tool or ""))
        if title:
            body.setdefault("title", str(title)[:240])
        if severity:
            body.setdefault("severity", str(severity))
        mapped = [str(item) for item in (evidence_ids or ()) if item]
        if mapped:
            body.setdefault("evidence_ids", mapped)
        evidence_node = self._exploration_evidence_node_for(exploration, evidence_ids)
        try:
            node_id = int(graph.add_finding(
                intent_id, evidence_node, payload=body, asset_ids=None,
            ))
            nodes[backend_id] = node_id
            return node_id
        except Exception as exc:  # noqa: BLE001
            nodes[backend_id] = None
            self._exploration_degrade(
                exploration, f"finding_write:{type(exc).__name__}: {exc}"
            )
            return None

    def _exploration_activity_open(self, exploration: dict[str, Any], tool: str,
                                   args: dict[str, Any]) -> int | None:
        """执行前开一条 activity（工具 + 参数指纹）；图不可用时返回 None。"""
        graph, intent_id = exploration.get("graph"), exploration.get("intent_id")
        if graph is None or intent_id is None:
            return None
        try:
            activity_id = graph.activity_open(
                intent_id, worker=f"runtime:{exploration.get('task_id')}",
                kind="reasoning_step", tool=str(tool),
                summary=str(args.get("url") or args.get("target") or "")[:200],
                metadata={"payload_ref": str(args.get("payload_ref") or "")},
            )
        except Exception as exc:  # noqa: BLE001
            exploration["degraded"] = f"{type(exc).__name__}: {exc}"
            return None
        exploration["activity_id"] = int(activity_id)
        return int(activity_id)

    def _exploration_activity_close(self, exploration: dict[str, Any],
                                    activity_id: int | None, tool: str,
                                    observation: dict[str, Any],
                                    args: dict[str, Any]) -> None:
        """执行后关掉 activity：记 is_error / summary / 证据 id（真结果，不是占位）。"""
        graph = exploration.get("graph")
        if graph is None or activity_id is None:
            return
        try:
            graph.activity_close(
                activity_id,
                is_error=not bool(observation.get("ok")),
                summary=str(observation.get("summary") or "")[:200],
                kind="reasoning_step",
            )
            graph.activity_touch(
                activity_id,
                metadata={
                    "tool": str(tool),
                    "fingerprint": _fingerprint(tool, args, None),
                    "payload_ref": str(args.get("payload_ref") or ""),
                    "evidence_ids": [str(i) for i in (observation.get("evidence_ids") or [])][:20],
                },
            )
        except Exception as exc:  # noqa: BLE001
            exploration["degraded"] = f"{type(exc).__name__}: {exc}"

    def _exploration_finish(self, exploration: dict[str, Any], *, outcome: str,
                            summary: str = "") -> dict[str, Any]:
        """收口：CAS running→done（等于"这个意图被这一步处理完了"），并刷新视图。"""
        graph, intent_id = exploration.get("graph"), exploration.get("intent_id")
        if graph is None or intent_id is None:
            return exploration
        try:
            activity_id = exploration.get("activity_id")
            if activity_id is not None:
                graph.activity_close(activity_id, is_error=outcome != "success")
            if bool(exploration.get("claimed_here", True)):
                exploration["cas_done"] = bool(graph.compare_and_set_intent_state(
                    intent_id,
                    exploration_module.IntentState.RUNNING,
                    exploration_module.IntentState.DONE,
                    reason=f"step:{outcome}",
                ))
            else:
                # FanOutRunner 持有该意图的 claim，会在子结果交账时 release_lease(outcome="done")。
                # 这里不抢着 CAS，避免 running→done 之后 runner 再 release 触发非法迁移。
                exploration["cas_done"] = False
                exploration["finished_by_claim_holder"] = True
            exploration["state"] = graph.get_intent(intent_id).state.value
            exploration["summary"] = str(summary or "")
        except Exception as exc:  # noqa: BLE001
            exploration["degraded"] = f"{type(exc).__name__}: {exc}"
        # 本步收口后显式落盘（图内钩子已逐次保存；这里保一份最终状态）。
        self._persist_exploration(str(exploration.get("task_id") or ""), graph)
        return exploration

    @staticmethod
    def _exploration_view(exploration: dict[str, Any]) -> dict[str, Any]:
        """给返回值/测试看的有界视图（不含图对象本身）。"""
        graph = exploration.get("graph")
        view = {
            "intent_id": exploration.get("intent_id"),
            "requested_intent_id": exploration.get("requested_intent_id"),
            "reused": bool(exploration.get("reused")),
            "reuse_reason": str(exploration.get("reuse_reason") or ""),
            "activity_id": exploration.get("activity_id"),
            "attempt_node_id": exploration.get("attempt_node_id"),
            "asset_node_ids": [
                int(value) for value in (exploration.get("asset_node_ids") or [])
            ],
            "evidence_node_ids": [
                int(value) for value in (exploration.get("evidence_nodes") or {}).values()
                if value is not None
            ],
            "finding_node_ids": [
                int(value) for value in (exploration.get("finding_nodes") or {}).values()
                if value is not None
            ],
            "state": str(exploration.get("state") or ""),
            "claimed": bool(exploration.get("claimed")),
            "fencing": int(exploration.get("fencing") or 0),
            "cas_done": bool(exploration.get("cas_done")),
            "degraded": str(exploration.get("degraded") or ""),
            "summary": str(exploration.get("summary") or ""),
        }
        if graph is not None:
            try:
                view["stats"] = dict(graph.stats())
                view["activities"] = int(graph.activity_count())
            except Exception:  # pragma: no cover - 视图失败不算业务失败
                view["stats"], view["activities"] = {}, 0
        return view

    def _index_for(self, target_fp: str) -> Any:
        """取目标桶的弹药索引：上层注入优先，否则按 SEED_ENTRIES 现建并缓存。"""
        if self.payload_index is not None:
            return self.payload_index
        if self._payload_index_cache is None or self._payload_index_fp != target_fp:
            entries = [
                dict(seed, target_fp=target_fp) for seed in payload_dict_module.SEED_ENTRIES
            ]
            self._payload_index_cache = payload_index_module.PayloadIndex.build(entries=entries)
            self._payload_index_fp = target_fp
        return self._payload_index_cache

    def _payload_from_index(self, tool: str, frame: DecisionFrame, task: dict[str, Any],
                            *, explicit: bool = False) -> dict[str, Any]:
        """注入/认证/授权族取参：先查 PayloadIndex，命中 → payload + payload_ref。

        语义边界（P4-01）：索引只回答"这类/这台目标上什么弹药打过"，不回答"打什么"。
        所以不命中**不是**否决票 —— 给 `fallback_hint`，参数留在即兴构造手里。
        """
        capability = str(getattr(frame, "required_capability", "") or "")
        note: dict[str, Any] = {
            "tool": tool, "payload_class": _payload_class_for(tool, capability),
            "payload_ref": "", "candidates": 0, "args": {}, "fallback_hint": "",
            "queried": False, "degraded": "", "target_fp": "",
        }
        if not note["payload_class"] or explicit:
            return note
        target_fp = _target_fingerprint(task.get("target"))
        note["target_fp"] = target_fp
        note["queried"] = True
        try:
            rows = self._index_for(target_fp).lookup(
                note["payload_class"], None, target_fp=target_fp
            )
        except Exception as exc:  # noqa: BLE001 - 查库失败不等于不能打
            note["degraded"] = f"{type(exc).__name__}: {exc}"
            note["fallback_hint"] = payload_dict_module.FALLBACK_HINT
            return note
        note["candidates"] = len(rows)
        if not rows:
            # 这一格还空着 → 即兴变异（FALLBACK_HINT 进事件，谁也没拦住这一步）。
            note["fallback_hint"] = payload_dict_module.FALLBACK_HINT
            return note
        row = rows[0]
        note["payload_ref"] = str(row.get("id") or "")
        note["args"] = {
            "payload": str(row.get("payload") or ""),
            "payload_ref": note["payload_ref"],
        }
        return note

    # ---------------------------------------------------------------- P4.5 护栏

    async def _decide(self, context: TaskContext,
                      tried_actions: list[dict[str, Any]] | None) -> DecisionFrame:
        """调用 Reasoner，并把结构化动作记忆传进去。

        `tried_actions` 是 L6 ⑦ 改动 1 新增的**可选**入参：Reasoner 不认识它时（测试桩、
        老实现）退回原来的一参调用，绝不让"给模型多一点上下文"这件事把整个 step 打断。
        这里用签名探测而不是 try/except TypeError —— 后者会把 Reasoner 内部真正的 TypeError
        也一起吞掉，排障时会找不到根因。
        """
        method = self.reasoner.decide
        accepts = False
        try:
            accepts = "tried_actions" in inspect.signature(method).parameters
        except (TypeError, ValueError):
            accepts = False
        if accepts:
            return await method(context, tried_actions=tried_actions)
        return await method(context)

    async def _load_runtime_context(self, task_id: str) -> dict[str, Any]:
        """读 task_context.context（V26）；测试桩没有这个接口时按空处理。"""
        getter = getattr(self.client, "get_context", None)
        if getter is None:
            return {}
        try:
            data = await getter(task_id) or {}
        except Exception as exc:  # 后端抖动不是终止任务的理由
            logger.warning("runtime get_context %s failed: %s", task_id, exc)
            return {}
        context = data.get("context") if isinstance(data, dict) else {}
        return dict(context) if isinstance(context, dict) else {}

    def _placeholder_history(self, task_id: str,
                             persisted: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
        """B3（N-39）：重建跨步占位符用的 history（下标 = 步号 - 1）。

        内存缓存（`_step_history`，完整 observation，带 body_preview）优先；
        缓存 miss（进程重启 / 换 worker / 别的进程跑过前面的步）时用
        `task_context.context.step_history` 的摘要补位。窗口外的步位留空，
        引用它会得到 `placeholder_undefined`，而不是第 N 步的错值。
        """
        return step_history_module.history_for_placeholders(
            persisted, cache=self._step_history.get(task_id) or {}
        )

    async def _save_runtime_context(self, task_id: str, context: dict[str, Any]) -> None:
        """只写 context，不动 steps/seconds/tokens（那是 worker 的账）。"""
        setter = getattr(self.client, "put_context", None)
        if setter is None:
            return
        try:
            await setter(task_id, context=context)
        except Exception as exc:
            logger.warning("runtime put_context %s failed: %s", task_id, exc)

    async def _track_invalid_args(self, task_id: str, tool: str,
                                  observation: dict[str, Any],
                                  runtime_context: dict[str, Any]) -> None:
        """1B（任务书 ⑤b/⑤c）：同一工具连续 3 次 invalid_args → 本任务内熔断。

        为什么记在 task_context 里而不是内存：worker 重启/多进程后仍然生效，
        否则"模型反复用空参数砸同一个工具"会在每次重启后重来一遍。
        """
        streak = runtime_context.get("invalid_args_streak")
        if not isinstance(streak, dict):
            streak = {}
            runtime_context["invalid_args_streak"] = streak
        disabled = [str(x) for x in (runtime_context.get("disabled_tools") or []) if x]
        is_invalid = str(observation.get("error") or "") == "invalid_args"
        if not is_invalid:
            if streak.pop(tool, None) is not None:
                await self._save_runtime_context(task_id, runtime_context)
            return
        streak[tool] = int(streak.get(tool) or 0) + 1
        count = streak[tool]
        try:
            await self.client.append_event(task_id, "invalid_args", {
                "tool": tool, "streak": count,
                "hint": str(observation.get("hint") or "")[:300],
                "missing": observation.get("required") or [],
                "available": observation.get("available") or {},
            })
        except Exception as exc:  # noqa: BLE001 事件写失败不影响主流程
            logger.warning("record invalid_args event failed: %s", exc)
        if count >= 3 and tool not in disabled:
            disabled.append(tool)
            runtime_context["disabled_tools"] = disabled
            # 2A/T1：把"为什么禁、禁在第几次、怎么恢复"一起留痕，供投影给模型。
            detail = runtime_context.get("disabled_tools_detail")
            if not isinstance(detail, dict):
                detail = {}
            detail[tool] = {
                "tool": tool,
                "reason": "连续 3 次 invalid_args，本任务内不再路由该工具",
                "streak_at_disable": count,
                "rearm_hint": rearm_hint(tool),
            }
            runtime_context["disabled_tools_detail"] = detail
            try:
                await self.client.append_event(task_id, "tool_disabled_for_task", {
                    "tool": tool, "streak": count,
                    "reason": "连续 3 次 invalid_args，本任务内不再路由该工具",
                    "hint": str(observation.get("hint") or "")[:300],
                })
            except Exception as exc:  # noqa: BLE001
                logger.warning("record tool_disabled_for_task failed: %s", exc)
        await self._save_runtime_context(task_id, runtime_context)

    async def _maybe_rearm(self, task_id: str, tool: str,
                           observation: dict[str, Any],
                           runtime_context: dict[str, Any]) -> list[dict[str, Any]]:
        """2A/T1：前置条件满足时解禁相关工具（新 channel / 新 session）。

        只在**真的出现了新 id** 时动手：同一个 channel 反复 pivot_open 不会每次清 streak，
        否则"三振"就成了摆设（每次成功一次 pivot_open 就洗白全部 invalid_args）。
        """
        spec = REARM_ON_SUCCESS.get(tool)
        if not spec or not observation.get("ok"):
            return []
        reason, related = spec
        new_id = _new_capability_id(tool, observation)
        if not new_id:
            return []
        seen_key = "seen_channels" if reason == "new_channel" else "seen_sessions"
        seen = [str(item) for item in (runtime_context.get(seen_key) or []) if str(item)]
        if new_id in seen:
            return []
        seen.append(new_id)
        runtime_context[seen_key] = seen[-20:]

        streak = runtime_context.get("invalid_args_streak")
        if not isinstance(streak, dict):
            streak = {}
            runtime_context["invalid_args_streak"] = streak
        disabled = [str(x) for x in (runtime_context.get("disabled_tools") or []) if x]
        detail = runtime_context.get("disabled_tools_detail")
        if not isinstance(detail, dict):
            detail = {}

        rearmed: list[dict[str, Any]] = []
        for name in related:
            cleared = int(streak.pop(name, 0) or 0)
            was_disabled = name in disabled
            if was_disabled:
                disabled.remove(name)
            info = detail.pop(name, None) if isinstance(detail, dict) else None
            if not cleared and not was_disabled:
                continue
            payload = {
                "tool": name,
                "reason": reason,
                "trigger": tool,
                "new_id": new_id,
                "streak_cleared": cleared,
                "was_disabled": was_disabled,
                "disabled_reason": (info or {}).get("reason") if isinstance(info, dict) else "",
            }
            rearmed.append(payload)
            try:
                await self.client.append_event(task_id, "circuit_rearm", payload)
            except Exception as exc:  # noqa: BLE001
                logger.warning("record circuit_rearm failed: %s", exc)

        if rearmed:
            runtime_context["disabled_tools"] = disabled
            runtime_context["disabled_tools_detail"] = detail
        await self._save_runtime_context(task_id, runtime_context)
        return rearmed

    @staticmethod
    def _disabled_tools_view(runtime_context: dict[str, Any] | None) -> list[dict[str, Any]]:
        """2A/T1：把熔断状态整理成给模型看的形状（有界、可解释）。

        `disabled_tools` 只有名字（1B 的写法）；`disabled_tools_detail` 才有原因。
        两者都读：老任务上下文（只有名字）也能显示出来，只是原因退化。
        """
        ctx = runtime_context or {}
        names = [str(x) for x in (ctx.get("disabled_tools") or []) if str(x)]
        detail = ctx.get("disabled_tools_detail")
        detail = detail if isinstance(detail, dict) else {}
        out: list[dict[str, Any]] = []
        for name in names[:8]:
            info = detail.get(name) if isinstance(detail.get(name), dict) else {}
            out.append({
                "tool": name,
                "reason": str(info.get("reason") or "连续 3 次 invalid_args，本任务内熔断")[:200],
                "streak_at_disable": int(info.get("streak_at_disable") or 3),
                "rearm_hint": str(info.get("rearm_hint") or rearm_hint(name))[:200],
            })
        return out

    @staticmethod
    def _known_evidence(context: TaskContext,
                        runtime_context: dict[str, Any] | None) -> set[str]:
        extra: list[str] = []
        for entry in (runtime_context or {}).get("recent_evidence") or []:
            if isinstance(entry, dict):
                extra.append(str(entry.get("id") or ""))
            else:
                extra.append(str(entry or ""))
        return critic_module.evidence_index(context, extra=extra)

    @staticmethod
    def _projection_source(task: dict[str, Any], tree: dict[str, Any] | None,
                           context: TaskContext, runtime_context: dict[str, Any] | None,
                           budget: dict[str, Any] | None) -> dict[str, Any]:
        source = dict(runtime_context or {})
        tree = tree or {}
        model = tree.get("target") if isinstance(tree.get("target"), dict) else {}
        source.setdefault("target", {
            "summary": str(task.get("target") or ""),
            "tech_stack": model.get("tech_stack") or [],
            "attack_surface": model.get("attack_surface") or [],
        })
        source.setdefault("scope", dict(context.scope or {}))
        if not source.get("tree"):
            source["tree"] = [
                {"id": str(item.get("id") or ""), "claim": str(item.get("claim") or ""),
                 "status": str(item.get("status") or "")}
                for item in (tree.get("hypotheses") or []) if isinstance(item, dict)
            ][:20]
        if not source.get("recent_evidence"):
            source["recent_evidence"] = [
                {"id": str(item.get("id") or ""), "type": str(item.get("type") or "")}
                for item in (context.evidence_digest or []) if item.get("id")
            ]
        source.setdefault("budget", dict(budget or {}))
        return source

    @staticmethod
    def _attach_p45(context: TaskContext, *, task: dict[str, Any],
                    tree: dict[str, Any] | None, budget: dict[str, Any],
                    runtime_context: dict[str, Any] | None,
                    stagnation_state: dict[str, Any] | None,
                    stagnation_limit: int) -> TaskContext:
        consecutive = int((stagnation_state or {}).get("consecutive_steps") or 0)
        context.stagnation = {
            "consecutive_steps": consecutive,
            "limit": int(stagnation_limit),
            "hint": stagnation_module.hint_active(stagnation_state, stagnation_limit),
        }
        note = (runtime_context or {}).get("critic_last")
        context.critic_note = dict(note) if isinstance(note, dict) else {}
        context.disabled_tools = ReasoningRuntime._disabled_tools_view(runtime_context)
        if projection_module.projection_enabled():
            source = ReasoningRuntime._projection_source(
                task, tree, context, runtime_context, budget
            )
            context.projection = projection_module.project(
                source, max_chars=projection_module.projection_max_chars()
            )
        else:
            context.projection = {}
        return context

    async def _record_progress(
        self,
        task_id: str,
        runtime_context: dict[str, Any] | None,
        stagnation_state: dict[str, Any] | None,
        *,
        limit: int,
        evidence_ids: list[str] | None,
        tool: str = "",
        observation: dict[str, Any] | None = None,
        tree: dict[str, Any] | None = None,
        critic_outcome: Any | None = None,
        action_entry: dict[str, Any] | None = None,
        step_entries: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """推进停滞计数 + 机制/证据摘要，并落 task_context.context。

        只写事件与上下文，**不做任何终止动作**（不 finalize、不转 waiting_user）。

        ``action_entry``：本步动作进结构化动作记忆（L6 ⑦ 改动 1）。和停滞计数走同一次
        put_context，避免两次写互相覆盖。

        ``step_entries``：本步 observation 摘要写进 ``context.step_history``（B3/N-39），
        同样是同一次 put_context；与 ``tried_actions`` 是两个不同的 key。
        """
        state, event = stagnation_module.observe(stagnation_state, evidence_ids, limit=limit)
        if event:
            try:
                await self.client.append_event(task_id, "stagnation", event)
            except Exception as exc:
                logger.warning("record stagnation event %s failed: %s", task_id, exc)

        merged = stagnation_module.merge(runtime_context, state)

        mechanism = merged.get("mechanism") if isinstance(merged.get("mechanism"), dict) else {}
        if tool:
            try:
                mechanism[tool] = int(mechanism.get(tool) or 0) + 1
            except (TypeError, ValueError):
                mechanism[tool] = 1
            ordered = sorted(
                mechanism.items(),
                key=lambda item: -int(item[1] if isinstance(item[1], int) else 0),
            )
            merged["mechanism"] = {str(k): int(v) for k, v in ordered[:30]}

        recent = merged.get("recent_evidence")
        recent = list(recent) if isinstance(recent, list) else []
        new_ids = [str(item) for item in (evidence_ids or []) if item]
        new_ids += [str(item) for item in ((observation or {}).get("evidence_ids") or []) if item]
        for evidence_id in dict.fromkeys(new_ids):
            entry = {"id": evidence_id, "type": _evidence_type_for(tool or "tool")}
            recent = [item for item in recent
                      if not (isinstance(item, dict) and str(item.get("id")) == evidence_id)]
            recent.append(entry)
        if recent:
            merged["recent_evidence"] = recent[-20:]

        hypotheses = [
            {"id": str(item.get("id") or ""), "claim": str(item.get("claim") or "")}
            for item in ((tree or {}).get("hypotheses") or []) if isinstance(item, dict)
        ]
        if hypotheses:
            merged["tree"] = hypotheses[:20]

        if critic_outcome is not None and getattr(critic_outcome, "checked", False):
            merged["critic_last"] = {} if critic_outcome.allowed else critic_outcome.note()

        # L6 ⑦ 改动 1：动作记忆（去重 + 上限裁剪在模块内做，这里只追加一条）。
        if action_entry:
            merged = action_memory_module.merge(
                merged,
                action_memory_module.record(
                    action_memory_module.load_state(merged), action_entry
                ),
            )

        # B3（N-39）：跨步占位符摘要（上限 20 条 / 单条 ≤2KB / 按 step 覆盖）。
        if step_entries is not None:
            merged = step_history_module.merge(merged, step_entries)

        await self._save_runtime_context(task_id, merged)
        return merged

    def _default_args(
        self,
        tool: str = "",
        task: dict[str, Any] | None = None,
        attempt_index: int = 0,
        payload_args: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """工具级兜底参数。

        实例方法（原来是 staticmethod）：WIRING(60) 之后这里要吃 PayloadIndex 的候选，
        而索引是有状态、可注入的（`self.payload_index`），静态方法拿不到。
        `payload_args` 由 step() 从 `_payload_from_index()` 取来：只补空缺键，
        显式参数/上层给的参数优先。
        """
        if not isinstance(self, ReasoningRuntime):
            # 兼容无实例调用 `ReasoningRuntime._default_args(tool, task, attempt)`
            # （docs/evidence 下的参数覆盖率审计脚本仍这样用）：把参数位左移一格，
            # 索引候选在这条路径上不参与（没有实例就没有 payload_index）。
            self, tool, task = None, self, tool  # type: ignore[assignment]
        task = task if isinstance(task, dict) else {}
        target = str(task.get("target") or "")
        args: dict[str, Any]
        if tool in ("http_request", "sandbox_http", "browser_capture", "crawl_website",
                    "fetch_js_content", "security_headers_check", "sqlmap_scan"):
            url = target
            if attempt_index > 0 and tool in ("http_request", "sandbox_http"):
                url += ("&" if "?" in url else "?") + f"aias_probe={attempt_index}"
            args = {"url": url, "method": "GET", "timeout": 10}
        elif tool == "dns_lookup":
            args = {"host": target.replace("https://", "").replace("http://", "").split("/")[0]}
        elif tool == "port_scan":
            host = target.replace("https://", "").replace("http://", "").split("/")[0]
            args = {"host": host, "ports": [80, 443, 8080, 8443]}
        elif tool in ("session_create", "credential_use"):
            args = {"target": target}
        elif tool in ("mutate_compare", "open_redirect_check"):
            args = {"url": target}
        else:
            args = {}
        # WIRING(60)：索引候选（payload + payload_ref）只填空缺，绝不覆盖显式参数。
        for key, value in (payload_args or {}).items():
            if key not in args or args[key] in (None, "", [], {}):
                args[key] = value
        return args

    @staticmethod
    def _build_context(
        task: dict[str, Any],
        events: list[dict[str, Any]],
        *,
        tree: dict[str, Any] | None = None,
        user_intent: str,
        budget: dict[str, Any],
        read_only: bool,
        max_risk: str,
    ) -> TaskContext:
        tree = tree or {}
        # P3-07: scope comes from the backend task, never from an empty default.
        scope = normalize_scope(task.get("scope"), read_only=read_only, max_risk=max_risk)
        # S2-01：intent profile 挂接——只算字段并填进去，**不改控制流**。
        # 这里是 TaskContext 唯一的生产构造点（worker → step → _build_context），
        # 所以规则意图分析每步跑一次（纯函数、无 I/O），profile_ref 落进上下文，
        # 首个 intent 的预算切片落进 intent_budget（切片总和 <= 任务总池 budget）。
        intent_mode = str(task.get("intent_mode") or "")
        if intent_mode not in planner_module.MODE_BUDGET:
            # 任务上的 "mode" 是执行模式（例如 login），不是意图预算档位，别混用。
            intent_mode = "auto"
        task_scope = task.get("scope") if isinstance(task.get("scope"), dict) else {}
        resolved_intent = (user_intent
                           or str(task.get("userIntent") or task.get("user_intent")
                                  or task.get("hint") or task_scope.get("user_intent") or "")).strip()
        profile = planner_module.analyze_intent(
            resolved_intent,
            target=str(task.get("target") or ""),
            mode=intent_mode,
        )
        task_id = str(task.get("taskId") or task.get("task_id") or "")
        try:
            from app.runtime.asset_service import task_asset_digest

            asset_digest = task_asset_digest(task_id, limit=10)
        except Exception as exc:  # noqa: BLE001 - 资产读失败不阻断推理
            logger.warning("task asset digest unavailable: %s", exc)
            asset_digest = {}
        return TaskContext(
            task_id=task_id,
            target=str(task.get("target") or ""),
            user_intent=resolved_intent,
            scope=scope,
            allowed_capabilities=list(scope["allowed_capabilities"]),
            denied_domains=list(scope["denied_domains"]),
            read_only=bool(scope["read_only"]),
            max_risk=scope["max_risk"],
            tree_digest=_tree_digest(tree),
            target_model=tree.get("target") or {},
            asset_digest=asset_digest,
            frontier=_frontier(tree),
            exhausted_summary=_exhausted_summary(tree),
            evidence_digest=_evidence_digest(events),
            recent_decisions=_recent_decisions(events),
            previous_next_action=_previous_next_action(events),
            session=_session_digest(tree, events),
            budget=budget,
            profile_ref=dict(profile.get("profile_ref") or {}),
            intent_budget=planner_module.budget_slice(profile, budget),
        )
