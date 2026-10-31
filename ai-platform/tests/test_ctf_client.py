"""P7：CTF 登录/选题/附件/提交（httpx MockTransport，不联网）。"""
from __future__ import annotations

import httpx
import pytest

from app.agent.executor import TOOL_NAMES
from app.ctf.client import CTFClient, reset_clients, safe_name


def _transport(calls):
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path, request.content, request.headers.get("cookie")))
        if request.url.path == "/login":
            return httpx.Response(200, text="ok", headers={"set-cookie": "sid=abc; Path=/"})
        if request.url.path == "/api/challenges":
            return httpx.Response(200, json={"items": [{"id": 1, "title": "web"}]})
        if request.url.path == "/api/submit":
            return httpx.Response(200, json={"correct": True})
        if request.url.path == "/files/a.zip":
            return httpx.Response(200, content=b"PK\x03\x04demo")
        return httpx.Response(404)

    return httpx.MockTransport(handler)


@pytest.mark.asyncio
async def test_login_list_submit_and_attachment(tmp_path):
    calls = []
    client = CTFClient("http://ctf.test", transport=_transport(calls))
    login = await client.login("/login", "alice", "secret")
    assert login["ok"] is True
    assert login["cookies"] == ["sid"]
    assert b"username=alice" in calls[0][2]

    listing = await client.list_challenges("/api/challenges")
    assert listing["ok"] is True
    assert "web" in listing["body"]
    assert calls[1][3] == "sid=abc"

    submitted = await client.submit_flag("/api/submit", "1", "flag{demo}")
    assert submitted["ok"] is True
    assert b"flag{demo}" in calls[2][2]

    downloaded = await client.download("/files/a.zip", task_id="t1", dest=str(tmp_path))
    assert downloaded["ok"] is True
    assert downloaded["size"] == 8
    assert open(downloaded["path"], "rb").read() == b"PK\x03\x04demo"
    await client.close()


def test_ctf_tools_registered_and_safe_names():
    assert {"ctf_login", "ctf_list_challenges", "ctf_download_attachment", "ctf_submit_flag"} <= TOOL_NAMES
    assert safe_name("../../etc/passwd") == "passwd"
    assert safe_name("附件.zip") == "zip"
    reset_clients()
