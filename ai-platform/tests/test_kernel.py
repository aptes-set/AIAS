"""执行内核测试（ADR-004）。

覆盖四件事：
1. 注册表与 TOOL_NAMES 一致（防"schema 有、实现没有"的死代码复发）；
2. 错误契约与重构前逐字一致；
3. 策略链能拦、能挂起、默认不改变行为；
4. 后置钩子不改变返回值。
"""
from __future__ import annotations

import asyncio

import pytest

from app.agent.tools import TOOL_NAMES
from app.kernel import registry
from app.kernel import hooks
from app.kernel.invoke import invoke_tool, set_policies
from app.kernel.policy import ApprovalPolicy, BudgetPolicy, Decision, Policy, build_policy_chain
from app.kernel.types import InvocationContext, ToolSpec

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def _isolate(tmp_path):
    """每个用例前后恢复注册表与策略链，避免互相污染。"""
    snapshot = dict(registry.all_specs())
    yield
    registry.clear()
    for spec in snapshot.values():
        registry.register(spec)
    set_policies(None)
    hooks.reset_stats()


async def _fake_handler(args, user_id=0, task_id=""):
    return {"ok": True, "args": args, "user_id": user_id, "task_id": task_id}


def _probe_spec(name: str = "_probe", **kw) -> ToolSpec:
    return ToolSpec(name, _fake_handler, **kw)


# ---------------------------------------------------------------- 注册表一致性

async def test_registry_matches_tool_names():
    """LLM 看到的工具必须全部可执行；注册表不能多也不能少。"""
    assert registry.registered_names() == TOOL_NAMES


async def test_every_spec_has_callable_handler():
    for name, spec in registry.all_specs().items():
        assert callable(spec.handler), name
        assert spec.name == name


async def test_dead_captcha_schema_is_not_exposed():
    """captcha_submit 有 schema 但不在 ALL_TOOLS —— 冻结这个事实，防止误加回来。"""
    from app.agent.tools import TOOL_CAPTCHA_SUBMIT

    assert TOOL_CAPTCHA_SUBMIT["function"]["name"] == "captcha_submit"
    assert "captcha_submit" not in TOOL_NAMES
    assert "captcha_submit" not in registry.registered_names()


# ---------------------------------------------------------------- 错误契约

async def test_unknown_tool_keeps_legacy_message():
    out = await invoke_tool("no_such_tool", {})
    assert out == {"error": "unknown tool: no_such_tool"}


async def test_exception_becomes_error_dict():
    async def boom(args):
        raise ValueError("kaboom")

    registry.register(ToolSpec("_boom", boom))
    out = await invoke_tool("_boom", {})
    assert out == {"error": "ValueError: kaboom"}


# ---------------------------------------------------------------- 正常路径

async def test_invoke_passes_args_and_extra():
    registry.register(_probe_spec(extra=("user_id", "task_id")))
    ctx = InvocationContext(user_id=7, task_id="t-9")
    out = await invoke_tool("_probe", {"a": 1}, ctx)
    assert out["ok"] is True
    assert out["args"] == {"a": 1}
    assert out["user_id"] == 7
    assert out["task_id"] == "t-9"


async def test_extra_omitted_when_not_declared():
    registry.register(_probe_spec("_probe_plain"))
    out = await invoke_tool("_probe_plain", {"x": 2}, InvocationContext(user_id=3))
    # 只传 args，handler 的默认值生效
    assert out["user_id"] == 0


async def test_hooks_count_but_do_not_change_result():
    registry.register(_probe_spec("_probe_hook"))
    out = await invoke_tool("_probe_hook", {})
    assert out["ok"] is True
    assert hooks.stats().get("tool._probe_hook") == 1


# ---------------------------------------------------------------- 策略链

class _DenyAll(Policy):
    name = "deny_all"

    @property
    def enabled(self) -> bool:
        return True

    async def check(self, inv):
        return Decision.deny("test.deny", "测试拒绝")


class _DeferAll(Policy):
    name = "defer_all"

    @property
    def enabled(self) -> bool:
        return True

    async def check(self, inv):
        return Decision.defer("test.defer", approval_id="ap-1", reason="等审批")


async def test_policy_deny_blocks_before_execution():
    called = {"n": 0}

    async def handler(args):
        called["n"] += 1
        return {"ok": True}

    registry.register(ToolSpec("_probe_deny", handler))
    out = await invoke_tool("_probe_deny", {}, policies=[_DenyAll()])
    assert out["blocked"] is True
    assert out["rule"] == "test.deny"
    assert called["n"] == 0, "被拦下的调用绝不能执行 handler"


async def test_policy_defer_returns_pending_approval():
    registry.register(_probe_spec("_probe_defer"))
    out = await invoke_tool("_probe_defer", {}, policies=[_DeferAll()])
    assert out["pending_approval"] == "ap-1"
    assert "ok" not in out


async def test_policy_error_fail_open_by_default():
    """普通策略出错 → 放行（不能因为统计/记录类策略的 bug 阻断业务）。"""

    class _Boom(Policy):
        name = "boom"

        @property
        def enabled(self) -> bool:
            return True

        async def check(self, inv):
            raise RuntimeError("policy bug")

    registry.register(_probe_spec("_probe_policy_boom"))
    out = await invoke_tool("_probe_policy_boom", {}, policies=[_Boom()])
    assert out["ok"] is True


