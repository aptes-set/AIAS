"""ReasoningRuntime API.

One explicit step is exposed first; a long-running loop belongs to the
worker/orchestrator layer, not to an unbounded HTTP request.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.llm import LLMClient
from app.runtime.client import TaskRuntimeClient
from app.runtime.local_login import fetch_captcha, login as local_login
from app.runtime.reasoner import Reasoner
from app.runtime.service import ReasoningRuntime
from app.runtime.tool_router import ToolRouter

router = APIRouter(prefix="/api/v1/runtime", tags=["runtime"])


class RuntimeStepRequest(BaseModel):
    tool_name: str | None = None
    tool_args: dict[str, Any] = Field(default_factory=dict)
    user_intent: str = ""
    budget: dict[str, Any] = Field(default_factory=dict)
    read_only: bool = False
    max_risk: str = "high"


class LocalLoginRequest(BaseModel):
    username: str
    password: str
    captcha_id: str
    captcha_code: str


class WaitRequest(BaseModel):
    state: str
    payload: dict[str, Any] = Field(default_factory=dict)


def _runtime() -> ReasoningRuntime:
    return ReasoningRuntime(
        reasoner=Reasoner(LLMClient()),
        router=ToolRouter(),
        client=TaskRuntimeClient(),
    )


@router.get("/health")
async def health() -> dict[str, Any]:
    return {
        "ok": True,
        "service": "reasoning-runtime",
        "backend": TaskRuntimeClient().base_url,
    }


@router.post("/tasks/{task_id}/step")
async def step(task_id: str, request: RuntimeStepRequest) -> dict[str, Any]:
    try:
        result = await _runtime().step(
            task_id,
            tool_name=request.tool_name,
            tool_args=request.tool_args,
            user_intent=request.user_intent,
            budget=request.budget,
            read_only=request.read_only,
            max_risk=request.max_risk,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"runtime step failed: {exc}") from exc
    return {"code": 200, "message": "ok", "data": result}


@router.post("/tasks/{task_id}/wait")
async def wait(task_id: str, request: WaitRequest) -> dict[str, Any]:
    allowed = {"waiting_user", "waiting_captcha", "waiting_credential", "waiting_approval"}
    if request.state not in allowed:
        raise HTTPException(status_code=400, detail=f"state must be one of {sorted(allowed)}")
    client = TaskRuntimeClient()
    try:
        await client.transition(task_id, request.state, actor="runtime",
                                reason="runtime requested human input")
    except Exception as exc:
        raise HTTPException(status_code=409, detail=f"cannot enter waiting state: {exc}") from exc
    await client.append_event(task_id, request.state, request.payload)
    return {"code": 200, "message": "ok", "data": {"task_id": task_id, "state": request.state}}


@router.post("/tasks/{task_id}/captcha")
async def captcha(task_id: str) -> dict[str, Any]:
    client = TaskRuntimeClient()
    # A direct local-login task is created in planning; no scan step is run.
    task = await client.get_task(task_id)
    if task.get("state") == "planning":
        await client.transition(task_id, "running", actor="runtime",
                                reason="direct local login handoff")
    captcha_data = await fetch_captcha()
    try:
        await client.transition(task_id, "waiting_captcha", actor="runtime",
                                reason="local login captcha required")
    except Exception as exc:
        raise HTTPException(status_code=409, detail=f"cannot wait for captcha: {exc}") from exc
    await client.append_event(task_id, "waiting_captcha", captcha_data)
    return {"code": 200, "message": "ok", "data": captcha_data}


@router.post("/tasks/{task_id}/login")
async def login(task_id: str, request: LocalLoginRequest) -> dict[str, Any]:
    client = TaskRuntimeClient()
    try:
        result = await local_login(
            request.username, request.password,
            request.captcha_id, request.captcha_code,
        )
    except Exception as exc:
        await client.append_event(task_id, "login_failed", {"error": str(exc)})
        raise HTTPException(status_code=401, detail=str(exc)) from exc

    evidence = await client.add_evidence(
        task_id, "session", "local:/api/auth/login",
        f"local login success: {result.get('username')}",
        {k: v for k, v in result.items() if k not in ("access_token", "refresh_token")},
    )
    await client.append_event(task_id, "local_login", {
        "username": result.get("username"),
        "evidence_id": evidence.get("id"),
    })
    await client.transition(task_id, "running", actor="runtime",
                            reason="local login resumed", metadata={"evidence_id": evidence.get("id")})
    return {"code": 200, "message": "ok", "data": {
        "username": result.get("username"),
        "evidence_id": evidence.get("id"),
        "must_change_password": result.get("must_change_password"),
    }}
