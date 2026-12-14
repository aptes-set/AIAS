"""意图级人工干预（A4「人工干预补齐」· 对等 ARTEX ``intent_intervention.go``）。

**它补的是哪一层**

``asset_intercept``（资产级）回答"这批资产要不要碰"；本模块回答"**这个意图还要不要
继续跑**"。一次任务里同一个意图（例如"打 login 接口的弱口令"）会反复重试，几十次
失败之后仍然被调度器捡起来——既烧预算，又把同一堵墙撞到天亮。ARTEX 的
``intent_intervention.go``（``validWorkerMessageRequestID`` / ``sendWorkerMessage``，
146 行）就是"人向正在跑的任务定向插话"的那一层；本仓把它落成**策略对象**：

    IntentRule(intent_id | intent_kind, action, reason, max_attempts=None)
    IntentInterventionPolicy.before_attempt(intent) -> Decision
    IntentInterventionPolicy.after_attempt(intent, outcome)   # done | failed | blocked

四个动作：

    stop          不再执行（``kind='deny'``，并且是**粘性**的：规则撤了也不自动复活，
                  要恢复必须显式下 ``allow_retry``）
    pause         返回等待（``kind='wait'``），**不消耗预算**——``before_attempt``
                  一个计数都不改，计数只在 ``after_attempt`` 里发生
    force_report  强制造收（``kind='report'``）：本意图进入报告阶段，
                  ``after_attempt`` 不再累加失败次数
    allow_retry   允许重试（同时清掉之前的粘性 stop）

``max_attempts`` 是**同一口径**的失败上限：``before_attempt`` 在失败次数触顶时按
``stop`` 处理（直接拒），``after_attempt`` 在累计失败触顶时把该意图标成已停。两边
都读 :meth:`IntentInterventionPolicy.limit_for`，不存在两套数法。

**与既有闸门的关系**

本模块同样**不替换** :mod:`app.intercept.intercept_gate`，也不碰
``app.runtime.exploration`` 的 8 状态机（状态迁移仍归 ``ExplorationGraph``）。
它是 ``ApprovalPolicy.check`` 之前的一层筛选：

- ``stop`` → 直接拒（不挂起、不打扰人）；
- ``pause`` → 交给既有 gate 挂起等人（``handoff`` → ``InterceptGate.before_call``）；
- ``KERNEL_APPROVAL_ENABLED=0``：``stop`` 仍生效（安全默认），``pause`` 退化为放行
  并标 ``degraded=True`` —— 口径与 :class:`app.kernel.policy.ApprovalPolicy` 一致
  （单一真源：:func:`app.intercept.asset_intercept.approval_gate_enabled`）。

**复用而不是复制**：``Decision`` 词表、降级口径、规则维审计动作常量都在
:mod:`app.intercept.asset_intercept` 里定义（同一份前置层，避免两套方言），
本模块只在其上追加 ``wait`` / ``report`` 两个 kind。

**审计**：规则的新增 / 删除 / 命中都写 append-only 的
:class:`app.intercept.intercept_audit.InterceptAudit`，rule id 放 ``request_id`` 列，
规则快照放 ``diff['rule']``。
"""
from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, replace
from typing import Any, Callable, Iterable, Mapping

from app.intercept.asset_intercept import (
    AUDIT_RULE_ADD,
    AUDIT_RULE_HIT,
    AUDIT_RULE_REMOVE,
    DECISION_ALLOW,
    DECISION_DENY,
    DECISION_SUSPEND,
    Decision,
    approval_gate_enabled,
)
from app.intercept.intercept_audit import (
    InterceptAudit,
    make_audit,
)

# --------------------------------------------------------------------- 常量
ACTION_STOP = "stop"
ACTION_PAUSE = "pause"
ACTION_FORCE_REPORT = "force_report"
ACTION_ALLOW_RETRY = "allow_retry"
ACTIONS: tuple[str, ...] = (
    ACTION_STOP,
    ACTION_PAUSE,
    ACTION_FORCE_REPORT,
    ACTION_ALLOW_RETRY,
)

