"""P7-2 / P7-3 tool 层：pivot_open / pivot_exec / pivot_close / asset_graph_get。

约定（与其他 *_tools.py 一致）：
- 导出 ``PIVOT_TOOL_SCHEMAS``（OpenAI function schema 列表）与 ``PIVOT_HANDLERS``（name -> async handler）；
- handler 签名 ``(args: dict, user_id: int = 0, task_id: str = "")``，由 kernel 按 ToolSpec.extra 传参；
- **永不抛异常**：失败一律 ``{"ok": false, "error": ..., "reason": ...}``（契约 I8）；
- 越界目标返回 ``out_of_scope``，不返回"提示"、不降级成建议（契约 I5）。

注册（由 lead 统一接线，见 P7-CONTRACT §8）：
    ToolSpec("pivot_open",  PIVOT_HANDLERS["pivot_open"],  extra=("user_id", "task_id"),
             side_effects="write", risk="medium", domains=("network",))
"""
from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)


def _pivot():
    """懒加载 app.runtime.pivot：app.runtime.__init__ 会 import executor，
    而 executor 又要 import 本模块的 schema —— 顶层 import 会成环。"""
    from app.runtime import pivot as module

    return module

TOOL_PIVOT_OPEN = {
    "type": "function",
    "function": {
        "name": "pivot_open",
        "description": (
            "Open an internal pivot channel through an already-authenticated entry point "
            "(e.g. a logged-in proxy endpoint found on the target). The channel carries an "
            "auth_session of the CURRENT task, has a TTL, is observable (channel_id) and can be "
            "closed. Both the entry and the inner target must be inside the task scope."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string",
                               "description": "auth_session id of this task (see session_create)"},
                "entry_url": {"type": "string",
                              "description": "Pivot entry, e.g. http://lab-l2-edge:18200/proxy"},
                "target": {"type": "string",
                           "description": "Inner base URL reachable only from the entry, "
                                          "e.g. http://lab-l2-app-internal:18201"},
                "param": {"type": "string",
                          "description": "Query parameter the entry proxies (default: url)"},
                "ttl_seconds": {"type": "integer", "minimum": 30, "maximum": 7200,
                                "description": "Channel lifetime in seconds (default 900)"},
                "label": {"type": "string", "description": "Free-form channel label"},
            },
            "required": ["session_id", "entry_url", "target"],
        },
    },
}

TOOL_PIVOT_EXEC = {
    "type": "function",
    "function": {
        "name": "pivot_exec",
        "description": (
            "Send one request through a pivot channel to an inner target. Targets outside the "
            "task scope are rejected with error=out_of_scope and no request is sent. On success "
            "the inner host/service is recorded in the task asset graph."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "channel_id": {"type": "string", "description": "Channel id from pivot_open"},
                "method": {"type": "string", "enum": ["GET", "HEAD"],
                           "description": "HTTP method supported by the entry (default GET)"},
                "path": {"type": "string",
                         "description": "Path appended to the channel target, e.g. /internal/flag"},
                "url": {"type": "string",
                        "description": "Absolute inner URL (overrides path); must stay in scope"},
            },
            "required": ["channel_id"],
        },
    },
}

TOOL_PIVOT_CLOSE = {
    "type": "function",
    "function": {
        "name": "pivot_close",
        "description": "Close a pivot channel and record it (further pivot_exec calls return channel_closed).",
        "parameters": {
            "type": "object",
            "properties": {
                "channel_id": {"type": "string", "description": "Channel id from pivot_open"},
            },
            "required": ["channel_id"],
        },
    },
}

