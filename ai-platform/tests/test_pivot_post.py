"""N-25 前半：pivot 通道放开 POST/PUT/PATCH（含 body 三种编码）+ 负向不回归。

用本地 HTTP 回显 server 当"靶场入口"，scope/ROE 走 monkeypatch（真后端在
scripts/e2e/verify_pivot.py 里验）。核心断言：

* POST / PUT / PATCH 打得出去，body 原样回显（raw / json / form 三种编码）；
* DELETE 仍被拒（``method_not_supported_by_channel`` + ``destructive=true``）；
* 没有 channel 时仍是 ``channel_id_required``（负向用例不回归）。
"""
from __future__ import annotations

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.runtime import pivot


class _Echo(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _reply(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        envelope = {
            "ok": True,
            "target": "echo",
            "status": 200,
            "method": self.command,
            "content_type": self.headers.get("Content-Type") or "",
            "body": body.decode("utf-8", "replace"),
            "query": self.path,
        }
        payload = json.dumps(envelope, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    do_GET = _reply
    do_POST = _reply
    do_PUT = _reply
    do_PATCH = _reply
    do_DELETE = _reply

    def log_message(self, *args) -> None:  # 测试输出保持干净
        return


@pytest.fixture()
def echo():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Echo)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield port
    srv.shutdown()
    srv.server_close()


@pytest.fixture()
def channel(echo, monkeypatch):
    pivot.reset_channels()
    port = echo
    scope = {
        "task_id": "t-pivot",
        "allow_hosts": ["127.0.0.1"],
        "deny_hosts": [],
        "allow_ports": [port],
        "roe": {"active": True, "code": "active", "reason": "unit test"},
    }

    async def fake_scope(task_id: str, user_id: int = 0) -> dict:
        return dict(scope)

    async def fake_asset(task_id: str, node: dict, user_id: int = 0) -> dict:
        return {"hosts": [node.get("host")]}

    monkeypatch.setattr(pivot, "fetch_task_scope", fake_scope)
    monkeypatch.setattr(pivot, "write_asset_node", fake_asset)
    ch = pivot.PivotChannel(
        channel_id="ch-unit", task_id="t-pivot", session_id="s-unit",
        entry_url=f"http://127.0.0.1:{port}/proxy", param="url",
        target=f"http://127.0.0.1:{port}", label="unit",
        headers={}, cookies={}, expires_at=pivot.time.time() + 600,
    )
    pivot._CHANNELS[ch.channel_id] = ch
    yield ch
    pivot.reset_channels()


def _exec(**kwargs):
    kwargs.setdefault("task_id", "t-pivot")
    kwargs.setdefault("channel_id", "ch-unit")
    return asyncio.run(pivot.exec_channel(**kwargs))


# ---------------------------------------------------------------- 写方法


def test_methods_include_write_verbs():
    for verb in ("GET", "HEAD", "POST", "PUT", "PATCH"):
        assert verb in pivot.CHANNEL_METHODS
    assert "DELETE" not in pivot.CHANNEL_METHODS
    assert "DELETE" in pivot.DESTRUCTIVE_METHODS


def test_post_raw_body_is_echoed(channel):
    out = _exec(method="POST", path="/echo", body="name=admin&role=root")
    assert out["ok"] is True, out
    assert out["method"] == "POST"
    assert out["body_encoding"] == "raw"
    assert out["request_body_bytes"] == len("name=admin&role=root")
    assert "name=admin&role=root" in out["body_preview"]
    assert out["upstream_status"] == 200


def test_put_json_body_is_echoed(channel):
    out = _exec(method="PUT", path="/echo", json_body={"role": "admin", "id": 7})
    assert out["ok"] is True, out
    assert out["method"] == "PUT"
    assert out["body_encoding"] == "json"
    assert '"role": "admin"' in out["body_preview"]


def test_patch_form_body_is_echoed(channel):
    out = _exec(method="PATCH", path="/echo", form={"a": "1", "b": "2"})
    assert out["ok"] is True, out
    assert out["body_encoding"] == "form"
    assert "a=1" in out["body_preview"] and "b=2" in out["body_preview"]


def test_post_without_body_is_allowed(channel):
    out = _exec(method="POST", path="/echo")
    assert out["ok"] is True, out
    assert out["body_encoding"] == "none"
    assert out["request_body_bytes"] == 0


def test_get_is_still_supported(channel):
    out = _exec(method="GET", path="/echo")
    assert out["ok"] is True, out
    assert out["method"] == "GET"


# ---------------------------------------------------------------- 负向


def test_delete_is_still_rejected(channel):
    out = _exec(method="DELETE", path="/echo")
    assert out["ok"] is False
    assert out["error"] == "method_not_supported_by_channel"
    assert out["destructive"] is True
    assert "DELETE" in out["reason"]
    assert out["allowed_methods"] == list(pivot.CHANNEL_METHODS)


def test_body_on_get_is_rejected(channel):
    out = _exec(method="GET", path="/echo", body="x=1")
    assert out["ok"] is False
    assert out["error"] == "body_not_allowed_for_method"


def test_body_too_large_is_rejected(channel):
    out = _exec(method="POST", path="/echo", body="x" * (pivot.MAX_BODY + 1))
    assert out["ok"] is False
    assert out["error"] == "body_too_large"
    assert out["limit"] == pivot.MAX_BODY


def test_no_channel_still_requires_channel_id():
    from app.agent.pivot_tools import PIVOT_HANDLERS

    out = asyncio.run(PIVOT_HANDLERS["pivot_exec"]({}, user_id=0, task_id="t-pivot"))
    assert out["ok"] is False
    assert out["error"] == "channel_id_required"
    assert "channel_id" in out["reason"]


def test_exec_channel_without_channel_id_reports_channel_id_required():
    out = asyncio.run(pivot.exec_channel(task_id="t-pivot", method="POST", path="/echo"))
    assert out["ok"] is False
    assert out["error"] == "channel_id_required"


# ---------------------------------------------------------------- proto 挂载点


def test_proto_mode_rejects_unknown_protocol():
    out = asyncio.run(pivot.exec_channel(task_id="t-pivot", mode="proto", proto="socks",
                                         proto_target="127.0.0.1:1"))
    assert out["ok"] is False
    assert out["error"] == "proto_not_supported"
    assert set(out["supported"]) == {"gopher", "redis", "mysql"}


def test_proto_mode_requires_task():
    out = asyncio.run(pivot.exec_channel(task_id="", mode="proto", proto="gopher",
                                         proto_target="127.0.0.1:1", payload=b"x"))
    assert out["ok"] is False
    assert out["error"] == "task_id_required"


def test_proto_mode_keeps_scope_gate(channel):
    """mode=proto 也走 ROE/scope：scope 外的端口必须被拒（一个字节都不发）。"""
    out = asyncio.run(pivot.exec_channel(task_id="t-pivot", mode="proto", proto="gopher",
                                         proto_target="127.0.0.1:9", payload=b"x"))
    assert out["ok"] is False
    assert out["error"] == "out_of_scope"
    assert out["layer"] in ("scope", "egress", "roe")


def test_proto_mode_gopher_writes_event(channel, monkeypatch, echo):
    """mode=proto 打通后必须写 proto_once 事件（含 bytes_sent/bytes_recv）。"""
    import socket

    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]

    def serve() -> None:
        conn, _ = srv.accept()
        conn.recv(128)
        conn.sendall(b"OK")
        conn.close()

    threading.Thread(target=serve, daemon=True).start()
    captured: list[dict] = []

    async def fake_emit(task_id: str, event_type: str, payload: dict) -> bool:
        captured.append({"task_id": task_id, "type": event_type, "payload": payload})
        return True

    monkeypatch.setattr(pivot, "fetch_task_scope", pivot.fetch_task_scope)
    async def scope_with_port(task_id: str, user_id: int = 0) -> dict:
        return {"allow_hosts": ["127.0.0.1"], "deny_hosts": [], "allow_ports": [port],
                "roe": {"active": True, "code": "active"}}

    monkeypatch.setattr(pivot, "fetch_task_scope", scope_with_port)
    monkeypatch.setattr(pivot, "_emit_event", fake_emit)
    out = asyncio.run(pivot.exec_channel(task_id="t-pivot", mode="proto", proto="gopher",
                                         proto_target=f"127.0.0.1:{port}", payload=b"PING"))
    srv.close()
    assert out["ok"] is True, out
    assert out["bytes_sent"] == 4
    assert out["bytes_recv"] == 2
    assert captured and captured[0]["type"] == "proto_once"
    payload = captured[0]["payload"]
    assert set(payload) >= {"proto", "target", "bytes_sent", "bytes_recv"}
    assert payload["target"] == f"127.0.0.1:{port}"
