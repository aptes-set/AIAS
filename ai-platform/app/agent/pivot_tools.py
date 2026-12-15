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

from app.security.redact import redact_obj as _redact_obj

logger = logging.getLogger(__name__)


def _pivot():
    """懒加载 app.runtime.pivot：app.runtime.__init__ 会 import executor，
    而 executor 又要 import 本模块的 schema —— 顶层 import 会成环。"""
    from app.runtime import pivot as module

    return module


def _asset_service():
    """懒加载 app.runtime.asset_service（与 _pivot 同样的 import 环规避）。"""
    from app.runtime import asset_service as module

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
                "method": {"type": "string",
                           "enum": ["GET", "HEAD", "POST", "PUT", "PATCH"],
                           "description": ("HTTP method supported by the entry (default GET); "
                                           "destructive verbs stay refused")},
                "path": {"type": "string",
                         "description": "Path appended to the channel target, e.g. /internal/flag"},
                "url": {"type": "string",
                        "description": "Absolute inner URL (overrides path); must stay in scope"},
                "body": {"type": "string", "description": "Raw request body (mode=http)"},
                "json_body": {"type": "object", "description": "JSON body (mode=http)"},
                "form": {"type": "object", "description": "Form body (mode=http)"},
                "content_type": {"type": "string",
                                 "description": "Explicit Content-Type for raw bodies"},
                "mode": {"type": "string", "enum": ["http", "proto"],
                         "description": "http (default) or a single-shot protocol request"},
                "proto": {"type": "string", "enum": ["gopher", "redis", "mysql"],
                          "description": "Protocol for mode=proto (no persistent tunnel)"},
                "proto_target": {"type": "string", "description": "host:port for mode=proto"},
                "payload": {"type": "string", "description": "gopher raw payload bytes"},
                "commands": {"type": "array",
                             "description": "redis RESP commands, e.g. [[\"SET\",\"k\",\"v\"]]"},
                "db_user": {"type": "string", "description": "mysql user for mode=proto"},
                "db_passwd": {"type": "string", "description": "mysql password for mode=proto"},
                "db_path": {"type": "string",
                            "description": "local file to read through mysql LOAD_FILE"},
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
    mode = str(args.get("mode") or "http").strip().lower() or "http"
    # A single-shot protocol request targets host:port directly; it does not go
    # through an HTTP pivot channel, so it must not require a channel_id.
    if mode != "proto" and not channel_id:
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
            mode=mode,
            proto=str(args.get("proto") or ""),
            proto_target=str(args.get("proto_target") or ""),
            payload=args.get("payload"),
            commands=args.get("commands"),
            db_user=str(args.get("db_user") or ""),
            db_passwd=str(args.get("db_passwd") or ""),
            db_path=str(args.get("db_path") or ""),
            body=args.get("body"),
            json_body=args.get("json_body"),
            form=args.get("form"),
            content_type=str(args.get("content_type") or ""),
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
    """AI 读取任务资产图：优先进程统一视图（traffic/enrich/API/pivot 都在这一张图）。

    进程视图为空时回退后端旧 pivot 图，并把节点（只含 session 引用）并入进程图，
    之后的读取直接命中进程图；返回键保持旧契约
    ``ok/task_id/version/updated_at/hosts/edges/host_count/service_count/credential_count``。
    """
    tid = _task_id_of(args, task_id)
    if not tid:
        return {"ok": False, "error": "task_id_required",
                "reason": "asset_graph_get must run inside a task"}

    view = None
    try:
        view = _asset_service().get_task_asset_view(tid)
    except Exception:  # noqa: BLE001 - 进程图读取失败仍回退后端旧图
        logger.exception("asset_graph_get process view failed")
    if view and view.get("assets"):
        return _process_graph_response(tid, view)

    try:
        graph = await _pivot().read_asset_graph(tid, user_id=user_id)
    except Exception as exc:  # noqa: BLE001
        logger.exception("asset_graph_get failed")
        return {"ok": False, "error": "asset_graph_unavailable",
                "reason": f"{type(exc).__name__}: {exc}"}

    imported = False
    try:
        outcome = _asset_service().import_legacy_asset_graph(tid, graph)
        imported = bool(outcome.get("imported"))
    except Exception:  # noqa: BLE001 - 导入失败不改变本次可读到的旧图
        logger.exception("asset_graph_get legacy import failed")
    if imported:
        try:
            refreshed = _asset_service().get_task_asset_view(tid)
        except Exception:  # noqa: BLE001
            logger.exception("asset_graph_get process view refresh failed")
            refreshed = None
        if refreshed and refreshed.get("assets"):
            return _process_graph_response(tid, refreshed, imported=True)
    return _legacy_graph_response(tid, graph, imported=imported)


