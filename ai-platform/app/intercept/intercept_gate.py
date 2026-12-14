"""人工在环闸门（S5.6-01 · 阶段 5.6）。

**它补的是什么洞**：:class:`app.kernel.policy.ApprovalPolicy` 只回答"这个**工具**要不要
审批"，且决策在**后端**（``create_approval`` 落库 → 前端审批 → ``/resume``），AIAS 进程
里没有"这一次调用的挂起对象"：没有参数级判定、没有"改参数后批准"、没有 30 分钟超时、
没有"本任务内同类不再询问"。本模块把这三件事补在进程内，且落 append-only 审计。

一次危险调用的完整生命周期：

    out = gate.before_call("http_request", {"method": "DELETE", "url": ...},
                           target=..., evidence_ids=["ev-1"], task_id="t-9")
    # out.suspended is True；out.request 是人类要看的详情（工具/参数/目标/影响/证据/截止）

    gate.decide(out.request.id, "modify", actor="alice",
                modified_args={"method": "DELETE", "url": "...?dry_run=1"})
    out2 = gate.resume(out.request.id)      # allowed=True，args 已是改过的参数
    # 或 gate.decide(..., "reject", actor="alice", reason="禁删生产数据") → resume 拒绝
    # 或什么都不做：gate.timeout_sweep(now=created_at+1801) → 变 rejected，审计 action=timeout

三选一：批准 / 改参数后批准 / 拒绝。每一步都进 :mod:`app.intercept.intercept_audit`：
谁、何时、改了什么（diff）、结果、耗时（从挂起到决策）。

**时间可注入**：所有方法都收 ``now`` / 构造时收 ``clock``；超时 sweep 不需要真等 30 分钟。
**记忆按任务**：``remember`` 记 ``(task_id, pattern)``，pattern 是"同类动作"的键
（HTTP 写按方法，shell 按命中的规则码）；``forget`` 可撤销，撤销同样进审计。
"""
from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Sequence

from app.intercept.intercept_audit import (
    InMemoryAudit,
    InterceptAudit,
    diff_args,
    make_audit,
)
from app.intercept.intercept_rules import (
    HIGH,
    SAFE,
    DangerClassifier,
    Verdict,
    impact_summary,
    method_of,
)

#: 默认审批窗口：30 分钟（超时按拒绝处理）。
DEFAULT_TIMEOUT_SECONDS = 30 * 60

STATE_PENDING = "pending"
STATE_APPROVED = "approved"
STATE_REJECTED = "rejected"

ACTION_APPROVE = "approve"
ACTION_MODIFY = "modify"
ACTION_REJECT = "reject"
ACTION_TIMEOUT = "timeout"

#: 决策动作别名（前端/编排器传来的写法不统一，这里统一收口）。
_ACTION_ALIASES: dict[str, str] = {
    "approve": ACTION_APPROVE, "approved": ACTION_APPROVE, "allow": ACTION_APPROVE,
    "modify": ACTION_MODIFY, "modified": ACTION_MODIFY, "modify_approve": ACTION_MODIFY,
    "approve_modified": ACTION_MODIFY, "approve_with_changes": ACTION_MODIFY,
    "reject": ACTION_REJECT, "rejected": ACTION_REJECT, "deny": ACTION_REJECT,
    "denied": ACTION_REJECT, "refuse": ACTION_REJECT,
}

DECISION_ALLOWED = "allowed"
DECISION_ALLOWED_LOW = "allowed_low"
DECISION_REMEMBERED = "remembered"
DECISION_SUSPENDED = "suspended"


class InterceptError(RuntimeError):
    """本模块所有错误的基类。"""


class RequestNotFound(InterceptError):
    """request_id 不存在（已清理/拼错）。"""


class RequestClosed(InterceptError):
    """请求已经决策过，不能再决策第二次（要改只能新建请求）。"""


class InvalidDecision(InterceptError):
    """动作/参数不合法（例如 modify 不给 modified_args、actor 为空）。"""


def _new_request_id() -> str:
    return f"itc-{uuid.uuid4().hex[:12]}"


