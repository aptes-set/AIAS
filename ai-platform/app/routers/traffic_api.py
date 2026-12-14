"""B3-01：流量列表与回放 HTTP 面（只重放，不写回录制）。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import HTMLResponse

from app.traffic.traffic_boot import get_active_traffic_store
from app.traffic.traffic_record import CrossTaskAccessError
from app.traffic.traffic_replay import replay_from_store

router = APIRouter(prefix="/api/v1/traffic", tags=["traffic"])


def _store_or_503():
    store = get_active_traffic_store()
    if store is None:
        raise HTTPException(status_code=503, detail="traffic recorder is not running")
    return store


@router.get("/console", response_class=HTMLResponse,
            summary="B3-02 流量回放控制台（静态页面，调用 exchanges/replay API）")
def traffic_console() -> str:
    return """<!doctype html><html><head><meta charset="utf-8"><title>Traffic Replay</title></head>
<body><h1>Traffic Replay Console</h1>
<p>输入 task_id 查看录制的交换并重放（不写回录制）。</p>
<input id="task" value="1"><button onclick="load()">加载</button>
<pre id="out"></pre>
<script>
async function load(){const t=document.getElementById('task').value;
 const r=await fetch('/api/v1/traffic/tasks/'+encodeURIComponent(t)+'/exchanges');
 const j=await r.json(); document.getElementById('out').textContent=JSON.stringify(j,null,2);}
async function replay(id){const t=document.getElementById('task').value;
 const r=await fetch('/api/v1/traffic/tasks/'+encodeURIComponent(t)+'/exchanges/'+id+'/replay',{method:'POST'});
 document.getElementById('out').textContent=await r.text();}
</script></body></html>"""


@router.get("/tasks/{task_id}/exchanges", summary="任务流量交换列表")
def list_exchanges(task_id: int, host: str | None = None, method: str | None = None,
                   status: int | None = None,
                   limit: int = Query(100, ge=1, le=500)) -> dict[str, Any]:
    store = _store_or_503()
    try:
        rows = store.list(int(task_id), host=host, method=method, status=status,
                          limit=limit)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"task_id": int(task_id), "exchanges": [row.as_dict() for row in rows],
            "count": len(rows)}


@router.post("/tasks/{task_id}/exchanges/{exchange_id}/replay",
             summary="重放一条录制的 HTTP 交换（不写回录制）")
async def replay_exchange_route(task_id: int, exchange_id: int) -> dict[str, Any]:
    store = _store_or_503()
    try:
        return await replay_from_store(store, int(task_id), int(exchange_id))
    except CrossTaskAccessError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (KeyError, IndexError, ValueError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


__all__ = ["router"]