def _process_graph_response(task_id: str, view: dict, *, imported: bool = False) -> dict:
    """进程任务视图 → 旧工具响应键 + AI 资产明细。"""
    hosts = view.get("hosts") or []
    services = view.get("services") or []
    credentials = view.get("credentials") or []
    return {
        "ok": True,
        "task_id": task_id,
        "version": view.get("version"),
        "updated_at": view.get("updated_at"),
        "hosts": hosts,
        "edges": view.get("edges") or [],
        "host_count": int(view.get("host_count", len(hosts)) or 0),
        "service_count": int(view.get("service_count", len(services)) or 0),
        "credential_count": int(view.get("credential_count", len(credentials)) or 0),
        "assets": view.get("assets") or [],
        "asset_ids": view.get("asset_ids") or [],
        "services": services,
        "credentials": credentials,
        "source": "process",
        "imported": bool(imported),
    }


def _legacy_credentials(raw_credentials: Any) -> list[dict]:
    """旧 backend 凭据视图：只保留 session 引用字段（其余字段一律不带）。"""
    out: list[dict] = []
    seen: set[str] = set()
    for raw in raw_credentials or []:
        if isinstance(raw, dict):
            session_id = str(raw.get("session_id") or raw.get("sessionId") or "").strip()
            if not session_id or session_id in seen:
                continue
            seen.add(session_id)
            active = raw.get("active")
            out.append({
                "session_id": session_id,
                "label": str(raw.get("label") or ""),
                "role_tag": str(raw.get("role_tag") or raw.get("roleTag") or ""),
                "active": active if isinstance(active, bool) else None,
            })
        elif isinstance(raw, str) and raw.strip() and raw.strip() not in seen:
            seen.add(raw.strip())
            out.append({"session_id": raw.strip(), "label": "", "role_tag": "",
                        "active": None})
    return out


def _legacy_graph_response(task_id: str, graph: Any, *, imported: bool = False) -> dict:
    hosts = graph.get("hosts") or []
    if isinstance(hosts, dict):
        expanded = []
        for host_name, raw_node in hosts.items():
            if isinstance(raw_node, dict):
                item = dict(raw_node)
                item.setdefault("host", host_name)
                expanded.append(item)
        hosts = expanded
    normalized_hosts: list[dict] = []
    for raw in hosts if isinstance(hosts, (list, tuple)) else []:
        if not isinstance(raw, dict):
            continue
        host_name = str(raw.get("host") or "").strip()
        if not host_name:
            continue
        safe = _redact_obj({key: value for key, value in raw.items()
                            if key != "credentials"})
        safe["host"] = host_name
        safe["credentials"] = _legacy_credentials(raw.get("credentials"))
        normalized_hosts.append(safe)
    edges = [_redact_obj(dict(item)) for item in (graph.get("edges") or [])
             if isinstance(item, dict)]
    services = [
        {**service, "host": host["host"]}
        for host in normalized_hosts for service in (host.get("services") or [])
        if isinstance(service, dict)
    ]
    credentials = [
        {**credential, "host": host["host"]}
        for host in normalized_hosts for credential in (host.get("credentials") or [])
    ]
    return {
        "ok": True,
        "task_id": task_id,
        "version": graph.get("version"),
        "updated_at": graph.get("updated_at"),
        "hosts": normalized_hosts,
        "edges": edges,
        "host_count": len(normalized_hosts),
        "service_count": len(services),
        "credential_count": len(credentials),
        "assets": [],
        "asset_ids": [],
        "services": services,
        "credentials": credentials,
        "source": "legacy",
        "imported": bool(imported),
    }


PIVOT_HANDLERS: dict[str, Any] = {
    "pivot_open": _pivot_open,
    "pivot_exec": _pivot_exec,
    "pivot_close": _pivot_close,
    "asset_graph_get": _asset_graph_get,
}
