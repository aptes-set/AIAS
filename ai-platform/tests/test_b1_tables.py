"""B1-02 regression suite: sqlite scan_result + asset_snapshot tables/API."""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.db import open_db
from app.db.b1_tables import (
    add_asset_snapshot,
    add_scan_result,
    list_asset_snapshots,
    list_scan_results,
)
from app.routers import b1_tables_api


def _db():
    return open_db(":memory:")


def test_schema_has_scan_result_and_asset_snapshot():
    conn = _db()
    try:
        names = {row["name"] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        assert "scan_result" in names and "asset_snapshot" in names
    finally:
        conn.close()


def test_scan_result_add_list_order_and_limit():
    conn = _db()
    try:
        a = add_scan_result(conn, "t1", target="https://a.test", tool="nmap",
                            status="done", summary="open 80", created_at=100.0)
        b = add_scan_result(conn, "t1", target="https://b.test", tool="nuclei",
                            status="failed", summary=None, created_at=200.0)
        add_scan_result(conn, "t2", target="https://c.test", tool="nmap", status="done")
        rows = list_scan_results(conn, "t1")
        assert [row["id"] for row in rows] == [b, a]  # 倒序
        assert rows[0]["tool"] == "nuclei" and rows[0]["summary"] is None
        assert len(list_scan_results(conn, "t1", limit=1)) == 1
        assert list_scan_results(conn, "t2")[0]["target"] == "https://c.test"
    finally:
        conn.close()


def test_asset_snapshot_roundtrip_and_filter():
    conn = _db()
    try:
        one = add_asset_snapshot(conn, "t1", "asset-1",
                                 {"kind": "host", "name": "a.test", "ports": [80, 443]},
                                 created_at=100.0)
        two = add_asset_snapshot(conn, "t1", "asset-2", {"kind": "endpoint"})
        rows = list_asset_snapshots(conn, "t1")
        assert [row["id"] for row in rows] == [two, one]
        assert rows[1]["data"]["ports"] == [80, 443]
        only = list_asset_snapshots(conn, "t1", asset_id="asset-1")
        assert len(only) == 1 and only[0]["asset_id"] == "asset-1"
        with pytest.raises(ValueError):
            add_asset_snapshot(conn, "t1", "bad", ["not", "object"])
    finally:
        conn.close()


def test_b1_tables_http_routes():
    conn = _db()
    old = b1_tables_api.set_conn(conn)
    app = FastAPI()
    app.include_router(b1_tables_api.router)
    client = TestClient(app)
    try:
        created = client.post("/api/v1/tasks/t1/scan-results",
                              json={"target": "https://x.test", "tool": "nmap",
                                    "status": "done", "summary": "ok"})
        assert created.status_code == 201, created.text
        listed = client.get("/api/v1/tasks/t1/scan-results")
        assert listed.status_code == 200 and listed.json()["count"] == 1
        snap = client.post("/api/v1/tasks/t1/asset-snapshots",
                           json={"asset_id": "asset-x", "data": {"kind": "host"}})
        assert snap.status_code == 201
        snaps = client.get("/api/v1/tasks/t1/asset-snapshots",
                           params={"asset_id": "asset-x"})
        assert snaps.json()["count"] == 1
        assert snaps.json()["items"][0]["data"]["kind"] == "host"
    finally:
        b1_tables_api.set_conn(old)
        conn.close()