@dataclass
class InterceptRequest:
    """一个挂起中的危险调用（人类看到的就是这个对象）。"""

    id: str
    tool: str
    args: dict[str, Any]
    target: str
    impact: str
    evidence: tuple[str, ...] = ()
    created_at: float = 0.0
    deadline: float = 0.0
    state: str = STATE_PENDING
    danger: str = HIGH
    reasons: tuple[dict[str, Any], ...] = ()
    task_id: str = ""
    pattern: str = ""
    decision: str = ""
    actor: str = ""
    decided_at: float = 0.0
    reason: str = ""
    modified_args: dict[str, Any] | None = None

    # -- 状态 ------------------------------------------------------------
    @property
    def pending(self) -> bool:
        return self.state == STATE_PENDING

    @property
    def approved(self) -> bool:
        return self.state == STATE_APPROVED

    @property
    def rejected(self) -> bool:
        return self.state == STATE_REJECTED

    def expired(self, now: float) -> bool:
        """是否已过截止时间（仍挂起才算超时）。"""
        return self.pending and now >= self.deadline

    def remaining(self, now: float) -> float:
        """还有多少秒到期（已过期返回 0）。"""
        return max(0.0, self.deadline - now)

    def effective_args(self) -> dict[str, Any]:
        """真正要执行的参数：改参数批准时是改后的，否则是原始的。"""
        if self.modified_args is not None:
            return dict(self.modified_args)
        return dict(self.args)

    # -- 序列化 ----------------------------------------------------------
    def detail(self) -> dict[str, Any]:
        """挂起详情（工具名 / 参数 / 目标 / 预期影响 / 已用证据 / 时间 / 截止 / 状态）。"""
        return {
            "id": self.id,
            "task_id": self.task_id,
            "tool": self.tool,
            "args": dict(self.args),
            "target": self.target,
            "impact": self.impact,
            "danger": self.danger,
            "reasons": [dict(reason) for reason in self.reasons],
            "evidence": list(self.evidence),
            "created_at": self.created_at,
            "deadline": self.deadline,
            "state": self.state,
            "pattern": self.pattern,
            "options": [ACTION_APPROVE, ACTION_MODIFY, ACTION_REJECT],
            "decision": self.decision,
            "actor": self.actor,
            "decided_at": self.decided_at,
            "reason": self.reason,
            "modified_args": None if self.modified_args is None else dict(self.modified_args),
        }

    to_dict = detail


@dataclass
class GateOutcome:
    """before_call / resume 的返回：放行就带参数，挂起就带请求。"""

    allowed: bool
    decision: str
    tool: str
    args: dict[str, Any]
    target: str = ""
    verdict: Verdict | None = None
    request: InterceptRequest | None = None
    note: str = ""

    @property
    def suspended(self) -> bool:
        return self.decision == DECISION_SUSPENDED

    @property
    def request_id(self) -> str:
        return self.request.id if self.request is not None else ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "allowed": self.allowed,
            "decision": self.decision,
            "tool": self.tool,
            "args": dict(self.args),
            "target": self.target,
            "request_id": self.request_id,
            "danger": (self.verdict.danger if self.verdict else SAFE),
            "note": self.note,
        }