OUTCOME_DONE = "done"
OUTCOME_FAILED = "failed"
OUTCOME_BLOCKED = "blocked"
OUTCOMES: tuple[str, ...] = (OUTCOME_DONE, OUTCOME_FAILED, OUTCOME_BLOCKED)

#: 本模块在共用词表上追加的两个 kind。
DECISION_WAIT = "wait"
DECISION_REPORT = "report"
DECISION_KINDS: tuple[str, ...] = (
    DECISION_ALLOW,
    DECISION_DENY,
    DECISION_WAIT,
    DECISION_REPORT,
    DECISION_SUSPEND,
)

#: 具体度：点名某个意图 > 点名一类意图。
SCOPE_INTENT = "intent"
SCOPE_INTENT_KIND = "intent_kind"
SCOPE_SPECIFICITY: dict[str, int] = {SCOPE_INTENT: 2, SCOPE_INTENT_KIND: 1}

DEFAULT_ACTOR_INTENT = "policy:intent_intervention"

#: 读"意图种类"时尝试的字段（对象属性 / 映射键 / payload 键）。
_KIND_KEYS: tuple[str, ...] = ("intent_kind", "kind", "type", "strategy", "category")
#: ``exploration.NodeKind.INTENT`` 的字符串值：这是"节点类别"，不是意图种类。
_NODE_KIND_NOISE = "intent"


class IntentRuleError(ValueError):
    """规则不合法（action / intent_id / max_attempts 写错）——报错，不猜。"""


def _as_text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _new_rule_id() -> str:
    return f"inr-{uuid.uuid4().hex[:10]}"


def intent_key(intent: Any) -> str:
    """意图的稳定键。

    接受 ``exploration.GraphNode``（``.id``）、``{"intent_id": ...}`` 映射、
    纯字符串/整数 id。取不到就返回 ``""``（空意图 = 不吃任何"点名意图"的规则，
    只剩"按种类"规则能命中）。
    """
    if isinstance(intent, (str, int)) and not isinstance(intent, bool):
        return _as_text(intent)
    if isinstance(intent, Mapping):
        for key in ("intent_id", "id", "key"):
            text = _as_text(intent.get(key))
            if text:
                return text
        return ""
    for key in ("intent_id", "id"):
        try:
            text = _as_text(getattr(intent, key, None))
        except Exception:  # pragma: no cover - 属性异常当作没有
            text = ""
        if text:
            return text
    return ""


def intent_kind(intent: Any) -> str:
    """意图的种类（``intent_kind`` / ``kind`` / payload 里的同名字段）。

    显式跳过 ``exploration.NodeKind.INTENT``（值是 ``"intent"``）：那是节点类别，
    把它当意图种类会让"按种类"规则命中所有意图。
    """
    def pick(container: Mapping[str, Any]) -> str:
        for key in _KIND_KEYS:
            text = _as_text(container.get(key)).lower()
            if text and text != _NODE_KIND_NOISE:
                return text
        return ""

    if isinstance(intent, Mapping):
        found = pick(intent)
        if found:
            return found
        payload = intent.get("payload")
        return pick(payload) if isinstance(payload, Mapping) else ""

    found = ""
    for key in _KIND_KEYS:
        try:
            value = getattr(intent, key, None)
        except Exception:  # pragma: no cover
            value = None
        text = _as_text(getattr(value, "value", value)).lower()
        if text and text != _NODE_KIND_NOISE:
            found = text
            break
    if found:
        return found
    try:
        payload = getattr(intent, "payload", None)
    except Exception:  # pragma: no cover
        payload = None
    return pick(payload) if isinstance(payload, Mapping) else ""


