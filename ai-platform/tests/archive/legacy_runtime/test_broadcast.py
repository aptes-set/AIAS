"""A9-02 regression suite: per-task broadcaster + SSE + orchestrator publish."""
from __future__ import annotations

import importlib
import queue
import threading
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.broadcast import Broadcaster, set_broadcaster
from app.runtime.task_orchestrator import (
    MemoryTaskStore,
    TaskOrchestrator,
    set_task_orchestrator,
)


def _view(task_id="t1"):
    return {"taskId": task_id, "state": "running", "mode": "auto"}


# ---------------------------------------------------------------- broadcaster
def test_publish_without_subscribers_is_noop():
    b = Broadcaster()
    assert b.publish("t1", {"x": 1}) == 0
    assert b.stats()["dropped"] == 0
    assert b.subscriber_count("t1") == 0


def test_subscribe_publish_and_close():
    b = Broadcaster()
    sub = b.subscribe("t1")
    sub2 = b.subscribe("t1")
    assert b.subscriber_count("t1") == 2
    assert b.publish("t1", {"kind": "done"}) == 2
    assert sub.get_nowait() == {"kind": "done"}
    assert sub2.get_nowait() == {"kind": "done"}
    assert b.publish("other", {"kind": "x"}) == 0

    sub.close()
    sub.close()  # 幂等
    assert b.subscriber_count("t1") == 1
    assert b.publish("t1", {"kind": "finding"}) == 1
    sub2.close()
    assert b.subscriber_count() == 0
    assert b.stats()["tasks"] == {}


def test_full_subscriber_drops_new_events_and_counts():
    b = Broadcaster(maxsize=1)
    sub = b.subscribe("t1")
    assert b.publish("t1", "first") == 1
    assert b.publish("t1", "second") == 0  # 不阻塞
    assert sub.dropped == 1
    assert b.stats()["dropped"] == 1
    assert b.stats()["dropped_by_task"] == {"t1": 1}
    assert sub.get_nowait() == "first"
    with pytest.raises(queue.Empty):
        sub.get_nowait()


def test_reset_closes_subscribers():
    b = Broadcaster()
    sub = b.subscribe("t1")
    b.reset()
    assert sub.closed is True
    assert b.subscriber_count() == 0


# ---------------------------------------------------------------- orchestrator wiring
def test_orchestrator_trigger_publishes_same_event():
    b = Broadcaster()
    old_b = set_broadcaster(b)
    old_o = set_task_orchestrator(TaskOrchestrator(store=MemoryTaskStore()))
    try:
        from app.runtime.task_orchestrator import get_task_orchestrator

        orch = get_task_orchestrator()
        orch.sync_view(_view())
        sub = b.subscribe("t1")
        orch.notify_done("t1", 42, "step complete")
        event = sub.get_nowait()
        assert event["kind"] == "done" and event["intent_id"] == 42
        assert event["detail"] == "step complete"
        # 存储账仍保留（直播失败/无订阅不影响 drain）
        assert len(orch.drain_triggers("t1")) == 1
    finally:
        set_broadcaster(old_b)
        set_task_orchestrator(old_o)


# ---------------------------------------------------------------- router SSE
def _app():
    runtime = importlib.import_module("app.routers.runtime")
    app = FastAPI()
    app.include_router(runtime.router)
    return app, runtime


def test_sse_stream_delivers_event_and_closes_on_max_events():
    b = Broadcaster()
    old_b = set_broadcaster(b)
    try:
        app, _ = _app()
        client = TestClient(app)

        def _publish_when_subscribed():
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline and b.subscriber_count("tstream") == 0:
                time.sleep(0.01)
            b.publish("tstream", {"kind": "done", "id": 7})

        timer = threading.Thread(target=_publish_when_subscribed, daemon=True)
        timer.start()
        try:
            res = client.get("/api/v1/runtime/tasks/tstream/events/stream",
                             params={"max_events": 1, "timeout": 2.0})
        finally:
            timer.join(timeout=1.0)
        assert res.status_code == 200
        assert res.headers["content-type"].startswith("text/event-stream")
        assert ": connected" in res.text
        assert '"kind": "done"' in res.text
        assert '"id": 7' in res.text
        assert b.subscriber_count("tstream") == 0  # 流结束即退订
    finally:
        set_broadcaster(old_b)


def test_sse_stream_times_out_without_events():
    b = Broadcaster()
    old_b = set_broadcaster(b)
    try:
        app, _ = _app()
        client = TestClient(app)
        res = client.get("/api/v1/runtime/tasks/none/events/stream",
                         params={"timeout": 0.05})
        assert res.status_code == 200
        assert ": connected" in res.text
        assert "data:" not in res.text
        assert b.subscriber_count("none") == 0
    finally:
        set_broadcaster(old_b)


def test_sse_rejects_bad_max_events():
    b = Broadcaster()
    old_b = set_broadcaster(b)
    try:
        app, _ = _app()
        client = TestClient(app)
        res = client.get("/api/v1/runtime/tasks/t/events/stream",
                         params={"max_events": -1})
        assert res.status_code == 422
    finally:
        set_broadcaster(old_b)