async def test_security_policy_error_fail_closed():
    """安全类策略（fail_closed）出错 → 拒绝。一个 bug 不能变成治理失效。"""

    class _BoomClosed(Policy):
        name = "boom_closed"
        fail_closed = True

        @property
        def enabled(self) -> bool:
            return True

        async def check(self, inv):
            raise RuntimeError("policy bug")

    called = {"n": 0}

    async def handler(args):
        called["n"] += 1
        return {"ok": True}

    registry.register(ToolSpec("_probe_closed", handler))
    out = await invoke_tool("_probe_closed", {}, policies=[_BoomClosed()])
    assert out["blocked"] is True
    assert out["rule"] == "policy.boom_closed.error"
    assert called["n"] == 0


async def test_default_policies_are_inert(monkeypatch):
    """默认（未开开关）必须与重构前行为一致：放行。"""
    for flag in ("KERNEL_SCOPE_ENABLED", "KERNEL_APPROVAL_ENABLED",
                 "KERNEL_BUDGET_ENABLED", "KERNEL_EGRESS_ENABLED"):
        monkeypatch.delenv(flag, raising=False)
    registry.register(_probe_spec("_probe_default", requires_approval=True, risk="high"))
    out = await invoke_tool("_probe_default", {"url": "http://x"})
    assert out["ok"] is True


async def test_approval_policy_defers_when_enabled(monkeypatch):
    monkeypatch.setenv("KERNEL_APPROVAL_ENABLED", "1")
    registry.register(_probe_spec("_probe_appr", requires_approval=True, risk="high"))
    out = await invoke_tool("_probe_appr", {}, policies=[ApprovalPolicy()])
    assert out.get("pending_approval")
    assert out["rule"] == "approval.required"


async def test_approval_policy_allows_when_present_in_ctx(monkeypatch):
    monkeypatch.setenv("KERNEL_APPROVAL_ENABLED", "1")
    registry.register(_probe_spec("_probe_appr2", requires_approval=True, risk="high"))
    ctx = InvocationContext(approved={"_probe_appr2"})
    out = await invoke_tool("_probe_appr2", {}, ctx, policies=[ApprovalPolicy()])
    assert out["ok"] is True


async def test_approval_policy_ignores_low_risk(monkeypatch):
    monkeypatch.setenv("KERNEL_APPROVAL_ENABLED", "1")
    registry.register(_probe_spec("_probe_low", requires_approval=False))
    out = await invoke_tool("_probe_low", {}, policies=[ApprovalPolicy()])
    assert out["ok"] is True


async def test_budget_policy_counts_and_limits(monkeypatch):
    monkeypatch.setenv("KERNEL_BUDGET_ENABLED", "1")
    registry.register(_probe_spec("_probe_budget"))
    ctx = InvocationContext()
    chain = [BudgetPolicy(max_calls=2)]
    assert (await invoke_tool("_probe_budget", {}, ctx, policies=chain))["ok"] is True
    assert (await invoke_tool("_probe_budget", {}, ctx, policies=chain))["ok"] is True
    third = await invoke_tool("_probe_budget", {}, ctx, policies=chain)
    assert third["blocked"] is True
    assert third["rule"] == "budget.calls"


async def test_scope_policy_denies_exclusion(monkeypatch):
    from app.kernel.policy import ScopePolicy

    monkeypatch.setenv("KERNEL_SCOPE_ENABLED", "1")
    registry.register(_probe_spec("_probe_scope", extra=("user_id",)))
    out = await invoke_tool(
        "_probe_scope", {"url": "https://app.test/payments/prod"},
        policies=[ScopePolicy(exclusions={"payments/prod"})],
    )
    assert out["blocked"] is True
    assert out["rule"] == "scope.exclusion"


# ---------------------------------------------------------------- 兼容性

async def test_execute_tool_is_thin_adapter():
    """executor.execute_tool 仍接受旧签名，并透传到内核。"""
    from app.agent.executor import execute_tool

    registry.register(_probe_spec("_probe_adapter", extra=("user_id", "task_id")))
    out = await execute_tool("_probe_adapter", {"k": "v"}, user_id=5, task_id="t1")
    assert out["ok"] is True
    assert out["user_id"] == 5 and out["task_id"] == "t1"


async def test_high_risk_tools_are_marked():
    """高风险/有副作用的工具必须标注，供 P1 的 ROE/审批使用。"""
    specs = registry.all_specs()
    assert specs["execute_code"].risk == "high"
    assert specs["execute_code"].requires_approval is False
    assert specs["execute_code"].side_effects == "exec"
    assert specs["http_request"].side_effects == "read"
    assert specs["session_create"].side_effects == "write"

@pytest.mark.asyncio
async def test_budget_policy_shares_counter_across_task_invocations(monkeypatch):
    """同一 task_id 的多次 execute_tool 共享预算，而不是每次调用重置。"""
    from app.kernel.context import reset_budget

    monkeypatch.setenv("KERNEL_BUDGET_ENABLED", "1")
    registry.register(_probe_spec("_probe_budget_task"))
    reset_budget("budget-task-x")
    ctx = InvocationContext(task_id="budget-task-x")
    chain = [BudgetPolicy(max_calls=2)]
    assert (await invoke_tool("_probe_budget_task", {}, ctx, policies=chain))["ok"] is True
    assert (await invoke_tool("_probe_budget_task", {}, ctx, policies=chain))["ok"] is True
    third = await invoke_tool("_probe_budget_task", {}, ctx, policies=chain)
    assert third["blocked"] is True
    assert third["rule"] == "budget.calls"
    reset_budget("budget-task-x")
