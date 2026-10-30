"""Auth bootstrap tests."""
import pytest

from app.agents.auth_bootstrap import bootstrap_auth


async def fake_ok(name, args, **kwargs):
    if name == "http_request":
        return {"status": 200, "body": '{"code":200}', "headers": {}}
    if name == "session_create":
        return {"sessionId": args.get("sessionId"), "cookiesCount": 1,
                "cookies": ["session"], "isCurrent": True}
    return {"status": 200, "body": "", "headers": {}}


async def fake_no_cookie(name, args, **kwargs):
    if name == "session_create":
        return {"sessionId": args.get("sessionId"), "cookiesCount": 0,
                "cookies": [], "isCurrent": True}
    return {"status": 200, "body": '{"code":200}', "headers": {}}


@pytest.mark.asyncio
async def test_auth_bootstrap_ok():
    r = await bootstrap_auth("http://ctf.local/index", fake_ok, user_id=1, task_id="1")
    assert r["ok"] is True
    assert r["username"].startswith("ai")
    assert "_" not in r["username"]


@pytest.mark.asyncio
async def test_auth_bootstrap_requires_cookie():
    r = await bootstrap_auth("http://ctf.local/index", fake_no_cookie, user_id=1, task_id="2")
    assert r["ok"] is False
