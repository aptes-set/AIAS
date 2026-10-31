"""P5 Web3/ICS 域工具测试。"""
from __future__ import annotations

import struct
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.agent.executor import TOOL_NAMES
from app.agent.ics_tools import build_modbus_read, parse_modbus_read
from app.agent.web3_tools import scan_solidity


def test_solidity_scan_rules():
    code = """
    function withdraw() public {
        require(tx.origin == owner);
        (bool ok,) = msg.sender.call{value: 1}("");
        unchecked { x += 1; }
        uint t = block.timestamp;
    }
    """
    out = scan_solidity(code)
    rules = {f["rule"] for f in out["findings"]}
    assert {"solidity.tx_origin_auth", "solidity.low_level_call",
            "solidity.unchecked", "solidity.timestamp_random"} <= rules
    assert out["risk"] == "high"


def test_modbus_build_and_parse():
    req = build_modbus_read(unit=1, address=0, count=2, function=3)
    assert req[7] == 3
    response = struct.pack(">HHHBB", 1, 0, 7, 1, 3) + bytes([4, 0x00, 0x0A, 0x00, 0x14])
    out = parse_modbus_read(response)
    assert out["values"] == [10, 20]
    assert out["unit"] == 1


def test_modbus_exception_parse():
    response = struct.pack(">HHHBBB", 1, 0, 3, 1, 0x83, 2)
    out = parse_modbus_read(response)
    assert out["error"] == "modbus exception"
    assert out["exception"] == 2


def test_tools_registered_and_schemas_valid():
    assert {"solidity_scan", "modbus_read", "modbus_parse"} <= TOOL_NAMES

@pytest.mark.asyncio
async def test_web3_rpc_read_only(monkeypatch):
    import json
    import os

    from app.agent.web3_tools import web3_rpc

    class H(BaseHTTPRequestHandler):
        def log_message(self, *args):
            return
        def do_POST(self):
            n = int(self.headers.get("content-length") or 0)
            req = json.loads(self.rfile.read(n))
            body = json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": "0x1"}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    monkeypatch.setenv("ALLOW_INTERNAL_TARGETS", "1")
    try:
        url = f"http://127.0.0.1:{httpd.server_port}"
        ok = await web3_rpc({"rpcUrl": url, "method": "eth_chainId"})
        assert ok["ok"] and ok["result"] == "0x1"
        denied = await web3_rpc({"rpcUrl": url, "method": "eth_sendTransaction"})
        assert "read-only" in denied["error"]
    finally:
        httpd.shutdown()
        httpd.server_close()
        t.join(timeout=2)
