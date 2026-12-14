"""A1-05 regression suite: agent/profile/tool/MCP management + role resolution."""
from __future__ import annotations

import importlib

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.runtime.agent_registry import (
    AgentConflict,
    AgentNotFound,
    AgentRegistry,
    AgentValidationError,
    ProfileConflict,
    ProfileNotFound,
    ProfileValidationError,
    ToolNotFound,
    McpServerNotFound,
    set_agent_registry,
)
from app.runtime.task_orchestrator import (
    MemoryTaskStore,
    TaskOrchestrator,
    set_task_orchestrator,
)


def _reg(tmp_path):
    return AgentRegistry(path=tmp_path / "agent_registry.json", clock=lambda: 1000.0)


# ---------------------------------------------------------------- agents
def test_builtin_agents_seeded_and_protected(tmp_path):
    reg = _reg(tmp_path)
    keys = [a["key"] for a in reg.list_agents()]
    assert keys[:4] == ["planner", "worker", "mainagent", "reasoner"]
    assert all(a["builtin"] for a in reg.list_agents()[:4])

    created = reg.create_agent("custom_ops", "Custom Ops", "custom agent")
    assert created["builtin"] is False and created["role"] == "assistant"
    assert reg.get_agent("custom_ops")["name"] == "Custom Ops"
    with pytest.raises(AgentConflict):
        reg.create_agent("custom_ops", "dup")
    with pytest.raises(AgentValidationError):
        reg.create_agent("Bad-Key", "bad")
    with pytest.raises(AgentValidationError):
        reg.create_agent("another", "   ")
    with pytest.raises(AgentValidationError):
        reg.update_agent("planner", name="hacked")
    with pytest.raises(AgentValidationError):
        reg.delete_agent("worker")
    with pytest.raises(AgentNotFound):
        reg.get_agent("missing")

    reg.update_agent("custom_ops", name="Custom Ops 2", description="updated")
    assert reg.get_agent("custom_ops")["description"] == "updated"
    assert reg.delete_agent("custom_ops") == {"deleted": "custom_ops"}


def test_agent_config_patch_tristate_and_visibility(tmp_path):
    reg = _reg(tmp_path)
    profile = reg.create_profile("P1", "openai", "gpt-test", api_key="sk-secret-1234")
    reg.update_agent_config("worker", {
        "max_turns": -5, "run_seconds": 30, "web_search": True,
        "interactive_shell": False, "llm_profile_id": profile["id"],
        "trigger_run_mode": "events", "trigger_merge_mode": "merge",
        "trigger_max_parallel": 3,
    })
    agent = reg.get_agent("worker")
    assert agent["max_turns"] == 0  # 负数归一为 0
    assert agent["run_seconds"] == 30 and agent["web_search"] is True
    assert agent["llm_profile_id"] == profile["id"]
    assert agent["trigger_run_mode"] == "events"

    reg.update_agent_config("worker", {"llm_profile_id": None})
    assert reg.get_agent("worker")["llm_profile_id"] is None
    with pytest.raises(AgentValidationError):
        reg.update_agent_config("worker", {"llm_profile_id": 9999})
    with pytest.raises(AgentValidationError):
        reg.update_agent_config("worker", {"bogus": 1})
    with pytest.raises(AgentValidationError):
        reg.update_agent_config("worker", {"web_search": "yes"})

    vis = reg.set_agent_visibility("worker", mcp=["filesystem", "filesystem"],
                                   skills=["api-recon"], tools=["http_get"])
    assert vis["visibility"]["mcp"] == ["filesystem"]
    assert reg.get_agent("worker")["visibility"]["skills"] == ["api-recon"]
    with pytest.raises(AgentNotFound):
        reg.set_agent_visibility("nope", mcp=[])