# --------------------------------------------------------------------- 规则
@dataclass(frozen=True)
class IntentRule:
    """一条意图级规则：对"某个意图 / 某类意图"下策略。

    ``intent_id`` 与 ``intent_kind`` 至少给一个（两个都给 = 点名意图优先，种类作废；
    构造时只校验"至少一个"，匹配时按具体度排序）。
    """

    intent_id: str = ""
    action: str = ""
    reason: str = ""
    max_attempts: int | None = None
    intent_kind: str = ""
    id: str = ""
    created_at: float = 0.0
    enabled: bool = True

    def __post_init__(self) -> None:
        action = _as_text(self.action).lower()
        if action not in ACTIONS:
            raise IntentRuleError(f"未知 action {self.action!r}，合法值 {ACTIONS}")
        if not _as_text(self.intent_id) and not _as_text(self.intent_kind):
            raise IntentRuleError("intent_id 与 intent_kind 至少给一个（否则规则没有对象）")
        if self.max_attempts is not None:
            try:
                limit = int(self.max_attempts)
            except (TypeError, ValueError):
                raise IntentRuleError(
                    f"max_attempts 必须是正整数，收到 {self.max_attempts!r}"
                )
            if limit <= 0:
                raise IntentRuleError(f"max_attempts 必须 > 0，收到 {limit}")

    @property
    def scope(self) -> str:
        return SCOPE_INTENT if _as_text(self.intent_id) else SCOPE_INTENT_KIND

    @property
    def specificity(self) -> int:
        return SCOPE_SPECIFICITY[self.scope]

    @property
    def effective_action(self) -> str:
        return _as_text(self.action).lower()

    @property
    def limit(self) -> int | None:
        return None if self.max_attempts is None else int(self.max_attempts)

    def matches(self, key: str, kind: str) -> bool:
        """点名意图就只认 id；按种类就只认种类（不回退，避免"顺手命中"）。"""
        if self.scope == SCOPE_INTENT:
            return bool(key) and _as_text(self.intent_id) == key
        return bool(kind) and _as_text(self.intent_kind).lower() == kind

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "intent_id": _as_text(self.intent_id),
            "intent_kind": _as_text(self.intent_kind).lower(),
            "action": self.effective_action,
            "reason": self.reason,
            "max_attempts": self.limit,
            "enabled": bool(self.enabled),
            "created_at": self.created_at,
        }


@dataclass(frozen=True)
class AttemptOutcome:
    """一次 ``after_attempt`` 的结果（计数 + 是否触顶 + 是否计入失败）。"""

    intent: str
    outcome: str
    attempts: int = 0
    failures: int = 0
    counted_failure: bool = False
    stopped: bool = False
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "intent": self.intent,
            "outcome": self.outcome,
            "attempts": self.attempts,
            "failures": self.failures,
            "counted_failure": self.counted_failure,
            "stopped": self.stopped,
            "reason": self.reason,
        }


