"""MCP server 可执行文件 preflight：缺解释器/命令时在任何 spawn 之前给出诊断。"""
from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Any, Mapping

__all__ = ["preflight_entry", "require_entry"]


def _executable_exists(command: str) -> bool:
    raw = str(command or "").strip().strip('"')
    if not raw:
        return False
    candidate = Path(os.path.expanduser(raw))
    has_separator = any(sep in raw for sep in ("/", "\\"))
    if candidate.is_absolute() or has_separator:
        return candidate.is_file()
    return shutil.which(raw) is not None


def preflight_entry(entry: Mapping[str, Any]) -> dict[str, Any]:
    """检查 catalog entry 的 command[0]（解释器/可执行文件）是否存在。

    对于 ``python script.py`` 形式，command[0] 只检查解释器；script 是否存
    在由真正的 discover 进程启动错误给出（脚本缺失也带原始可执行路径）。
    返回结构固定 {ok, error, reason, command, executable}，调用方据此不启动进程。
    """
    command = entry.get("command") if isinstance(entry, Mapping) else None
    if not isinstance(command, (list, tuple)) or not command:
        return {
            "ok": False, "error": "mcp_command_missing",
            "reason": "MCP server command is missing", "command": [],
            "executable": "",
        }
    executable = str(command[0] or "").strip()
    if not _executable_exists(executable):
        return {
            "ok": False, "error": "mcp_command_not_found",
            "reason": f"MCP command/interpreter not found: {executable}",
            "command": [str(item) for item in command], "executable": executable,
        }
    return {
        "ok": True, "error": "", "reason": "", "command": [str(item) for item in command],
        "executable": executable,
    }


def require_entry(entry: Mapping[str, Any]) -> None:
    checked = preflight_entry(entry)
    if not checked["ok"]:
        raise RuntimeError(f"{checked['error']}: {checked['reason']}")
