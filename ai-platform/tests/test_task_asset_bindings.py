"""A1-13 regression suite: manual task-asset binding overlay + HTTP."""
from __future__ import annotations

import importlib

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.runtime.asset_graph import AssetGraph
from app.runtime.task_assets import TaskAssetStore, set_task_asset_store
from app.runtime.task_views import TaskScopeStore, list_task_assets

runtime_router = importlib.import_module("app.routers.runtime")


def test_binding_store_attach_list_detach_and_validation(tmp_path):
    path = tmp_path / "bindings.json"
    store = TaskAssetStore(path=path, clock=lambda: 100.0)
    assert store.list_bindings("task-uuid-1") == []
    assert store.attach("task-uuid-1", [3, 1, 3]) == [1, 3]
    assert store.list_bindings("task-uuid-1") == [1, 3]
    assert store.attach("task-uuid-1", [2]) == [1, 2, 3]
    assert store.detach("task-uuid-1", 2) is True
    assert store.detach("task-uuid-1", 2) is False
    with pytest.raises(Exception):
        store.attach("task-uuid-1", ["bad"])
    with pytest.raises(Exception):
        store.attach("bad task id", [1])

    reloaded = TaskAssetStore(path=path)
    assert reloaded.list_bindings("task-uuid-1") == [1, 3]


def test_manual_bindings_visible_in_asset_view_and_http(tmp_path):
    graph = AssetGraph()
    aid = graph.upsert_subdomain("www.example.test", record_type="A", task_id=2)
    store = TaskAssetStore(path=tmp_path / "bindings.json", clock=lambda: 1.0)
    scope = TaskScopeStore(path=tmp_path / "scope.json", clock=lambda: 1.0)
    old = set_task_asset_store(store)
    app = FastAPI()
    app.include_router(runtime_router.router)
    client = TestClient(app)
    try:
        before = list_task_assets("task-uuid-1", graph=graph, scope_store=scope)
        assert before["count"] == 0
        posted = client.post("/api/v1/runtime/tasks/task-uuid-1/assets",
                             json={"asset_ids": [aid]})
        assert posted.status_code == 200, posted.text
        assert posted.json()["asset_ids"] == [aid]

        viewed = list_task_assets("task-uuid-1", graph=graph, scope_store=scope)
        assert viewed["count"] == 1
        assert viewed["assets"][0]["asset_id"] == aid
        # 原任务 2 仍然看到自己的资产（overlay 不改 asset.task_ids）
        own = list_task_assets("2", graph=graph, scope_store=scope)
        assert own["count"] >= 1
        assert aid in {node["asset_id"] for node in own["assets"]}

        deleted = client.delete(f"/api/v1/runtime/tasks/task-uuid-1/assets/{aid}")
        assert deleted.status_code == 200 and deleted.json()["ok"] is True
        assert list_task_assets("task-uuid-1", graph=graph, scope_store=scope)["count"] == 0
        assert client.delete(f"/api/v1/runtime/tasks/task-uuid-1/assets/{aid}").status_code == 404
    finally:
        set_task_asset_store(old)
