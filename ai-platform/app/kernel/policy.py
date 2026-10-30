"""策略链（ADR-004 第 2~5 步）。

每条策略都是**可插拔、可关闭**的：
- 默认 ``enabled=False``，只观察不改行为（保证重构不改变现有行为）；
- 打开方式：``KERNEL_SCOPE_ENABLED=1`` 等环境变量，或测试里直接构造链。

四类策略与阶段对应：
- ScopePolicy     P1  Engagement 的 targets/exclusions
- ApprovalPolicy  P1  高风险原语挂起等审批
- BudgetPolicy    P1  请求/时间/token 三线
- EgressPolicy    P4  唯一出站口 + 白名单

注意：策略**只能**返回 Decision，不能执行工具，也不能改结果。
"""
from __future__ import annotations

import logging
import os

from app.kernel.types import Decision, Invocation

logger = logging.getLogger(__name__)


def _flag(name: str, default: str = "0") -> bool:
    return os.getenv(name, default).strip() in ("1", "true", "True", "yes")


class Policy:
    """策略基类：默认放行。

    ``fail_closed``：策略自身抛异常时，是"放行"还是"拒绝"。
    安全类策略（范围/审批）必须 fail-closed —— 否则一个策略 bug 会变成"治理全部失效"。
    """

    name = "base"
    env_flag = ""
    fail_closed = False

    @property
    def enabled(self) -> bool:
        return _flag(self.env_flag) if self.env_flag else False

    async def check(self, inv: Invocation) -> Decision:  # pragma: no cover - 抽象
        return Decision.allow()


class ScopePolicy(Policy):
    """范围/排除项检查（P1 实现，当前只记录目标）。"""

    name = "scope"
    env_flag = "KERNEL_SCOPE_ENABLED"
    fail_closed = True

    def __init__(self, allowed_targets: set[str] | None = None,
                 exclusions: set[str] | None = None) -> None:
        self.allowed_targets = {t.lower() for t in (allowed_targets or set())}
        self.exclusions = {t.lower() for t in (exclusions or set())}

    async def check(self, inv: Invocation) -> Decision:
        target = str((inv.effective_args or {}).get("url") or "").lower()
        if not target:
            return Decision.allow()
        if not self.enabled:
            return Decision.allow()
        for bad in self.exclusions:
            if bad and bad in target:
                return Decision.deny("scope.exclusion", f"目标命中排除项：{bad}")
        if self.allowed_targets and not any(t in target for t in self.allowed_targets):
            return Decision.deny("scope.not_allowed", "目标不在 Engagement 范围内")
        return Decision.allow()


class ApprovalPolicy(Policy):
    """高风险动作审批（P1）。

    打开前：全部放行（现有行为）。
    打开后：``spec.requires_approval`` 且未在 ``ctx.approved`` 里 → 挂起。
    """

    name = "approval"
    env_flag = "KERNEL_APPROVAL_ENABLED"
    fail_closed = True

    async def check(self, inv: Invocation) -> Decision:
        if not self.enabled:
            return Decision.allow()
        if not inv.spec.requires_approval:
            return Decision.allow()
        if inv.name in inv.ctx.approved:
            return Decision.allow()
        return Decision.defer(
            "approval.required",
            approval_id=f"{inv.ctx.task_id}:{inv.name}",
            reason=f"{inv.name} 属 {inv.spec.risk} 风险动作，需人工批准",
        )


class BudgetPolicy(Policy):
    """请求/时间/token 预算（P1）。打开前只计数。"""

    name = "budget"
    env_flag = "KERNEL_BUDGET_ENABLED"

    def __init__(self, max_calls: int = 0) -> None:
        self.max_calls = int(max_calls or 0)

    async def check(self, inv: Invocation) -> Decision:
        used = inv.ctx.bump("kernel.calls")
        if not self.enabled:
            return Decision.allow()
        if self.max_calls and used > self.max_calls:
            return Decision.deny("budget.calls", f"调用次数超限（{used}>{self.max_calls}）")
        return Decision.allow()


class EgressPolicy(Policy):
    """出站白名单（P4）。打开前只记录目标。"""

    name = "egress"
    env_flag = "KERNEL_EGRESS_ENABLED"

    async def check(self, inv: Invocation) -> Decision:
        target = str((inv.effective_args or {}).get("url") or "")
        if target and self.enabled:
            logger.info("kernel.egress target=%s tool=%s", target, inv.name)
        return Decision.allow()


DEFAULT_POLICIES: tuple[Policy, ...] = (
    ScopePolicy(),
    ApprovalPolicy(),
    BudgetPolicy(),
    EgressPolicy(),
)


def build_policy_chain(policies: list[Policy] | None = None) -> list[Policy]:
    """构造策略链。默认四件套；测试可传自定义链。"""
    return list(policies) if policies is not None else list(DEFAULT_POLICIES)
