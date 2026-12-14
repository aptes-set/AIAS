"""B5-02：记住/撤销同类动作的 HTTP 面（复用 InterceptGate 的任务内记忆）。

路由只做三件事：列出某任务已记住的 pattern、对已批准请求 remember、按 pattern 或
request_id forget。记忆本身仍是 gate 进程内字典 + append-only 审计，不另造存储。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from app.intercept.intercept_gate import (
    InterceptError,
    InvalidDecision,
    RequestNotFound,
)
from app.kernel.policy import get_intercept_gate

router = APIRouter(tags=["intercept-remember"])


class RememberIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: str = Field(..., min_length=1, max_length=128)
    actor: str = Field(..., min_length=1, max_length=128)
    reason: str = Field("", max_length=2000)


class ForgetIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pattern: str = Field(..., min_length=1, max_length=512)
    actor: str = Field(..., min_length=1, max_length=128)
    reason: str = Field("", max_length=2000)


def _error(exc: InterceptError) -> HTTPException:
    if isinstance(exc, RequestNotFound):
        return HTTPException(status_code=404, detail={"code": "RequestNotFound",
                                                       "message": str(exc)})
    if isinstance(exc, InvalidDecision):
        return HTTPException(status_code=400, detail={"code": "InvalidDecision",
                                                       "message": str(exc)})
    return HTTPException(status_code=400, detail={"code": type(exc).__name__,
                                                   "message": str(exc)})


@router.get("/api/v1/intercept/remembered", summary="查询任务内已记住的同类动作 pattern")
def list_remembered(task_id: str | None = None) -> dict[str, Any]:
    gate = get_intercept_gate()
    patterns = gate.remembered_patterns(task_id)
    return {"task_id": task_id if task_id is not None else gate.task_id,
            "patterns": patterns, "count": len(patterns)}


@router.post("/api/v1/intercept/remembered", summary="对已批准请求记住同类动作")
def remember_pattern(body: RememberIn) -> dict[str, Any]:
    gate = get_intercept_gate()
    try:
        pattern = gate.remember(body.request_id, body.actor, reason=body.reason)
    except InterceptError as exc:
        raise _error(exc) from exc
    return {"request_id": body.request_id, "pattern": pattern, "remembered": True}


@router.post("/api/v1/intercept/remembered/forget", summary="撤销记忆（pattern 或 request_id）")
def forget_pattern(body: ForgetIn) -> dict[str, Any]:
    gate = get_intercept_gate()
    try:
        removed = gate.forget(body.pattern, body.actor, reason=body.reason)
    except InterceptError as exc:
        raise _error(exc) from exc
    return {"pattern": body.pattern, "forgotten": bool(removed)}


__all__ = ["router"]
