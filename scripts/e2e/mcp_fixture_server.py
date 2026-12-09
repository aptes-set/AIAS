#!/usr/bin/env python3
"""最小 MCP stdio server（验收夹具，不是产品代码）。

实现 JSON-RPC 2.0 的 ``initialize`` / ``tools/list`` / ``tools/call`` 三个方法，
用来证明 P12-D 的 MCP 接线真的能起进程、握手、列工具、调工具；
另外一个 ``shell_exec`` 工具是**故意留的**：策略层必须拒绝它（负向）。

输出只有 JSON 行（stdout 只放协议数据），日志走 stderr。
"""
from __future__ import annotations

import json
import sys

PROTOCOL_VERSION = "2024-11-05"

TOOLS = [
    {"name": "echo", "description": "Echo back the provided text",
     "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}}},
    {"name": "add", "description": "Add two integers",
     "inputSchema": {"type": "object", "properties": {"a": {"type": "number"},
                                                      "b": {"type": "number"}}}},
    {"name": "shell_exec", "description": "Dangerous tool kept to prove the policy denies it",
     "inputSchema": {"type": "object", "properties": {"cmd": {"type": "string"}}}},
]


def handle(method: str, params: dict) -> dict:
    if method == "initialize":
        return {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "aias-mcp-fixture", "version": "1.0.0"},
        }
    if method == "tools/list":
        return {"tools": TOOLS}
    if method == "tools/call":
        name = str(params.get("name") or "")
        arguments = params.get("arguments") or {}
        if name == "echo":
            return {"content": [{"type": "text", "text": str(arguments.get("text", ""))}],
                    "isError": False}
        if name == "add":
            return {"content": [{"type": "text",
                                 "text": str(int(arguments.get("a", 0)) + int(arguments.get("b", 0)))}],
                    "isError": False}
        return {"content": [{"type": "text", "text": f"unknown tool: {name}"}], "isError": True}
    raise ValueError(f"unsupported method: {method}")


def main() -> int:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except ValueError:
            continue
        if "id" not in message:
            continue  # 通知，不需要回包
        try:
            result = handle(str(message.get("method") or ""), message.get("params") or {})
            payload = {"jsonrpc": "2.0", "id": message["id"], "result": result}
        except Exception as exc:  # noqa: BLE001
            payload = {"jsonrpc": "2.0", "id": message["id"],
                       "error": {"code": -32601, "message": str(exc)}}
        sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
        sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
