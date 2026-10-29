"""CP-7.4：tool_server 新增 trivy / kube-bench 路由与协议矩阵单测。"""
import os
import sys
import tempfile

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


def _h():
    return {"X-Internal-Token": "test-token"}


@pytest.mark.asyncio
async def test_health_lists_cp7_tools(client):
    r = await client.get("/internal/tool/health")
    data = await r.json()
    assert {"trivy", "kube-bench", "kubectl"} <= set(data["tools"].keys())
    assert "k8s" in data["protocols"]


@pytest.mark.asyncio
async def test_trivy_requires_token(client):
    r = await client.post("/internal/tool/trivy", json={"target": "nginx:1.25"})
    assert r.status == 401


@pytest.mark.asyncio
async def test_trivy_requires_target(client):
    r = await client.post("/internal/tool/trivy", json={"target_type": "image"}, headers=_h())
    assert r.status == 400


@pytest.mark.asyncio
async def test_trivy_rejects_bad_target_type(client):
    r = await client.post(
        "/internal/tool/trivy",
        json={"target_type": "galaxy", "target": "x"},
        headers=_h(),
    )
    assert r.status == 400


@pytest.mark.asyncio
async def test_trivy_fs_degrades_without_binary(client, monkeypatch):
    from core.vuln_engine import trivy_scanner

    tmp = tempfile.gettempdir()
    monkeypatch.setattr(tool_server, "TRIVY_FS_ALLOWLIST", (tmp,))
    monkeypatch.setattr(trivy_scanner, "_binary", lambda: None)
    r = await client.post(
        "/internal/tool/trivy",
        json={"target_type": "fs", "target": tmp},
        headers=_h(),
    )
    body = await r.json()
    assert r.status == 200
    assert body["error"] == "trivy not installed"


@pytest.mark.asyncio
async def test_trivy_fs_outside_allowlist_rejected(client, monkeypatch):
    tmp = tempfile.gettempdir()
    monkeypatch.setattr(tool_server, "TRIVY_FS_ALLOWLIST", (tmp,))
    r = await client.post(
        "/internal/tool/trivy",
        json={"target_type": "fs", "target": os.path.abspath(os.sep)},
        headers=_h(),
    )
    assert r.status == 403


@pytest.mark.asyncio
async def test_kube_bench_requires_token(client):
    r = await client.post("/internal/tool/kube-bench", json={})
    assert r.status == 401


@pytest.mark.asyncio
async def test_kube_bench_degrades_without_binary(client, monkeypatch):
    from core.vuln_engine import kube_bench

    monkeypatch.setattr(kube_bench, "_binary", lambda: None)
    r = await client.post("/internal/tool/kube-bench", json={}, headers=_h())
    body = await r.json()
    assert body["error"] == "kube-bench not installed"
