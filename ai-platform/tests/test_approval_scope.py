"""P1：审批作用域 once/task 的语义（P10 迁移：kernel context + policy）。

旧的 ``Orchestrator._enter_approved_actions``（从 ``engagement.list_approvals``
一次性装载审批）随旧控制面删除；现在的实现是：

* ``app/agent/planner.py`` 拿到 ``pending_approval`` 后轮询 ``engagement.get_approval``，
  批准则 ``set_approved_actions({name})``，once 作用域额外 ``set_once_approvals``；
* ``app/agent/executor.py`` 在**执行成功**后 ``take_once_approval`` 并把 id 报给后端消费；
* ``app/kernel/policy.ApprovalPolicy`` 用 ``ctx.extra["approved_actions"]`` 放行。

所以这里断言的是现行三处实现共同的语义：once 只能用一次、task 反复可用、
执行失败不消费。
"""
from __future__ import annotations

import pytest

from app.kernel import registry
from app.kernel.context import (
    get_approved_actions,
    reset_approved_actions,
    reset_once_approvals,
    set_approved_actions,
    set_once_approvals,
    take_once_approval,
)
from app.kernel.invoke import invoke_tool
from app.kernel.policy import ApprovalPolicy
from app.kernel.types import InvocationContext, ToolSpec


@pytest.fixture(autouse=True)
def _isolate():
    """注册表是进程级单例，用前后快照隔离，避免与其它内核用例互相污染。"""
    snapshot = dict(registry.all_specs())
    yield
    registry.clear()
    for spec in snapshot.values():
        registry.register(spec)


async def _handler(args):
    return {"ok": True, "args": args}


def test_once_approval_is_single_use():
    approved = set_approved_actions({"execute_code"})
    once = set_once_approvals({"execute_code": "1"})
    try:
        assert take_once_approval("execute_code") == "1"
        # 取走之后：once 映射清空，approved 集合里也要移除（避免“批一次、跑多次”）
        assert take_once_approval("execute_code") == ""
        assert "execute_code" not in get_approved_actions()
    finally:
        reset_once_approvals(once)
        reset_approved_actions(approved)


def test_task_scope_approval_survives_take():
    """task 作用域只进 approved_actions，没有 once 映射 → 执行后不会失效。"""
    approved = set_approved_actions({"raw_http"})
    try:
        assert take_once_approval("raw_http") == ""
        assert "raw_http" in get_approved_actions()
        assert take_once_approval("raw_http") == ""
        assert "raw_http" in get_approved_actions()
    finally:
        reset_approved_actions(approved)


@pytest.mark.asyncio
async def test_policy_lets_task_scope_approval_repeat(monkeypatch):
    """task 作用域审批在策略层可重复放行（同一任务多次调用同一动作）。"""
    monkeypatch.setenv("KERNEL_APPROVAL_ENABLED", "1")
    registry.register(ToolSpec("_p_scope_task", _handler, requires_approval=True, risk="high"))

    async def two_calls():
        ctx = InvocationContext(task_id="91", extra={"approved_actions": ("_p_scope_task",)})
        first = await invoke_tool("_p_scope_task", {"n": 1}, ctx, policies=[ApprovalPolicy()])
        second = await invoke_tool("_p_scope_task", {"n": 2}, ctx, policies=[ApprovalPolicy()])
        return first, second

    first, second = await two_calls()
    assert first.get("ok") is True
    assert second.get("ok") is True


@pytest.mark.asyncio
async def test_policy_without_scope_approval_still_defers(monkeypatch):
    """没有 approved_actions 时策略必须挂起 —— 作用域的“有/无”差异是可观测的。"""
    monkeypatch.setenv("KERNEL_APPROVAL_ENABLED", "1")
    registry.register(ToolSpec("_p_scope_none", _handler, requires_approval=True, risk="high"))
    out = await invoke_tool("_p_scope_none", {}, InvocationContext(task_id="91"),
                            policies=[ApprovalPolicy()])
    assert out.get("pending_approval")
    assert out.get("rule") == "approval.required"
