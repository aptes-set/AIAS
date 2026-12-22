"""N-23 前端可见性：/login-handoff/finish 的归属不一致必须透出 400。

后端（Java `InternalAuthSessionController`）在 X-User-Id 与任务归属不一致时返回 400
且零写入。AI 侧如果把这个 400 吞掉（旧行为：只记 auth_session_error 然后返回
"登录完成"），用户会以为登录态已落库，实际后续工具还是匿名 —— 所以这里钉死
"必须 400 + 明确文案 + 事件留痕"。
"""
from __future__ import annotations

import importlib

import pytest
from fastapi import HTTPException

from app.agent import executor as agent_executor

# `app.routers.__init__` re-exports the router object under the name `runtime`,
# so `from app.routers import runtime` would give the APIRouter, not the module.
runtime_router = importlib.import_module("app.routers.runtime")


class _FakeClient:
    def __init__(self) -> None:
        self.events: list[tuple[str, str, dict]] = []

    async def append_event(self, task_id: str, event_type: str, payload: dict) -> dict:
        self.events.append((task_id, event_type, payload))
        return {"ok": True}

    async def get_task(self, task_id: str) -> dict:
        return {"user_id": 1}

    async def transition(self, task_id: str, state: str, **kwargs) -> dict:
        return {"ok": True, "state": state}


class _FakeHelper:
    class SessionExpired(Exception):
        pass

    class HelperUnavailable(Exception):
        pass

    async def screen_cookies(self, label: str, refresh: bool, url: str) -> dict:
        return {
            "url": url or "http://lab/login",
            "title": "lab",
            "cookies": [
                {"name": "sid", "value": "abc", "domain": "lab"},
                {"name": "theme", "value": "dark", "domain": "lab"},
            ],
        }


@pytest.fixture()
def patched(monkeypatch):
    fake_client = _FakeClient()
    monkeypatch.setattr(runtime_router, "TaskRuntimeClient", lambda *a, **kw: fake_client)
    monkeypatch.setattr(runtime_router, "captcha_helper", _FakeHelper())
    return fake_client


@pytest.mark.asyncio
async def test_finish_propagates_400_on_owner_mismatch(monkeypatch, patched):
    async def fake_create(args, user_id=0, task_id=""):
        return {
            "auth_session_error": "HTTP 400: X-User-Id 与任务归属不一致",
            "session_id": args.get("sessionId"),
        }

    monkeypatch.setattr(agent_executor, "_dispatch_session_create", fake_create)

    with pytest.raises(HTTPException) as excinfo:
        await runtime_router.login_handoff_finish(
            "task-1",
            runtime_router.LoginHandoffFinishRequest(user_id=999, resume=False),
        )
    assert excinfo.value.status_code == 400
    assert "X-User-Id" in str(excinfo.value.detail)
    assert "未写入" in str(excinfo.value.detail)
    assert any(e[1] == "login_finish_failed" for e in patched.events)
    assert not any(e[1] == "login_finished" for e in patched.events), (
        "a rejected write must not emit login_finished"
    )


@pytest.mark.asyncio
async def test_finish_still_succeeds_when_backend_accepts(monkeypatch, patched):
    async def fake_create(args, user_id=0, task_id=""):
        return {"auth_session_id": "sess-1", "session_id": args.get("sessionId")}

    monkeypatch.setattr(agent_executor, "_dispatch_session_create", fake_create)

    result = await runtime_router.login_handoff_finish(
        "task-2", runtime_router.LoginHandoffFinishRequest(user_id=1, resume=False)
    )
    assert result["code"] == 200
    assert result["data"]["auth_session_id"] == "sess-1"
    assert result["data"]["cookie_count"] == 2
    assert any(e[1] == "login_finished" for e in patched.events)
