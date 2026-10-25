"""0.3b 集成测试：backend.write_http_exchange 入口统一脱敏（4 例）"""
from __future__ import annotations

import json
from unittest.mock import patch

import httpx
import pytest

from app.clients import backend as backend_mod


class _Resp:
    status_code = 200
    def raise_for_status(self): pass
    def json(self):
        return {"code": 200, "message": "ok", "data": {"exchangeId": 42}}


@pytest.mark.asyncio
async def test_authorization_header_masked():
    captured: dict = {}

    async def fake_post(url, json=None, headers=None):
        captured["json"] = json
        return _Resp()

    with patch("httpx.AsyncClient") as AsyncCli:
        ctx = AsyncCli.return_value.__aenter__.return_value
        ctx.post = fake_post
        await backend_mod.write_http_exchange(
            {
                "taskId": 1, "method": "POST", "url": "http://x",
                "requestHeaders": json.dumps({"Authorization": "Bearer abc123secret", "Content-Type": "application/json"}),
                "requestBody": "hello",
                "responseStatus": 200,
                "responseHeaders": json.dumps({"Content-Type": "text/plain"}),
                "responseBody": "ok",
            },
            user_id=1,
        )

    sent_headers = json.loads(captured["json"]["requestHeaders"])
    assert sent_headers["Authorization"] == "***"
    assert sent_headers["Content-Type"] == "application/json"
    assert captured["json"]["source"] == "engine"


@pytest.mark.asyncio
async def test_binary_body_omitted():
    captured: dict = {}

    async def fake_post(url, json=None, headers=None):
        captured["json"] = json
        return _Resp()

    with patch("httpx.AsyncClient") as AsyncCli:
        ctx = AsyncCli.return_value.__aenter__.return_value
        ctx.post = fake_post
        await backend_mod.write_http_exchange(
            {
                "taskId": 1, "method": "GET", "url": "http://x",
                "requestHeaders": json.dumps({}),
                "responseStatus": 200,
                "responseHeaders": json.dumps({"Content-Type": "application/octet-stream"}),
                "responseBody": b"\x00\x01\x02binary".decode("latin1"),
            },
            user_id=1,
        )

    assert captured["json"]["bodyOmitted"] == 1
    assert captured["json"]["responseBody"] in (None, "")


@pytest.mark.asyncio
async def test_oversized_body_truncated():
    captured: dict = {}

    async def fake_post(url, json=None, headers=None):
        captured["json"] = json
        return _Resp()

    huge = "A" * (2 * 1024 * 1024)  # 2 MB
    with patch("httpx.AsyncClient") as AsyncCli:
        ctx = AsyncCli.return_value.__aenter__.return_value
        ctx.post = fake_post
        await backend_mod.write_http_exchange(
            {
                "taskId": 1, "method": "GET", "url": "http://x",
                "requestHeaders": json.dumps({}),
                "responseStatus": 200,
                "responseHeaders": json.dumps({"Content-Type": "text/plain"}),
                "responseBody": huge,
            },
            user_id=1,
        )

    assert captured["json"]["bodyTruncated"] == 1
    assert len(captured["json"]["responseBody"]) < len(huge)


@pytest.mark.asyncio
async def test_cookies_masked():
    captured: dict = {}

    async def fake_post(url, json=None, headers=None):
        captured["json"] = json
        return _Resp()

    with patch("httpx.AsyncClient") as AsyncCli:
        ctx = AsyncCli.return_value.__aenter__.return_value
        ctx.post = fake_post
        await backend_mod.write_http_exchange(
            {
                "taskId": 1, "method": "GET", "url": "http://x",
                "requestHeaders": json.dumps({}),
                "requestCookies": json.dumps({"sid": "abc123", "theme": "dark"}),
                "responseStatus": 200,
                "responseHeaders": json.dumps({}),
            },
            user_id=1,
        )

    cookies = json.loads(captured["json"]["requestCookies"])
    assert cookies["sid"] == "***"
    assert cookies["theme"] == "***"