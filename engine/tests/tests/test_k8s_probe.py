"""CP-7.5：K8s 只读探测单测（纯函数判定 + 假 HTTP 服务端集成）。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import pytest
import pytest_asyncio
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from core.protocols import k8s


def _ns_200():
    return {"status": 200, "body": '{"items":[{"metadata":{"name":"default"}}]}'}


def test_evaluate_anonymous_read_is_vulnerable():
    vuln, ev = k8s.evaluate_api({"status": 200, "body": '{"gitVersion":"v1.30.0"}'}, _ns_200(), {"status": 200})
    assert vuln is True
    assert ev["anonymous_namespace_read"] is True
    assert ev["namespace_count"] == 1
    assert ev["git_version"] == "v1.30.0"


def test_evaluate_401_not_vulnerable():
    vuln, ev = k8s.evaluate_api({"status": 200}, {"status": 401}, {"status": 403})
    assert vuln is False
    assert ev["auth_required"] is True


def test_evaluate_403_not_vulnerable():
    vuln, ev = k8s.evaluate_api(None, {"status": 403}, None)
    assert vuln is False
    assert ev["anonymous_namespace_read"] is False


def test_evaluate_healthz_recorded():
    _, ev = k8s.evaluate_api({"status": 200}, {"status": 401}, {"status": 200})
    assert ev["healthz_status"] == 200


def test_evaluate_bad_json_body_tolerated():
    vuln, ev = k8s.evaluate_api({"status": 200, "body": "not-json"}, {"status": 200, "body": "x"}, None)
    assert vuln is True
    assert "namespace_count" not in ev


@pytest_asyncio.fixture
async def fake_api():
    app = web.Application()
    app.router.add_get("/version", lambda r: web.json_response({"gitVersion": "v1.30.1"}))
    app.router.add_get("/api/v1/namespaces", lambda r: web.json_response({"items": []}))
    app.router.add_get("/healthz", lambda r: web.Response(text="ok"))
    client = TestClient(TestServer(app))
    await client.start_server()
    yield client
    await client.close()


@pytest.mark.asyncio
async def test_http_get_plain(fake_api):
    resp = await k8s._http_get(fake_api.server.host, fake_api.server.port, "/version", use_tls=False)
    assert resp["status"] == 200
    assert "v1.30.1" in resp["body"]


@pytest.mark.asyncio
async def test_probe_unreachable(monkeypatch):
    async def fake_try(path, host, port, timeout, use_tls=True):
        return {"error": "ConnectionRefusedError", "status": 0}

    monkeypatch.setattr(k8s, "_try", fake_try)
    res = await k8s.probe("127.0.0.1", 6443, timeout=0.5)
    assert res.reachable is False
    assert "ConnectionRefusedError" in (res.error or "")


@pytest.mark.asyncio
async def test_probe_anonymous_read(monkeypatch):
    async def fake_try(path, host, port, timeout, use_tls=True):
        if path == "/version":
            return {"status": 200, "body": '{"gitVersion":"v1.29.0"}'}
        if path.startswith("/api/v1/namespaces"):
            return _ns_200()
        if path == "/healthz":
            return {"status": 200, "body": "ok"}
        return {"error": "nope", "status": 0}

    monkeypatch.setattr(k8s, "_try", fake_try)
    res = await k8s.probe("10.0.0.1", 6443, timeout=1)
    assert res.reachable is True
    assert res.vulnerable is True
    assert res.capability == "detect"
    assert res.evidence["git_version"] == "v1.29.0"


@pytest.mark.asyncio
async def test_probe_auth_required_not_vulnerable(monkeypatch):
    async def fake_try(path, host, port, timeout, use_tls=True):
        if path == "/version":
            return {"status": 200, "body": "{}"}
        if path.startswith("/api/v1/namespaces"):
            return {"status": 403, "body": "Forbidden"}
        return {"status": 401, "body": ""}

    monkeypatch.setattr(k8s, "_try", fake_try)
    res = await k8s.probe("10.0.0.2", 6443, timeout=1)
    assert res.vulnerable is False
    assert res.evidence["auth_required"] is True


@pytest.mark.asyncio
async def test_probe_kubelet_anonymous(monkeypatch):
    async def fake_try(path, host, port, timeout, use_tls=True):
        if path == "/version":
            return {"status": 200, "body": "{}"}
        if port == 10250:
            return {"status": 200, "body": '{"items":[]}'}
        return {"status": 401, "body": ""}

    monkeypatch.setattr(k8s, "_try", fake_try)
    res = await k8s.probe("10.0.0.3", 6443, timeout=1)
    assert res.vulnerable is True
    assert res.evidence["anonymous_kubelet_pods"] is True


@pytest.mark.asyncio
async def test_probe_fallback_to_8080(monkeypatch):
    seen = []

    async def fake_try(path, host, port, timeout, use_tls=True):
        seen.append((port, use_tls))
        if port == 6443:
            return {"error": "refused", "status": 0}
        if path == "/version":
            return {"status": 200, "body": "{}"}
        return {"status": 401, "body": ""}

    monkeypatch.setattr(k8s, "_try", fake_try)
    res = await k8s.probe("10.0.0.4", 6443, timeout=0.2)
    assert res.reachable is True
    assert (8080, False) in seen
