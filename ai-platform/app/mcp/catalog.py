"""MCP 内置清单（第一层，N-21）。

仓库带一份"我们已经验证过怎么接"的清单：``config/mcp_builtin.json``。
清单只回答两个问题：

1. 这个 server 的**规范实现**是什么（command / env / transport）；
2. 它的**工具面**怎么分：哪些是只读（无 engagement 可连）、哪些必须要授权。

它**不**回答"现在允许连吗"——那两件事分别由 :mod:`app.mcp.state`（是否被显式
启用）和 :mod:`app.mcp.gate`（engagement / scope 授权）决定。

清单缺文件、坏 JSON、缺字段时一律返回空表（fail-closed）：不认识 = 不允许。
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

__all__ = [
    "ENV_CATALOG",
    "DEFAULT_RELATIVE",
    "catalog_path",
    "load_catalog",
    "entries",
    "names",
    "entry",
    "read_only_tools",
    "is_read_only",
    "as_servers",
    "enable_hint",
]

ENV_CATALOG = "MCP_BUILTIN_CONFIG"
DEFAULT_RELATIVE = Path("config") / "mcp_builtin.json"
CLI = "python -m app.mcp.enable"


def catalog_path(path: str | Path | None = None) -> Path:
    if path:
        return Path(path)
    override = os.getenv(ENV_CATALOG, "").strip()
    if override:
        return Path(override)
    # app/mcp/catalog.py → app/mcp → app → ai-platform
    root = Path(__file__).resolve().parents[2]
    return root / DEFAULT_RELATIVE


def _normalize(row: dict[str, Any]) -> dict[str, Any] | None:
    name = str(row.get("name") or "").strip()
    if not name:
        return None
    command = row.get("command")
    if not isinstance(command, list) or not command:
        return None
    allow = [str(item) for item in (row.get("allow") or []) if str(item).strip()]
    read_only = [str(item) for item in (row.get("read_only_tools") or []) if str(item).strip()]
    deny = [str(item) for item in (row.get("deny") or []) if str(item).strip()]
    env = row.get("env") if isinstance(row.get("env"), dict) else {}
    env = {str(k): str(v) for k, v in env.items()}
    # 身份标签：运行时靠 env.AIAS_MCP_SERVER 把"进程"和"清单项"对上，
    # 少写也补上（不带标签的 server 会被当成未纳管 → 见 gate）。
    env.setdefault("AIAS_MCP_SERVER", name)
    server_read_only = row.get("read_only")
    if server_read_only is None:
        server_read_only = bool(allow) and set(allow) == set(read_only)
    return {
        "name": name,
        "title": str(row.get("title") or name),
        "description": str(row.get("description") or ""),
        "command": [str(item) for item in command],
        "transport": str(row.get("transport") or "stdio"),
        "enabled": bool(row.get("enabled") is True),
        "read_only": bool(server_read_only),
        "target": str(row.get("target") or ""),
        "allow": allow,
        "read_only_tools": read_only,
        "deny": deny,
        "env": env,
        "timeout": float(row.get("timeout") or 10.0),
    }


def load_catalog(path: str | Path | None = None) -> dict[str, Any]:
    """读清单；返回 ``{"version", "transport", "path", "servers": {name: entry}}``。"""
    file = catalog_path(path)
    out: dict[str, Any] = {"version": None, "transport": "stdio",
                           "path": str(file), "servers": {}, "error": ""}
    if not file.is_file():
        out["error"] = f"catalog missing: {file}"
        return out
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        out["error"] = f"catalog unreadable: {type(exc).__name__}: {exc}"
        return out
    rows = data.get("servers") if isinstance(data, dict) else data
    if isinstance(data, dict):
        out["version"] = data.get("version")
        out["transport"] = str(data.get("transport") or "stdio")
    servers: dict[str, dict[str, Any]] = {}
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        entry_row = _normalize(row)
        if entry_row:
            servers[entry_row["name"]] = entry_row
    out["servers"] = servers
    return out


def entries(path: str | Path | None = None) -> list[dict[str, Any]]:
    return list(load_catalog(path)["servers"].values())


def names(path: str | Path | None = None) -> list[str]:
    return sorted(load_catalog(path)["servers"])


def entry(name: str, path: str | Path | None = None) -> dict[str, Any] | None:
    return load_catalog(path)["servers"].get(str(name or "").strip())


def read_only_tools(name_or_entry: Any) -> list[str]:
    row = name_or_entry if isinstance(name_or_entry, dict) else entry(str(name_or_entry))
    return list((row or {}).get("read_only_tools") or [])


def is_read_only(name_or_entry: Any, tool: str) -> bool:
    """工具级只读判定。

    有 ``read_only_tools`` 就以它为准（列出来的才是只读）；只有整个 server 声明
    只读、又没细列工具时，才把 ``allow`` 整体当只读。写类工具永远不算只读 ——
    否则"无 engagement 只能读"就成了摆设。
    """
    row = name_or_entry if isinstance(name_or_entry, dict) else entry(str(name_or_entry))
    if not row:
        return False
    tool = str(tool or "")
    if not tool:
        return False
    listed = list(row.get("read_only_tools") or [])
    if listed:
        return tool in set(listed)
    allow = set(row.get("allow") or [])
    return bool(row.get("read_only")) and (not allow or tool in allow)


def as_servers(path: str | Path | None = None, *, only: list[str] | None = None,
               enabled_only: bool = False) -> list[dict[str, Any]]:
    """转成 ``MCP_CONFIG`` 认识的行（name/command/allow/timeout/env）。

    ``enabled`` / ``read_only`` / ``target`` 这些额外字段对面会忽略，但保留着
    方便排障时一眼看出"这行是不是启用过的"。
    """
    from . import state as state_mod  # noqa: PLC0415 避免和 __init__ 循环

    enabled = set(state_mod.enabled_names())
    rows: list[dict[str, Any]] = []
    for row in entries(path):
        if only and row["name"] not in only:
            continue
        is_on = row["name"] in enabled
        if enabled_only and not is_on:
            continue
        rows.append({
            "name": row["name"],
            "command": row["command"],
            "allow": row["allow"],
            "timeout": row["timeout"],
            "env": row["env"],
            "enabled": is_on,
            "read_only": row["read_only"],
            "target": row["target"],
            "source": "builtin",
        })
    return rows


def enable_hint(name: str, *, path: str | Path | None = None) -> str:
    """"怎么启用"的原文提示：命令一照抄就能用（容器内外两种写法都给）。"""
    name = str(name or "<name>")
    known = names(path)
    joined = ", ".join(known) if known else "(清单为空)"
    return (
        f"MCP server `{name}` 未启用（内置清单默认 enabled=false）。启用方式：\n"
        f"  cd ai-platform && {CLI} {name}\n"
        f"  容器内：docker exec -w /app -e PYTHONPATH=/app aias-ai {CLI} {name}\n"
        f"  查看状态：{CLI} --list\n"
        f"清单里的 server：{joined}"
    )
