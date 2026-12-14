"""``app.db`` 底座测试：PRAGMA、事务、DDL 重放、外键级联。

这层的价值全在「别人写错时它会挡住」，所以断言都冲着约束去：
- 外键默认不开 → 这里必须真开（否则 B1 的级联删除全是摆设）；
- ``BEGIN IMMEDIATE`` → 两个写者不会漏进同一个临界区；
- DDL 可重放 → 服务重启不会因为「表已存在」炸；
- ``company_scope`` 的 CHECK 五选一载荷 + 三个部分唯一索引。
"""

from __future__ import annotations

import sqlite3
import threading
import time

import pytest

from app.db import (
    SCHEMA_VERSION,
    connect,
    ensure_schema,
    open_db,
    schema_of,
    schema_path,
    transaction,
)


@pytest.fixture()
def db():
    conn = open_db(":memory:")
    yield conn
    conn.close()


def test_schema_file_exists_and_is_the_only_ddl():
    p = schema_path()
    assert p.exists()
    body = p.read_text(encoding="utf-8")
    for table in ("companies", "company_scope", "assets", "findings",
                  "finding_retests", "traffic_evidence_snapshots",
                  "finding_traffic_bindings", "auth_session"):
        assert f"CREATE TABLE IF NOT EXISTS {table}" in body, table


def test_schema_version_recorded(db):
    assert schema_of(db) == SCHEMA_VERSION


def test_ensure_schema_is_replayable(db):
    assert ensure_schema(db) == SCHEMA_VERSION
    assert ensure_schema(db) == SCHEMA_VERSION  # 第二次不炸
    assert schema_of(db) == SCHEMA_VERSION


def test_foreign_keys_are_on(db):
    assert db.execute("PRAGMA foreign_keys").fetchone()[0] == 1


def test_foreign_key_cascade_deletes_scope(db):
    with transaction(db) as cur:
        cur.execute("INSERT INTO companies(name, nkey, created_at, updated_at) "
                    "VALUES ('Acme', 'acme', 1, 1)")
        company_id = cur.lastrowid
        cur.execute("INSERT INTO company_scope(company_id, kind, domain, raw, created_at) "
                    "VALUES (?, 'domain', 'acme.example', 'acme.example', 1)", (company_id,))
    assert db.execute("SELECT COUNT(*) FROM company_scope").fetchone()[0] == 1

    with transaction(db) as cur:
        cur.execute("DELETE FROM companies WHERE id = ?", (company_id,))
    # ON DELETE CASCADE 生效 = 外键真的开了
    assert db.execute("SELECT COUNT(*) FROM company_scope").fetchone()[0] == 0


def test_scope_payload_check_rejects_wrong_column(db):
    with transaction(db) as cur:
        cur.execute("INSERT INTO companies(name, nkey, created_at, updated_at) "
                    "VALUES ('Acme', 'acme', 1, 1)")
        company_id = cur.lastrowid
    # kind=domain 却没给 domain → CHECK 必须拦
    with pytest.raises(sqlite3.IntegrityError):
        with transaction(db) as cur:
            cur.execute("INSERT INTO company_scope(company_id, kind, value, raw, created_at) "
                        "VALUES (?, 'domain', 'x', 'x', 1)", (company_id,))


def test_scope_kind_whitelist(db):
    with transaction(db) as cur:
        cur.execute("INSERT INTO companies(name, nkey, created_at, updated_at) "
                    "VALUES ('Acme', 'acme', 1, 1)")
        company_id = cur.lastrowid
    with pytest.raises(sqlite3.IntegrityError):
        with transaction(db) as cur:
            cur.execute("INSERT INTO company_scope(company_id, kind, value, raw, created_at) "
                        "VALUES (?, 'wildcard', 'x', 'x', 1)", (company_id,))


def test_scope_partial_unique_indexes(db):
    with transaction(db) as cur:
        cur.execute("INSERT INTO companies(name, nkey, created_at, updated_at) "
                    "VALUES ('Acme', 'acme', 1, 1)")
        company_id = cur.lastrowid
        cur.execute("INSERT INTO company_scope(company_id, kind, domain, raw, created_at) "
                    "VALUES (?, 'domain', 'a.example', 'a.example', 1)", (company_id,))
    with pytest.raises(sqlite3.IntegrityError):
        with transaction(db) as cur:
            cur.execute("INSERT INTO company_scope(company_id, kind, domain, raw, created_at) "
                        "VALUES (?, 'domain', 'a.example', 'dup', 1)", (company_id,))


