"""MCP（Model Context Protocol）最小客户端（CP-7.6）。

实现 stdio transport 的 JSON-RPC 2.0 客户端，只覆盖接入外部工具所需的三件事：
``initialize`` / ``tools/list`` / ``tools/call``。

刻意不依赖官方 ``mcp`` SDK：
- 引擎/中台镜像里不必为了协议适配新增运行时依赖；
- 协议面很小（单行 JSON + id 匹配），自己实现可测、可控；
- 真正的 SDK 调用面（resources/prompts/sampling）后续按需接入。

安全约束见 ``policy.ToolPolicy``：工具名白名单 + 参数大小上限 + 危险工具拒绝。
"""

from __future__ import annotations

import json
import queue
import subprocess
import sys
import threading
import time
from typing import Any

PROTOCOL_VERSION = "2024-11-05"


class McpError(RuntimeError):
    pass


class McpTimeout(McpError):
    pass


class StdioMcpClient:
    def __init__(self, command: list[str], *, env: dict[str, str] | None = None,
                 timeout: float = 10.0, cwd: str | None = None):
        self.command = list(command)
        self.env = env
        self.timeout = timeout
        self.cwd = cwd
        self._proc: subprocess.Popen | None = None
        self._queue: queue.Queue[str | None] = queue.Queue()
        self._reader: threading.Thread | None = None
        self._next_id = 0

    # -- lifecycle ------------------------------------------------------
    def start(self) -> None:
        if self._proc is not None:
            return
        self._proc = subprocess.Popen(
            self.command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            bufsize=1,
            env=self.env,
            cwd=self.cwd,
        )
        self._reader = threading.Thread(target=self._pump, daemon=True)
        self._reader.start()

    def _pump(self) -> None:
        assert self._proc and self._proc.stdout
        for line in self._proc.stdout:
            self._queue.put(line)
        self._queue.put(None)

    def close(self) -> None:
        proc, self._proc = self._proc, None
        if proc is None:
            return
        try:
            if proc.stdin:
                proc.stdin.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            proc.terminate()
            proc.wait(timeout=3)
        except Exception:  # noqa: BLE001
            try:
                proc.kill()
            except Exception:  # noqa: BLE001
                pass

    def __enter__(self) -> "StdioMcpClient":
        self.start()
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # -- rpc ------------------------------------------------------------
    def _write(self, payload: dict[str, Any]) -> None:
        if not self._proc or not self._proc.stdin:
            raise McpError("client not started")
        try:
            self._proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
            self._proc.stdin.flush()
        except (BrokenPipeError, OSError) as exc:
            raise McpError("MCP server stdin closed") from exc

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        msg: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        self._write(msg)

    def request(self, method: str, params: dict[str, Any] | None = None,
                timeout: float | None = None) -> dict[str, Any]:
        if not self._proc:
            raise McpError("client not started")
        self._next_id += 1
        rid = self._next_id
        msg: dict[str, Any] = {"jsonrpc": "2.0", "id": rid, "method": method}
        if params is not None:
            msg["params"] = params
        self._write(msg)
        deadline = time.time() + (timeout or self.timeout)
        while True:
            remaining = deadline - time.time()
            if remaining <= 0:
                raise McpTimeout(f"MCP request timed out: {method}")
            try:
                line = self._queue.get(timeout=remaining)
            except queue.Empty:
                raise McpTimeout(f"MCP request timed out: {method}") from None
            if line is None:
                raise McpError("MCP server closed stdout")
            line = line.strip()
            if not line:
                continue
            try:
                data = json.loads(line)
            except ValueError:
                continue  # 忽略非 JSON 噪声（部分 server 会打日志到 stdout）
            if data.get("id") != rid:
                continue  # 通知/其它请求
            if "error" in data:
                err = data["error"] or {}
                raise McpError(f"{err.get('code')}: {err.get('message')}")
            return data.get("result") or {}

    # -- MCP surface ----------------------------------------------------
    def initialize(self) -> dict[str, Any]:
        result = self.request("initialize", {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": {"name": "sentinel-x", "version": "4.0"},
        })
        self.notify("notifications/initialized")
        return result

    def list_tools(self) -> list[dict[str, Any]]:
        result = self.request("tools/list", {})
        return list(result.get("tools") or [])

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        return self.request("tools/call", {"name": name, "arguments": arguments or {}})


def python_server(command: str) -> list[str]:
    """便捷构造：用当前解释器跑一个 python 版 MCP server 脚本。"""
    return [sys.executable, command]
