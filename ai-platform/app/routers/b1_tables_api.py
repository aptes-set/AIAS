"""B1-02：scan_result / asset_snapshot HTTP 面（任务隔离的追加与列表）。"""
from __future__ import annotations

import threading
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.db.b1_tables import (
    add_asset_snapshot,
    add_scan_result,
    list_asset_snapshots,
    list_scan_results,
)
from app.db.conn import open_db

router = APIRouter(prefix="/api/v1", tags=["b1-tables"])

_LOCK = threading.RLock()
_CONN: Any | None = None


def get_conn() -> Any:
    global _CONN
    with _LOCK:
        if _CONN is None:
            _CONN = open_db()
        return _CONN


def set_conn(conn: Any | None) -> Any | None:
    global _CONN
    with _LOCK:
        old = _CONN
        _CONN = conn
        return old


class ScanResultIn(BaseModel):
    target: str = Field("", max_length=1024)
    tool: str = Field("", max_length=128)
    status: str = Field("", max_length=64)
    summary: str | None = Field(None, max_length=16000)


class AssetSnapshotIn(BaseModel):
    asset_id: str = Field(..., min_length=1, max_length=256)
    data: dict[str, Any] = Field(default_factory=dict)


@router.post("/tasks/{task_id}/scan-results", status_code=201,
             summary="追加一条扫描结果")
def create_scan_result(task_id: str, body: ScanResultIn) -> dict[str, Any]:
    rid = add_scan_result(get_conn(), task_id, target=body.target, tool=body.tool,
                          status=body.status, summary=body.summary)
    return {"id": rid, "task_id": task_id}


@router.get("/tasks/{task_id}/scan-results", summary="列出任务扫描结果（倒序）")
def get_scan_results(task_id: str, limit: int = Query(100, ge=1, le=500),
                     offset: int = Query(0, ge=0)) -> dict[str, Any]:
    rows = list_scan_results(get_conn(), task_id, limit=limit, offset=offset)
    return {"task_id": task_id, "items": rows, "count": len(rows)}


@router.post("/tasks/{task_id}/asset-snapshots", status_code=201,
             summary="追加一条资产快照")
def create_asset_snapshot(task_id: str, body: AssetSnapshotIn) -> dict[str, Any]:
    try:
        rid = add_asset_snapshot(get_conn(), task_id, body.asset_id, body.data)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"id": rid, "task_id": task_id, "asset_id": body.asset_id}


@router.get("/tasks/{task_id}/asset-snapshots", summary="列出任务资产快照")
def get_asset_snapshots(task_id: str, asset_id: str | None = None,
                        limit: int = Query(100, ge=1, le=500)) -> dict[str, Any]:
    rows = list_asset_snapshots(get_conn(), task_id, asset_id=asset_id, limit=limit)
    return {"task_id": task_id, "items": rows, "count": len(rows)}


__all__ = ["get_conn", "router", "set_conn"]
