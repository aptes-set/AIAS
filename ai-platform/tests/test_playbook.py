"""M9 剧本收集测试。"""
from __future__ import annotations

import pytest
from app.agent.task_registry import TaskRegistry
from app.collector.spec import ResponseSpec


class FakeEngine:
    def __init__(self, resp):
        self._resp = resp
    async def execute(self, spec, user_id=0, task_id=""):
        if not self._resp.exchange_id:
            self._resp.exchange_id = "e1"
        return self._resp


class FakeStore:
    def current(self, user_id=0): return None
    def get(self, sid, user_id=0): return None


@pytest.mark.asyncio
async def test_http_request_returns_label(monkeypatch):
    import app.agent.executor as ex
    monkeypatch.setattr("app.collector.http_engine.get_engine",
        lambda: FakeEngine(ResponseSpec(status=200, body="ok", exchange_id="e1")), raising=True)
    monkeypatch.setattr("app.collector.session.get_store", lambda: FakeStore(), raising=True)
    r = await ex.execute_tool("http_request",
        {"method": "GET", "url": "http://t/x", "label": "playbook:idor:step1:login"},
        user_id=1, task_id="t1")
    assert r.get("label") == "playbook:idor:step1:login"


@pytest.fixture
def registry(tmp_path):
    return TaskRegistry(str(tmp_path))


def _mk(registry):
    return registry.create_task(user_id=1, url="http://t/", hint="", mode="auto")


def test_collect_step(registry):
    t = _mk(registry)
    registry.append_event(t.task_id, {"type": "tool_result", "name": "http_request",
        "result": {"label": "playbook:idor:step1:login", "exchange_id": "e1", "status": 200}})
    assert len(t.playbook) == 1
    s = t.playbook[0]
    assert s["scenario"] == "idor" and s["step"] == "step1" and s["action"] == "login"
    assert s["exchangeId"] == "e1"


def test_multi_step(registry):
    t = _mk(registry)
    for i, a in enumerate(["login", "access", "compare"], 1):
        registry.append_event(t.task_id, {"type": "tool_result", "name": "http_request",
            "result": {"label": f"playbook:privesc:step{i}:{a}", "exchange_id": f"e{i}", "status": 200}})
    assert len(t.playbook) == 3
    assert [s["step"] for s in t.playbook] == ["step1", "step2", "step3"]


def test_ignore_non_playbook(registry):
    t = _mk(registry)
    registry.append_event(t.task_id, {"type": "tool_result", "name": "http_request",
        "result": {"label": "m6-smoke", "status": 200}})
    assert t.playbook == []


def test_ignore_malformed(registry):
    t = _mk(registry)
    registry.append_event(t.task_id, {"type": "tool_result", "name": "http_request",
        "result": {"label": "playbook:idor:step1", "status": 200}})
    assert t.playbook == []


def test_action_with_colon(registry):
    t = _mk(registry)
    registry.append_event(t.task_id, {"type": "tool_result", "name": "http_request",
        "result": {"label": "playbook:flow:step1:create:order:v2", "status": 200}})
    assert t.playbook[0]["action"] == "create:order:v2"


def test_error_step(registry):
    t = _mk(registry)
    registry.append_event(t.task_id, {"type": "tool_result", "name": "http_request",
        "result": {"label": "playbook:idor:step1:probe", "exchange_id": "e9", "error": "connect_error"}})
    assert t.playbook[0]["error"] == "connect_error"


@pytest.mark.asyncio
async def test_persist_reload(tmp_path):
    reg = TaskRegistry(str(tmp_path))
    t = reg.create_task(user_id=1, url="http://t/", hint="", mode="auto")
    reg.append_event(t.task_id, {"type": "tool_result", "name": "http_request",
        "result": {"label": "playbook:idor:step1:x", "exchange_id": "e1", "status": 200}})
    reg._write_json(t)
    reg2 = TaskRegistry(str(tmp_path))
    await reg2.load_from_disk()
    t2 = reg2.get(t.task_id)
    assert len(t2.playbook) == 1


def test_coexist_with_hypotheses(registry):
    t = _mk(registry)
    registry.append_event(t.task_id, {"type": "tool_result", "name": "analyze_js",
        "result": {"hypothesis_id": "js-x", "status": "pending"}})
    registry.append_event(t.task_id, {"type": "tool_result", "name": "http_request",
        "result": {"label": "playbook:idor:step1:x", "exchange_id": "e1", "status": 200}})
    assert len(t.hypotheses) == 1 and len(t.playbook) == 1


# ---------- M9.7 档位B：断点恢复 ----------

def test_restart_task_sets_cursor(registry):
    t = _mk(registry)
    for i, a in enumerate(["login", "access"], 1):
        registry.append_event(t.task_id, {
            "type": "tool_result", "name": "http_request",
            "result": {"label": f"playbook:idor:step{i}:{a}", "exchange_id": f"e{i}", "status": 200},
        })
    ok = registry.restart_task(t.task_id)
    assert ok is True
    assert t.resume_mode is True
    assert t.playbook_cursor == 3  # step1/2 completed -> cursor=3
    assert t.state == "running"


def test_restart_task_failed_step_stops_cursor(registry):
    t = _mk(registry)
    registry.append_event(t.task_id, {
        "type": "tool_result", "name": "http_request",
        "result": {"label": "playbook:idor:step1:login", "exchange_id": "e1", "status": 200},
    })
    registry.append_event(t.task_id, {
        "type": "tool_result", "name": "http_request",
        "result": {"label": "playbook:idor:step2:access", "error": "connect_error"},
    })
    registry.restart_task(t.task_id)
    assert t.playbook_cursor == 2  # step1 completed -> cursor=2（step2 failed，不算 completed）


def test_restart_task_no_playbook(registry):
    t = _mk(registry)
    assert registry.restart_task(t.task_id) is False
    assert t.resume_mode is False


def test_get_resume_context(registry):
    t = _mk(registry)
    registry.append_event(t.task_id, {
        "type": "tool_result", "name": "http_request",
        "result": {"label": "playbook:idor:step1:login", "exchange_id": "e1", "status": 200},
    })
    registry.restart_task(t.task_id)
    ctx = registry.get_resume_context(t.task_id)
    assert ctx is not None
    assert ctx["resume_mode"] is True
    assert ctx["cursor"] == 2
    assert len(ctx["completed"]) == 1
    assert ctx["completed"][0]["exchangeId"] == "e1"
