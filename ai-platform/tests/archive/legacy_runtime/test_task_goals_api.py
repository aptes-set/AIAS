"""A1-12 regression suite: per-task goal management store + HTTP."""
from __future__ import annotations

import importlib

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

runtime_router = importlib.import_module("app.routers.runtime")
from app.runtime.task_goals import (
    GoalError,
    GoalNotFound,
    TaskGoalStore,
    set_task_goal_store,
)


def test_goal_store_crud_persistence_and_validation(tmp_path):
    path = tmp_path / "goals.json"
    store = TaskGoalStore(path=path, clock=lambda: 100.0)
    goal = store.add_goal("t1", "确认登录面", origin="manual")
    assert goal.id == 1 and goal.status == "open"
    assert [g.text for g in store.list_goals("t1")] == ["确认登录面"]
    assert store.list_goals("t2") == []

    updated = store.update_goal("t1", goal.id, text="确认登录并取证", status="done")
    assert updated.status == "done" and updated.text.endswith("取证")
    with pytest.raises(GoalError):
        store.add_goal("t1", "   ")
    with pytest.raises(GoalError):
        store.update_goal("t1", goal.id, status="bogus")
    with pytest.raises(GoalNotFound):
        store.update_goal("t1", 999, text="x")

    reloaded = TaskGoalStore(path=path, clock=lambda: 200.0)
    rows = reloaded.list_goals("t1")
    assert len(rows) == 1 and rows[0].status == "done"
    assert reloaded.delete_goal("t1", goal.id) is True
    assert reloaded.delete_goal("t1", goal.id) is False
    assert TaskGoalStore(path=path).list_goals("t1") == []


def test_goal_http_crud(tmp_path):
    store = TaskGoalStore(path=tmp_path / "goals.json", clock=lambda: 100.0)
    old = set_task_goal_store(store)
    app = FastAPI()
    app.include_router(runtime_router.router)
    client = TestClient(app)
    try:
        created = client.post("/api/v1/runtime/tasks/t1/goals",
                              json={"text": "拿到 admin 证据", "origin": "human"})
        assert created.status_code == 201, created.text
        gid = created.json()["id"]
        listed = client.get("/api/v1/runtime/tasks/t1/goals")
        assert listed.status_code == 200 and listed.json()["count"] == 1

        patched = client.patch(f"/api/v1/runtime/tasks/t1/goals/{gid}",
                               json={"status": "done", "text": "拿到 admin 证据(完成)"})
        assert patched.status_code == 200
        assert patched.json()["status"] == "done"

        assert client.patch("/api/v1/runtime/tasks/t1/goals/999",
                            json={"status": "done"}).status_code == 404
        bad = client.post("/api/v1/runtime/tasks/t1/goals", json={"text": ""})
        assert bad.status_code in (400, 422)
        deleted = client.delete(f"/api/v1/runtime/tasks/t1/goals/{gid}")
        assert deleted.status_code == 200 and deleted.json()["ok"] is True
        assert client.delete(f"/api/v1/runtime/tasks/t1/goals/{gid}").status_code == 404
    finally:
        set_task_goal_store(old)