TOOL_ASSET_GRAPH_GET = {
    "type": "function",
    "function": {
        "name": "asset_graph_get",
        "description": (
            "Read the internal asset graph of the current task: hosts -> services -> credential "
            "references (auth_session ids, never plaintext cookies)."
        ),
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
}

PIVOT_TOOL_SCHEMAS = [
    TOOL_PIVOT_OPEN,
    TOOL_PIVOT_EXEC,
    TOOL_PIVOT_CLOSE,
    TOOL_ASSET_GRAPH_GET,
]


def _task_id_of(args: dict, task_id: str) -> str:
    return str(args.get("task_id") or task_id or "").strip()


async def _pivot_open(args: dict, user_id: int = 0, task_id: str = "") -> dict:
    tid = _task_id_of(args, task_id)
    try:
        return await _pivot().open_channel(
            task_id=tid,
            session_id=str(args.get("session_id") or args.get("sessionId") or "").strip(),
            entry_url=str(args.get("entry_url") or args.get("entryUrl") or "").strip(),
            target=str(args.get("target") or "").strip(),
            param=str(args.get("param") or "url"),
            ttl_seconds=args.get("ttl_seconds", args.get("ttlSeconds")),
            label=str(args.get("label") or ""),
            user_id=user_id,
        )
    except Exception as exc:  # noqa: BLE001 工具层不抛异常
        logger.exception("pivot_open failed")
        return {"ok": False, "error": "pivot_open_failed", "reason": f"{type(exc).__name__}: {exc}"}


async def _pivot_exec(args: dict, user_id: int = 0, task_id: str = "") -> dict:
    tid = _task_id_of(args, task_id)
    channel_id = str(args.get("channel_id") or args.get("channelId") or "").strip()
    if not channel_id:
        return {"ok": False, "error": "channel_id_required",
                "reason": "pivot_exec needs a channel_id from pivot_open"}
    try:
        return await _pivot().exec_channel(
            task_id=tid,
            channel_id=channel_id,
            method=str(args.get("method") or "GET"),
            path=str(args.get("path") or ""),
            url=str(args.get("url") or ""),
            user_id=user_id,
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("pivot_exec failed")
        return {"ok": False, "error": "pivot_exec_failed", "reason": f"{type(exc).__name__}: {exc}"}


async def _pivot_close(args: dict, user_id: int = 0, task_id: str = "") -> dict:
    tid = _task_id_of(args, task_id)
    channel_id = str(args.get("channel_id") or args.get("channelId") or "").strip()
    if not channel_id:
        return {"ok": False, "error": "channel_id_required", "reason": "pivot_close needs a channel_id"}
    try:
        return _pivot().close_channel(task_id=tid, channel_id=channel_id)
    except Exception as exc:  # noqa: BLE001
        logger.exception("pivot_close failed")
        return {"ok": False, "error": "pivot_close_failed", "reason": f"{type(exc).__name__}: {exc}"}


async def _asset_graph_get(args: dict, user_id: int = 0, task_id: str = "") -> dict:
    tid = _task_id_of(args, task_id)
    if not tid:
        return {"ok": False, "error": "task_id_required",
                "reason": "asset_graph_get must run inside a task"}
    try:
        graph = await _pivot().read_asset_graph(tid, user_id=user_id)
    except Exception as exc:  # noqa: BLE001
        logger.exception("asset_graph_get failed")
        return {"ok": False, "error": "asset_graph_unavailable",
                "reason": f"{type(exc).__name__}: {exc}"}
    hosts = graph.get("hosts") or []
    return {
        "ok": True,
        "task_id": tid,
        "version": graph.get("version"),
        "updated_at": graph.get("updated_at"),
        "hosts": hosts,
        "edges": graph.get("edges") or [],
        "host_count": len(hosts),
        "service_count": sum(len(host.get("services") or []) for host in hosts),
        "credential_count": sum(len(host.get("credentials") or []) for host in hosts),
    }


PIVOT_HANDLERS: dict[str, Any] = {
    "pivot_open": _pivot_open,
    "pivot_exec": _pivot_exec,
    "pivot_close": _pivot_close,
    "asset_graph_get": _asset_graph_get,
}
