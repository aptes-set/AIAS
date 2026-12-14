"""A4-04 regression suite: per-task intercept rules CRUD/toggle + policy block."""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.intercept.asset_intercept import asset_view
from app.kernel.policy import ApprovalPolicy
from app.kernel.types import Invocation, InvocationContext, ToolSpec
from app.routers import intercept_rules_api
from app.runtime.task_intercept_rules import (
    TaskInterceptRuleError,
    TaskInterceptRuleNotFound,
    TaskInterceptRuleStore,
    evaluate_task_intercept,
    set_task_intercept_rule_store,
)


async def _handler(_args):
    return {"ok": True}


def test_rule_store_crud_toggle_and_match(tmp_path):
    store = TaskInterceptRuleStore(path=tmp_path / "rules.json", clock=lambda: 100.0)
    rule = store.create("t1", action="block", kind="asset", pattern="*blocked.test*",
                        note="客户禁止")
    assert rule.id == 1 and rule.enabled is True
    assert [r.id for r in store.list_rules("t1")] == [1]
    assert store.list_rules("t2") == []
    assert store.match("t1", "https://blocked.test/x") is not None
    assert store.match("t1", "https://ok.test/x") is None

    toggled = store.toggle("t1", rule.id)
    assert toggled.enabled is False
    assert store.match("t1", "https://blocked.test/x") is None
    updated = store.update("t1", rule.id, action="allow", enabled=True,
                           pattern="*blocked.test*")
    assert updated.action == "allow" and updated.enabled is True
    assert store.match("t1", "https://blocked.test/x").action == "allow"
    with pytest.raises(TaskInterceptRuleError):
        store.create("t1", action="maybe", pattern="x")
    with pytest.raises(TaskInterceptRuleNotFound):
        store.toggle("t1", 999)
    assert store.delete("t1", rule.id) is True
    assert store.delete("t1", rule.id) is False
    reloaded = TaskInterceptRuleStore(path=tmp_path / "rules.json")
    assert reloaded.list_rules("t1") == []


def test_rule_http_crud_and_toggle(tmp_path):
    store = TaskInterceptRuleStore(path=tmp_path / "rules.json", clock=lambda: 100.0)
    old = set_task_intercept_rule_store(store)
    app = FastAPI()
    app.include_router(intercept_rules_api.router)
    client = TestClient(app)
    try:
        created = client.post("/api/v1/tasks/t1/intercept-rules", json={
            "action": "block", "kind": "asset", "pattern": "*blocked.test*",
            "note": "禁止"})
        assert created.status_code == 201, created.text
        rid = created.json()["id"]
        listed = client.get("/api/v1/tasks/t1/intercept-rules")
        assert listed.status_code == 200 and listed.json()["count"] == 1
        toggled = client.post(f"/api/v1/tasks/t1/intercept-rules/{rid}/toggle")
        assert toggled.status_code == 200 and toggled.json()["enabled"] is False
        updated = client.put(f"/api/v1/tasks/t1/intercept-rules/{rid}",
                             json={"enabled": True, "pattern": "*blocked.test*"})
        assert updated.status_code == 200 and updated.json()["enabled"] is True
        assert client.put("/api/v1/tasks/t1/intercept-rules/999",
                          json={"action": "block"}).status_code == 404
        assert client.delete(f"/api/v1/tasks/t1/intercept-rules/{rid}").status_code == 200
        assert client.delete(f"/api/v1/tasks/t1/intercept-rules/{rid}").status_code == 404
    finally:
        set_task_intercept_rule_store(old)


def test_task_block_rule_enforced_by_approval_policy(tmp_path):
    store = TaskInterceptRuleStore(path=tmp_path / "rules.json", clock=lambda: 100.0)
    store.create("t1", action="block", kind="asset", pattern="*blocked.test*")
    old = set_task_intercept_rule_store(store)
    try:
        assert evaluate_task_intercept("t1", asset_view("https://blocked.test/x")) is not None
        policy = ApprovalPolicy(asset_policy=None, intent_policy=None)
        inv = Invocation(
            ToolSpec("http_request", _handler),
            {"method": "GET", "url": "https://blocked.test/x"},
            InvocationContext(user_id=1, task_id="t1"),
        )
        decision = policy._intervention(inv)  # noqa: SLF001 - 测试干预前置层
        assert decision is not None and decision.denied is True
        assert "task_intercept.block" in decision.rule
        # 别的任务不受该任务规则影响
        inv2 = Invocation(inv.spec, inv.args, InvocationContext(user_id=1, task_id="t2"))
        assert policy._intervention(inv2) is None  # noqa: SLF001
    finally:
        set_task_intercept_rule_store(old)
