"""A4-04：任务级拦截规则 HTTP（list/create/update/delete/toggle）。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app.runtime.task_intercept_rules import (
    TaskInterceptRuleError,
    TaskInterceptRuleNotFound,
    get_task_intercept_rule_store,
)

router = APIRouter(tags=["intercept-rules"])


class RuleCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: str = Field("block", max_length=16)
    kind: str = Field("asset", max_length=32)
    pattern: str = Field(..., min_length=1, max_length=2048)
    note: str = Field("", max_length=1000)
    enabled: bool = True


class RuleUpdateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: str | None = Field(None, max_length=16)
    kind: str | None = Field(None, max_length=32)
    pattern: str | None = Field(None, min_length=1, max_length=2048)
    note: str | None = Field(None, max_length=1000)
    enabled: bool | None = None


def _store():
    return get_task_intercept_rule_store()


@router.get("/api/v1/tasks/{task_id}/intercept-rules",
            summary="列出任务级拦截规则")
def list_rules(task_id: str) -> dict[str, Any]:
    try:
        rows = _store().list_rules(task_id)
    except TaskInterceptRuleError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"task_id": task_id, "rules": [r.to_dict() for r in rows],
            "count": len(rows)}


@router.post("/api/v1/tasks/{task_id}/intercept-rules", status_code=201,
             summary="新增任务级拦截规则")
def create_rule(task_id: str, body: RuleCreateIn) -> dict[str, Any]:
    try:
        rule = _store().create(task_id, action=body.action, kind=body.kind,
                               pattern=body.pattern, note=body.note, enabled=body.enabled)
    except TaskInterceptRuleError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return rule.to_dict()


@router.put("/api/v1/tasks/{task_id}/intercept-rules/{rule_id}",
            summary="修改任务级拦截规则")
def update_rule(task_id: str, rule_id: int, body: RuleUpdateIn) -> dict[str, Any]:
    try:
        rule = _store().update(task_id, rule_id, action=body.action, kind=body.kind,
                               pattern=body.pattern, note=body.note, enabled=body.enabled)
    except TaskInterceptRuleNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except TaskInterceptRuleError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return rule.to_dict()


@router.delete("/api/v1/tasks/{task_id}/intercept-rules/{rule_id}",
               summary="删除任务级拦截规则")
def delete_rule(task_id: str, rule_id: int) -> dict[str, Any]:
    try:
        removed = _store().delete(task_id, rule_id)
    except TaskInterceptRuleError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not removed:
        raise HTTPException(status_code=404, detail=f"rule {rule_id} not found")
    return {"deleted": rule_id, "ok": True}


@router.post("/api/v1/tasks/{task_id}/intercept-rules/{rule_id}/toggle",
             summary="启用/停用任务级拦截规则")
def toggle_rule(task_id: str, rule_id: int) -> dict[str, Any]:
    try:
        rule = _store().toggle(task_id, rule_id)
    except TaskInterceptRuleNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except TaskInterceptRuleError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return rule.to_dict()


__all__ = ["router"]
