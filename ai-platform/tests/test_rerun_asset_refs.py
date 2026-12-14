"""A1-08 regression suite: graph registry + rerun intent/blocked + asset refs."""
from __future__ import annotations

import importlib

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.runtime.exploration import EdgeKind, ExplorationGraph
from app.runtime.graph_registry import (
    GraphRegistry,
    get_graph,
    register_graph,
    reset_graph_registry,
    unregister_graph,
)
from app.runtime.rerun import (
    RerunConflict,
    RerunError,
    RerunNotFound,
    asset_refs,
    rerun_blocked,
    rerun_intent,
)
from app.runtime.task_orchestrator import (
    MemoryTaskStore,
    TaskOrchestrator,
    set_task_orchestrator,
)


def _graph_with_blocked():
    graph = ExplorationGraph(exploration_id=1, label="t1")
    i1 = graph.add_intent({"summary": "blocked net"}, anchors=[77])
    i2 = graph.add_intent({"summary": "blocked auth"}, anchors=[77])
    graph.block_intent(i1, "network down")
    graph.block_intent(i2, "provider outage")
    finding = graph.add_finding(i1, payload={"title": "SQL injection", "severity": "high"},
                                asset_ids=[77])
    fact = graph.add_fact(i1, {"summary": "endpoint returns 200"})
    graph._link(fact, EdgeKind.ASSET, 77)  # 测试补一条 fact--asset 边
    return graph, i1, i2, finding, fact


def test_graph_registry_roundtrip():
    reg = GraphRegistry()
    graph = ExplorationGraph()
    old = reg.register("t1", graph)
    assert old is None and reg.get("t1") is graph and reg.has("t1")
    other = ExplorationGraph()
    assert reg.register("t1", other, replace=False) is graph
    assert reg.get("t1") is graph
    reg.register("t1", other)
    assert reg.get("t1") is other
    assert reg.task_ids() == ["t1"]
    assert reg.unregister("t1") is True and reg.get("t1") is None
    assert reg.unregister("t1") is False


def test_rerun_intent_reopens_and_revives_task():
    graph, i1, i2, finding, fact = _graph_with_blocked()
    reset_graph_registry()
    register_graph("t1", graph)
    try:
        orch = TaskOrchestrator(store=MemoryTaskStore())
        orch.sync_view({"taskId": "t1", "state": "done"})
        result = rerun_intent(orch, "t1", i1, reason="retry")
        assert result["reopened"] == i1 and result["revived"] is True
        assert graph.get_intent(i1).state.value == "queued"
        assert orch.get("t1").status == "running"
        with pytest.raises(RerunConflict):
            rerun_intent(orch, "t1", i1)  # 已 queued 不可再重跑
        with pytest.raises(RerunNotFound):
            rerun_intent(orch, "t1", 99999)
    finally:
        reset_graph_registry()


def test_rerun_blocked_batch_uses_reopen_blocked_intents():
    graph, i1, i2, finding, fact = _graph_with_blocked()
    reset_graph_registry()
    register_graph("t1", graph)
    try:
        orch = TaskOrchestrator(store=MemoryTaskStore())
        orch.sync_view({"taskId": "t1", "state": "running"})
        orch.apply_pause("t1")
        result = rerun_blocked(orch, "t1")  # 内部走 reopen_blocked_intents
        assert result["reopened"] == 2 and result["revived"] is True
        assert graph.get_intent(i1).state.value == "queued"
        assert graph.get_intent(i2).state.value == "queued"
        assert orch.get("t1").paused is False
        # 没有 blocked 时 count=0，不改任务
        assert rerun_blocked(orch, "t1")["reopened"] == 0
    finally:
        reset_graph_registry()


def test_asset_refs_groups_nodes_by_kind():
    graph, i1, i2, finding, fact = _graph_with_blocked()
    reset_graph_registry()
    register_graph("t1", graph)
    try:
        refs = asset_refs("t1", 77)
        assert {r["id"] for r in refs["intents"]} == {i1, i2}
        assert {r["id"] for r in refs["facts"]} == {fact}
        assert [r["id"] for r in refs["findings"]] == [finding]
        assert all(r["state"] for r in refs["findings"])
    finally:
        reset_graph_registry()


def test_missing_graph_and_bad_asset_id():
    reset_graph_registry()
    orch = TaskOrchestrator(store=MemoryTaskStore())
    orch.sync_view({"taskId": "t1", "state": "running"})
    with pytest.raises(RerunNotFound):
        rerun_intent(orch, "t1", 1)
    with pytest.raises(RerunNotFound):
        asset_refs("t1", 1)
    graph = ExplorationGraph()
    register_graph("t1", graph)
    try:
        with pytest.raises(RerunError):
            asset_refs("t1", 0)
    finally:
        reset_graph_registry()


# ---------------------------------------------------------------- HTTP
def test_rerun_and_asset_refs_http_routes():
    runtime = importlib.import_module("app.routers.runtime")
    graph, i1, i2, finding, fact = _graph_with_blocked()
    reset_graph_registry()
    register_graph("t1", graph)
    orch = TaskOrchestrator(store=MemoryTaskStore())
    orch.sync_view({"taskId": "t1", "state": "done"})
    old_o = set_task_orchestrator(orch)
    app = FastAPI()
    app.include_router(runtime.router)
    client = TestClient(app)
    try:
        refs = client.get("/api/v1/runtime/tasks/t1/asset-refs", params={"asset_id": 77})
        assert refs.status_code == 200, refs.text
        assert len(refs.json()["findings"]) == 1

        rerun = client.post(f"/api/v1/runtime/tasks/t1/intents/{i1}/rerun",
                            json={"reason": "manual"})
        assert rerun.status_code == 200, rerun.text
        assert rerun.json()["reopened"] == i1
        assert orch.get("t1").status == "running"

        batch = client.post("/api/v1/runtime/tasks/t1/intents/rerun-blocked", json={})
        assert batch.status_code == 200 and batch.json()["reopened"] == 1

        conflict = client.post(f"/api/v1/runtime/tasks/t1/intents/{i1}/rerun", json={})
        assert conflict.status_code == 409
        missing = client.post("/api/v1/runtime/tasks/t1/intents/99999/rerun", json={})
        assert missing.status_code == 404
    finally:
        set_task_orchestrator(old_o)
        reset_graph_registry()
