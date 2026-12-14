"""A9-04 regression suite: task constraints CRUD + planner/worker prompt injection."""
from __future__ import annotations

import asyncio
import importlib

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.runtime.runtime_settings import RuntimeSettings, set_runtime_settings
from app.runtime.task_constraints import (
    ConstraintError,
    ConstraintNotFound,
    ConstraintStore,
    set_task_constraint_store,
)
from app.runtime.task_orchestrator import (
    MemoryTaskStore,
    TaskOrchestrator,
    set_task_orchestrator,
)


def _store(tmp_path):
    return ConstraintStore(path=tmp_path / "constraints.json", clock=lambda: 1000.0)


# ---------------------------------------------------------------- CRUD
def test_constraint_crud_order_and_errors(tmp_path):
    store = _store(tmp_path)
    deny = store.add_constraint("t1", "Deny", "禁止修改生产数据")
    allow = store.add_constraint("t1", "allow", "允许爆破登录")
    rows = store.list_constraints("t1")
    assert [r["kind"] for r in rows] == ["allow", "deny"]  # allow 在前
    assert rows[0]["id"] == allow["id"] and rows[0]["origin"] == "human"

    updated = store.update_constraint("t1", deny["id"], "allow", "改为允许只读查询")
    assert updated["kind"] == "allow" and updated["text"] == "改为允许只读查询"
    assert store.delete_constraint("t1", allow["id"]) is True
    assert [r["text"] for r in store.list_constraints("t1")] == ["改为允许只读查询"]

    with pytest.raises(ConstraintError):
        store.add_constraint("t1", "maybe", "x")
    with pytest.raises(ConstraintError):
        store.add_constraint("t1", "deny", "   ")
    with pytest.raises(ConstraintNotFound):
        store.update_constraint("t1", 999, "deny", "x")
    with pytest.raises(ConstraintNotFound):
        store.delete_constraint("t1", 999)
    with pytest.raises(ConstraintError):
        store.list_constraints("bad/id")


def test_constraint_limit_and_persistence(tmp_path):
    path = tmp_path / "constraints.json"
    store = ConstraintStore(path=path, clock=lambda: 1000.0)
    for i in range(5):
        store.add_constraint("t1", "deny", f"rule-{i}")
    second = ConstraintStore(path=path)
    rows = second.list_constraints("t1")
    assert [r["text"] for r in rows] == [f"rule-{i}" for i in range(5)]
    next_id = second.add_constraint("t1", "allow", "next")["id"]
    assert int(next_id) == 6  # id 跨重开继续递增


# ---------------------------------------------------------------- render/injection
def test_render_for_task_respects_switches(tmp_path):
    store = _store(tmp_path)
    store.add_constraint("t1", "deny", "禁止碰生产库")
    store.add_constraint("t1", "allow", "允许读日志")
    settings = RuntimeSettings()
    old_s = set_runtime_settings(settings)
    old_c = set_task_constraint_store(store)
    try:
        block = store.render_for_task("t1", role="worker")
        assert "【操作约束】" in block and "禁止碰生产库" in block
        assert "允许读日志" in block and "deny" in block and "allow" in block
        assert "不构成授权" in block
        assert store.render_for_task("missing", role="worker") == ""

        settings.update({"constraints_inject_worker": False})
        assert store.render_for_task("t1", role="worker") == ""
        assert store.render_for_task("t1", role="planner") != ""
        settings.update({"constraints_inject_planner": False})
        assert store.render_for_task("t1", role="planner") == ""
    finally:
        set_task_constraint_store(old_c)
        set_runtime_settings(old_s)


def test_reasoner_injects_constraint_block(tmp_path):
    from app.runtime.reasoner import Reasoner

    store = _store(tmp_path)
    store.add_constraint("t-cons", "deny", "禁止删除生产数据")
    settings = RuntimeSettings()
    old_s = set_runtime_settings(settings)
    old_c = set_task_constraint_store(store)

    captured: list[str] = []

    class _Llm:
        available = True
        last_usage = {}

        async def chat_json(self, system_prompt, _payload):
            captured.append(system_prompt)
            return {
                "task_id": "t-cons", "current_hypothesis": "H1",
                "claim": "ok", "required_capability": "recon.http",
                "next_action": "GET /", "decision": "continue",
            }

    class _Ctx:
        task_id = "t-cons"
        previous_next_action = None

    try:
        import app.runtime.reasoner as reasoner_mod

        old_payload = reasoner_mod.build_prompt_payload
        old_guard = reasoner_mod.guard_note
        reasoner_mod.build_prompt_payload = lambda _ctx: {}
        reasoner_mod.guard_note = lambda _ctx: ""
        try:
            frame = asyncio.run(Reasoner(_Llm())._from_provider(_Ctx()))  # noqa: SLF001
            assert frame is not None
            assert "禁止删除生产数据" in captured[0]
            assert "不构成授权" in captured[0]
            settings.update({"constraints_inject_worker": False})
            captured.clear()
            asyncio.run(Reasoner(_Llm())._from_provider(_Ctx()))  # noqa: SLF001
            assert "禁止删除生产数据" not in captured[0]
        finally:
            reasoner_mod.build_prompt_payload = old_payload
            reasoner_mod.guard_note = old_guard
    finally:
        set_task_constraint_store(old_c)
        set_runtime_settings(old_s)


# ---------------------------------------------------------------- HTTP
def test_constraints_http_crud(tmp_path):
    runtime = importlib.import_module("app.routers.runtime")
    store = _store(tmp_path)
    orch = TaskOrchestrator(store=MemoryTaskStore())
    orch.sync_view({"taskId": "t1", "state": "running"})
    old_c = set_task_constraint_store(store)
    old_o = set_task_orchestrator(orch)
    old_s = set_runtime_settings(RuntimeSettings())
    app = FastAPI()
    app.include_router(runtime.router)
    client = TestClient(app)
    try:
        listed = client.get("/api/v1/runtime/tasks/t1/constraints")
        assert listed.status_code == 200
        assert listed.json()["constraints"] == []
        assert listed.json()["injection"]["planner"] is True

        added = client.post("/api/v1/runtime/tasks/t1/constraints",
                            json={"kind": "deny", "text": "禁止删库"})
        assert added.status_code == 201, added.text
        cid = added.json()["constraint"]["id"]
        assert added.json()["constraint"]["kind"] == "deny"

        bad = client.post("/api/v1/runtime/tasks/t1/constraints",
                          json={"kind": "nope", "text": "x"})
        assert bad.status_code == 400

        edited = client.put(f"/api/v1/runtime/tasks/t1/constraints/{cid}",
                            json={"kind": "allow", "text": "允许读库"})
        assert edited.status_code == 200
        assert edited.json()["constraint"]["text"] == "允许读库"

        deleted = client.delete(f"/api/v1/runtime/tasks/t1/constraints/{cid}")
        assert deleted.status_code == 200 and deleted.json()["ok"] is True
        missing = client.delete(f"/api/v1/runtime/tasks/t1/constraints/{cid}")
        assert missing.status_code == 404
    finally:
        set_task_constraint_store(old_c)
        set_task_orchestrator(old_o)
        set_runtime_settings(old_s)