# ---------------------------------------------------------------- profiles
def test_profile_crud_activation_and_redaction(tmp_path):
    reg = _reg(tmp_path)
    p1 = reg.create_profile("OpenAI 1", "openai", "gpt-4o-mini",
                            base_url="https://user:pass@api.example/v1",
                            api_key="sk-super-secret", is_default=True)
    p2 = reg.create_profile("DeepSeek", "deepseek", "deepseek-chat", api_key="sk-ds")
    assert p1["api_key"] == "" and p1["api_key_set"] is True
    assert "secret" not in str(p1) and "pass" not in p1["base_url"]
    assert "***" in p1["base_url"]
    assert p1["available"] is True
    assert p2["is_default"] is False
    assert reg.active_profile()["id"] == p1["id"]

    reg.activate_profile(p2["id"])
    assert reg.active_profile()["id"] == p2["id"]
    assert reg.get_profile(p1["id"])["is_default"] is False
    with pytest.raises(ProfileConflict):
        reg.create_profile("openai 1", "openai", "x")
    with pytest.raises(ProfileValidationError):
        reg.create_profile("", "openai", "x")
    with pytest.raises(ProfileValidationError):
        reg.update_profile(p2["id"], {"model": ""})

    p1b = reg.update_profile(p1["id"], {"name": "OpenAI Renamed", "api_key": "sk-new-secret"})
    assert p1b["name"] == "OpenAI Renamed" and p1b["api_key_set"] is True
    assert reg.get_profile(p1["id"], redact=False)["api_key"] == "sk-new-secret"

    reg.update_agent_config("worker", {"llm_profile_id": p1["id"]})
    deleted = reg.delete_profile(p1["id"])
    assert deleted["deleted"] == p1["id"] and "worker" in deleted["cleared_agents"]
    assert reg.get_agent("worker")["llm_profile_id"] is None
    with pytest.raises(ProfileNotFound):
        reg.get_profile(p1["id"])


# ---------------------------------------------------------------- resolution
def test_resolve_task_role_llm_precedence(tmp_path, monkeypatch):
    reg = _reg(tmp_path)
    p_agent = reg.create_profile("Agent", "openai", "m-agent", api_key="k-agent")
    p_task = reg.create_profile("Task", "deepseek", "m-task", api_key="k-task")
    p_global = reg.create_profile("Global", "qwen", "m-global", api_key="k-global",
                                  is_default=True)

    # agent binding wins
    reg.update_agent_config("worker", {"llm_profile_id": p_agent["id"]})
    r = reg.resolve_task_role_llm({}, "worker")
    assert r["source"] == "agent_binding" and r["profile_id"] == p_agent["id"]
    assert "k-agent" not in str(r)

    # no agent binding → task chain active
    reg.update_agent_config("worker", {"llm_profile_id": None})
    r = reg.resolve_task_role_llm(
        {"llm_profile_ids": [p_task["id"]], "active_llm_profile_id": p_task["id"]}, "worker")
    assert r["source"] == "task_chain" and r["profile_id"] == p_task["id"]
    assert r["available"] is True

    # task chain active None → exhausted, no fallback to global
    r = reg.resolve_task_role_llm(
        {"llm_profile_ids": [p_task["id"]], "active_llm_profile_id": None}, "worker")
    assert r["source"] == "task_chain" and r["available"] is False
    assert "耗尽" in r["reason"]

    # task chain empty → globally active profile
    r = reg.resolve_task_role_llm({}, "planner")
    assert r["source"] == "global_profile" and r["profile_id"] == p_global["id"]

    # agent bound profile missing/unavailable falls through to task/global
    reg.update_agent_config("planner", {"llm_profile_id": p_agent["id"]})
    reg.update_profile(p_agent["id"], {"api_key": ""})
    r = reg.resolve_task_role_llm({}, "planner")
    assert r["source"] == "global_profile"

    # no profiles at all → environment fallback
    reg2 = _reg(tmp_path / "empty")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-env-secret")
    monkeypatch.setenv("DEEPSEEK_MODEL", "deepseek-env")
    r = reg2.resolve_task_role_llm({}, "worker")
    assert r["source"] == "environment" and r["available"] is True
    assert "sk-env-secret" not in str(r)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    r = reg2.resolve_task_role_llm({}, "worker")
    assert r["source"] == "global" and r["available"] is False


# ---------------------------------------------------------------- tools / MCP
def test_tool_toggle_filters_tool_router(tmp_path):
    from app.runtime.tool_router import ToolRouter

    reg = _reg(tmp_path)
    tools = reg.list_tools()
    assert tools and all("enabled" in t for t in tools)
    name = tools[0]["name"]
    old = set_agent_registry(reg)
    try:
        reg.set_tool_enabled(name, False)
        assert name not in {m["name"] for m in ToolRouter().manifests()}
        assert name not in {t["name"] for t in reg.list_tools() if t["enabled"]}
        reg.reset_tool(name)
        assert name in {m["name"] for m in ToolRouter().manifests()}
        with pytest.raises(ToolNotFound):
            reg.set_tool_enabled("no-such-tool", False)
    finally:
        set_agent_registry(old)


def test_mcp_catalog_enable_disable(tmp_path, monkeypatch):
    state_path = tmp_path / "mcp_state.json"
    monkeypatch.setenv("MCP_USER_STATE", str(state_path))
    reg = _reg(tmp_path)
    servers = reg.list_mcp_servers()
    assert servers, "builtin mcp catalog should not be empty"
    name = servers[0]["name"]

    reg.set_mcp_enabled(name, True)
    by_name = {s["name"]: s for s in reg.list_mcp_servers()}
    assert by_name[name]["enabled"] is True
    reg.set_mcp_enabled(name, False)
    by_name = {s["name"]: s for s in reg.list_mcp_servers()}
    assert by_name[name]["enabled"] is False
    with pytest.raises(McpServerNotFound):
        reg.set_mcp_enabled("no-such-server", True)


