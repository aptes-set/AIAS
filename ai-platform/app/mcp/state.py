"""MCP 启用状态（用户级，N-21）。

配置分三层，这一层只管"哪些 server 被显式启用"：

1. 仓库内置清单 —— ``config/mcp_builtin.json``（:mod:`app.mcp.catalog`），**只读**，
   默认全部 ``enabled=false``；改它不算启用。
2. 用户级 state —— 本模块。``python -m app.mcp.enable <name>`` 写这里，
   默认落在 ``~/.aias/mcp_state.json``（``MCP_USER_STATE`` 可改）。
3. 运行期请求 —— ``mcp_call`` 的 server/tool 参数，再逐次过 :mod:`app.mcp.gate`。

为什么要分：仓库带的清单是"我们知道怎么接"，不是"现在就允许连"。启用是操作者
的显式动作，落在用户目录，不污染仓库、不进镜像、每台机器可以不一样。
"""
from __future__ import annotations

import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any

__all__ = [
    "state_path",
    "load_state",
    "save_state",
    "enabled_names",
    "is_enabled",
    "enable",
    "disable",
    "reset_state",
]

ENV_STATE = "MCP_USER_STATE"
DEFAULT_DIR = ".aias"
DEFAULT_FILE = "mcp_state.json"


def state_path() -> Path:
    override = os.getenv(ENV_STATE, "").strip()
    if override:
        return Path(override).expanduser()
    return Path.home() / DEFAULT_DIR / DEFAULT_FILE


def _empty() -> dict[str, Any]:
    return {"version": 1, "servers": {}}


def load_state(path: str | Path | None = None) -> dict[str, Any]:
    """读用户级 state；文件不存在/坏掉一律当成"什么都没启用"（fail-closed）。"""
    file = Path(path or state_path())
    if not file.is_file():
        return _empty()
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _empty()
    if not isinstance(data, dict):
        return _empty()
    servers = data.get("servers")
    if not isinstance(servers, dict):
        data["servers"] = {}
    return data


def save_state(state: dict[str, Any], path: str | Path | None = None) -> Path:
    """原子写（临时文件 + replace），避免半截 JSON 把启用状态读成空。"""
    file = Path(path or state_path())
    file.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(state or _empty(), ensure_ascii=False, indent=2, sort_keys=True)
    fd, tmp = tempfile.mkstemp(prefix=".mcp_state.", dir=str(file.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
        os.replace(tmp, file)
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass
    return file


def _entry(state: dict[str, Any], name: str) -> dict[str, Any] | None:
    row = (state.get("servers") or {}).get(name)
    return row if isinstance(row, dict) else None


def enabled_names(path: str | Path | None = None) -> list[str]:
    state = load_state(path)
    return sorted(name for name, row in (state.get("servers") or {}).items()
                  if isinstance(row, dict) and row.get("enabled") is True)


def is_enabled(name: str, path: str | Path | None = None) -> bool:
    if not name:
        return False
    row = _entry(load_state(path), name)
    return bool(row and row.get("enabled") is True)


def enable(name: str, *, note: str = "", path: str | Path | None = None) -> dict[str, Any]:
    name = str(name or "").strip()
    if not name:
        raise ValueError("server name required")
    state = load_state(path)
    servers = state.setdefault("servers", {})
    row = dict(servers.get(name) or {})
    row.update({"enabled": True, "enabled_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "enabled_by": os.getenv("USER") or os.getenv("USERNAME") or "operator",
                "note": note})
    servers[name] = row
    save_state(state, path)
    return row


def disable(name: str, *, path: str | Path | None = None) -> dict[str, Any]:
    state = load_state(path)
    servers = state.setdefault("servers", {})
    row = dict(servers.get(name) or {})
    row.update({"enabled": False, "disabled_at": time.strftime("%Y-%m-%dT%H:%M:%S")})
    servers[name] = row
    save_state(state, path)
    return row


def reset_state(path: str | Path | None = None) -> None:
    """把用户级 state 清空（测试/回滚用）；不删文件以外的任何东西。"""
    save_state(_empty(), path)
