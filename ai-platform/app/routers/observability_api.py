"""A9-03：日志查询与 SSE 流（ARTEX ``/api/logs`` 对照）。

* ``GET /api/v1/logs?limit=&since=&level=&tag=``：从进程内 ``LogSink`` ring 读取；
  ``next_seq`` 供客户端增量游标。
* ``GET /api/v1/logs/stream``：SSE；订阅者队列满时丢行由 sink 的 ``dropped`` 计数；
  ``timeout`` 到点收尾，``max_events`` 可选限制条数（测试/有界客户端）。
"""
from __future__ import annotations

import asyncio
import json
import queue
import time
from typing import Any

from fastapi import APIRouter, Query, Request
from fastapi.responses import StreamingResponse

from app.logsink import get_log_sink

router = APIRouter(prefix="/api/v1", tags=["observability"])

SSE_POLL_SEC = 0.2
SSE_HEARTBEAT_SEC = 15.0


@router.get("/logs")
async def list_logs(limit: int = Query(200, ge=1, le=3000),
                    since: int = Query(0, ge=0),
                    level: str = Query("", max_length=20),
                    tag: str = Query("", max_length=64)) -> dict[str, Any]:
    sink = get_log_sink()
    rows = sink.snapshot(limit=limit, since=since, level=level, tag=tag)
    return {
        "logs": rows,
        "next_seq": sink.seq,
        "capacity": sink.capacity,
        "dropped": sink.dropped,
        "subscribers": sink.subscriber_count(),
    }


@router.get("/logs/stream")
async def stream_logs(request: Request,
                      max_events: int = Query(0, ge=0, le=10000),
                      timeout: float = Query(30.0, gt=0, le=3600)) -> StreamingResponse:
    sink = get_log_sink()
    subscriber = sink.subscribe()

    async def _events():
        sent = 0
        deadline = time.monotonic() + float(timeout)
        last_heartbeat = time.monotonic()
        try:
            yield ": connected\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    line = subscriber.get_nowait()
                except queue.Empty:
                    line = None
                if line is not None:
                    yield f"data: {json.dumps(line, ensure_ascii=False, default=str)}\n\n"
                    sent += 1
                    if max_events and sent >= max_events:
                        break
                    continue
                now = time.monotonic()
                if now >= deadline:
                    break
                if now - last_heartbeat >= SSE_HEARTBEAT_SEC:
                    yield ": heartbeat\n\n"
                    last_heartbeat = now
                await asyncio.sleep(SSE_POLL_SEC)
        finally:
            sink.unsubscribe(subscriber)

    return StreamingResponse(
        _events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
