"""A1-05：agent / LLM profile / tool / MCP 管理面 HTTP 路由。

与 ARTEX ``server_mgmt.go`` 的管理接口对等：agent CRUD/运行参数/可见性、LLM profile
CRUD/激活、task 角色 LLM 解析、内置工具目录启停、MCP server 启停。

路由只做参数校验/错误映射；状态与业务规则全部在
:mod:`app.runtime.agent_registry`（JSON 原子持久化）。LLM profile 的 api_key 只写不读，
所有响应经 registry 的 ``redact`` 视图。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.runtime.agent_registry import (
    AgentRegistryError,
    get_agent_registry,
)

router = APIRouter(prefix="/api/v1", tags=["agent-admin"])


def _error(exc: AgentRegistryError) -> HTTPException:
    return HTTPException(status_code=exc.status_code,
                         detail={"code": exc.code, "message": exc.detail})


class AgentCreateRequest(BaseModel):
    key: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)


class AgentUpdateRequest(BaseModel):
    name: str | None = Field(default=None, max_length=120)
    description: str | None = Field(default=None, max_length=2000)


class AgentConfigPatch(BaseModel):
    max_turns: int | None = None
    run_seconds: int | None = None
    web_search: bool | None = None
    interactive_shell: bool | None = None
    llm_profile_id: int | None = None
    trigger_run_mode: str | None = None
    trigger_merge_mode: str | None = None
    trigger_max_parallel: int | None = None


class AgentVisibilityRequest(BaseModel):
    mcp: list[str] | None = None
    skills: list[str] | None = None
    tools: list[str] | None = None


class LLMProfileCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    provider: str = Field(min_length=1, max_length=80)
    model: str = Field(min_length=1, max_length=120)
    base_url: str = Field(default="", max_length=2048)
    api_key: str = Field(default="", max_length=4096)
    is_default: bool = False


class LLMProfilePatch(BaseModel):
    name: str | None = Field(default=None, max_length=120)
    provider: str | None = Field(default=None, max_length=80)
    model: str | None = Field(default=None, max_length=120)
    base_url: str | None = Field(default=None, max_length=2048)
    api_key: str | None = Field(default=None, max_length=4096)
    is_default: bool | None = None


class EnabledToggle(BaseModel):
    enabled: bool


# ---------------------------------------------------------------- agents
@router.get("/agents")
async def list_agents() -> dict[str, Any]:
    return {"agents": get_agent_registry().list_agents()}


@router.post("/agents", status_code=201)
async def create_agent(request: AgentCreateRequest) -> dict[str, Any]:
    try:
        agent = get_agent_registry().create_agent(
            request.key, request.name, request.description)
    except AgentRegistryError as exc:
        raise _error(exc) from exc
    return {"agent": agent}


@router.get("/agents/{agent_key}")
async def get_agent(agent_key: str) -> dict[str, Any]:
    try:
        return {"agent": get_agent_registry().get_agent(agent_key)}
    except AgentRegistryError as exc:
        raise _error(exc) from exc


@router.patch("/agents/{agent_key}")
async def update_agent(agent_key: str, request: AgentUpdateRequest) -> dict[str, Any]:
    patch = request.model_dump(exclude_unset=True)
    if not patch:
        raise HTTPException(status_code=400, detail="empty agent patch")
    try:
        agent = get_agent_registry().update_agent(agent_key, **patch)
    except AgentRegistryError as exc:
        raise _error(exc) from exc
    return {"agent": agent}


@router.delete("/agents/{agent_key}")
async def delete_agent(agent_key: str) -> dict[str, Any]:
    try:
        return get_agent_registry().delete_agent(agent_key)
    except AgentRegistryError as exc:
        raise _error(exc) from exc


@router.patch("/agents/{agent_key}/config")
async def patch_agent_config(agent_key: str, request: AgentConfigPatch) -> dict[str, Any]:
    patch = request.model_dump(exclude_unset=True)
    if not patch:
        raise HTTPException(status_code=400, detail="empty agent config patch")
    try:
        agent = get_agent_registry().update_agent_config(agent_key, patch)
    except AgentRegistryError as exc:
        raise _error(exc) from exc
    return {"agent": agent}


@router.get("/agents/{agent_key}/visibility")
async def get_agent_visibility(agent_key: str) -> dict[str, Any]:
    try:
        agent = get_agent_registry().get_agent(agent_key)
    except AgentRegistryError as exc:
        raise _error(exc) from exc
    return {"agent_key": agent_key, "visibility": agent["visibility"]}


@router.put("/agents/{agent_key}/visibility")
async def set_agent_visibility(agent_key: str,
                               request: AgentVisibilityRequest) -> dict[str, Any]:
    try:
        return get_agent_registry().set_agent_visibility(
            agent_key, mcp=request.mcp, skills=request.skills, tools=request.tools)
    except AgentRegistryError as exc:
        raise _error(exc) from exc


# ---------------------------------------------------------------- LLM profiles
@router.get("/llm-profiles")
async def list_llm_profiles() -> dict[str, Any]:
    registry = get_agent_registry()
    return {"profiles": registry.list_profiles(), "active": registry.active_profile()}


@router.post("/llm-profiles", status_code=201)
async def create_llm_profile(request: LLMProfileCreateRequest) -> dict[str, Any]:
    try:
        profile = get_agent_registry().create_profile(
            request.name, request.provider, request.model,
            base_url=request.base_url, api_key=request.api_key,
            is_default=request.is_default)
    except AgentRegistryError as exc:
        raise _error(exc) from exc
    return {"profile": profile}


@router.get("/llm-profiles/{profile_id}")
async def get_llm_profile(profile_id: int) -> dict[str, Any]:
    try:
        return {"profile": get_agent_registry().get_profile(profile_id)}
    except AgentRegistryError as exc:
        raise _error(exc) from exc


@router.patch("/llm-profiles/{profile_id}")
async def patch_llm_profile(profile_id: int, request: LLMProfilePatch) -> dict[str, Any]:
    patch = request.model_dump(exclude_unset=True)
    if not patch:
        raise HTTPException(status_code=400, detail="empty profile patch")
    try:
        profile = get_agent_registry().update_profile(profile_id, patch)
    except AgentRegistryError as exc:
        raise _error(exc) from exc
    return {"profile": profile}


@router.delete("/llm-profiles/{profile_id}")
async def delete_llm_profile(profile_id: int) -> dict[str, Any]:
    try:
        return get_agent_registry().delete_profile(profile_id)
    except AgentRegistryError as exc:
        raise _error(exc) from exc


@router.post("/llm-profiles/{profile_id}/activate")
async def activate_llm_profile(profile_id: int) -> dict[str, Any]:
    try:
        profile = get_agent_registry().activate_profile(profile_id)
    except AgentRegistryError as exc:
        raise _error(exc) from exc
    return {"profile": profile, "active": True}


# ---------------------------------------------------------------- tools / MCP
@router.get("/tools")
async def list_tools() -> dict[str, Any]:
    return {"tools": get_agent_registry().list_tools()}


@router.put("/tools/{tool_name}/enabled")
async def set_tool_enabled(tool_name: str, request: EnabledToggle) -> dict[str, Any]:
    try:
        return get_agent_registry().set_tool_enabled(tool_name, request.enabled)
    except AgentRegistryError as exc:
        raise _error(exc) from exc


@router.post("/tools/{tool_name}/reset")
async def reset_tool(tool_name: str) -> dict[str, Any]:
    return get_agent_registry().reset_tool(tool_name)


@router.get("/mcp")
async def list_mcp() -> dict[str, Any]:
    return {"servers": get_agent_registry().list_mcp_servers()}


@router.put("/mcp/{server_name}/enabled")
async def set_mcp_enabled(server_name: str, request: EnabledToggle) -> dict[str, Any]:
    try:
        return get_agent_registry().set_mcp_enabled(server_name, request.enabled)
    except AgentRegistryError as exc:
        raise _error(exc) from exc


# ---------------------------------------------------------------- task resolution
@router.get("/tasks/{task_id}/llm-resolution")
async def resolve_task_llm(task_id: str) -> dict[str, Any]:
    """按 agent→任务链→全局→环境解析 planner/worker/mainagent 的 LLM。"""
    from app.runtime.client import TaskRuntimeClient
    from app.runtime.task_orchestrator import get_task_orchestrator

    task_data: dict[str, Any] | None = None
    record = get_task_orchestrator().get(task_id)
    if record is not None:
        task_data = record.to_dict()
    else:
        try:
            task_data = await TaskRuntimeClient().get_task(task_id)
        except Exception as exc:  # noqa: BLE001 - backend 不可用/不存在都按 404
            raise HTTPException(status_code=404, detail=f"task {task_id} not found") from exc
    registry = get_agent_registry()
    roles = {
        agent_key: registry.resolve_task_role_llm(task_data, agent_key)
        for agent_key in ("mainagent", "planner", "worker")
    }
    return {"task_id": task_id, "roles": roles}
