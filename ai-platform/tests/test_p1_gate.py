"""P1 Step 3：范围策略 + 审批挂起（ADR-004 / 审计 A0-4、A2-7）。

两条硬约束（都对着现行内核 app/kernel/policy.py）：
1. 挂了交战但范围校验器缺失/不可用/抛异常 → **拒绝**（fail-closed），不是放行；
2. 高风险工具在需要审批时 → 返回 `pending_approval`，且 handler **不被执行**。

P10 迁移：原第 3 条（ExploitAgent 拿到挂起结果后不把 pending_approval 写进 fact 喂 LLM）
断言的是已删除的旧栈 ExploitAgent；现行 planner 遇到 pending_approval 只会发
`approval_required` 事件并等在审批中心，不再把门禁结果当观测回填 —— 该能力已并入
P12 运行时，两条旧用例随之移除。
"""
from __future__ import annotations

import pytest

from app.kernel.invoke import invoke_tool
from app.kernel.policy import ApprovalPolicy, ScopePolicy
from app.kernel.registry import register
from app.kernel.types import InvocationContext, ToolSpec

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def _isolate():
    """每个用例前后恢复注册表/策略链，避免测试之间互相污染。"""
    from app.kernel import registry
    from app.kernel.invoke import set_policies

    snapshot = dict(registry.all_specs())
    yield
    registry.clear()
    for spec in snapshot.values():
        registry.register(spec)
    set_policies(None)


# ---------------------------------------------------------------- 范围策略

async def _handler(args):
    return {"ok": True, "args": args}


async def test_scope_allows_when_no_engagement(monkeypatch):
    monkeypatch.setenv("KERNEL_SCOPE_ENABLED", "1")
    register(ToolSpec("_p_scope_ok", _handler))
    ctx = InvocationContext(user_id=1)
    out = await invoke_tool("_p_scope_ok", {"url": "https://x.test"},
                            ctx, policies=[ScopePolicy()])
    assert out["ok"] is True


async def test_scope_denies_when_engagement_but_no_checker(monkeypatch):
    """A2-7：挂了交战却没有校验器 → 拒绝，绝不能默默放行。"""
    monkeypatch.setenv("KERNEL_SCOPE_ENABLED", "1")
    register(ToolSpec("_p_scope_nochk", _handler))
    ctx = InvocationContext(user_id=1, extra={"engagement_id": 12})
    out = await invoke_tool("_p_scope_nochk", {"url": "https://x.test"},
                            ctx, policies=[ScopePolicy()])
    assert out["blocked"] is True
    assert out["rule"] == "scope.no_checker"


async def test_scope_denies_when_checker_unavailable(monkeypatch):
    monkeypatch.setenv("KERNEL_SCOPE_ENABLED", "1")

    async def unavailable(engagement_id, user_id, target):
        return None

    register(ToolSpec("_p_scope_unavail", _handler))
    ctx = InvocationContext(user_id=1, extra={"engagement_id": 12})
    out = await invoke_tool("_p_scope_unavail", {"url": "https://x.test"},
                            ctx, policies=[ScopePolicy(checker=unavailable)])
    assert out["blocked"] is True
    assert out["rule"] == "scope.checker_unavailable"


async def test_scope_denies_outside_range(monkeypatch):
    monkeypatch.setenv("KERNEL_SCOPE_ENABLED", "1")
    seen = {}

    async def checker(engagement_id, user_id, target):
        seen["args"] = (engagement_id, user_id, target)
        return False

    register(ToolSpec("_p_scope_out", _handler))
    ctx = InvocationContext(user_id=1, extra={"engagement_id": 12})
    out = await invoke_tool("_p_scope_out", {"url": "https://evil.test"},
                            ctx, policies=[ScopePolicy(checker=checker)])
    assert out["blocked"] is True
    assert out["rule"] == "scope.not_allowed"
    assert seen["args"] == (12, 1, "https://evil.test")


async def test_scope_allows_inside_range(monkeypatch):
    monkeypatch.setenv("KERNEL_SCOPE_ENABLED", "1")

    async def checker(engagement_id, user_id, target):
        return True

    register(ToolSpec("_p_scope_in", _handler))
    ctx = InvocationContext(user_id=1, extra={"engagement_id": 12})
    out = await invoke_tool("_p_scope_in", {"url": "https://app.test"},
                            ctx, policies=[ScopePolicy(checker=checker)])
    assert out["ok"] is True


async def test_scope_checker_error_fails_closed(monkeypatch):
    monkeypatch.setenv("KERNEL_SCOPE_ENABLED", "1")

    async def boom(engagement_id, user_id, target):
        raise RuntimeError("backend down")

    register(ToolSpec("_p_scope_boom", _handler))
    ctx = InvocationContext(user_id=1, extra={"engagement_id": 12})
    out = await invoke_tool("_p_scope_boom", {"url": "https://app.test"},
                            ctx, policies=[ScopePolicy(checker=boom)])
    assert out["blocked"] is True
    assert out["rule"] == "scope.checker_error"


# ---------------------------------------------------------------- 审批策略

async def test_approval_defers_high_risk_and_does_not_run(monkeypatch):
    monkeypatch.setenv("KERNEL_APPROVAL_ENABLED", "1")
    called = {"n": 0}

    async def risky(args):
        called["n"] += 1
        return {"ok": True}

    register(ToolSpec("_p_risk", risky, requires_approval=True, risk="high"))
    out = await invoke_tool("_p_risk", {}, InvocationContext(task_id="91"),
                            policies=[ApprovalPolicy()])
    assert out["pending_approval"]
    assert out["rule"] == "approval.required"
    assert called["n"] == 0


async def test_approval_allows_preapproved_action(monkeypatch):
    monkeypatch.setenv("KERNEL_APPROVAL_ENABLED", "1")
    register(ToolSpec("_p_risk2", _handler, requires_approval=True, risk="high"))
    ctx = InvocationContext(task_id="91", extra={"approved_actions": ("_p_risk2",)})
    out = await invoke_tool("_p_risk2", {}, ctx, policies=[ApprovalPolicy()])
    assert out["ok"] is True


# ---------------------------------------------------------------- 上下文透传

async def test_execute_tool_carries_engagement_from_context():
    """编排器 set_engagement 之后，execute_tool 组装的 ctx.extra 必须带上它。"""
    from app.agent.executor import execute_tool
    from app.kernel.context import reset_engagement, set_engagement
    from app.kernel.invoke import set_policies
    from app.kernel.policy import Policy
    from app.kernel.types import Decision

    seen: dict = {}

    class _Capture(Policy):
        name = "capture"

        @property
        def enabled(self) -> bool:
            return True

        async def check(self, inv):
            seen["extra"] = dict(inv.ctx.extra)
            return Decision.allow()

    register(ToolSpec("_p_ctx", _handler))
    token = set_engagement(42)
    try:
        set_policies([_Capture()])
        out = await execute_tool("_p_ctx", {"url": "https://app.test"})
    finally:
        set_policies(None)
        reset_engagement(token)

    assert out["ok"] is True
    assert seen["extra"]["engagement_id"] == 42


async def test_context_is_isolated_after_reset():
    from app.kernel.context import current_extra, reset_engagement, set_engagement

    token = set_engagement(7)
    assert current_extra()["engagement_id"] == 7
    reset_engagement(token)
    assert "engagement_id" not in current_extra()
