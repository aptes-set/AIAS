"""0.12 reaper 集成测试（8 例，走真实 backend + MySQL）"""
from __future__ import annotations

import asyncio
import os

import httpx
import pymysql

BACKEND_URL = os.getenv("BACKEND_URL", "http://backend:8080")
INTERNAL_TOKEN = os.getenv("INTERNAL_API_TOKEN", "")
MYSQL_HOST = os.getenv("MYSQL_HOST", "mysql")
MYSQL_PWD = os.getenv("MYSQL_ROOT_PASSWORD", "root")
USER_ID = 1


def _db():
    return pymysql.connect(
        host=MYSQL_HOST, user="root", password=MYSQL_PWD,
        database="sentinel_x", charset="utf8mb4", autocommit=True,
    )


def _headers():
    return {"X-User-Id": str(USER_ID), "X-Internal-Token": INTERNAL_TOKEN,
            "Content-Type": "application/json"}


async def _create_intent(c, task_id, node_id, *, max_attempts=3, status="pending"):
    r = await c.post(
        f"{BACKEND_URL}/api/internal/attack-state/{task_id}",
        json={"nodeType": "intent", "nodeId": node_id, "parentIds": [],
              "content": f"intent {node_id}", "maxAttempts": max_attempts},
        headers=_headers(),
    )
    r.raise_for_status()
    assert r.json()["code"] == 200, r.text
    if status != "pending":
        conn = _db()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE attack_state SET status=%s, attempts=%s WHERE task_id=%s AND node_id=%s",
                    (status, max_attempts, task_id, node_id),
                )
        finally:
            conn.close()


def _make_stale(task_id, node_id, minutes=15):
    conn = _db()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE attack_state SET update_time = DATE_SUB(NOW(), INTERVAL %s MINUTE) "
                "WHERE task_id=%s AND node_id=%s",
                (minutes, task_id, node_id),
            )
    finally:
        conn.close()


def _get_status(task_id, node_id):
    conn = _db()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT status, version FROM attack_state WHERE task_id=%s AND node_id=%s",
                (task_id, node_id),
            )
            return cur.fetchone()
    finally:
        conn.close()


def _cleanup(task_id):
    conn = _db()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM attack_state WHERE task_id=%s", (task_id,))
    finally:
        conn.close()


async def test_1_return_pending_when_attempts_below_max():
    tid = 2001
    try:
        async with httpx.AsyncClient() as c:
            await _create_intent(c, tid, "i1", max_attempts=3)
            conn = _db()
            try:
                with conn.cursor() as cur:
                    cur.execute("UPDATE attack_state SET status='verifying', attempts=1 WHERE task_id=%s AND node_id='i1'", (tid,))
            finally:
                conn.close()
            _make_stale(tid, "i1")
            r = await c.post(f"{BACKEND_URL}/api/internal/attack-state/{tid}/reap?staleMinutes=10", headers=_headers())
            body = r.json()["data"]
            assert body["returned"] == 1, body
            assert body["rejected"] == 0
            assert _get_status(tid, "i1")[0] == "pending"
    finally:
        _cleanup(tid)
    print("[1] OK: attempts<max → returned to pending")


async def test_2_reject_when_attempts_at_max():
    tid = 2002
    try:
        async with httpx.AsyncClient() as c:
            await _create_intent(c, tid, "i1", max_attempts=3)
            conn = _db()
            try:
                with conn.cursor() as cur:
                    cur.execute("UPDATE attack_state SET status='verifying', attempts=3 WHERE task_id=%s AND node_id='i1'", (tid,))
            finally:
                conn.close()
            _make_stale(tid, "i1")
            r = await c.post(f"{BACKEND_URL}/api/internal/attack-state/{tid}/reap?staleMinutes=10", headers=_headers())
            body = r.json()["data"]
            assert body["rejected"] == 1, body
            assert _get_status(tid, "i1")[0] == "rejected"
    finally:
        _cleanup(tid)
    print("[2] OK: attempts>=max → rejected")


async def test_3_not_stale_not_touched():
    tid = 2003
    try:
        async with httpx.AsyncClient() as c:
            await _create_intent(c, tid, "i1", status="verifying")
            r = await c.post(f"{BACKEND_URL}/api/internal/attack-state/{tid}/reap?staleMinutes=10", headers=_headers())
            assert r.json()["data"]["scanned"] == 0
            assert _get_status(tid, "i1")[0] == "verifying"
    finally:
        _cleanup(tid)
    print("[3] OK: not stale → untouched")


