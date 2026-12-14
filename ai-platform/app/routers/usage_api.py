"""A9-05：命令 / 工具统计 / LLM 记录与用量 / webui 清单 HTTP 面。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from app.runtime import usage_views

router = APIRouter(prefix="/api/v1", tags=["usage"])


@router.get("/commands", summary="工具/命令调用历史")
def commands(task_id: str = "", tool: str = "",
             limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0)
             ) -> dict[str, Any]:
    return usage_views.list_commands(task_id=task_id, tool=tool, limit=limit, offset=offset)


@router.get("/tool-stats", summary="全工具用量汇总")
def tool_stats() -> dict[str, Any]:
    return usage_views.tool_stats()


@router.get("/llm-records", summary="LLM 录制记录分页/过滤")
def list_records(task_id: str = "", intent_id: str = "", provider: str = "",
                 model: str = "", ok: bool | None = Query(None),
                 limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0)
                 ) -> dict[str, Any]:
    return usage_views.list_llm_records(
        task_id=task_id, intent_id=intent_id, provider=provider, model=model,
        ok=ok, limit=limit, offset=offset)


@router.get("/llm-records/{record_id}", summary="单条 LLM 录制")
def get_record(record_id: str) -> dict[str, Any]:
    row = usage_views.get_llm_record(record_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"llm record {record_id} not found")
    return row


@router.delete("/llm-records/{record_id}", summary="删除单条 LLM 录制")
def delete_record(record_id: str) -> dict[str, Any]:
    if not usage_views.delete_llm_record(record_id):
        raise HTTPException(status_code=404, detail=f"llm record {record_id} not found")
    return {"ok": True, "deleted": record_id}


@router.get("/llm-usage", summary="LLM 用量统计")
def llm_usage() -> dict[str, Any]:
    return usage_views.llm_usage_stats()


@router.get("/llm-token-by-model", summary="按模型 token 聚合")
def token_by_model() -> dict[str, Any]:
    rows = usage_views.token_by_model()
    return {"models": rows, "count": len(rows)}


@router.get("/llm-tasks", summary="有 LLM 记录的任务用量")
def llm_tasks(limit: int = Query(100, ge=1, le=500)) -> dict[str, Any]:
    rows = usage_views.llm_tasks(limit=limit)
    return {"tasks": rows, "count": len(rows)}


@router.get("/webui/manifest", summary="webui 静态资源存在性清单")
def webui_manifest() -> dict[str, Any]:
    return usage_views.webui_manifest()


__all__ = ["router"]
