"""B5-01：统一拦截审计查询 HTTP 面（asset + intent 两层合并）。

两个策略单例各自维护 append-only 的 InterceptAudit；本路由只读 query，不写审计：
``GET /api/v1/intercept/audit`` 支持 task_id/request_id/actor/action/tool/result/时间窗
与 layer 过滤，合并后按 ``at`` 降序（newest_first=true 默认）返回并带 ``layer`` 标签；
``GET /api/v1/intercept/audit/{layer}/{seq}`` 按层 + seq 取单条。合并时只读两个策略的
``history(limit=None)``，不改策略状态，也不绕过 append-only 语义。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from app.routers.asset_intercept_api import get_policy as get_asset_policy
from app.routers.intent_intervention_api import get_policy as get_intent_policy

router = APIRouter(prefix="/api/v1/intercept", tags=["intercept"])


def _collect(*, task_id: str = "", request_id: str = "", actor: str = "",
             action: str = "", tool: str = "", result: str = "",
             since: float | None = None, until: float | None = None,
             layer: str = "all") -> list[dict[str, Any]]:
    wanted = (layer or "all").strip().lower()
    filters = {
        "task_id": task_id or None, "request_id": request_id or None,
        "actor": actor or None, "action": action or None, "tool": tool or None,
        "result": result or None, "since": since, "until": until,
        "limit": None, "newest_first": False,
    }
    rows: list[dict[str, Any]] = []
    if wanted in ("all", "asset", "asset_intercept"):
        for item in get_asset_policy().history(**filters):
            rows.append({**item, "layer": "asset"})
    if wanted in ("all", "intent", "intent_intervention"):
        for item in get_intent_policy().history(**filters):
            rows.append({**item, "layer": "intent"})
    return rows


@router.get("/audit", summary="合并的拦截审计查询（asset/intent 两层，可按层过滤）")
def list_intercept_audit(
    task_id: str = Query("", max_length=256),
    request_id: str = Query("", max_length=256),
    actor: str = Query("", max_length=256),
    action: str = Query("", max_length=128),
    tool: str = Query("", max_length=256),
    result: str = Query("", max_length=128),
    layer: str = Query("all", max_length=32),
    since: float | None = None,
    until: float | None = None,
    limit: int = Query(100, ge=1, le=500),
    newest_first: bool = True,
) -> dict[str, Any]:
    rows = _collect(task_id=task_id, request_id=request_id, actor=actor, action=action,
                    tool=tool, result=result, since=since, until=until, layer=layer)
    rows.sort(key=lambda row: (float(row.get("at") or 0.0), int(row.get("seq") or 0),
                               str(row.get("layer") or "")),
              reverse=bool(newest_first))
    total = len(rows)
    rows = rows[: int(limit)]
    return {"records": rows, "count": len(rows), "total": total,
            "layer": (layer or "all"), "newest_first": bool(newest_first)}


@router.get("/audit/{layer}/{seq}", summary="按层 + seq 取一条拦截审计")
def get_intercept_audit(layer: str, seq: int) -> dict[str, Any]:
    want = str(layer or "").strip().lower()
    rows = [item for item in _collect(layer=want) if int(item.get("seq") or -1) == int(seq)]
    if not rows:
        raise HTTPException(status_code=404, detail=f"intercept audit {layer}/{seq} not found")
    return rows[0]


__all__ = ["router"]
