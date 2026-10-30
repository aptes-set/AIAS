"""Session isolation regression: concurrent users must never share cookies."""
import pytest

from app.collector.session import SessionSpec, SessionStore


def _spec(sid, label, cookies=None):
    return SessionSpec(session_id=sid, label=label, cookies=cookies or {})


@pytest.mark.asyncio
async def test_sessions_are_partitioned_by_user():
    store = SessionStore()
    await store.create(_spec("a", "user-a", {"sid": "A"}), user_id=1)
    await store.create(_spec("b", "user-b", {"sid": "B"}), user_id=2)

    assert store.get("a", 1).cookies == {"sid": "A"}
    assert store.get("a", 2) is None
    assert store.get("b", 1) is None
    assert store.get("b", 2).cookies == {"sid": "B"}


@pytest.mark.asyncio
async def test_current_pointer_is_per_user():
    store = SessionStore()
    await store.create(_spec("a", "user-a"), user_id=1)
    await store.create(_spec("b", "user-b"), user_id=2)
    assert store.current(1).session_id == "a"
    assert store.current(2).session_id == "b"


@pytest.mark.asyncio
async def test_cannot_switch_to_another_users_session():
    store = SessionStore()
    await store.create(_spec("a", "user-a"), user_id=1)
    await store.create(_spec("b", "user-b"), user_id=2)
    res = await store.switch("b", user_id=1)
    assert "error" in res
    assert store.current(1).session_id == "a"


@pytest.mark.asyncio
async def test_list_only_returns_own_sessions():
    store = SessionStore()
    await store.create(_spec("a", "user-a"), user_id=1)
    await store.create(_spec("b", "user-b"), user_id=2)
    assert [s["sessionId"] for s in store.list(1)] == ["a"]
    assert [s["sessionId"] for s in store.list(2)] == ["b"]


@pytest.mark.asyncio
async def test_delete_is_scoped():
    store = SessionStore()
    await store.create(_spec("a", "user-a"), user_id=1)
    await store.delete("a", user_id=2)
    assert store.get("a", 1) is not None