async def test_4_pending_not_touched():
    tid = 2004
    try:
        async with httpx.AsyncClient() as c:
            await _create_intent(c, tid, "i1", status="pending")
            _make_stale(tid, "i1")
            r = await c.post(f"{BACKEND_URL}/api/internal/attack-state/{tid}/reap?staleMinutes=10", headers=_headers())
            assert r.json()["data"]["scanned"] == 0
            assert _get_status(tid, "i1")[0] == "pending"
    finally:
        _cleanup(tid)
    print("[4] OK: pending → untouched")


async def test_5_fact_not_touched():
    tid = 2005
    try:
        async with httpx.AsyncClient() as c:
            r = await c.post(f"{BACKEND_URL}/api/internal/attack-state/{tid}",
                             json={"nodeType": "fact", "nodeId": "f1", "parentIds": [],
                                   "content": "fact", "factType": "observation"},
                             headers=_headers())
            assert r.json()["code"] == 200
            conn = _db()
            try:
                with conn.cursor() as cur:
                    cur.execute("UPDATE attack_state SET status='verifying' WHERE task_id=%s AND node_id='f1'", (tid,))
            finally:
                conn.close()
            _make_stale(tid, "f1")
            r = await c.post(f"{BACKEND_URL}/api/internal/attack-state/{tid}/reap?staleMinutes=10", headers=_headers())
            assert r.json()["data"]["scanned"] == 0
            assert _get_status(tid, "f1")[0] == "verifying"
    finally:
        _cleanup(tid)
    print("[5] OK: fact → untouched")


async def test_6_mixed_batch():
    tid = 2006
    try:
        async with httpx.AsyncClient() as c:
            await _create_intent(c, tid, "a", max_attempts=3)
            await _create_intent(c, tid, "b", max_attempts=3)
            await _create_intent(c, tid, "c", max_attempts=3)
            conn = _db()
            try:
                with conn.cursor() as cur:
                    cur.execute("UPDATE attack_state SET status='verifying', attempts=1 WHERE task_id=%s AND node_id IN ('a','b')", (tid,))
                    cur.execute("UPDATE attack_state SET status='verifying', attempts=3 WHERE task_id=%s AND node_id='c'", (tid,))
            finally:
                conn.close()
            for nid in ("a", "b", "c"):
                _make_stale(tid, nid)
            r = await c.post(f"{BACKEND_URL}/api/internal/attack-state/{tid}/reap?staleMinutes=10", headers=_headers())
            body = r.json()["data"]
            assert body["scanned"] == 3, body
            assert body["returned"] == 2, body
            assert body["rejected"] == 1, body
            assert _get_status(tid, "a")[0] == "pending"
            assert _get_status(tid, "b")[0] == "pending"
            assert _get_status(tid, "c")[0] == "rejected"
    finally:
        _cleanup(tid)
    print("[6] OK: 3 mixed → 2 returned, 1 rejected")


async def test_7_task_scoped_only():
    t_a, t_b = 2007, 2008
    try:
        async with httpx.AsyncClient() as c:
            await _create_intent(c, t_a, "i1", max_attempts=3)
            await _create_intent(c, t_b, "i1", max_attempts=3)
            conn = _db()
            try:
                with conn.cursor() as cur:
                    cur.execute("UPDATE attack_state SET status='verifying' WHERE task_id IN (%s,%s)", (t_a, t_b))
            finally:
                conn.close()
            _make_stale(t_a, "i1")
            _make_stale(t_b, "i1")
            r = await c.post(f"{BACKEND_URL}/api/internal/attack-state/{t_a}/reap?staleMinutes=10", headers=_headers())
            assert r.json()["data"]["returned"] == 1
            assert _get_status(t_a, "i1")[0] == "pending"
            assert _get_status(t_b, "i1")[0] == "verifying"
    finally:
        _cleanup(t_a)
        _cleanup(t_b)
    print("[7] OK: taskId scoped")


async def test_8_empty_no_error():
    tid = 2099
    try:
        async with httpx.AsyncClient() as c:
            r = await c.post(f"{BACKEND_URL}/api/internal/attack-state/{tid}/reap?staleMinutes=10", headers=_headers())
            body = r.json()["data"]
            assert body["scanned"] == 0
            assert body["returned"] == 0
            assert body["rejected"] == 0
    finally:
        _cleanup(tid)
    print("[8] OK: empty → all zeros")


async def main():
    tests = [test_1_return_pending_when_attempts_below_max,
             test_2_reject_when_attempts_at_max,
             test_3_not_stale_not_touched,
             test_4_pending_not_touched,
             test_5_fact_not_touched,
             test_6_mixed_batch,
             test_7_task_scoped_only,
             test_8_empty_no_error]
    for t in tests:
        await t()
    print("\n[PASS] 0.12 reaper E2E PASSED — 8/8")


if __name__ == "__main__":
    asyncio.run(main())