# --------------------------------------------------------------------- 策略
class IntentInterventionPolicy:
    """意图级规则表 + 尝试计数 + 判定 + 审计（时钟可注入）。"""

    name = "intent_intervention"

    def __init__(
        self,
        *,
        audit: InterceptAudit | None = None,
        gate: Any = None,
        clock: Callable[[], float] | None = None,
        task_id: str = "",
        actor: str = DEFAULT_ACTOR_INTENT,
        approval_enabled: bool | None = None,
        default_max_attempts: int | None = None,
    ) -> None:
        self.audit: InterceptAudit = audit if audit is not None else make_audit(None)
        self._gate = gate
        self._clock = clock
        self.task_id = _as_text(task_id)
        self.actor = _as_text(actor) or DEFAULT_ACTOR_INTENT
        #: ``None`` = 每次判定现读环境变量（单一真源 approval_gate_enabled）
        self._approval_enabled = approval_enabled
        #: 没有规则给 ``max_attempts`` 时用的兜底上限（``None`` = 不设上限）
        self.default_max_attempts = (
            None if default_max_attempts is None else int(default_max_attempts)
        )
        self._rules: dict[str, IntentRule] = {}
        self._seq: dict[str, int] = {}
        self._seq_no = 0
        self._attempts: dict[str, int] = {}
        self._failures: dict[str, int] = {}
        #: 粘性 stop：命中过 stop / 触顶后留下，撤规则也不自动复活
        self._stopped: dict[str, str] = {}
        #: 已进入报告阶段的意图（force_report 命中后置位）
        self._reporting: set[str] = set()
        self._lock = threading.RLock()

    # ------------------------------------------------------------------ 时间
    def now(self) -> float:
        return float(self._clock()) if self._clock is not None else time.time()

    def _at(self, now: float | None) -> float:
        return self.now() if now is None else float(now)

    def _approval_on(self, explicit: bool | None) -> bool:
        if explicit is not None:
            return bool(explicit)
        if self._approval_enabled is not None:
            return bool(self._approval_enabled)
        return approval_gate_enabled()

    @property
    def gate(self):
        """既有 :class:`InterceptGate`：注入优先，否则进程级单例（懒建）。"""
        if self._gate is not None:
            return self._gate
        from app.kernel.policy import get_intercept_gate

        return get_intercept_gate()

    # ------------------------------------------------------------------ 规则
    def add_rule(
        self,
        rule: IntentRule,
        *,
        actor: str | None = None,
        now: float | None = None,
    ) -> IntentRule:
        """登记一条规则（补 id / created_at），并写一条 ``rule_add`` 审计。"""
        stamp = self._at(now)
        prepared = rule
        if not _as_text(prepared.id):
            prepared = replace(prepared, id=_new_rule_id())
        if not prepared.created_at:
            prepared = replace(prepared, created_at=stamp)
        with self._lock:
            self._rules[prepared.id] = prepared
            self._seq_no += 1
            self._seq[prepared.id] = self._seq_no
        self._audit_rule(
            AUDIT_RULE_ADD,
            rule_id=prepared.id,
            payload=prepared.to_dict(),
            result="added",
            actor=actor,
            reason=prepared.reason or f"新增意图级规则 {prepared.id}",
            now=stamp,
        )
        return prepared

    def remove_rule(
        self,
        rule_id: str,
        *,
        actor: str | None = None,
        now: float | None = None,
        reason: str = "",
    ) -> bool:
        """删一条规则（删除也审计；没找到同样留 ``not_found``）。"""
        key = _as_text(rule_id)
        with self._lock:
            rule = self._rules.pop(key, None)
            self._seq.pop(key, None)
        self._audit_rule(
            AUDIT_RULE_REMOVE,
            rule_id=key,
            payload=(rule.to_dict() if rule is not None else {"id": key}),
            result=("removed" if rule is not None else "not_found"),
            actor=actor,
            reason=reason or (f"删除意图级规则 {key}" if rule is not None
                              else f"删除不存在的规则 {key}"),
            now=now,
        )
        return rule is not None

    def list_rules(self) -> list[IntentRule]:
        """列规则：点名意图在前，同具体度最新的在前。"""
        with self._lock:
            rows = list(self._rules.values())
            seq = dict(self._seq)
        return sorted(
            rows,
            key=lambda rule: (rule.specificity, float(rule.created_at or 0.0),
                              int(seq.get(rule.id, 0))),
            reverse=True,
        )

    def get_rule(self, rule_id: str) -> IntentRule | None:
        with self._lock:
            return self._rules.get(_as_text(rule_id))

    def match(self, intent: Any) -> IntentRule | None:
        """命中的规则（点名意图 > 按种类；同级取最新）。"""
        key, kind = intent_key(intent), intent_kind(intent)
        with self._lock:
            rows = list(self._rules.values())
            seq = dict(self._seq)
        alive = [rule for rule in rows if rule.enabled and rule.matches(key, kind)]
        if not alive:
            return None
        return max(
            alive,
            key=lambda rule: (rule.specificity, float(rule.created_at or 0.0),
                              int(seq.get(rule.id, 0))),
        )

    def limit_for(self, intent: Any) -> int | None:
        """失败上限（``before_attempt`` 与 ``after_attempt`` 共用的唯一口径）。"""
        rule = self.match(intent)
        if rule is not None and rule.limit is not None:
            return rule.limit
        return self.default_max_attempts

    # ------------------------------------------------------------------ 计数
    def counters(self, intent: Any) -> tuple[int, int]:
        """``(attempts, failures)`` —— 只由 ``after_attempt`` 推进。"""
        key = intent_key(intent)
        with self._lock:
            return (self._attempts.get(key, 0), self._failures.get(key, 0))

    def attempts(self, intent: Any) -> int:
        return self.counters(intent)[0]

    def failures(self, intent: Any) -> int:
        return self.counters(intent)[1]

    def is_stopped(self, intent: Any) -> bool:
        """该意图当前是否处于 stop（规则命中留下的粘性态或触顶）。"""
        key = intent_key(intent)
        with self._lock:
            if key in self._stopped:
                return True
        rule = self.match(intent)
        return rule is not None and rule.effective_action == ACTION_STOP

    def in_report(self, intent: Any) -> bool:
        key = intent_key(intent)
        with self._lock:
            return key in self._reporting

    def reset(self, intent: Any) -> None:
        """清空该意图的计数与粘性态（运维"重来一次"，不动规则表）。"""
        key = intent_key(intent)
        with self._lock:
            self._attempts.pop(key, None)
            self._failures.pop(key, None)
            self._stopped.pop(key, None)
            self._reporting.discard(key)

    # ------------------------------------------------------------------ 尝试前
    def before_attempt(
        self,
        intent: Any,
        *,
        actor: str | None = None,
        approval_enabled: bool | None = None,
        now: float | None = None,
    ) -> Decision:
        """执行前判定：``deny`` 不执行 / ``wait`` 等待 / ``report`` 造收 / ``allow`` 继续。

        **不消耗预算**：本方法一个计数都不改（``attempts`` / ``failures`` 只在
        ``after_attempt`` 里推进），所以 ``pause`` 反复问都不会把预算耗掉。
        """
        at = self._at(now)
        key, kind = intent_key(intent), intent_kind(intent)
        rule = self.match(intent)
        approval_on = self._approval_on(approval_enabled)
        _, failures = self.counters(intent)
        limit = self.limit_for(intent)

        # 1) 失败上限：与 after_attempt 同一个 limit_for，触顶按 stop 处理。
        if limit is not None and failures >= limit:
            reason = (
                f"意图 {key or '（未命名）'} 已失败 {failures} 次（上限 {limit}），"
                f"按 stop 处理，不再执行"
            )
            return self._hit(
                rule,
                key=key,
                kind=DECISION_DENY,
                action=(rule.effective_action if rule is not None else ACTION_STOP),
                scope=(rule.scope if rule is not None else ""),
                reason=reason,
                actor=actor,
                now=at,
                extra={"auto_stop": True, "failures": failures, "limit": limit},
            )

        # 2) 粘性 stop：stop 规则留下的态；只有 allow_retry 能解除。
        with self._lock:
            sticky = self._stopped.get(key)
        if sticky is not None and not (
            rule is not None and rule.effective_action == ACTION_ALLOW_RETRY
        ):
            if rule is None or not rule.reason:
                stuck_reason = sticky
            else:
                stuck_reason = f"{sticky}；规则 {rule.id}：{rule.reason}"
            return self._hit(
                rule,
                key=key,
                kind=DECISION_DENY,
                action=(rule.effective_action if rule is not None else ACTION_STOP),
                scope=(rule.scope if rule is not None else ""),
                reason=stuck_reason,
                actor=actor,
                now=at,
                extra={"sticky_stop": True},
            )

        # 3) 没有规则：常规重试。
        if rule is None:
            return Decision(
                kind=DECISION_ALLOW,
                reason=f"意图 {key or '（未命名）'} 无干预规则，按常规重试",
                target=key,
                policy=self.name,
            )

        # 4) 按规则动作。
        if rule.effective_action == ACTION_STOP:
            reason = rule.reason or f"规则 {rule.id} 要求停止意图 {key or kind}"
            with self._lock:
                self._stopped[key] = reason
            return self._hit(
                rule, key=key, kind=DECISION_DENY, action=ACTION_STOP,
                scope=rule.scope, reason=reason, actor=actor, now=at,
                extra={"stop": True},
            )

        if rule.effective_action == ACTION_PAUSE:
            reason = rule.reason or f"规则 {rule.id} 要求暂停意图 {key or kind}，等待人工"
            degraded = not approval_on
            if degraded:
                reason += "（KERNEL_APPROVAL_ENABLED=0：pause 退化为放行）"
            else:
                reason += "（交给既有 intercept_gate 挂起，等人决策）"
            return self._hit(
                rule,
                key=key,
                kind=(DECISION_ALLOW if degraded else DECISION_WAIT),
                action=ACTION_PAUSE,
                scope=rule.scope,
                reason=reason,
                actor=actor,
                now=at,
                extra={"degraded": degraded},
                degraded=degraded,
            )

        if rule.effective_action == ACTION_FORCE_REPORT:
            reason = rule.reason or f"规则 {rule.id} 强制造收意图 {key or kind}"
            degraded = not approval_on
            with self._lock:
                self._reporting.add(key)
            if degraded:
                reason += "（KERNEL_APPROVAL_ENABLED=0：造收也退化为放行，仅留痕）"
            return self._hit(
                rule,
                key=key,
                kind=(DECISION_ALLOW if degraded else DECISION_REPORT),
                action=ACTION_FORCE_REPORT,
                scope=rule.scope,
                reason=reason,
                actor=actor,
                now=at,
                extra={"degraded": degraded},
                degraded=degraded,
            )

        # 5) allow_retry：允许继续，并解除之前的粘性 stop。
        with self._lock:
            self._stopped.pop(key, None)
        reason = rule.reason or f"规则 {rule.id} 允许意图 {key or kind} 继续重试"
        return self._hit(
            rule, key=key, kind=DECISION_ALLOW, action=ACTION_ALLOW_RETRY,
            scope=rule.scope, reason=reason, actor=actor, now=at,
        )

    # ------------------------------------------------------------------ 尝试后
    def after_attempt(
        self,
        intent: Any,
        outcome: str,
        *,
        actor: str | None = None,
        now: float | None = None,
    ) -> AttemptOutcome:
        """累计次数：``done`` / ``failed`` / ``blocked``；失败触顶自动 stop。

        ``force_report`` 生效期间不累加失败次数（本意图已进入报告阶段，失败不再
        算"还要重试"的证据）。
        """
        at = self._at(now)
        key, kind = intent_key(intent), intent_kind(intent)
        action = _as_text(outcome).lower()
        if action not in OUTCOMES:
            raise IntentRuleError(f"未知 outcome {outcome!r}，合法值 {OUTCOMES}")

        rule = self.match(intent)
        limit = self.limit_for(intent)

        with self._lock:
            self._attempts[key] = self._attempts.get(key, 0) + 1
            reporting = key in self._reporting
            counted = action == OUTCOME_FAILED and not reporting
            if counted:
                self._failures[key] = self._failures.get(key, 0) + 1
            attempts = self._attempts[key]
            failures = self._failures.get(key, 0)
            if action == OUTCOME_DONE:
                self._reporting.discard(key)
                self._stopped.pop(key, None)

        stopped = False
        reason = ""
        if (
            action != OUTCOME_DONE
            and not reporting
            and limit is not None
            and failures >= limit
        ):
            reason = (
                f"意图 {key or '（未命名）'} 累计失败 {failures} 次，达到上限 {limit}，"
                f"自动 stop"
            )
            with self._lock:
                self._stopped[key] = reason
            stopped = True
            self._audit_hit(
                rule,
                key=key,
                decision_kind=DECISION_DENY,
                action=(rule.effective_action if rule is not None else ACTION_STOP),
                scope=(rule.scope if rule is not None else ""),
                reason=reason,
                actor=actor,
                now=at,
                extra={"outcome": action, "attempts": attempts, "failures": failures,
                       "limit": limit, "auto_stop": True},
            )

        return AttemptOutcome(
            intent=key,
            outcome=action,
            attempts=attempts,
            failures=failures,
            counted_failure=counted,
            stopped=stopped,
            reason=reason,
        )

    # ------------------------------------------------------------------ 交接
    def handoff(
        self,
        decision: Decision,
        tool: str,
        args: Mapping[str, Any] | None = None,
        target: str = "",
        *,
        task_id: str | None = None,
        evidence_ids: Iterable[str] | None = None,
        now: float | None = None,
    ):
        """``wait`` 命中 → 交给**既有** ``InterceptGate.before_call`` 挂起。

        其余 kind 返回 ``None``：``deny`` 不挂起（不打扰人）、``allow`` / ``report``
        不需要审批。挂起对象与超时仍归 gate。
        """
        if decision.kind != DECISION_WAIT:
            return None
        return self.gate.before_call(
            tool,
            dict(args or {}),
            target or decision.target,
            evidence_ids=list(evidence_ids or ()),
            task_id=(self.task_id if task_id is None else task_id),
            now=now,
        )

    # ------------------------------------------------------------------ 审计
    def _audit_rule(
        self,
        action: str,
        *,
        rule_id: str,
        payload: Mapping[str, Any],
        result: str,
        actor: str | None = None,
        reason: str = "",
        now: float | None = None,
    ) -> None:
        self.audit.append(
            action=action,
            actor=_as_text(actor) or self.actor,
            request_id=rule_id,
            task_id=self.task_id,
            result=result,
            reason=reason,
            at=self._at(now),
            diff={"rule": dict(payload)},
        )

    def _hit(
        self,
        rule: IntentRule | None,
        *,
        key: str,
        kind: str,
        action: str,
        scope: str,
        reason: str,
        actor: str | None,
        now: float,
        extra: Mapping[str, Any] | None = None,
        degraded: bool = False,
    ) -> Decision:
        self._audit_hit(
            rule,
            key=key,
            decision_kind=kind,
            action=action,
            scope=scope,
            reason=reason,
            actor=actor,
            now=now,
            extra=extra,
            degraded=degraded,
        )
        return Decision(
            kind=kind,
            reason=reason,
            rule_id=(rule.id if rule is not None else ""),
            action=action,
            scope=scope,
            target=key,
            policy=self.name,
            degraded=degraded,
        )

    def _audit_hit(
        self,
        rule: IntentRule | None,
        *,
        key: str,
        decision_kind: str,
        action: str,
        scope: str,
        reason: str,
        actor: str | None,
        now: float,
        extra: Mapping[str, Any] | None = None,
        degraded: bool = False,
    ) -> None:
        body = {
            "intent": key,
            "kind": decision_kind,
            "action": action,
            "scope": scope,
            "degraded": bool(degraded),
        }
        body.update(dict(extra or {}))
        self.audit.append(
            action=AUDIT_RULE_HIT,
            actor=_as_text(actor) or self.actor,
            request_id=(rule.id if rule is not None else ""),
            task_id=self.task_id,
            target=key,
            result=decision_kind,
            reason=reason,
            at=now,
            diff=({"rule": rule.to_dict()} if rule is not None else {}),
            args_before=body,
        )

    # ------------------------------------------------------------------ 查询
    def history(self, **filters: Any) -> list[dict[str, Any]]:
        """审计查询透传（与 gate.history 同一形状）。"""
        return [record.to_dict() for record in self.audit.query(**filters)]

    def close(self) -> None:
        self.audit.close()


def install_intent_intervention(**kwargs: Any) -> IntentInterventionPolicy:
    """构造默认意图级策略（编排器/测试接线用）。"""
    return IntentInterventionPolicy(**kwargs)


__all__ = [
    "ACTION_ALLOW_RETRY",
    "ACTION_FORCE_REPORT",
    "ACTION_PAUSE",
    "ACTION_STOP",
    "ACTIONS",
    "AttemptOutcome",
    "DECISION_KINDS",
    "DECISION_REPORT",
    "DECISION_WAIT",
    "IntentInterventionPolicy",
    "IntentRule",
    "IntentRuleError",
    "OUTCOMES",
    "OUTCOME_BLOCKED",
    "OUTCOME_DONE",
    "OUTCOME_FAILED",
    "SCOPE_INTENT",
    "SCOPE_INTENT_KIND",
    "SCOPE_SPECIFICITY",
    "install_intent_intervention",
    "intent_key",
    "intent_kind",
]
