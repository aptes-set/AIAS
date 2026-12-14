"""A1-09 regression suite: task LLM profile-chain update + frontier endpoint."""
from __future__ import annotations

import importlib

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.runtime.agent_registry import AgentRegistry, set_agent_registry
from app.runtime.exploration import ExplorationGraph
from app.runtime.graph_registry import register_graph, reset_graph_registry
from app.runtime.task_llm import (
    TaskLLMError,
    update_task_llm_profiles,
    validate_task_profile_ids,
)
from app.runtime.task_orchestrator import (
    MemoryTaskStore,
    TaskOrchestrator,
    set_task_orchestrator,
)


def _profile_registry(tmp_path):
    reg = AgentRegistry(path=tmp_path / "agents.json")
    p1 = reg.create_profile("P1", "openai", "m1", api_key="k1")
    p2 = reg.create_profile("P2", "deepseek", "m2", api_key="k2")
    p3 = reg.create_profile("P3", "qwen", "m3", api_key="")  # 无 key：不可用
    return reg, p1["id"], p2["id"], p3["id"]


def test_validate_profile_ids_rejects_bad_duplicate_missing_nokey(tmp_path):
    reg, pid1, pid2, pid3 = _profile_registry(tmp_path)
    assert validate_task_profile_ids([pid1, pid2], registry=reg) == [pid1, pid2]
    assert validate_task_profile_ids([], registry=reg) == []
    with pytest.raises(TaskLLMError):
        validate_task_profile_ids([pid1, pid1], registry=reg)
    with pytest.raises(TaskLLMError):
        validate_task_profile_ids([0], registry=reg)
    with pytest.raises(TaskLLMError):
        validate_task_profile_ids([999], registry=reg)
    with pytest.raises(TaskLLMError):
        validate_task_profile_ids([pid3], registry=reg)  # 未设置 API Key


def test_update_task_llm_profiles_emits_switch_event_and_clears(tmp_path):
    reg, pid1, pid2, pid3 = _profile_registry(tmp_path)
    orch = TaskOrchestrator(store=MemoryTaskStore())
    orch.sync_view({"taskId": "t1", "state": "running"})
    orch.replace_llm_profiles("t1", [pid1], active_profile_id=pid1)

    result = update_task_llm_profiles(orch, "t1", [pid1, pid2],
                                      active_profile_id=pid2, registry=reg)
    assert result["llm_profile_ids"] == [pid1, pid2]
    assert result["active_llm_profile_id"] == pid2
    assert result["switch_event"]["kind"] == "task_llm_switch"
    assert result["switch_event"]["from_profile_id"] == pid1
    assert result["switch_event"]["to_profile_id"] == pid2

    same = update_task_llm_profiles(orch, "t1", [pid1, pid2],
                                    active_profile_id=pid2, registry=reg)
    assert same["switch_event"] is None  # active 没变不发事件

    with pytest.raises(TaskLLMError):
        update_task_llm_profiles(orch, "t1", [pid1, pid2],
                                 active_profile_id=pid3, registry=reg)
    with pytest.raises(TaskLLMError):
        update_task_llm_profiles(orch, "t1", [pid1], active_profile_id=pid2, registry=reg)

    cleared = update_task_llm_profiles(orch, "t1", [], registry=reg)
    assert cleared["llm_profile_ids"] == [] and cleared["active_llm_profile_id"] is None
    assert cleared["switch_event"]["to_profile_id"] is None


def test_http_llm_profiles_and_frontier(tmp_path):
    runtime = importlib.import_module("app.routers.runtime")
    reg, pid1, pid2, pid3 = _profile_registry(tmp_path)
    orch = TaskOrchestrator(store=MemoryTaskStore())
    orch.sync_view({"taskId": "t1", "state": "running"})
    graph = ExplorationGraph(exploration_id=1)
    low = graph.add_intent({"summary": "low"}, priority=1)
    high = graph.add_intent({"summary": "high"}, priority=10)
    reset_graph_registry()
    register_graph("t1", graph)
    old_r = set_agent_registry(reg)
    old_o = set_task_orchestrator(orch)
    app = FastAPI()
    app.include_router(runtime.router)
    client = TestClient(app)
    try:
        updated = client.put("/api/v1/runtime/tasks/t1/llm-profiles", json={
            "llm_profile_ids": [pid1, pid2], "active_llm_profile_id": pid2})
        assert updated.status_code == 200, updated.text
        assert updated.json()["active_llm_profile_id"] == pid2
        assert updated.json()["switch_event"]["to_profile_id"] == pid2

        bad = client.put("/api/v1/runtime/tasks/t1/llm-profiles", json={
            "llm_profile_ids": [pid1, pid1]})
        assert bad.status_code == 400

        frontier = client.get("/api/v1/runtime/tasks/t1/frontier", params={"limit": 5})
        assert frontier.status_code == 200, frontier.text
        items = frontier.json()["frontier"]
        assert [i["id"] for i in items] == [high, low]  # priority 高在前

        reset_graph_registry()
        missing = client.get("/api/v1/runtime/tasks/t1/frontier")
        assert missing.status_code == 404
    finally:
        set_agent_registry(old_r)
        set_task_orchestrator(old_o)
        reset_graph_registry()
