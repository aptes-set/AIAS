"""MCP（Model Context Protocol）最小客户端（CP-7.6）。

实现 stdio transport 的 JSON-RPC 2.0 客户端，只覆盖接入外部工具所需的三件事：
``initialize`` / ``tools/list`` / ``tools/call``。

刻意不依赖官方 ``mcp`` SDK：
- 引擎/中台镜像里不必为了协议适配新增运行时依赖；
- 协议面很小（单行 JSON + id 匹配），自己实现可测、可控；
- 真正的 SDK 调用面（resources/prompts/sampling）后续按需接入。

安全约束见 ``policy.ToolPolicy``：工具名白名单 + 参数大小上限 + 危险工具拒绝。

N-21 补的两处闸门（都在本文件里，调用方零改动）：

* :meth:`StdioMcpClient.start` —— 起进程前过 :func:`app.mcp.gate.decide_start`
  （内置清单 + 是否被显式启用 + 非只读 server 是否绑了 engagement）；
* :meth:`StdioMcpClient.request` —— ``tools/call`` 过 :func:`app.mcp.gate.decide_call`
  （只读工具/engagement/scope），并把每次调用写成 ``mcp_call`` 事件、
  每次拒绝写成 ``mcp_denied`` 事件（:mod:`app.mcp.audit`）。
  未带 ``AIAS_MCP_SERVER`` 标签且不在清单里的进程按"未纳管"放行（既有
  ``MCP_CONFIG`` 白名单语义不变，见 :func:`app.mcp.gate.decide_start`）。
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import time
from typing import Any

from . import audit as audit_mod
from . import gate as gate_mod

PROTOCOL_VERSION = "2024-11-05"
SERVER_LABEL_ENV = "AIAS_MCP_SERVER"


class McpError(RuntimeError):
    pass


class McpTimeout(McpError):
    pass


class StdioMcpClient:
    def __init__(self, command: list[str], *, env: dict[str, str] | None = None,
                 timeout: float = 10.0, cwd: str | None = None,
                 server: str = ""):
        self.command = list(command)
        self.env = env
        self.timeout = timeout
        self.cwd = cwd
        self.server = str(server or (env or {}).get(SERVER_LABEL_ENV) or "")
        self._proc: subprocess.Popen | None = None
        self._queue: queue.Queue[str | None] = queue.Queue()
        self._reader: threading.Thread | None = None
        self._next_id = 0

    # -- lifecycle ------------------------------------------------------
    def authorize(self) -> Any:
        """起进程前的闸门判定（公开出来便于排障/验收直接断言）。"""
        return gate_mod.decide_start(self.server, command=self.command, env=self.env)

    def start(self) -> None:
        if self._proc is not None:
            return
        decision = self.authorize()
        if not decision.allow:
            audit_mod.mcp_denied(decision.server or self.server, "", code=decision.code,
                                 reason=decision.reason)
            raise McpError(decision.message())
        self.server = decision.server or self.server
        # 清单里的 env 是"增量"（AIAS_MCP_SERVER 之类的标签），不能整体顶替子进程环境：
        # 顶替会丢掉 PATH/HOME/SYSTEMROOT，server 直接起不来（Windows 必踩）。
        child_env = None
        if self.env:
            child_env = {**os.environ,
                         **{str(k): str(v) for k, v in self.env.items()}}
        self._proc = subprocess.Popen(
            self.command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            bufsize=1,
            env=child_env,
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
        """发一次 JSON-RPC 请求；``tools/call`` 额外过授权闸门 + 写审计。"""
        if method != "tools/call":
            return self._request_raw(method, params, timeout=timeout)

        call_params = dict(params or {})
        tool = str(call_params.get("name") or "")
        arguments = call_params.get("arguments") if isinstance(
            call_params.get("arguments"), dict) else {}
        decision = gate_mod.decide_call(self.server, tool)
        if not decision.allow:
            audit_mod.mcp_denied(decision.server or self.server, tool, code=decision.code,
                                 reason=decision.reason, arguments=arguments)
            raise McpError(decision.message())
        started = time.time()
        try:
            result = self._request_raw(method, params, timeout=timeout)
        except McpError as exc:
            audit_mod.mcp_call(decision.server or self.server, tool, arguments, ok=False,
                               latency_ms=int((time.time() - started) * 1000),
                               error=str(exc))
            raise
        audit_mod.mcp_call(decision.server or self.server, tool, arguments, ok=True,
                           latency_ms=int((time.time() - started) * 1000))
        return result

    def _request_raw(self, method: str, params: dict[str, Any] | None = None,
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
