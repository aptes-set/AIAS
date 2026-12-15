"""A1-11：MCP tool 发现与缓存（ARTEX ``discoverAndCacheMCP`` / ``pgMCPTools``）。

MCP 清单（``app.mcp.catalog``）只描述"怎么连"；这里真正起一次 stdio MCP 连接，
``initialize`` + ``tools/list``，把工具（name/description/input_schema）按 server
缓存到 JSON（``AIAS_MCP_TOOLS_CACHE``，默认 data/mcp_tools_cache.json）。

* 成功缓存 TTL 3600s，失败缓存 TTL 60s（避免每次刷新都重打坏 server，又能较快恢复）；
* ``force=True`` / HTTP ``/refresh`` 绕过缓存；
* 工具数上限 500，单工具 schema 原样保留（不执行任何工具）；
* 未在 catalog 出现的 server 返回 ``unknown MCP server``，不缓存、不启动进程；
* raw stdio 调用失败只返回结构化 error（不抛给 HTTP），由上层决定 UI 提示。

边界：缓存是进程级 JSON 文件（跨 worker 共享需要共享盘）；stdio 客户端的使用受
``app.mcp.gate`` 管理（测试注入 client_factory 绕开真实子进程）；HTTP detail 只读缓存，
不执行 tool/call。
"""
from __future__ import annotations

import copy
import json
import logging
import os
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable, Mapping

from app.mcp import catalog
from app.mcp.client import StdioMcpClient
from app.mcp.preflight import preflight_entry

logger = logging.getLogger(__name__)

ENV_TOOLS_CACHE = "AIAS_MCP_TOOLS_CACHE"
OK_TTL_SEC = 3600.0
ERROR_TTL_SEC = 60.0
MAX_TOOLS = 500


