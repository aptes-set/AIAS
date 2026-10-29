"""engine tool_server 测试：鉴权 fail-closed + nikto/sqlmap 处理器。"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import pytest
import pytest_asyncio
from aiohttp.test_utils import TestClient, TestServer

from core import tool_server


@pytest_asyncio.fixture
async def client(monkeypatch):
    monkeypatch.setattr(tool_server, "INTERNAL_TOKEN", "test-token")
    app = tool_server.create_app()
    async with TestClient(TestServer(app)) as c:
        yield c


def _auth_headers():
    return {"X-Internal-Token": "test-token"}


@pytest.mark.asyncio
async def test_health_lists_new_tools(client):
    r = await client.get("/internal/tool/health")
    assert r.status == 200
    data = await r.json()
    assert {"nmap", "nikto", "nuclei", "sqlmap"} <= set(data["tools"].keys())
    assert "memcached" in data["protocols"] and "smb" in data["protocols"]


@pytest.mark.asyncio
async def test_probe_requires_token(client):
    r = await client.post("/internal/tool/probe", json={"host": "127.0.0.1"})
    assert r.status == 401


@pytest.mark.asyncio
async def test_probe_returns_findings(client, monkeypatch):
    from core.protocols import dispatcher

    async def fake_all(host, protocols=None, timeout=4, port_overrides=None, auth=None):
        return [{
            "protocol": "memcached", "host": host, "port": 11211,
            "reachable": True, "vulnerable": True, "capability": "detect",
            "evidence": {"version": "1.6.21"}, "error": None,
        }]

    monkeypatch.setattr(dispatcher, "probe_all", fake_all)
    r = await client.post("/internal/tool/probe", json={"host": "10.0.0.5"},
                          headers=_auth_headers())
    assert r.status == 200
    data = await r.json()
    assert data["count"] == 1
    assert data["findings"][0]["protocol"] == "memcached"


@pytest.mark.asyncio
async def test_probe_requires_host(client):
    r = await client.post("/internal/tool/probe", json={}, headers=_auth_headers())
    assert r.status == 400


@pytest.mark.asyncio
async def test_nikto_requires_token(client):
    r = await client.post("/internal/tool/nikto", json={"url": "http://x"})
    assert r.status == 401


@pytest.mark.asyncio
async def test_sqlmap_requires_token(client):
    r = await client.post("/internal/tool/sqlmap", json={"url": "http://x"})
    assert r.status == 401


@pytest.mark.asyncio
async def test_nikto_parses_json_output(client, monkeypatch):
    async def fake_run(cmd, timeout, stdin_data=None):
        out_file = cmd[cmd.index("-output") + 1]
        with open(out_file, "w", encoding="utf-8") as f:
            json.dump([
                {"id": "999957", "msg": "Server leaks inodes via ETags"},
                {"id": "000123", "msg": "Missing X-Frame-Options header"},
            ], f)
        return {"exit_code": 0, "stdout": "", "stderr": "", "elapsed_ms": 12}

    monkeypatch.setattr(tool_server, "_run", fake_run)
    r = await client.post("/internal/tool/nikto", json={"url": "http://x"}, headers=_auth_headers())
    assert r.status == 200
    data = await r.json()
    assert data["count"] == 2
    assert data["findings"][0]["id"] == "999957"


@pytest.mark.asyncio
async def test_nikto_falls_back_to_stdout(client, monkeypatch):
    async def fake_run(cmd, timeout, stdin_data=None):
        return {
            "exit_code": 0,
            "stdout": "+ Server: nginx\n+ /admin/: Admin login page\n",
            "stderr": "",
            "elapsed_ms": 5,
        }

    monkeypatch.setattr(tool_server, "_run", fake_run)
    r = await client.post("/internal/tool/nikto", json={"url": "http://x"}, headers=_auth_headers())
    data = await r.json()
    assert data["count"] == 2
    assert data["findings"][0]["raw"].startswith("Server:")


@pytest.mark.asyncio
async def test_nikto_requires_url(client):
    r = await client.post("/internal/tool/nikto", json={}, headers=_auth_headers())
    assert r.status == 400
