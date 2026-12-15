#!/usr/bin/env python3
"""Local Python MCP stdio fixture server for real-process E2E tests.

Implements JSON-RPC 2.0 initialize / tools/list / tools/call. It is never a
client double: production ``StdioMcpClient`` spawns this file as a subprocess.
"""
from __future__ import annotations

import json
import os
import sys
import time

PROTOCOL_VERSION = "2024-11-05"

TOOLS = [
    {"name": "echo", "description": "Echo back the provided text",
     "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}}},
    {"name": "add", "description": "Add two integers",
     "inputSchema": {"type": "object", "properties": {"a": {"type": "number"},
                                                      "b": {"type": "number"}}}},
    {"name": "shell_exec", "description": "Dangerous tool used to prove deny policy",
     "inputSchema": {"type": "object", "properties": {"cmd": {"type": "string"}}}},
    {"name": "slow", "description": "Sleep before replying (timeout fixture)",
     "inputSchema": {"type": "object", "properties": {"ms": {"type": "number"}}}},
]


def _tools() -> list[dict]:
    only = {item for item in os.getenv("FIXTURE_TOOLS_ONLY", "").split(",") if item}
    return [tool for tool in TOOLS if not only or tool["name"] in only]


def handle(method: str, params: dict) -> dict:
    if method == "initialize":
        return {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "aias-stdio-fixture", "version": "1.0.0"},
        }
    if method == "tools/list":
        return {"tools": _tools()}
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
        if name == "slow":
            time.sleep(max(0.0, float(arguments.get("ms", 500)) / 1000.0))
            return {"content": [{"type": "text", "text": "slow-done"}], "isError": False}
        return {"content": [{"type": "text", "text": f"unknown tool: {name}"}],
                "isError": True}
    raise ValueError(f"unsupported method: {method}")


def main() -> int:
    silent = os.getenv("FIXTURE_SILENT", "").strip() in ("1", "true", "yes")
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except ValueError:
            continue
        if "id" not in message:
            continue
        if silent:
            continue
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
    raise SystemExit(main())
