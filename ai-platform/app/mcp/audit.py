"""MCP 调用审计（第三层，N-21）。

每次 MCP 调用都要留一条 **task_event**，形状固定：

```
mcp_call   {server, tool, args_hash, ok, latency_ms, task_id, error?}
mcp_denied {server, tool, code, reason, args_hash, task_id}
```

"走现有 runtime 事件写入路径"= 复用 :meth:`app.runtime.client.TaskRuntimeClient.append_event`
（``POST /api/internal/v1/tasks/{task_id}/events``），不另开一张表/一套存储。

为什么用队列 + 后台线程：MCP 的 stdio 调用链是**同步**的（``subprocess`` + 行读取），
而事件写入是 ``async``（httpx）。在同步路径里 ``asyncio.run`` 会踩到"已有事件循环"
（在 FastAPI worker 里就是这样），所以审计**不阻塞**调用方：入队即返回，后台线程
用独立事件循环把事件发出去；验收/单测可以 ``drain()`` 等它落地。
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import queue
import threading
import time
from collections import deque
from typing import Any

logger = logging.getLogger(__name__)

__all__ = [
    "args_hash",
    "emit",
    "drain",
    "recent",
    "clear",
    "mcp_call",
    "mcp_denied",
    "resolve_task_id",
]

MAX_RECENT = 200
_RECENT: deque[dict[str, Any]] = deque(maxlen=MAX_RECENT)
_QUEUE: "queue.Queue[dict[str, Any] | None]" = queue.Queue()
_LOCK = threading.Lock()
_WORKER: threading.Thread | None = None
_STOP = False


def args_hash(tool: str, arguments: dict[str, Any] | None = None) -> str:
    """参数指纹：工具名 + 规范化 JSON 的 sha256 前 16 位（可复现、不含明文）。"""
    payload = json.dumps({"tool": str(tool or ""), "arguments": arguments or {}},
                         ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def resolve_task_id(task_id: str = "") -> str:
    """事件要挂到任务上：显式给了就用，否则读内核上下文（worker 每任务一层）。"""
    if task_id:
        return str(task_id)
    try:
        from app.kernel.context import get_task_context  # noqa: PLC0415

        return str(get_task_context()[0] or "")
    except Exception:  # noqa: BLE001 没有上下文 = 没有任务，退化成进程内审计
        return ""


def _disabled() -> bool:
    return os.getenv("MCP_AUDIT_DISABLED", "").strip().lower() in ("1", "true", "yes", "on")


def _deliver(record: dict[str, Any]) -> None:
    task_id = str(record.get("task_id") or "")
    if not task_id:
        record["written"] = False
        record["write_error"] = "no task context (skipped backend event)"
        return
    try:
        import asyncio  # noqa: PLC0415

        from app.runtime.client import TaskRuntimeClient  # noqa: PLC0415

        client = TaskRuntimeClient()
        asyncio.run(client.append_event(task_id, record["type"], record["payload"]))
        record["written"] = True
    except Exception as exc:  # noqa: BLE001 审计失败不能反过来打断调用
        record["written"] = False
        record["write_error"] = f"{type(exc).__name__}: {exc}"
        logger.warning("MCP 审计写入失败 task=%s type=%s: %s", task_id,
                       record.get("type"), exc)


def _worker() -> None:
    while True:
        try:
            item = _QUEUE.get(timeout=0.2)
        except queue.Empty:
            if _STOP:
                return
            continue
        if item is None:
            return
        _deliver(item)


def _ensure_worker() -> None:
    global _WORKER, _STOP
    with _LOCK:
        if _WORKER is not None and _WORKER.is_alive():
            return
        _STOP = False
        _WORKER = threading.Thread(target=_worker, name="mcp-audit", daemon=True)
        _WORKER.start()


def emit(event_type: str, payload: dict[str, Any], *, task_id: str = "",
         wait: bool = False, timeout: float = 5.0) -> dict[str, Any]:
    """记录一条 MCP 事件（入队 + 后台写 task_event）。返回进程内记录。

    ``task_id`` 必须在**调用方上下文**里解析（见 :func:`resolve_task_id`）：
    后台线程没有 contextvars，等到线程里再读内核上下文一定是空的。
    """
    record = {
        "type": str(event_type),
        "payload": dict(payload or {}),
        "task_id": resolve_task_id(task_id),
        "ts": time.time(),
        "written": False,
    }
    _RECENT.append(record)
    if _disabled():
        record["write_error"] = "audit disabled (MCP_AUDIT_DISABLED)"
        return record
    _ensure_worker()
    _QUEUE.put(record)
    if wait:
        drain(timeout=timeout)
    return record


def drain(timeout: float = 5.0) -> bool:
    """等队列排空（验收/单测用）。返回 True 表示在超时内清空。"""
    deadline = time.time() + max(0.0, float(timeout))
    while time.time() < deadline:
        if _QUEUE.empty():
            # 给后台线程一点时间把最后一条落盘
            time.sleep(0.05)
            return _QUEUE.empty()
        time.sleep(0.02)
    return _QUEUE.empty()


def recent(limit: int = 50, *, event_type: str = "") -> list[dict[str, Any]]:
    rows = [dict(item) for item in list(_RECENT)]
    if event_type:
        rows = [item for item in rows if item.get("type") == event_type]
    return rows[-max(1, int(limit)):]


def clear() -> None:
    _RECENT.clear()


def mcp_call(server: str, tool: str, arguments: dict[str, Any] | None, *,
             ok: bool, latency_ms: int, task_id: str = "", error: str = "",
             wait: bool = False) -> dict[str, Any]:
    payload = {
        "server": str(server or ""),
        "tool": str(tool or ""),
        "args_hash": args_hash(tool, arguments),
        "ok": bool(ok),
        "latency_ms": int(latency_ms),
    }
    if error:
        payload["error"] = str(error)[:300]
    return emit("mcp_call", payload, task_id=task_id, wait=wait)


def mcp_denied(server: str, tool: str, *, code: str, reason: str = "",
               arguments: dict[str, Any] | None = None, task_id: str = "",
               wait: bool = False) -> dict[str, Any]:
    payload = {
        "server": str(server or ""),
        "tool": str(tool or ""),
        "code": str(code or ""),
        "reason": str(reason or "")[:400],
        "args_hash": args_hash(tool, arguments),
    }
    return emit("mcp_denied", payload, task_id=task_id, wait=wait)
