"""A2-05 regression suite: taskmeta routes + task LLM resolution wiring."""
from __future__ import annotations

import importlib

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.runtime.agent_registry import AgentRegistry, set_agent_registry
from app.runtime.task_orchestrator import (
    MemoryTaskStore,
    TaskOrchestrator,
    set_task_orchestrator,
)
from app.routers import agent_admin_api, taskmeta_api


def test_taskmeta_router_covers_templates_categories_metadata():
    paths = {getattr(route, "path", "") for route in taskmeta_api.router.routes}
    assert "/task-templates" in paths
    assert "/task-categories" in paths
    assert "/task-metadata/schema" in paths
    assert "/task-templates/{template_id}/instantiate" in paths


def test_task_llm_resolution_http_uses_registry(tmp_path):
    reg = AgentRegistry(path=tmp_path / "agents.json")
    p = reg.create_profile("P1", "openai", "m1", api_key="sk-abc")
    reg.activate_profile(p["id"])
    old_reg = set_agent_registry(reg)
    orch = TaskOrchestrator(store=MemoryTaskStore())
    orch.sync_view({"taskId": "t1", "state": "running"})
    old_orch = set_task_orchestrator(orch)
    app = FastAPI()
    app.include_router(agent_admin_api.router)
    client = TestClient(app)
    try:
        assert callable(reg.resolve_task_role_llm)
        res = client.get("/api/v1/tasks/t1/llm-resolution")
        assert res.status_code == 200, res.text
        assert set(res.json()["roles"]) == {"mainagent", "planner", "worker"}
        assert res.json()["roles"]["worker"]["provider"] == "openai"
    finally:
        set_agent_registry(old_reg)
        set_task_orchestrator(old_orch)
