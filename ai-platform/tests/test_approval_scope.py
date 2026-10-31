"""P1：审批作用域 once/task 的加载与消费语义。"""
from __future__ import annotations

import pytest

import app.engagement as engagement
from app.agents.orchestrator import Orchestrator
from app.kernel.context import (
    get_approved_actions,
    reset_approved_actions,
    reset_once_approvals,
    take_once_approval,
)


def _orchestrator():
    o = object.__new__(Orchestrator)
    o.user_id = 1
    o.task_id = 91
    o._event_bus = None
    return o


@pytest.mark.asyncio
async def test_once_and_task_approvals_are_loaded(monkeypatch):
    monkeypatch.setenv("KERNEL_APPROVAL_ENABLED", "1")

    async def rows(user_id, task_id, status=""):
        return [
            {"id": 1, "action": "execute_code", "scope": "once", "consumedAt": None},
            {"id": 2, "action": "raw_http", "scope": "task", "consumedAt": None},
            {"id": 3, "action": "credential_use", "scope": "once", "consumedAt": "2026-10-31T14:00:00"},
        ]

    monkeypatch.setattr(engagement, "list_approvals", rows)
    approved_token, once_token = await _orchestrator()._enter_approved_actions()
    try:
        actions = get_approved_actions()
        assert set(actions) == {"execute_code", "raw_http"}
        assert take_once_approval("execute_code") == "1"
        assert take_once_approval("credential_use") == ""
        assert set(get_approved_actions()) == {"raw_http"}
    finally:
        if once_token is not None:
            reset_once_approvals(once_token)
        if approved_token is not None:
            reset_approved_actions(approved_token)
