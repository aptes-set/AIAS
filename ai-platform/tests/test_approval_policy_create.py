"""P1：ApprovalPolicy 必须真正创建后端 pending 审批。"""
from __future__ import annotations

import pytest

import app.engagement as engagement
from app.kernel.policy import ApprovalPolicy
from app.kernel.types import Invocation, InvocationContext, ToolSpec


def _inv(task_id="42", user_id=1, approved=()):
    spec = ToolSpec("execute_code", lambda: None, requires_approval=True, risk="high")
    ctx = InvocationContext(user_id=user_id, task_id=task_id,
                            approved=set(approved), extra={})
    return Invocation(spec=spec, args={"code": "print(1)"}, ctx=ctx)


@pytest.mark.asyncio
async def test_policy_creates_pending_approval(monkeypatch):
    monkeypatch.setenv("KERNEL_APPROVAL_ENABLED", "1")
    seen = {}

    async def fake_create(user_id, **kwargs):
        seen.update({"user_id": user_id, **kwargs})
        return {"id": 99}

    monkeypatch.setattr(engagement, "create_approval", fake_create)
    decision = await ApprovalPolicy().check(_inv())
    assert decision.deferred is True
    assert decision.approval_id == "99"
    assert seen["action"] == "execute_code"
    assert seen["task_id"] == 42
    assert seen["risk_level"] == "high"
    assert seen["payload"]["args"]["code"] == "print(1)"


@pytest.mark.asyncio
async def test_policy_create_failure_still_blocks(monkeypatch):
    monkeypatch.setenv("KERNEL_APPROVAL_ENABLED", "1")

    async def boom(*args, **kwargs):
        raise RuntimeError("backend down")

    monkeypatch.setattr(engagement, "create_approval", boom)
    decision = await ApprovalPolicy().check(_inv())
    assert decision.deferred is True
    assert decision.approval_id == "42:execute_code"


@pytest.mark.asyncio
async def test_approved_action_bypasses(monkeypatch):
    monkeypatch.setenv("KERNEL_APPROVAL_ENABLED", "1")
    decision = await ApprovalPolicy().check(_inv(approved=("execute_code",)))
    assert decision.allowed is True
