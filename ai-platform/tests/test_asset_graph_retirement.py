"""W4：pivot 成功路径只写 runtime AssetGraph，不再 POST backend legacy asset-graph。"""
from __future__ import annotations

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest

from app.runtime import asset_service, pivot
from app.runtime.asset_graph import AssetGraph

_ORIGINAL_CLIENT = httpx.AsyncClient


class _Echo(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_GET(self):
        payload = json.dumps({
            "ok": True, "target": "echo", "status": 200,
            "length": 2, "body": "ok",
        }).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        return


@pytest.fixture()
def echo_port():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Echo)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield port
    srv.shutdown()
    srv.server_close()


def test_pivot_success_writes_only_runtime_graph_and_never_posts_legacy_asset_graph(
        echo_port, monkeypatch):
    task_id = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    old_graph = asset_service.set_asset_graph(AssetGraph())
    http_calls: list[tuple[str, str]] = []

    class _GuardedClient(_ORIGINAL_CLIENT):
        async def request(self, method, url, **kwargs):
            http_calls.append((str(method).upper(), str(url)))
            if str(method).upper() == "POST" and "/asset-graph" in str(url):
                raise AssertionError(f"legacy backend asset-graph write attempted: {url}")
            return await super().request(method, url, **kwargs)

    monkeypatch.setattr(pivot.httpx, "AsyncClient", _GuardedClient)
    monkeypatch.setattr(pivot, "fetch_auth_session", _auth_session)
    monkeypatch.setattr(pivot, "fetch_task_scope", _scope(echo_port))
    monkeypatch.setenv("ALLOW_INTERNAL_TARGETS", "1")

    channel = pivot.PivotChannel(
        channel_id="ch-w4", task_id=task_id, session_id="s-w4",
        entry_url=f"http://127.0.0.1:{echo_port}/proxy", param="url",
        target=f"http://127.0.0.1:{echo_port}", label="w4",
        headers={}, cookies={}, expires_at=pivot.time.time() + 600,
    )
    pivot._CHANNELS[channel.channel_id] = channel
    try:
        result = asyncio.run(pivot.exec_channel(
            task_id=task_id, channel_id=channel.channel_id, path="/internal"))
        runtime_view = asset_service.get_task_asset_view(task_id)
    finally:
        pivot.reset_channels()
        asset_service.set_asset_graph(old_graph)

    assert result["ok"] is True
    assert result["asset_graph"]["written"] is True
    assert result["asset_graph"]["source"] == "runtime_asset_graph"
    assert not [url for method, url in http_calls
                if method == "POST" and "/asset-graph" in url]

    # 兼容符号明确是只读 no-op，不产生 backend HTTP（旧 import/monkeypatch 不炸）。
    compat = asyncio.run(pivot.write_asset_node(task_id, {"host": "127.0.0.1", "port": echo_port}))
    assert compat["retired"] is True and compat["written"] is False
    assert not [url for method, url in http_calls if "/asset-graph" in url]
    # 节点确实进了共享 runtime 图（task alias），而不是只留在局部变量里。
    assert any(host["host"] == "127.0.0.1"
               for host in runtime_view.get("hosts") or [])


async def _auth_session(task_id, session_id, user_id=0):
    return {"id": session_id, "label": "w4", "role_tag": "user",
            "cookies": {"s": "1"}, "headers": {"X-Role": "user"}}


def _scope(port: int):
    async def _fetch(task_id, user_id=0):
        return {
            "task_id": task_id, "allow_hosts": ["127.0.0.1"],
            "deny_hosts": [], "allow_ports": [port],
            "roe": {"active": True, "code": "active", "reason": "w4"},
        }
    return _fetch
