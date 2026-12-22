"""A1-07 regression suite: task coverage, coverage graph, task scope CRUD."""
from __future__ import annotations

import importlib

import pytest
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
    ScopeError,
    ScopeNotFound,
    TaskScopeStore,
    coverage_graph,
    set_task_scope_store,
    task_coverage,
)


def _store(tmp_path, name="scope.json"):
    return TaskScopeStore(path=tmp_path / name, clock=lambda: 1000.0)


# ---------------------------------------------------------------- scope
def test_scope_crud_dedupe_and_persistence(tmp_path):
    path = tmp_path / "scope.json"
    store = TaskScopeStore(path=path, clock=lambda: 1000.0)
    row = store.add_scope("t1", "Domain", "Example.TEST", "主域")
    assert row["kind"] == "domain" and row["value"] == "Example.TEST" and row["id"] == 1
    with pytest.raises(ScopeError):
        store.add_scope("t1", "domain", "example.test")  # 同 kind+value 去重
    second = store.add_scope("t1", "ip", "203.0.113.7", "出口 IP")
    rows = store.list_scope("t1")
    assert [r["kind"] for r in rows] == ["domain", "ip"]

    reopened = TaskScopeStore(path=path)
    assert [r["value"] for r in reopened.list_scope("t1")] == ["Example.TEST", "203.0.113.7"]
    assert reopened.add_scope("t1", "url", "https://x.test/api")["id"] == 3
    assert reopened.delete_scope("t1", second["id"]) is True
    with pytest.raises(ScopeNotFound):
        reopened.delete_scope("t1", 999)
    with pytest.raises(ScopeError):
        store.add_scope("t1", "nonsense", "x")
    with pytest.raises(ScopeError):
        store.add_scope("t1", "domain", "   ")
    with pytest.raises(ScopeError):
        store.list_scope("bad/id")


# ---------------------------------------------------------------- coverage/graph
def _task_graph():
    graph = AssetGraph()
    root_id = graph.upsert_root_domain("example.test", task_id=1)
    sub_id = graph.upsert_subdomain("www.example.test", record_type="A", task_id=1)
    svc_id = graph.upsert_http_service("https://www.example.test/", task_id=1)
    other_id = graph.upsert_subdomain("other.test", record_type="A", task_id=2)
    graph.get(sub_id).evidence_ids.append(101)
    return graph, root_id, sub_id, svc_id, other_id


def test_task_coverage_filters_by_task_and_counts_tested():
    graph, root_id, sub_id, svc_id, other_id = _task_graph()
    cov = task_coverage("1", graph=graph)
    assert cov["enabled"] is True and cov["task_id"] == "1"
    assert cov["total"] == 3 and cov["tested"] == 1
    assert cov["percent"] == 33.3
    by_type = {row["type"]: row for row in cov["by_type"]}
    assert by_type["subdomain"]["total"] == 1 and by_type["subdomain"]["tested"] == 1
    assert by_type["http_service"]["tested"] == 0
    # 任务 2 的资产不混入
    cov2 = task_coverage("2", graph=graph)
    assert cov2["total"] == 2 and cov2["tested"] == 0  # subdomain + 自动生成的 root_domain
    assert task_coverage("999", graph=graph)["total"] == 0


def test_coverage_graph_nodes_edges_and_in_scope(tmp_path):
    graph, root_id, sub_id, svc_id, other_id = _task_graph()
    empty = _store(tmp_path, "empty.json")
    data = coverage_graph("1", graph=graph, scope_store=empty)
    assert data["total_assets"] == 3 and data["scope_applied"] is False
    asset_nodes = {n["asset_id"]: n for n in data["nodes"] if n["kind"] == "asset"}
    assert set(asset_nodes) == {root_id, sub_id, svc_id}
    assert all(n["in_scope"] is True for n in asset_nodes.values())
    assert any(n["kind"] == "root_domain" and n["label"] == "example.test"
               for n in data["nodes"])
    assert any(e["rel"] == "contains" and e["source"] == "domain:example.test"
               and e["target"] == f"asset:{sub_id}" for e in data["edges"])

    only_other = _store(tmp_path, "other.json")
    only_other.add_scope("1", "domain", "other.test")
    out = coverage_graph("1", graph=graph, scope_store=only_other)
    assert out["scope_applied"] is True
    assert all(n["in_scope"] is False for n in out["nodes"] if n["kind"] == "asset")

    only_other.add_scope("1", "domain", "example.test")
    hit = coverage_graph("1", graph=graph, scope_store=only_other)
    assert all(n["in_scope"] is True for n in hit["nodes"] if n["kind"] == "asset")


# ---------------------------------------------------------------- HTTP
def test_task_view_http_routes(tmp_path):
    runtime = importlib.import_module("app.routers.runtime")
    graph, root_id, sub_id, svc_id, other_id = _task_graph()
    old_graph = asset_service.set_asset_graph(graph)
    store = _store(tmp_path, "http.json")
    old_store = set_task_scope_store(store)
    orch = TaskOrchestrator(store=MemoryTaskStore())
    orch.sync_view({"taskId": "1", "state": "running"})
    old_orch = set_task_orchestrator(orch)
    app = FastAPI()
    app.include_router(runtime.router)
    client = TestClient(app)
    try:
        cov = client.get("/api/v1/runtime/tasks/1/coverage")
        assert cov.status_code == 200, cov.text
        assert cov.json()["total"] == 3

        g = client.get("/api/v1/runtime/tasks/1/coverage-graph")
        assert g.status_code == 200 and any(n["kind"] == "root_domain" for n in g.json()["nodes"])

        assert client.get("/api/v1/runtime/tasks/1/scope").json()["scope"] == []
        added = client.post("/api/v1/runtime/tasks/1/scope",
                            json={"kind": "domain", "value": "example.test", "reason": "主域"})
        assert added.status_code == 201, added.text
        sid = added.json()["scope"]["id"]
        assert client.get("/api/v1/runtime/tasks/1/scope").json()["scope"][0]["id"] == sid

        deleted = client.delete(f"/api/v1/runtime/tasks/1/scope/{sid}")
        assert deleted.status_code == 200 and deleted.json()["ok"] is True
        assert client.delete(f"/api/v1/runtime/tasks/1/scope/{sid}").status_code == 404
        bad = client.post("/api/v1/runtime/tasks/1/scope",
                          json={"kind": "domain", "value": "   "})
        assert bad.status_code in (400, 422)
    finally:
        asset_service.set_asset_graph(old_graph)
        set_task_scope_store(old_store)
        set_task_orchestrator(old_orch)
