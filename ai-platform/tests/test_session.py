"""
M3 会话管理测试。

策略：mock backend_client 与 get_engine，不依赖真实后端、不污染 ai_session 表。
覆盖：create/get/list/switch/current/update_cookies/delete/自动登录/Set-Cookie 解析。
"""
from __future__ import annotations

import pytest

import app.collector.session as session_mod
from app.collector.session import SessionSpec, SessionStore, _extract_set_cookies
from app.collector.spec import ResponseSpec


# ---------- fixtures ----------

class FakeBackend:
    async def create_session(self, payload, user_id):
        return {"ok": True}

    async def update_session(self, session_id, payload, user_id):
        return {"ok": True}


class FakeEngine:
    def __init__(self, response: ResponseSpec):
        self._resp = response

    async def execute(self, spec, user_id=0, task_id=""):
        return self._resp


@pytest.fixture
def store(monkeypatch):
    monkeypatch.setattr(session_mod, "backend_client", FakeBackend())
    return SessionStore()


def _spec(sid: str, label: str, **kw) -> SessionSpec:
    return SessionSpec(session_id=sid, label=label, **kw)


# ---------- Set-Cookie 解析 ----------

def test_extract_set_cookies_basic():
    lines = ["sid=abc; Path=/; HttpOnly", "role=user"]
    out = _extract_set_cookies(lines)
    assert out == {"sid": "abc", "role": "user"}


def test_extract_set_cookies_with_comma_in_expires():
    lines = ["sid=abc; Expires=Wed, 21 Oct 2026 07:28:00 GMT; Path=/"]
    out = _extract_set_cookies(lines)
    assert out == {"sid": "abc"}


def test_extract_set_cookies_empty():
    assert _extract_set_cookies([]) == {}
    assert _extract_set_cookies(None) == {}
    assert _extract_set_cookies([""]) == {}


# ---------- 基础 CRUD ----------

@pytest.mark.asyncio
async def test_create_anonymous(store):
    res = await store.create(_spec("s1", "匿名"), user_id=1)
    assert res["sessionId"] == "s1"
    assert res["isCurrent"] is True
    assert store.current(1).session_id == "s1"


@pytest.mark.asyncio
async def test_create_duplicate(store):
    await store.create(_spec("s1", "A"), user_id=1)
    res = await store.create(_spec("s1", "B"), user_id=1)
    assert "error" in res
    assert "已存在" in res["error"]


@pytest.mark.asyncio
async def test_create_missing_fields(store):
    res = await store.create(_spec("", "label"), user_id=1)
    assert "error" in res
    res = await store.create(_spec("s1", ""), user_id=1)
    assert "error" in res


@pytest.mark.asyncio
async def test_get_and_list(store):
    await store.create(_spec("s1", "A", role_tag="user"), user_id=1)
    await store.create(_spec("s2", "B", role_tag="admin"), user_id=1)
    assert store.get("s1", 1).label == "A"
    assert store.get("nope", 1) is None
    items = store.list(1)
    assert len(items) == 2
    sids = {i["sessionId"] for i in items}
    assert sids == {"s1", "s2"}
    # 后创建的 s2 是 current
    current = [i for i in items if i["isCurrent"]]
    assert len(current) == 1 and current[0]["sessionId"] == "s2"


@pytest.mark.asyncio
async def test_switch(store):
    await store.create(_spec("s1", "A"), user_id=1)
    await store.create(_spec("s2", "B"), user_id=1)
    res = await store.switch("s1", user_id=1)
    assert res["current"] == "s1"
    assert store.current(1).session_id == "s1"


@pytest.mark.asyncio
async def test_switch_empty_back_to_anonymous(store):
    await store.create(_spec("s1", "A"), user_id=1)
    res = await store.switch("", user_id=1)
    assert res["current"] is None
    assert store.current(1) is None


@pytest.mark.asyncio
async def test_switch_nonexistent(store):
    res = await store.switch("not_exist", user_id=1)
    assert "error" in res


@pytest.mark.asyncio
async def test_update_cookies(store):
    await store.create(_spec("s1", "A", cookies={"old": "1"}), user_id=1)
    res = await store.update_cookies("s1", {"new": "2"}, user_id=1)
    assert res["cookiesCount"] == 2
    assert store.get("s1", 1).cookies == {"old": "1", "new": "2"}


@pytest.mark.asyncio
async def test_update_cookies_nonexistent(store):
    res = await store.update_cookies("nope", {"a": "1"}, user_id=1)
    assert "error" in res


@pytest.mark.asyncio
async def test_delete(store):
    await store.create(_spec("s1", "A"), user_id=1)
    assert store.current(1).session_id == "s1"
    res = await store.delete("s1", user_id=1)
    assert res["deleted"] == "s1"
    assert store.get("s1", 1) is None
    assert store.current(1) is None


# ---------- 自动登录 ----------

@pytest.mark.asyncio
async def test_auto_login_success(store, monkeypatch):
    resp = ResponseSpec(status=200, set_cookies=["sid=abc; Path=/; HttpOnly", "role=user"])
    monkeypatch.setattr(session_mod, "get_engine", lambda: FakeEngine(resp))

    spec = _spec(
        "s1", "登录A", role_tag="user",
        auto_login=True,
        login_url="http://target/login",
        login_payload={"user": "alice", "pass": "p"},
    )
    res = await store.create(spec, user_id=1)
    assert res["sessionId"] == "s1"
    assert store.get("s1", 1).cookies == {"sid": "abc", "role": "user"}


@pytest.mark.asyncio
async def test_auto_login_http_401(store, monkeypatch):
    resp = ResponseSpec(status=401, body_preview="unauthorized")
    monkeypatch.setattr(session_mod, "get_engine", lambda: FakeEngine(resp))

    spec = _spec(
        "s1", "登录失败", auto_login=True,
        login_url="http://target/login", login_payload={"u": "x"},
    )
    res = await store.create(spec, user_id=1)
    assert "error" in res
    assert "401" in res["error"]
    assert store.get("s1", 1) is None  # 登录失败不落库


@pytest.mark.asyncio
async def test_auto_login_network_error(store, monkeypatch):
    resp = ResponseSpec(error="timeout: 0.5s")
    monkeypatch.setattr(session_mod, "get_engine", lambda: FakeEngine(resp))

    spec = _spec(
        "s1", "网络错误", auto_login=True,
        login_url="http://target/login", login_payload={"u": "x"},
    )
    res = await store.create(spec, user_id=1)
    assert "error" in res
    assert "timeout" in res["error"]
    assert store.get("s1", 1) is None