def _atomic_write(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".mcp_tools.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass


class MCPToolCache:
    def __init__(self, *, path: str | os.PathLike[str] | None = None,
                 clock: Callable[[], float] | None = None,
                 ok_ttl: float = OK_TTL_SEC, error_ttl: float = ERROR_TTL_SEC) -> None:
        self._path = Path(path).expanduser() if path else self._default_path()
        self._clock = clock or time.time
        self.ok_ttl = float(ok_ttl)
        self.error_ttl = float(error_ttl)
        self._lock = threading.RLock()
        self._entries: dict[str, dict[str, Any]] = {}
        self._load()
        self._file_stamp = self._stat()

    def _stat(self) -> tuple[int, int] | None:
        try:
            info = self._path.stat()
        except OSError:
            return None
        return int(info.st_mtime_ns), int(info.st_size)

    def refresh_from_disk(self) -> bool:
        """API / 其它进程刷新缓存后，让已存在的单例看到最新工具表。"""
        with self._lock:
            stamp = self._stat()
            if stamp == self._file_stamp:
                return False
            self._load()
            self._file_stamp = stamp
            return True

    @staticmethod
    def _default_path() -> Path:
        override = (os.getenv(ENV_TOOLS_CACHE) or "").strip()
        if override:
            return Path(override).expanduser()
        return Path(__file__).resolve().parents[2] / "data" / "mcp_tools_cache.json"

    def _load(self) -> None:
        if not self._path.exists():
            self._entries = {}
            return
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            logger.warning("mcp tool cache %s unreadable: %s", self._path, exc)
            return
        servers = raw.get("servers") if isinstance(raw, Mapping) else None
        if isinstance(servers, Mapping):
            self._entries = {str(k): dict(v) for k, v in servers.items()
                             if isinstance(v, Mapping)}

    def _save_locked(self) -> None:
        try:
            _atomic_write(self._path, {"version": 1, "servers": self._entries})
            self._file_stamp = self._stat()
        except OSError as exc:
            logger.warning("mcp tool cache save failed: %s", exc)

    def get(self, server: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._entries.get(str(server))
            return copy.deepcopy(row) if row is not None else None

    def is_fresh(self, entry: Mapping[str, Any] | None, *, now: float | None = None) -> bool:
        if not entry:
            return False
        stamp = float(entry.get("fetched_at") or 0.0)
        at = float(self._clock() if now is None else now)
        ttl = self.ok_ttl if entry.get("ok") else self.error_ttl
        return (at - stamp) <= ttl and at >= stamp - ttl

    def put(self, server: str, *, tools: list[dict[str, Any]], ok: bool,
            error: str = "", fetched_at: float | None = None) -> dict[str, Any]:
        stamp = float(self._clock() if fetched_at is None else fetched_at)
        row = {"server": str(server), "tools": list(tools), "count": len(tools),
               "ok": bool(ok), "error": str(error or ""), "fetched_at": stamp}
        with self._lock:
            self._entries[str(server)] = row
            self._save_locked()
        return copy.deepcopy(row)

    def clear(self, server: str | None = None) -> int:
        with self._lock:
            if server is None:
                count = len(self._entries)
                self._entries.clear()
            else:
                count = 1 if self._entries.pop(str(server), None) is not None else 0
            if count:
                self._save_locked()
            return count

    def list_servers(self) -> list[dict[str, Any]]:
        with self._lock:
            return [copy.deepcopy(self._entries[name]) for name in sorted(self._entries)]

    def task_ids(self) -> list[str]:
        with self._lock:
            return sorted(self._entries)


def _normalize_tools(raw_tools: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for raw in list(raw_tools or [])[:MAX_TOOLS]:
        if not isinstance(raw, Mapping):
            continue
        name = str(raw.get("name") or "").strip()
        if not name:
            continue
        schema = raw.get("inputSchema")
        if schema is None:
            schema = raw.get("input_schema")
        out.append({
            "name": name,
            "description": str(raw.get("description") or ""),
            "input_schema": copy.deepcopy(schema) if schema is not None else {},
        })
    return out


def discover_server_tools(server: str, *, cache: MCPToolCache | None = None,
                          catalog_entry: Mapping[str, Any] | None = None,
                          client_factory: Callable[[Mapping[str, Any]], Any] | None = None,
                          force: bool = False,
                          now: float | None = None) -> dict[str, Any]:
    """发现(或取缓存)一个 MCP server 的 tools；失败返回结构化 error。"""
    name = str(server or "").strip()
    store = cache or get_tool_cache()
    entry = dictionary_entry = catalog_entry
    if dictionary_entry is None:
        entry = catalog.entry(name)
    if not isinstance(entry, Mapping):
        return {"server": name, "tools": [], "count": 0, "ok": False,
                "error": "unknown MCP server", "fetched_at": float(store._clock()),
                "cached": False}
    snap = store.get(name)
    if not force and store.is_fresh(snap, now=now):
        result = dict(snap or {})
        result["cached"] = True
        return result
    command = entry.get("command")
    if not isinstance(command, list) or not command:
        result = {"server": name, "tools": [], "count": 0, "ok": False,
                  "error": "MCP server command missing",
                  "fetched_at": float(now if now is not None else store._clock()),
                  "cached": False}
        store.put(name, tools=[], ok=False, error=result["error"],
                  fetched_at=result["fetched_at"])
        return result
    checked = preflight_entry(entry)
    if not checked["ok"]:
        result = {"server": name, "tools": [], "count": 0, "ok": False,
                  "error": f"{checked['error']}: {checked['reason']}",
                  "error_code": checked["error"],
                  "fetched_at": float(now if now is not None else store._clock()),
                  "cached": False}
        store.put(name, tools=[], ok=False, error=result["error"],
                  fetched_at=result["fetched_at"])
        return result
    env = dict(entry.get("env") or {})
    timeout = float(entry.get("timeout") or 10.0)
    factory = client_factory or (
        lambda cfg: StdioMcpClient(list(cfg["command"]), env=dict(cfg.get("env") or {}),
                                   timeout=float(cfg.get("timeout") or 10.0), server=name))
    try:
        client = factory(entry)
        with client as session:
            session.initialize()
            tools = _normalize_tools(session.list_tools())
        stamp = float(now if now is not None else store._clock())
        row = store.put(name, tools=tools, ok=True, error="", fetched_at=stamp)
        row["cached"] = False
        return row
    except Exception as exc:  # noqa: BLE001 - 结构化错误给 HTTP/UI
        stamp = float(now if now is not None else store._clock())
        logger.warning("discover MCP %s failed: %s", name, exc)
        row = store.put(name, tools=[], ok=False,
                        error=f"{type(exc).__name__}: {exc}"[:500], fetched_at=stamp)
        row["cached"] = False
        return row


def list_cached_tools(*, cache: MCPToolCache | None = None) -> list[dict[str, Any]]:
    return (cache or get_tool_cache()).list_servers()


# ---------------------------------------------------------------- 单例
_LOCK = threading.RLock()
_DEFAULT: MCPToolCache | None = None


def get_tool_cache() -> MCPToolCache:
    global _DEFAULT
    with _LOCK:
        if _DEFAULT is None:
            _DEFAULT = MCPToolCache()
        return _DEFAULT


def set_tool_cache(cache: MCPToolCache | None) -> MCPToolCache | None:
    global _DEFAULT
    with _LOCK:
        old = _DEFAULT
        _DEFAULT = cache
        return old


def reset_tool_cache() -> None:
    global _DEFAULT
    with _LOCK:
        _DEFAULT = None


__all__ = [
    "ENV_TOOLS_CACHE", "ERROR_TTL_SEC", "MCPToolCache", "MAX_TOOLS", "OK_TTL_SEC",
    "discover_server_tools", "get_tool_cache", "list_cached_tools", "reset_tool_cache",
    "set_tool_cache",
]
