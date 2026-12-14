"""A5-01 regression suite: traffic exchange -> evidence snapshot -> finding binding."""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.db import open_db
from app.findings.service import FindingsService
from app.routers import findings_api
from app.traffic.traffic_record import CrossTaskAccessError, HttpExchange, TrafficStore

PREFIX = findings_api.PREFIX


def _exchange(**over):
    base = dict(task_id=1, method="GET", url="https://target.example/api/orders/7",
                headers={"Authorization": "Bearer t"}, req_body="",
                resp_status=200, resp_headers={"Content-Type": "application/json"},
                resp_body='{"ok": true}', ts=1000.0)
    base.update(over)
    return HttpExchange(**base)


def _svc():
    service = FindingsService(open_db(":memory:"))
    fid = service.add("1", node_id=1, name="越权读单", severity="high", evidence="GET /o/7")
    return service, fid


def test_bind_exchange_creates_snapshot_and_is_idempotent():
    svc, fid = _svc()
    try:
        ex = _exchange()
        ex.id = 17
        first = svc.bind_exchange(fid, ex, role="baseline", note="抓包")
        assert first["created"] is True and len(first["snapshot_id"]) == 16
        assert len(first["bindings"]) == 1
        assert first["bindings"][0]["url"].endswith("/api/orders/7")
        assert first["bindings"][0]["role"] == "baseline"

        second = svc.bind_exchange(fid, ex)
        assert second["created"] is False and second["snapshot_id"] == first["snapshot_id"]
        assert len(second["bindings"]) == 1
        row = svc.conn.execute(
            "SELECT source_traffic_id, url, status, req_len, resp_len "
            "FROM traffic_evidence_snapshots WHERE id = ?", (first["snapshot_id"],)).fetchone()
        assert row["source_traffic_id"] == str(ex.id)
        assert row["status"] == 200 and row["resp_len"] == len(ex.resp_body)

        # 另一条 finding 绑同一交换：复用同一快照，各自只有一条绑定
        other = svc.add("1", node_id=2, name="另一个", severity="medium", evidence="e")
        third = svc.bind_exchange(other, ex)
        assert third["snapshot_id"] == first["snapshot_id"] and third["created"] is True
        assert svc.conn.execute(
            "SELECT COUNT(*) AS n FROM traffic_evidence_snapshots").fetchone()["n"] == 1
        assert len(svc.list_traffic(other)) == 1
    finally:
        svc.close()


def test_put_exchange_snapshot_uses_body_hashes():
    svc, _fid = _svc()
    try:
        ex = _exchange(req_body='{"a": 1}', resp_body="hello")
        sid = svc.put_exchange_snapshot(ex)
        row = svc.conn.execute(
            "SELECT req_hash, resp_hash, req_len, resp_len "
            "FROM traffic_evidence_snapshots WHERE id = ?", (sid,)).fetchone()
        assert len(row["req_hash"]) == 64 and len(row["resp_hash"]) == 64
        assert row["req_len"] == 8 and row["resp_len"] == 5
    finally:
        svc.close()


def test_auto_route_http(monkeypatch):
    svc, fid = _svc()
    store = TrafficStore()
    item = store.add(_exchange())
    with pytest.raises(CrossTaskAccessError):
        store.get(2, item.id)
    findings_api.set_service(svc)
    monkeypatch.setattr(findings_api, "get_active_traffic_store", lambda: store)
    app = FastAPI()
    app.include_router(findings_api.router)
    client = TestClient(app)
    try:
        first = client.post(f"{PREFIX}/{fid}/traffic/auto",
                            json={"exchange_id": item.id, "task_id": 1})
        assert first.status_code == 201, first.text
        assert first.json()["created"] is True and first.json()["count"] == 1
        second = client.post(f"{PREFIX}/{fid}/traffic/auto",
                             json={"exchange_id": item.id, "task_id": 1})
        assert second.status_code == 201 and second.json()["created"] is False
        listed = client.get(f"{PREFIX}/{fid}/traffic")
        assert listed.json()["count"] == 1
        missing = client.post(f"{PREFIX}/{fid}/traffic/auto",
                              json={"exchange_id": 9999, "task_id": 1})
        assert missing.status_code == 404
        cross = client.post(f"{PREFIX}/{fid}/traffic/auto",
                            json={"exchange_id": item.id, "task_id": 2})
        assert cross.status_code == 404
    finally:
        findings_api.set_service(None)
        svc.close()
