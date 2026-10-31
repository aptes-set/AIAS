"""A8-5：审批通过后自动续跑（ExploitAgent 的 gate 重试）。"""
from __future__ import annotations

import pytest

import app.engagement as engagement
from app.agents.exploit import ExploitAgent
from app.kernel.context import current_extra


def _agent(tool_fn):
    agent = ExploitAgent(task_id=1, user_id=1, dag=None, finding=None, llm=object())
    agent.execute_tool_fn = tool_fn
    return agent


@pytest.mark.asyncio
async def test_approved_retries_same_action(monkeypatch):
    calls = []

    async def tool(name, args, **kwargs):
        calls.append((name, args, current_extra()))
        return {"status": 200, "body": "ok"}

    async def approval(user_id, approval_id):
        return {"id": approval_id, "status": "approved", "scope": "once"}

    monkeypatch.setenv("APPROVAL_AUTO_RESUME", "1")
    monkeypatch.setattr(engagement, "get_approval", approval)
    agent = _agent(tool)
    out = await agent._resume_after_approval("http_request", {"url": "http://x"}, {"pending_approval": 7})
    assert out == {"status": 200, "body": "ok"}
    assert [(c[0], c[1]) for c in calls] == [("http_request", {"url": "http://x"})]
    assert "http_request" in calls[0][2].get("approved_actions", ())
    assert current_extra().get("approved_actions") is None


@pytest.mark.asyncio
async def test_rejected_does_not_retry(monkeypatch):
    calls = []

    async def tool(name, args, **kwargs):
        calls.append(name)
        return {}

    async def approval(user_id, approval_id):
        return {"id": approval_id, "status": "rejected"}

    monkeypatch.setenv("APPROVAL_AUTO_RESUME", "1")
    monkeypatch.setattr(engagement, "get_approval", approval)
    agent = _agent(tool)
    assert await agent._resume_after_approval("x", {}, {"pending_approval": 7}) is None
    assert calls == []


@pytest.mark.asyncio
async def test_timeout_returns_none(monkeypatch):
    async def tool(name, args, **kwargs):
        raise AssertionError("不应重试")

    async def approval(user_id, approval_id):
        return {"status": "pending"}

    monkeypatch.setenv("APPROVAL_AUTO_RESUME", "1")
    monkeypatch.setenv("APPROVAL_RESUME_TIMEOUT", "0.2")
    monkeypatch.setenv("APPROVAL_RESUME_POLL", "0.05")
    monkeypatch.setattr(engagement, "get_approval", approval)
    agent = _agent(tool)
    assert await agent._resume_after_approval("x", {}, {"pending_approval": 7}) is None


@pytest.mark.asyncio
async def test_disabled_by_env(monkeypatch):
    async def tool(name, args, **kwargs):
        raise AssertionError("不应重试")

    monkeypatch.setenv("APPROVAL_AUTO_RESUME", "0")
    agent = _agent(tool)
    assert await agent._resume_after_approval("x", {}, {"pending_approval": 7}) is None


@pytest.mark.asyncio
async def test_retry_that_still_pends_returns_none(monkeypatch):
    async def tool(name, args, **kwargs):
        return {"pending_approval": 8}

    async def approval(user_id, approval_id):
        return {"status": "approved"}

    monkeypatch.setenv("APPROVAL_AUTO_RESUME", "1")
    monkeypatch.setattr(engagement, "get_approval", approval)
    agent = _agent(tool)
    assert await agent._resume_after_approval("x", {}, {"pending_approval": 7}) is None
