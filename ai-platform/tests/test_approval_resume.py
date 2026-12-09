"""A8-5：审批通过后自动续跑 —— 一次性审批的消费边界。

P10 迁移：旧栈 ``ExploitAgent._resume_after_approval`` 随旧控制面删除，现行实现有两处：

* ``app/agent/planner.py``：拿到 ``pending_approval`` 后轮询 ``engagement.get_approval``，
  批准 → ``set_approved_actions`` (+ once 作用域 ``set_once_approvals``) → 原样重试同一动作；
  拒绝/超时 → ``{"blocked": True, "reason": "approval rejected/timeout"}``，绝不再跑。
* ``app/agent/executor.py``：**执行成功才** ``take_once_approval`` 并把审批 id 报给后端消费；
  挂起（pending_approval）/阻断（blocked）/报错（error）都不消费。

planner 那段是生成器 + 轮询循环，用工具级替身断言“重试/不重试”会变成测 mock；
真正会回归错的是**消费边界**，所以这里断言 executor 与 kernel.context 的契约。
"""
from __future__ import annotations

import pytest

from app.agent.executor import execute_tool
from app.clients import backend as backend_client
from app.kernel import registry
from app.kernel.context import (
    get_approved_actions,
    reset_approved_actions,
    reset_once_approvals,
    set_approved_actions,
    set_once_approvals,
    take_once_approval,
)
from app.kernel.types import ToolSpec

NAME = "_p_resume_ok"


@pytest.fixture(autouse=True)
def _isolate():
    snapshot = dict(registry.all_specs())
    yield
    registry.clear()
    for spec in snapshot.values():
        registry.register(spec)


@pytest.fixture()
def consume_calls(monkeypatch):
    """替换后端消费接口：单测不打 backend。"""
    calls: list[tuple[int, int]] = []

    async def fake(user_id, approval_id):
        calls.append((user_id, approval_id))
        return {"id": approval_id, "consumed": True}

    monkeypatch.setattr(backend_client, "consume_approval", fake)
    return calls


def _grant_once(action: str = NAME, approval_id: str = "7"):
    """模拟“审批通过”：approved_actions 放行 + once 映射记住 id。"""
    return set_approved_actions({action}), set_once_approvals({action: approval_id})


@pytest.mark.asyncio
async def test_successful_call_consumes_once_approval(consume_calls):
    async def ok(args):
        return {"ok": True}

    registry.register(ToolSpec(NAME, ok))
    approved, once = _grant_once()
    try:
        out = await execute_tool(NAME, {}, user_id=5, task_id="91")
        assert out == {"ok": True}
        # 执行成功后：后端被通知一次，contextvar 里的 once 已取走、approved 已移除
        assert consume_calls == [(5, 7)]
        assert take_once_approval(NAME) == ""
        assert NAME not in get_approved_actions()
    finally:
        reset_once_approvals(once)
        reset_approved_actions(approved)


@pytest.mark.asyncio
async def test_pending_approval_does_not_consume(consume_calls):
    """仍挂着审批（pending_approval）→ 不消费，下次批准后还能用。"""

    async def pending(args):
        return {"pending_approval": "8", "rule": "approval.required"}

    registry.register(ToolSpec(NAME, pending))
    approved, once = _grant_once()
    try:
        out = await execute_tool(NAME, {}, user_id=5, task_id="91")
        assert out["pending_approval"] == "8"
        assert consume_calls == []
        assert take_once_approval(NAME) == "7"
    finally:
        reset_once_approvals(once)
        reset_approved_actions(approved)


@pytest.mark.asyncio
async def test_blocked_result_does_not_consume(consume_calls):
    """被策略阻断（scope/roa）→ 不算“跑成功”，审批额度保留。"""

    async def blocked(args):
        return {"blocked": True, "rule": "scope.not_allowed", "reason": "不在范围内"}

    registry.register(ToolSpec(NAME, blocked))
    approved, once = _grant_once()
    try:
        out = await execute_tool(NAME, {}, user_id=5, task_id="91")
        assert out["blocked"] is True
        assert consume_calls == []
        assert take_once_approval(NAME) == "7"
    finally:
        reset_once_approvals(once)
        reset_approved_actions(approved)


@pytest.mark.asyncio
async def test_error_result_does_not_consume(consume_calls):
    async def boom(args):
        return {"error": "tool crashed"}

    registry.register(ToolSpec(NAME, boom))
    approved, once = _grant_once()
    try:
        out = await execute_tool(NAME, {}, user_id=5, task_id="91")
        assert out["error"] == "tool crashed"
        assert consume_calls == []
        assert take_once_approval(NAME) == "7"
    finally:
        reset_once_approvals(once)
        reset_approved_actions(approved)


@pytest.mark.asyncio
async def test_consume_failure_does_not_change_tool_result(consume_calls, monkeypatch):
    """消费接口挂了也不能把工具结果改成失败（只是审批可能被重复用）。"""

    async def ok(args):
        return {"ok": True, "value": 3}

    async def broken(user_id, approval_id):
        raise RuntimeError("backend down")

    registry.register(ToolSpec(NAME, ok))
    monkeypatch.setattr(backend_client, "consume_approval", broken)
    approved, once = _grant_once()
    try:
        out = await execute_tool(NAME, {}, user_id=5, task_id="91")
        assert out == {"ok": True, "value": 3}
    finally:
        reset_once_approvals(once)
        reset_approved_actions(approved)
