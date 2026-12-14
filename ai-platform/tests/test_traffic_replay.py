"""B3-01 regression suite: traffic replay request rebuild + replay/list HTTP."""
from __future__ import annotations

import asyncio
import importlib

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.traffic.traffic_record import CrossTaskAccessError, HttpExchange, TrafficStore
from app.traffic.traffic_replay import (
    HOP_BY_HOP,
    build_replay_request,
    replay_exchange,
    replay_from_store,
)


class _Resp:
    status_code = 200
    headers = {"Content-Type": "application/json", "X-Trace": "t1"}
    text = '{"ok": true}'


class _FakeClient:
    def __init__(self, fail=False):
        self.calls = []
        self.fail = fail

    async def request(self, method, url, headers=None, content=None):
        self.calls.append({"method": method, "url": url, "headers": dict(headers or {}),
                           "content": content})
        if self.fail:
            raise RuntimeError("network down")
        return _Resp()


def _store_with_exchange():
    store = TrafficStore()
    item = store.add(HttpExchange(
        task_id=1, method="POST", url="https://api.example.test/orders?id=1",
        headers={"Host": "api.example.test", "Connection": "keep-alive",
                 "Authorization": "Bearer t", "Content-Type": "application/json",
                 "Content-Length": "9"},
        req_body='{"a": 1}'))
    return store, item


def test_build_replay_request_strips_hop_by_hop():
    _store, item = _store_with_exchange()
    req = build_replay_request(item)
    assert req["method"] == "POST" and req["url"].endswith("/orders?id=1")
    assert "host" not in {k.lower() for k in req["headers"]}
    assert "connection" not in {k.lower() for k in req["headers"]}
    assert "content-length" not in {k.lower() for k in req["headers"]}
    assert req["headers"].get("authorization") == "Bearer t"
    assert req["headers"].get("content-type") == "application/json"
    assert req["body"] == b'{"a": 1}'
    assert {"host", "connection", "content-length"} <= set(HOP_BY_HOP)


def test_replay_exchange_and_store_roundtrip():
    store, item = _store_with_exchange()
    fake = _FakeClient()
    result = asyncio.run(replay_exchange(item, client=fake))
    assert result["ok"] is True and result["status_code"] == 200
    assert result["body"] == '{"ok": true}'
    assert result["headers"]["x-trace"] == "t1"
    assert fake.calls[0]["method"] == "POST"
    assert fake.calls[0]["content"] == b'{"a": 1}'

    via_store = asyncio.run(replay_from_store(store, 1, item.id, client=fake))
    assert via_store["ok"] is True
    with pytest.raises(CrossTaskAccessError):
        store.get(2, item.id)

    failed = asyncio.run(replay_exchange(item, client=_FakeClient(fail=True)))
    assert failed["ok"] is False and "network down" in failed["error"]


def test_traffic_http_list_and_replay(monkeypatch):
    api = importlib.import_module("app.routers.traffic_api")
    store, item = _store_with_exchange()
    monkeypatch.setattr(api, "get_active_traffic_store", lambda: store)

    async def fake_replay(_store, task_id, exchange_id):
        if int(task_id) != 1:
            raise CrossTaskAccessError("cross task")
        return {"ok": True, "method": "POST", "url": item.url, "status_code": 200,
                "headers": {}, "body": "ok", "truncated": False, "elapsed_ms": 1.0,
                "error": ""}

    monkeypatch.setattr(api, "replay_from_store", fake_replay)
    app = FastAPI()
    app.include_router(api.router)
    client = TestClient(app)
    listed = client.get("/api/v1/traffic/tasks/1/exchanges")
    assert listed.status_code == 200, listed.text
    assert listed.json()["count"] == 1
    replayed = client.post(f"/api/v1/traffic/tasks/1/exchanges/{item.id}/replay")
    assert replayed.status_code == 200 and replayed.json()["ok"] is True
    cross = client.post(f"/api/v1/traffic/tasks/2/exchanges/{item.id}/replay")
    assert cross.status_code == 404
