"""A2-04 regression suite: task assets binding view."""
from __future__ import annotations

import importlib

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.runtime import asset_service
from app.runtime.asset_graph import AssetGraph
from app.runtime.task_orchestrator import (
    MemoryTaskStore,
    TaskOrchestrator,
    set_task_orchestrator,
)
from app.runtime.task_views import (
    TaskScopeStore,
    list_task_assets,
    set_task_scope_store,
)


def _graph():
    graph = AssetGraph()
    root = graph.upsert_root_domain("example.test", task_id=1)
    sub = graph.upsert_subdomain("www.example.test", record_type="A", task_id=1)
    other = graph.upsert_subdomain("other.test", record_type="A", task_id=2)
    graph.get(sub).evidence_ids.append(9)
    return graph, root, sub, other


def test_list_task_assets_filters_task_and_scope(tmp_path):
    graph, root, sub, other = _graph()
    store = TaskScopeStore(path=tmp_path / "scope.json", clock=lambda: 1.0)
    data = list_task_assets("1", graph=graph, scope_store=store)
    assert data["task_id"] == "1" and data["scope_applied"] is False
    ids = {node["asset_id"] for node in data["assets"]}
    assert ids == {root, sub} and other not in ids
    sub_node = next(n for n in data["assets"] if n["asset_id"] == sub)
    assert sub_node["tested"] is True and sub_node["in_scope"] is True

    store.add_scope("1", "domain", "other.test")
    scoped = list_task_assets("1", graph=graph, scope_store=store)
    assert all(node["in_scope"] is False for node in scoped["assets"])


def test_task_assets_http_route(tmp_path):
    runtime = importlib.import_module("app.routers.runtime")
    graph, root, sub, other = _graph()
    old_graph = asset_service.set_asset_graph(graph)
    store = TaskScopeStore(path=tmp_path / "scope.json", clock=lambda: 1.0)
    old_store = set_task_scope_store(store)
    orch = TaskOrchestrator(store=MemoryTaskStore())
    orch.sync_view({"taskId": "1", "state": "running"})
    old_orch = set_task_orchestrator(orch)
    app = FastAPI()
    app.include_router(runtime.router)
    client = TestClient(app)
    try:
        res = client.get("/api/v1/runtime/tasks/1/assets")
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["count"] == 2
        assert {a["asset_id"] for a in body["assets"]} == {root, sub}
        assert next(a for a in body["assets"] if a["asset_id"] == sub)["tested"] is True
    finally:
        asset_service.set_asset_graph(old_graph)
        set_task_scope_store(old_store)
        set_task_orchestrator(old_orch)
