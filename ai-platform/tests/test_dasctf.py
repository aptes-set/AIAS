"""DASCTF Bearer 适配器：不依赖真实账号。"""
from __future__ import annotations

import httpx
import pytest

from app.ctf.dasctf import DASCTFClient, DASCTFError


@pytest.mark.asyncio
async def test_list_challenges_uses_bearer_and_params():
    seen = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers.get("authorization")
        seen["url"] = str(request.url)
        return httpx.Response(200, json={"data": {"data": [{"name": "x"}], "pagination": {"total": 1}}})

    client = DASCTFClient("tok", transport=httpx.MockTransport(handler))
    try:
        body = await client.list_challenges("p1", category="WEB", solved=False)
    finally:
        await client.close()
    assert seen["auth"] == "Bearer tok"
    assert "/api/v1/practice/p1/challenges/" in seen["url"]
    assert "category=WEB" in seen["url"]
    assert body["data"]["data"][0]["name"] == "x"


@pytest.mark.asyncio
async def test_start_wait_submit():
    calls = []

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path, request.content))
        if request.method == "POST" and request.url.path.endswith("/target/"):
            return httpx.Response(202, json={"data": {"status": "pending"}})
        if request.method == "GET":
            return httpx.Response(200, json={"data": {
                "status": "running", "access_url": "http://target/"}})
        if request.method == "POST" and request.url.path.endswith("/submit/"):
            return httpx.Response(200, json={"data": {"is_correct": True}})
        if request.method == "DELETE":
            return httpx.Response(200, json={"success": True})
        return httpx.Response(404)

    client = DASCTFClient("tok", transport=httpx.MockTransport(handler))
    try:
        await client.start_target("p1", "c1")
        target = await client.wait_target("p1", "c1")
        result = await client.submit_flag("p1", "c1", "flag{x}")
        await client.destroy_target("p1", "c1")
    finally:
        await client.close()
    assert target["access_url"] == "http://target/"
    assert result["is_correct"] is True
    assert [c[0] for c in calls] == ["POST", "GET", "POST", "DELETE"]


@pytest.mark.asyncio
async def test_missing_token_rejected():
    with pytest.raises(DASCTFError):
        DASCTFClient("")