class InterceptGate:
    """危险动作挂起 + 三选一决策 + 任务内记忆 + append-only 审计。"""

    def __init__(
        self,
        *,
        classifier: DangerClassifier | None = None,
        audit: InterceptAudit | None = None,
        audit_path: str | None = None,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        clock: Callable[[], float] | None = None,
        task_id: str = "",
        suspend_low: bool = False,
        audit_low: bool = False,
    ) -> None:
        self.classifier = classifier or DangerClassifier()
        self.audit = audit if audit is not None else make_audit(audit_path)
        self.timeout_seconds = float(timeout_seconds)
        self._clock = clock
        self.task_id = str(task_id or "")
        #: low 级别是否也挂起（默认只留痕：low 的副作用可回滚）
        self.suspend_low = bool(suspend_low)
        #: low 级别是否也写审计（默认不写，避免噪声）
        self.audit_low = bool(audit_low)
        self._requests: dict[str, InterceptRequest] = {}
        self._events: dict[str, threading.Event] = {}
        self._memory: dict[tuple[str, str], dict[str, Any]] = {}
        self._lock = threading.RLock()

    # ------------------------------------------------------------------ 时间
    def now(self) -> float:
        return float(self._clock()) if self._clock is not None else time.time()

    def _at(self, now: float | None) -> float:
        return self.now() if now is None else float(now)

    # ------------------------------------------------------------------ 记忆
    def pattern_of(self, tool: str, verdict: Verdict, args: Mapping[str, Any] | None = None) -> str:
        """"同类动作"的键：同一工具 + 同一类风险点。"""
        args = args or {}
        if verdict.danger == SAFE:
            return f"{tool}:safe"
        primary = verdict.primary
        if primary is not None and primary.code.startswith("http."):
            return f"{tool}:{method_of(args)}"
        code = primary.code if primary is not None else verdict.danger
        return f"{tool}:{code}"

    def is_remembered(
        self,
        tool: str,
        args: Mapping[str, Any] | None = None,
        target: str = "",
        *,
        task_id: str | None = None,
    ) -> bool:
        verdict = self.classifier.classify(tool, args or {}, target)
        pattern = self.pattern_of(tool, verdict, args or {})
        key = (self.task_id if task_id is None else task_id, pattern)
        with self._lock:
            return key in self._memory

    def remembered_patterns(self, task_id: str | None = None) -> list[str]:
        scope = self.task_id if task_id is None else task_id
        with self._lock:
            return sorted(pattern for (tid, pattern) in self._memory if tid == scope)

    def remember(
        self,
        request_id: str,
        actor: str,
        *,
        reason: str = "",
        now: float | None = None,
    ) -> str:
        """记住"本任务内同类不再询问"，返回 pattern。需先有该请求（已批准）。"""
        actor = self._require_actor(actor)
        with self._lock:
            request = self._get_locked(request_id)
            if not request.approved:
                raise InvalidDecision(
                    f"只有已批准的请求才能记住：{request_id} 当前 {request.state}"
                )
            key = (request.task_id, request.pattern)
            self._memory[key] = {"actor": actor, "request_id": request.id, "at": self._at(now)}
        self.audit.append(
            action="remember",
            actor=actor,
            request_id=request.id,
            task_id=request.task_id,
            tool=request.tool,
            target=request.target,
            result=STATE_APPROVED,
            reason=reason or f"本任务内同类不再询问（{request.pattern}）",
            at=self._at(now),
            args_before=request.effective_args(),
            evidence=request.evidence,
        )
        return request.pattern

    def forget(
        self,
        pattern_or_request: str,
        actor: str,
        *,
        reason: str = "",
        now: float | None = None,
    ) -> bool:
        """撤销记忆（撤销也审计）。传 request_id 或 pattern 都行。"""
        actor = self._require_actor(actor)
        with self._lock:
            scope = self.task_id
            pattern = pattern_or_request
            request = self._requests.get(pattern_or_request)
            if request is not None:
                pattern = request.pattern
                scope = request.task_id
            removed = self._memory.pop((scope, pattern), None)
            task_for_audit = scope
        self.audit.append(
            action="forget",
            actor=actor,
            request_id=(request.id if request is not None else ""),
            task_id=task_for_audit,
            tool=(request.tool if request is not None else ""),
            target=(request.target if request is not None else ""),
            result=("revoked" if removed else "not_found"),
            reason=reason or f"撤销记忆 {pattern}",
            at=self._at(now),
        )
        return removed is not None

    # ------------------------------------------------------------------ 主入口
    def before_call(
        self,
        tool: str,
        args: Mapping[str, Any] | None = None,
        target: str = "",
        evidence_ids: Sequence[str] | None = None,
        *,
        task_id: str | None = None,
        now: float | None = None,
    ) -> GateOutcome:
        """危险动作执行前调用：安全放行；危险则建请求并**挂起**。"""
        args = dict(args or {})
        task = self.task_id if task_id is None else str(task_id or "")
        verdict = self.classifier.classify(tool, args, target)
        pattern = self.pattern_of(tool, verdict, args)

        if not verdict.suspended and not (self.suspend_low and verdict.danger != SAFE):
            if verdict.danger != SAFE and self.audit_low:
                self.audit.append(
                    action="suspend", actor="gate", task_id=task, tool=tool, target=target,
                    result="allowed", reason=impact_summary(verdict), at=self._at(now),
                    args_before=args,
                )
            decision = DECISION_ALLOWED if verdict.danger == SAFE else DECISION_ALLOWED_LOW
            return GateOutcome(
                allowed=True, decision=decision, tool=tool, args=args, target=target,
                verdict=verdict,
                note=("无风险" if verdict.danger == SAFE else impact_summary(verdict)),
            )

        with self._lock:
            remembered = self._memory.get((task, pattern))
        if remembered is not None:
            return GateOutcome(
                allowed=True, decision=DECISION_REMEMBERED, tool=tool, args=args,
                target=target, verdict=verdict,
                note=f"本任务内同类已批准（{pattern}，by {remembered.get('actor', '')}）",
            )

        created = self._at(now)
        evidence = tuple(str(item) for item in (evidence_ids or ()))
        request = InterceptRequest(
            id=_new_request_id(),
            tool=str(tool or ""),
            args=args,
            target=str(target or ""),
            impact=impact_summary(verdict),
            evidence=evidence,
            created_at=created,
            deadline=created + self.timeout_seconds,
            state=STATE_PENDING,
            danger=verdict.danger,
            reasons=tuple(reason.to_dict() for reason in verdict.reasons),
            task_id=task,
            pattern=pattern,
        )
        with self._lock:
            self._requests[request.id] = request
            self._events[request.id] = threading.Event()
        self.audit.append(
            action="suspend",
            actor="gate",
            request_id=request.id,
            task_id=task,
            tool=request.tool,
            target=request.target,
            result=STATE_PENDING,
            reason=request.impact,
            at=created,
            args_before=args,
            duration_ms=0.0,
            evidence=evidence,
        )
        return GateOutcome(
            allowed=False, decision=DECISION_SUSPENDED, tool=request.tool, args=args,
            target=request.target, verdict=verdict, request=request, note=request.impact,
        )

    # ------------------------------------------------------------------ 决策
    def decide(
        self,
        request_id: str,
        action: str,
        actor: str,
        modified_args: Mapping[str, Any] | None = None,
        reason: str = "",
        *,
        now: float | None = None,
    ) -> InterceptRequest:
        """三选一：approve / modify（改参数后批准）/ reject。同步写审计。"""
        actor = self._require_actor(actor)
        normalized = _ACTION_ALIASES.get(str(action or "").strip().lower(), "")
        if not normalized:
            raise InvalidDecision(
                f"未知决策 {action!r}：只接受 approve / modify / reject"
            )
        if normalized == ACTION_MODIFY and modified_args is None:
            raise InvalidDecision("modify 必须给 modified_args（改了什么就执行什么）")
        if modified_args is not None and not isinstance(modified_args, Mapping):
            raise InvalidDecision("modified_args 必须是 dict")

        at = self._at(now)
        with self._lock:
            request = self._get_locked(request_id)
            if not request.pending:
                raise RequestClosed(
                    f"请求 {request_id} 已是 {request.state}（{request.decision}），不能重复决策"
                )
            before = dict(request.args)
            after: dict[str, Any] | None = None
            if normalized == ACTION_MODIFY:
                after = dict(modified_args or {})
                request.modified_args = after
                request.state = STATE_APPROVED
            elif normalized == ACTION_APPROVE:
                request.modified_args = None
                request.state = STATE_APPROVED
            else:
                request.state = STATE_REJECTED
            request.decision = normalized
            request.actor = actor
            request.decided_at = at
            request.reason = str(reason or "")
            event = self._events.get(request.id)
            diff = diff_args(before, after) if after is not None else {}
            duration = max(0.0, at - request.created_at) * 1000.0
            snapshot = request
        if event is not None:
            event.set()
        self.audit.append(
            action=normalized,
            actor=actor,
            request_id=snapshot.id,
            task_id=snapshot.task_id,
            tool=snapshot.tool,
            target=snapshot.target,
            result=snapshot.state,
            reason=snapshot.reason,
            at=at,
            diff=diff,
            args_before=before,
            args_after=(after if after is not None else before),
            duration_ms=duration,
            evidence=snapshot.evidence,
        )
        return snapshot

    def resume(self, request_id: str) -> GateOutcome:
        """取决策结果：批准 → 放行（带最终参数）；拒绝/超时 → 仍不放行。"""
        with self._lock:
            request = self._get_locked(request_id)
            if request.pending:
                return GateOutcome(
                    allowed=False, decision=DECISION_SUSPENDED, tool=request.tool,
                    args=request.effective_args(), target=request.target,
                    request=request, note="仍在等待人工决策",
                )
            effective = request.effective_args()
            state = request.state
            decision = request.decision
            note = request.reason
            tool, target = request.tool, request.target
        return GateOutcome(
            allowed=(state == STATE_APPROVED),
            decision=(DECISION_ALLOWED if state == STATE_APPROVED else decision),
            tool=tool, args=effective, target=target, request=request, note=note,
        )

    def wait(
        self,
        request_id: str,
        timeout: float | None = None,
        *,
        now: float | None = None,
    ) -> InterceptRequest:
        """等人工决策；超时（到达 deadline）则按拒绝处理并记录。

        真实等待上限由调用方给（编排器给 30 分钟）；单测传 0.01~0.05 即可。
        只要还没到 deadline，返回时仍是 pending —— 调用方可以再 wait 一次。
        """
        with self._lock:
            request = self._get_locked(request_id)
            event = self._events.get(request.id)
            if request.pending and event is None:
                event = threading.Event()
                self._events[request.id] = event
        if request.pending and event is not None:
            limit = self.timeout_seconds if timeout is None else max(0.0, float(timeout))
            event.wait(limit)
        at = self._at(now)
        with self._lock:
            request = self._get_locked(request_id)
            if request.pending and request.expired(at):
                self._expire_locked(request, at)
        return request

    def timeout_sweep(self, now: float | None = None) -> list[InterceptRequest]:
        """把所有过了 deadline 的挂起请求按拒绝处理（定时器/接口都可调）。"""
        at = self._at(now)
        expired: list[InterceptRequest] = []
        with self._lock:
            targets = [req for req in self._requests.values() if req.expired(at)]
            for request in targets:
                self._expire_locked(request, at)
                expired.append(request)
        return expired

    def _expire_locked(self, request: InterceptRequest, at: float) -> InterceptRequest:
        """超时按拒绝处理：state=rejected，decision=timeout，审计 action=timeout。"""
        request.state = STATE_REJECTED
        request.decision = ACTION_TIMEOUT
        request.actor = "system:timeout"
        request.decided_at = at
        request.reason = (
            request.reason
            or f"审批超时（{self.timeout_seconds:.0f}s 内无决策），按拒绝处理"
        )
        event = self._events.get(request.id)
        duration = max(0.0, at - request.created_at) * 1000.0
        snapshot = request
        if event is not None:
            event.set()
        self.audit.append(
            action=ACTION_TIMEOUT,
            actor="system:timeout",
            request_id=snapshot.id,
            task_id=snapshot.task_id,
            tool=snapshot.tool,
            target=snapshot.target,
            result=STATE_REJECTED,
            reason=snapshot.reason,
            at=at,
            args_before=snapshot.args,
            args_after=snapshot.effective_args(),
            duration_ms=duration,
            evidence=snapshot.evidence,
        )
        return snapshot

    # ------------------------------------------------------------------ 查询
    def get(self, request_id: str) -> InterceptRequest:
        with self._lock:
            return self._get_locked(request_id)

    def pending_requests(self, task_id: str | None = None) -> list[InterceptRequest]:
        with self._lock:
            rows = [req for req in self._requests.values() if req.pending]
        if task_id is not None:
            rows = [req for req in rows if req.task_id == task_id]
        return sorted(rows, key=lambda req: req.created_at)

    def all_requests(self, task_id: str | None = None) -> list[InterceptRequest]:
        with self._lock:
            rows = list(self._requests.values())
        if task_id is not None:
            rows = [req for req in rows if req.task_id == task_id]
        return sorted(rows, key=lambda req: req.created_at)

    def history(self, **filters: Any) -> list[dict[str, Any]]:
        """审计查询透传（task/request/actor/时间窗）。"""
        return [record.to_dict() for record in self.audit.query(**filters)]

    def close(self) -> None:
        self.audit.close()

    # ------------------------------------------------------------------ 内部
    def _get_locked(self, request_id: str) -> InterceptRequest:
        request = self._requests.get(str(request_id or ""))
        if request is None:
            raise RequestNotFound(f"没有这个挂起请求：{request_id!r}")
        return request

    @staticmethod
    def _require_actor(actor: str) -> str:
        text = str(actor or "").strip()
        if not text:
            raise InvalidDecision("决策必须带 actor（审计要写清是谁批的）")
        return text


def install_gate(**kwargs: Any) -> InterceptGate:
    """构造一个默认闸门的便捷函数（编排器接线用）。"""
    return InterceptGate(**kwargs)


__all__ = [
    "ACTION_APPROVE",
    "ACTION_MODIFY",
    "ACTION_REJECT",
    "ACTION_TIMEOUT",
    "DECISION_ALLOWED",
    "DECISION_ALLOWED_LOW",
    "DECISION_REMEMBERED",
    "DECISION_SUSPENDED",
    "DEFAULT_TIMEOUT_SECONDS",
    "GateOutcome",
    "InterceptError",
    "InterceptGate",
    "InterceptRequest",
    "InvalidDecision",
    "RequestClosed",
    "RequestNotFound",
    "STATE_APPROVED",
    "STATE_PENDING",
    "STATE_REJECTED",
    "InMemoryAudit",
    "install_gate",
]