# ---------------------------------------------------------------- persistence
def test_registry_persists_agents_profiles_and_disabled_tools(tmp_path):
    path = tmp_path / "state.json"
    first = AgentRegistry(path=path)
    first.create_agent("persisted", "Persisted")
    profile = first.create_profile("PersistProfile", "openai", "m", api_key="sk-x")
    first.update_agent_config("persisted", {"llm_profile_id": profile["id"]})
    first.update_agent_config("persisted", {"web_search": True})
    tools = first.list_tools()
    first.set_tool_enabled(tools[0]["name"], False)

    second = AgentRegistry(path=path)
    assert second.get_agent("persisted")["web_search"] is True
    assert second.get_agent("persisted")["llm_profile_id"] == profile["id"]
    assert second.list_profiles()[0]["api_key"] == ""
    assert second.get_profile(profile["id"], redact=False)["api_key"] == "sk-x"
    assert tools[0]["name"] in second.disabled_tools()


# ---------------------------------------------------------------- HTTP
def test_agent_admin_http_routes(tmp_path, monkeypatch):
    monkeypatch.setenv("MCP_USER_STATE", str(tmp_path / "mcp_state.json"))
    router_mod = importlib.import_module("app.routers.agent_admin_api")
    reg = _reg(tmp_path)
    old = set_agent_registry(reg)
    orch_old = set_task_orchestrator(TaskOrchestrator(store=MemoryTaskStore()))
    app = FastAPI()
    app.include_router(router_mod.router)
    client = TestClient(app)
    try:
        assert client.get("/api/v1/agents").status_code == 200
        created = client.post("/api/v1/agents", json={"key": "ops", "name": "Ops"})
        assert created.status_code == 201
        assert created.json()["agent"]["key"] == "ops"
        assert client.post("/api/v1/agents", json={"key": "ops", "name": "dup"}).status_code == 409

        prof = client.post("/api/v1/llm-profiles", json={
            "name": "HTTP Profile", "provider": "openai", "model": "m",
            "api_key": "sk-http-secret", "is_default": True})
        assert prof.status_code == 201
        pid = prof.json()["profile"]["id"]
        assert "sk-http-secret" not in prof.text

        cfg = client.patch("/api/v1/agents/ops/config",
                           json={"llm_profile_id": pid, "max_turns": 3})
        assert cfg.status_code == 200
        assert cfg.json()["agent"]["llm_profile_id"] == pid
        cleared = client.patch("/api/v1/agents/ops/config", json={"llm_profile_id": None})
        assert cleared.status_code == 200
        assert cleared.json()["agent"]["llm_profile_id"] is None

        vis = client.put("/api/v1/agents/ops/visibility",
                         json={"mcp": ["filesystem"], "tools": ["http_get"]})
        assert vis.status_code == 200 and vis.json()["visibility"]["mcp"] == ["filesystem"]

        tools = client.get("/api/v1/tools").json()["tools"]
        tname = tools[0]["name"]
        off = client.put(f"/api/v1/tools/{tname}/enabled", json={"enabled": False})
        assert off.status_code == 200 and off.json()["enabled"] is False
        assert client.post(f"/api/v1/tools/{tname}/reset").json()["enabled"] is True

        mcp = client.get("/api/v1/mcp").json()["servers"]
        assert mcp
        assert client.put(f"/api/v1/mcp/{mcp[0]['name']}/enabled",
                          json={"enabled": False}).status_code == 200

        assert client.post(f"/api/v1/llm-profiles/{pid}/activate").status_code == 200
        assert client.get("/api/v1/llm-profiles").json()["active"]["id"] == pid

        # task resolution 路由：任务记录来自 orchestrator
        from app.runtime.task_orchestrator import get_task_orchestrator

        get_task_orchestrator().sync_view({"taskId": "t1", "state": "running"})
        resolved = client.get("/api/v1/tasks/t1/llm-resolution")
        assert resolved.status_code == 200
        assert set(resolved.json()["roles"]) == {"mainagent", "planner", "worker"}
        assert resolved.json()["roles"]["worker"]["profile_id"] == pid

        assert client.get("/api/v1/agents/nope").status_code == 404
        assert client.patch("/api/v1/agents/planner", json={"name": "x"}).status_code == 400
    finally:
        set_agent_registry(old)
        set_task_orchestrator(orch_old)