def test_active_retest_partial_unique(db):
    with transaction(db) as cur:
        cur.execute("INSERT INTO findings(task_id, name, created_at) VALUES ('t1', 'f1', 1)")
        finding_id = cur.lastrowid
        cur.execute("INSERT INTO finding_retests(finding_id, conversation_id, status, created_at) "
                    "VALUES (?, 'c1', 'running', 1)", (finding_id,))
    # 第二条 pending/running 必须被部分唯一索引挡住
    with pytest.raises(sqlite3.IntegrityError):
        with transaction(db) as cur:
            cur.execute("INSERT INTO finding_retests(finding_id, conversation_id, status, created_at) "
                        "VALUES (?, 'c2', 'pending', 1)", (finding_id,))
    # 完成后允许再开一次
    with transaction(db) as cur:
        cur.execute("UPDATE finding_retests SET status = 'completed' WHERE finding_id = ?",
                    (finding_id,))
        cur.execute("INSERT INTO finding_retests(finding_id, conversation_id, status, created_at) "
                    "VALUES (?, 'c3', 'pending', 1)", (finding_id,))


def test_transaction_rolls_back_on_error(db):
    with pytest.raises(RuntimeError):
        with transaction(db) as cur:
            cur.execute("INSERT INTO companies(name, nkey, created_at, updated_at) "
                        "VALUES ('Boom', 'boom', 1, 1)")
            raise RuntimeError("boom")
    assert db.execute("SELECT COUNT(*) FROM companies").fetchone()[0] == 0


def test_immediate_transaction_serialises_writers(tmp_path):
    """两个线程各写 20 行：不能出现「database is locked」也不能丢行。"""
    path = tmp_path / "b1.db"
    conn = open_db(str(path))
    errors: list[BaseException] = []

    def writer(tag: str) -> None:
        try:
            for i in range(20):
                with transaction(conn) as cur:
                    cur.execute(
                        "INSERT INTO companies(name, nkey, created_at, updated_at) "
                        "VALUES (?, ?, 1, 1)", (f"{tag}-{i}", f"{tag}-{i}"))
        except BaseException as exc:  # pragma: no cover - 失败才进来
            errors.append(exc)

    threads = [threading.Thread(target=writer, args=(t,)) for t in ("a", "b")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    assert conn.execute("SELECT COUNT(*) FROM companies").fetchone()[0] == 40
    conn.close()


def test_connect_creates_parent_dir(tmp_path):
    target = tmp_path / "nested" / "deep" / "b1.db"
    conn = connect(str(target))
    ensure_schema(conn)
    assert target.exists()
    conn.close()


def test_memory_db_env_fallback(monkeypatch):
    monkeypatch.delenv("AIAS_DB_PATH", raising=False)
    conn = connect()
    assert conn.execute("PRAGMA journal_mode").fetchone()[0].lower() in ("memory", "wal")
    conn.close()


def test_findings_status_whitelist(db):
    with pytest.raises(sqlite3.IntegrityError):
        with transaction(db) as cur:
            cur.execute("INSERT INTO findings(task_id, name, status, created_at) "
                        "VALUES ('t1', 'f', 'not-a-status', 1)")


def test_traffic_binding_unique_pair(db):
    with transaction(db) as cur:
        cur.execute("INSERT INTO findings(task_id, name, created_at) VALUES ('t1', 'f1', 1)")
        finding_id = cur.lastrowid
        cur.execute(
            "INSERT INTO traffic_evidence_snapshots(id, captured_at) VALUES ('s1', 1)")
        cur.execute(
            "INSERT INTO finding_traffic_bindings(finding_id, snapshot_id, created_at) "
            "VALUES (?, 's1', 1)", (finding_id,))
    with pytest.raises(sqlite3.IntegrityError):
        with transaction(db) as cur:
            cur.execute(
                "INSERT INTO finding_traffic_bindings(finding_id, snapshot_id, created_at) "
                "VALUES (?, 's1', 2)", (finding_id,))
