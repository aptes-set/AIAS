"""
M4 工具面测试：schema 完整性 + 4 个工具 dispatch。

策略：mock get_engine / get_store / backend_client，不依赖真实后端。
"""
from __future__ import annotations

import pytest

import app.agent.executor as executor_mod
import app.collector.session as session_mod
from app.agent.tools import ALL_TOOLS, TOOL_NAMES
from app.agent.executor import execute_tool
from app.collector.spec import ResponseSpec


# ---------- schema ----------

def test_tool_registered():
    expected = {"http_request", "session_create", "session_switch", "evidence_get"}
    assert expected.issubset(TOOL_NAMES)
    assert len(ALL_TOOLS) >= 12


def test_tool_schemas_have_required_fields():
    for t in ALL_TOOLS:
        fn = t.get("function", {})
        assert t.get("type") == "function"
        assert fn.get("name")
        assert fn.get("description")
        assert fn.get("parameters", {}).get("type") == "object"


# ---------- http_request ----------

class FakeEngine:
    def __init__(self, response: ResponseSpec):
        self._resp = response

    async def execute(self, spec, user_id=0, task_id=""):
        self.last_spec = spec
        self.last_user = user_id
        self.last_task = task_id
        return self._resp


class FakeStore:
    def __init__(self, sessions=None):
        self._sessions = sessions or {}
        self._current = None

    def current(self, user_id=0):
        return self._sessions.get(self._current) if self._current else None

    def get(self, sid, user_id=0):
        return self._sessions.get(sid)

    async def update_cookies(self, sid, cookies, user_id):
        return {"ok": True}

    async def create(self, spec, user_id):
        self._sessions[spec.session_id] = spec
        self._current = spec.session_id
        return {"sessionId": spec.session_id, "label": spec.label, "isCurrent": True}

    async def switch(self, sid, user_id=0):
        if sid and sid not in self._sessions:
            return {"error": f"会话不存在: {sid}"}
        self._current = sid or None
        return {"current": self._current}


@pytest.mark.asyncio
async def test_http_request_basic(monkeypatch):
    eng = FakeEngine(ResponseSpec(status=200, body="ok", exchange_id="42"))
    monkeypatch.setattr(
        "app.collector.http_engine.get_engine", lambda: eng, raising=True
    )
    monkeypatch.setattr(
        "app.collector.session.get_store", lambda: FakeStore(), raising=True
    )
    res = await execute_tool(
        "http_request",
        {"method": "GET", "url": "http://t.com/x", "label": "probe"},
        user_id=7, task_id="task-9",
    )
    assert res["status"] == 200
    assert res["exchange_id"] == "42"
    assert eng.last_user == 7
    assert eng.last_task == "task-9"
    assert eng.last_spec.url == "http://t.com/x"


@pytest.mark.asyncio
async def test_http_request_session_injection(monkeypatch):
    from app.collector.session import SessionSpec
    sess = SessionSpec(
        session_id="s1", label="A", role_tag="user",
        cookies={"sid": "abc"}, headers={"X-Trace": "1"},
    )
    store = FakeStore({"s1": sess})
    store._current = "s1"
    eng = FakeEngine(ResponseSpec(status=200, exchange_id="43"))

    monkeypatch.setattr("app.collector.http_engine.get_engine", lambda: eng, raising=True)
    monkeypatch.setattr("app.collector.session.get_store", lambda: store, raising=True)

    res = await execute_tool(
        "http_request",
        {"method": "GET", "url": "http://t.com/p", "cookies": {"extra": "y"}},
        user_id=1, task_id="t1",
    )
    assert res["status"] == 200
    # 注入验证
    assert eng.last_spec.cookies.get("sid") == "abc"
    assert eng.last_spec.cookies.get("extra") == "y"
    assert eng.last_spec.headers.get("X-Trace") == "1"
    assert eng.last_spec.session_id == "s1"


# ---------- session_create / session_switch ----------

@pytest.mark.asyncio
async def test_session_create(monkeypatch):
    store = FakeStore()
    monkeypatch.setattr("app.collector.session.get_store", lambda: store, raising=True)

    res = await execute_tool(
        "session_create",
        {"sessionId": "s1", "label": "A", "roleTag": "user"},
        user_id=1,
    )
    assert res["sessionId"] == "s1"
    assert res["isCurrent"] is True


@pytest.mark.asyncio
async def test_session_switch(monkeypatch):
    from app.collector.session import SessionSpec
    store = FakeStore({"s1": SessionSpec(session_id="s1", label="A")})
    monkeypatch.setattr("app.collector.session.get_store", lambda: store, raising=True)

    res = await execute_tool("session_switch", {"sessionId": "s1"}, user_id=1)
    assert res["current"] == "s1"

    res = await execute_tool("session_switch", {"sessionId": ""}, user_id=1)
    assert res["current"] is None


# ---------- evidence_get ----------

class FakeBackend:
    async def get_http_exchange(self, eid, user_id):
        return {"id": str(eid), "status": 200, "userId": str(user_id)}


@pytest.mark.asyncio
async def test_evidence_get_by_id(monkeypatch):
    import app.clients.backend as backend_mod
    monkeypatch.setattr(backend_mod, "get_http_exchange", FakeBackend().get_http_exchange, raising=True)

    res = await execute_tool("evidence_get", {"exchangeId": 42}, user_id=1)
    assert res["id"] == "42"
    assert res["status"] == 200


@pytest.mark.asyncio
async def test_evidence_get_missing_id():
    res = await execute_tool("evidence_get", {}, user_id=1)
    assert "error" in res
    assert "exchangeId" in res["error"]
