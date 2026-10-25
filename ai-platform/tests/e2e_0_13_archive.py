"""0.13 archive E2E（8 例）"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os

import httpx
import pymysql

BACKEND_URL = os.getenv("BACKEND_URL", "http://backend:8080")
INTERNAL_TOKEN = os.getenv("INTERNAL_API_TOKEN", "")
MYSQL_PWD = os.getenv("MYSQL_ROOT_PASSWORD", "root")
USER_ID = 1


def _db():
    return pymysql.connect(host="mysql", user="root", password=MYSQL_PWD,
                           database="sentinel_x", charset="utf8mb4", autocommit=True)


def _h():
    return {"X-User-Id": str(USER_ID), "X-Internal-Token": INTERNAL_TOKEN,
            "Content-Type": "application/json"}


def _cleanup(task_id):
    conn = _db()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM http_exchange WHERE task_id=%s", (task_id,))
            cur.execute("DELETE FROM http_exchange_archive WHERE task_id=%s", (task_id,))
    finally:
        conn.close()


def _insert(task_id, *, days_old=0, req=None, resp=None, body_hash=None):
    conn = _db()
    try:
        with conn.cursor() as cur:
            cur.execute("""
                INSERT INTO http_exchange
                (task_id, user_id, method, url, request_body, response_body, body_hash, create_time)
                VALUES (%s, %s, %s, %s, %s, %s, %s, DATE_SUB(NOW(), INTERVAL %s DAY))
            """, (task_id, USER_ID, "GET", "http://t/x", req, resp, body_hash, days_old))
            return cur.lastrowid
    finally:
        conn.close()


def _get_main(eid):
    conn = _db()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT id, request_body, response_body, console_log, tls_info "
                        "FROM http_exchange WHERE id=%s", (eid,))
            return cur.fetchone()
    finally:
        conn.close()


def _count_archive(task_id):
    conn = _db()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM http_exchange_archive WHERE task_id=%s", (task_id,))
            return cur.fetchone()[0]
    finally:
        conn.close()


async def test_1_archive_old():
    tid = 3001
    try:
        eid = _insert(tid, days_old=40, req="req-body-1", resp="resp-body-1", body_hash="sha256:abc")
        async with httpx.AsyncClient() as c:
            r = await c.post(f"{BACKEND_URL}/api/internal/archive/run?days=30", headers=_h())
            assert r.json()["code"] == 200, r.text
            data = r.json()["data"]
            assert data["archived"] >= 1, data
        row = _get_main(eid)
        assert row[1] is None and row[2] is None, f"body 未清空: {row}"
        assert _count_archive(tid) == 1
    finally:
        _cleanup(tid)
    print("[1] OK: archive old record, body cleared")


async def test_2_skip_null_body():
    tid = 3002
    try:
        eid = _insert(tid, days_old=40, req=None, resp=None, body_hash=None)
        async with httpx.AsyncClient() as c:
            await c.post(f"{BACKEND_URL}/api/internal/archive/run?days=30", headers=_h())
        assert _count_archive(tid) == 0
        row = _get_main(eid)
        assert row is not None
    finally:
        _cleanup(tid)
    print("[2] OK: null body skipped")


async def test_3_skip_recent():
    tid = 3003
    try:
        eid = _insert(tid, days_old=5, req="r", resp="s", body_hash="h")
        async with httpx.AsyncClient() as c:
            await c.post(f"{BACKEND_URL}/api/internal/archive/run?days=30", headers=_h())
        assert _count_archive(tid) == 0
        row = _get_main(eid)
        assert row[1] == "r" and row[2] == "s"
    finally:
        _cleanup(tid)
    print("[3] OK: recent record untouched")


async def test_4_restore_roundtrip():
    tid = 3004
    try:
        req = '{"user":"admin","msg":"hello"}'
        resp = '{"token":"xyz"}'
        eid = _insert(tid, days_old=40, req=req, resp=resp, body_hash="sha256:deadbeef")
        async with httpx.AsyncClient() as c:
            await c.post(f"{BACKEND_URL}/api/internal/archive/run?days=30", headers=_h())
            r = await c.get(f"{BACKEND_URL}/api/internal/archive/{eid}", headers=_h())
            assert r.json()["code"] == 200, r.text
            bundle = r.json()["data"]
            assert bundle["request_body"] == req, bundle
            assert bundle["response_body"] == resp
            assert bundle["body_hash"] == "sha256:deadbeef"
            assert len(bundle["body_sha256"]) == 64
    finally:
        _cleanup(tid)
    print("[4] OK: restore roundtrip")


async def test_5_sha256_64_hex():
    tid = 3005
    try:
        eid = _insert(tid, days_old=40, req="REQ", resp="RESP", body_hash="sha256:x")
        async with httpx.AsyncClient() as c:
            await c.post(f"{BACKEND_URL}/api/internal/archive/run?days=30", headers=_h())
            r = await c.get(f"{BACKEND_URL}/api/internal/archive/{eid}", headers=_h())
            actual = r.json()["data"]["body_sha256"]
        assert len(actual) == 64, actual
        int(actual, 16)  # 必须是 hex
    finally:
        _cleanup(tid)
    print("[5] OK: sha256 64 hex")


async def test_6_batch():
    tid = 3006
    try:
        ids = [_insert(tid, days_old=40, req=f"r{i}", resp=f"s{i}", body_hash=f"h{i}")
               for i in range(5)]
        async with httpx.AsyncClient() as c:
            r = await c.post(f"{BACKEND_URL}/api/internal/archive/run?days=30", headers=_h())
            assert r.json()["data"]["archived"] >= 5
        assert _count_archive(tid) == 5
        for eid in ids:
            row = _get_main(eid)
            assert row[1] is None and row[2] is None
    finally:
        _cleanup(tid)
    print("[6] OK: batch 5 archived")


async def test_7_idempotent():
    tid = 3007
    try:
        eid = _insert(tid, days_old=40, req="r", resp="s", body_hash="h")
        async with httpx.AsyncClient() as c:
            await c.post(f"{BACKEND_URL}/api/internal/archive/run?days=30", headers=_h())
            await c.post(f"{BACKEND_URL}/api/internal/archive/run?days=30", headers=_h())
        assert _count_archive(tid) == 1
    finally:
        _cleanup(tid)
    print("[7] OK: idempotent")


async def test_8_empty_no_error():
    async with httpx.AsyncClient() as c:
        r = await c.post(f"{BACKEND_URL}/api/internal/archive/run?days=30", headers=_h())
        assert r.json()["code"] == 200, r.text
    print("[8] OK: empty no error")


async def main():
    for t in (test_1_archive_old, test_2_skip_null_body, test_3_skip_recent,
              test_4_restore_roundtrip, test_5_sha256_64_hex, test_6_batch,
              test_7_idempotent, test_8_empty_no_error):
        await t()
    print("\n[PASS] 0.13 archive E2E PASSED — 8/8")


if __name__ == "__main__":
    asyncio.run(main())