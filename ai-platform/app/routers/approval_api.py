"""A4-03：人工在环审批 HTTP 面（挂起请求列表 / 详情 / 三选一 / 超时清理）。

所有路由穿过 ``InterceptGate`` 的真实 API：``pending_requests``、``get``、
``decide``（approve / modify / reject）、``resume``、``timeout_sweep``。
错误映射：请求不存在 404、已关闭 409、非法决策 400。审批仍写 gate 自己的
append-only 审计（decide 内部完成），这里不另造审计表。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from app.intercept.intercept_gate import (
    InterceptError,
    InvalidDecision,
    RequestClosed,
    RequestNotFound,
)
from app.kernel.policy import get_intercept_gate

router = APIRouter(tags=["approvals"])


class ApprovalDecideIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: str = Field(..., min_length=1, max_length=32)
    actor: str = Field(..., min_length=1, max_length=128)
    modified_args: dict[str, Any] | None = None
    reason: str = Field("", max_length=2000)


def _error(exc: InterceptError) -> HTTPException:
    if isinstance(exc, RequestNotFound):
        status = 404
    elif isinstance(exc, RequestClosed):
        status = 409
    else:
        status = 400
    return HTTPException(status_code=status, detail={"code": type(exc).__name__,
                                                     "message": str(exc)})


@router.get("/api/v1/approvals", summary="待人工决策的危险动作请求")
def list_approvals(task_id: str | None = None,
                   limit: int = Query(100, ge=1, le=500)) -> dict[str, Any]:
    gate = get_intercept_gate()
    rows = gate.pending_requests(task_id=task_id)[: int(limit)]
    return {"requests": [row.detail() for row in rows], "count": len(rows)}


@router.post("/api/v1/approvals/timeout-sweep", summary="把超时的挂起请求转为拒绝")
def sweep_timeouts() -> dict[str, Any]:
    gate = get_intercept_gate()
    expired = gate.timeout_sweep()
    return {"expired": [row.detail() for row in expired], "count": len(expired)}


@router.get("/api/v1/approvals/{request_id}", summary="查看单个审批请求详情")
def get_approval(request_id: str) -> dict[str, Any]:
    gate = get_intercept_gate()
    try:
        return gate.get(request_id).detail()
    except InterceptError as exc:
        raise _error(exc) from exc


@router.post("/api/v1/approvals/{request_id}/decide", summary="审批：approve / modify / reject")
def decide_approval(request_id: str, body: ApprovalDecideIn) -> dict[str, Any]:
    gate = get_intercept_gate()
    try:
        request = gate.decide(
            request_id, body.action, body.actor, body.modified_args, body.reason)
        outcome = gate.resume(request_id)
    except InterceptError as exc:
        raise _error(exc) from exc
    return {"request": request.detail(), "outcome": outcome.to_dict()}


__all__ = ["router"]
