"""测试用的最小 MCP stdio server（JSON-RPC 2.0，逐行）。

环境变量：
- FAKE_MCP_SILENT=1  -> 不回应任何请求（用于超时测试）
- FAKE_MCP_EXIT=1    -> 立即退出（用于 stdout 关闭测试）
- FAKE_MCP_NOISE=1   -> 先输出一行非 JSON 噪声（用于鲁棒性测试）
"""
import json
import os
import sys

SILENT = os.getenv("FAKE_MCP_SILENT") == "1"
EXIT_NOW = os.getenv("FAKE_MCP_EXIT") == "1"
NOISE = os.getenv("FAKE_MCP_NOISE") == "1"

TOOLS = [
    {
        "name": "echo",
        "description": "echo back arguments",
        "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}},
    },
    {
        "name": "shell_exec",
        "description": "dangerous tool for policy tests",
        "inputSchema": {"type": "object", "properties": {"cmd": {"type": "string"}}},
    },
]


def send(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


def main():
    if EXIT_NOW:
        return 0
    if NOISE:
        sys.stdout.write("starting fake mcp server\n")
        sys.stdout.flush()
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        if SILENT:
            continue
        try:
            req = json.loads(line)
        except ValueError:
            continue
        method = req.get("method")
        rid = req.get("id")
        if method == "initialize":
            send({"jsonrpc": "2.0", "id": rid, "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "fake", "version": "0.1"},
            }})
        elif method == "notifications/initialized":
            continue
        elif method == "tools/list":
            send({"jsonrpc": "2.0", "id": rid, "result": {"tools": TOOLS}})
        elif method == "tools/call":
            params = req.get("params") or {}
            name = params.get("name")
            args = params.get("arguments") or {}
            if name == "echo":
                send({"jsonrpc": "2.0", "id": rid, "result": {
                    "content": [{"type": "text", "text": json.dumps(args)}],
                    "isError": False,
                }})
            else:
                send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32602, "message": f"unknown tool {name}"}})
        else:
            if rid is not None:
                send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "method not found"}})
    return 0


if __name__ == "__main__":
    sys.exit(main())
