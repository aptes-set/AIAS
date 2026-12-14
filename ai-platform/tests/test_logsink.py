"""A9-03 regression suite: process log sink + /api/v1/logs endpoints."""
from __future__ import annotations

import importlib
import logging
import queue
import threading
import time

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.logsink import (
    LogSink,
    get_log_sink,
    install_log_sink,
    log_sink_installed,
    set_log_sink,
    uninstall_log_sink,
)


def _record(msg, level=logging.INFO, name="aias-test"):
    return logging.LogRecord(name=name, level=level, pathname=__file__, lineno=1,
                             msg=msg, args=(), exc_info=None)


def test_ring_seq_and_filters():
    now = [100.0]
    sink = LogSink(capacity=3, clock=lambda: now[0])
    for i in range(5):
        sink.emit(_record(f"[planner] step-{i}", logging.INFO if i % 2 == 0 else logging.ERROR))
        now[0] += 1
    rows = sink.snapshot(limit=10)
    assert [r["seq"] for r in rows] == [3, 4, 5]  # ring 只保留最后 3 条
    assert rows[-1]["tag"] == "planner"
    assert rows[-1]["text"] == "[planner] step-4"

    assert [r["seq"] for r in sink.snapshot(since=3)] == [4, 5]
    assert [r["seq"] for r in sink.snapshot(level="error")] == [4]
    assert [r["seq"] for r in sink.snapshot(tag="planner", limit=2)] == [4, 5]
    assert sink.recent(1)[0]["seq"] == 5


def test_subscribers_receive_and_full_queue_drops_without_blocking():
    sink = LogSink(capacity=10)
    sub = sink.subscribe(maxsize=1)
    sink.emit(_record("first"))
    sink.emit(_record("second"))  # 队满：丢新行并计数，不阻塞
    assert sub.get_nowait()["text"] == "first"
    assert sink.dropped == 1
    try:
        sub.get_nowait()
    except queue.Empty:
        pass
    else:  # pragma: no cover
        raise AssertionError("queue should be empty")
    assert sink.subscriber_count() == 1
    assert sink.unsubscribe(sub) is True
    assert sink.unsubscribe(sub) is False
    assert sink.subscriber_count() == 0


def test_install_is_idempotent_and_uninstall_cleans_up():
    sink = LogSink(capacity=50)
    old = set_log_sink(sink)
    root = logging.getLogger()
    old_level = root.level
    root.setLevel(logging.INFO)
    try:
        assert log_sink_installed() is False
        install_log_sink(sink)
        install_log_sink(sink)
        assert log_sink_installed() is True
        assert root.handlers.count(sink) == 1
        logging.getLogger("aias-install-test").warning("[worker] installed line")
        texts = [r["text"] for r in get_log_sink().snapshot(limit=20)]
        assert any("installed line" in text for text in texts)
        assert uninstall_log_sink(sink) is True
        assert sink not in root.handlers
    finally:
        if sink in root.handlers:
            root.removeHandler(sink)
        root.setLevel(old_level)
        set_log_sink(old)


# ---------------------------------------------------------------- HTTP
def test_logs_http_and_sse_stream():
    observability = importlib.import_module("app.routers.observability_api")
    sink = LogSink(capacity=50)
    old = set_log_sink(sink)
    app = FastAPI()
    app.include_router(observability.router)
    client = TestClient(app)
    try:
        sink.emit(_record("[api] hello"))
        sink.emit(_record("[api] oops", logging.ERROR))
        got = client.get("/api/v1/logs", params={"since": 0, "limit": 10})
        assert got.status_code == 200
        body = got.json()
        assert body["next_seq"] == 2 and body["capacity"] == 50
        assert [r["text"] for r in body["logs"]] == ["[api] hello", "[api] oops"]
        filtered = client.get("/api/v1/logs", params={"level": "error"})
        assert len(filtered.json()["logs"]) == 1

        def _emit_when_subscribed():
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline and sink.subscriber_count() == 0:
                time.sleep(0.01)
            sink.emit(_record("[stream] live"))

        timer = threading.Thread(target=_emit_when_subscribed, daemon=True)
        timer.start()
        try:
            streamed = client.get("/api/v1/logs/stream",
                                  params={"max_events": 1, "timeout": 2.0})
        finally:
            timer.join(timeout=1.0)
        assert streamed.status_code == 200
        assert streamed.headers["content-type"].startswith("text/event-stream")
        assert ": connected" in streamed.text and "live" in streamed.text
        assert sink.subscriber_count() == 0

        timed = client.get("/api/v1/logs/stream", params={"timeout": 0.05})
        assert timed.status_code == 200 and "data:" not in timed.text
        assert sink.subscriber_count() == 0
    finally:
        set_log_sink(old)
