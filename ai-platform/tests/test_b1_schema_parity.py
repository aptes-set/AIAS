"""B1-03 regression suite: sqlite/MySQL B1 table parity + append-only triggers."""
from __future__ import annotations

import re
import sqlite3
from pathlib import Path

import pytest

from app.db import open_db

ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS = ROOT / "backend" / "src" / "main" / "resources" / "db" / "migration"


def _tables_from_sql(text: str, backtick: bool = False) -> set[str]:
    pattern = r"CREATE TABLE IF NOT EXISTS\s+`?(\w+)`?" if backtick else \
        r"CREATE TABLE IF NOT EXISTS\s+(\w+)"
    return {name for name in re.findall(pattern, text, re.I)}


def test_sqlite_schema_covers_v29_v38_v39_tables():
    schema_text = (ROOT / "ai-platform" / "app" / "db" / "schema_b1.sql").read_text(
        encoding="utf-8")
    sqlite_tables = _tables_from_sql(schema_text)
    for name in ("V29__auth_session.sql", "V38__b1_company_finding_retests.sql",
                 "V39__b1_state_machine_and_db_tables.sql"):
        migration = (MIGRATIONS / name).read_text(encoding="utf-8")
        expected = _tables_from_sql(migration, backtick=True)
        assert expected, f"{name} 没有解析到表"
        assert expected <= sqlite_tables, f"{name} 缺表: {expected - sqlite_tables}"
    assert {"scan_result", "asset_snapshot", "finding_status_history",
            "task_state", "task_transition", "auth_session"} <= sqlite_tables


def test_finding_status_history_append_only_triggers_reject_update_delete():
    conn = open_db(":memory:")
    try:
        triggers = {row["name"] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='trigger'").fetchall()}
        assert "trg_finding_status_history_no_update" in triggers
        assert "trg_finding_status_history_no_delete" in triggers
        assert "trg_task_transition_no_update" in triggers
        assert "trg_task_transition_no_delete" in triggers

        with conn:
            cur = conn.execute("INSERT INTO findings(task_id, created_at) VALUES ('t1', 1.0)")
            fid = int(cur.lastrowid)
            conn.execute(
                "INSERT INTO finding_status_history(finding_id, from_status, to_status, "
                "actor, created_at) VALUES (?, 'open', 'triaged', 'alice', 2.0)", (fid,))
        with pytest.raises(sqlite3.DatabaseError, match="append-only"):
            with conn:
                conn.execute("UPDATE finding_status_history SET to_status='fixed'")
        with pytest.raises(sqlite3.DatabaseError, match="append-only"):
            with conn:
                conn.execute("DELETE FROM finding_status_history")
        # 行还在且未被改写（append-only 拒绝必须回滚，而不是静默跳过）
        rows = conn.execute("SELECT to_status FROM finding_status_history").fetchall()
        assert [row["to_status"] for row in rows] == ["triaged"]
        # 对齐 MySQL：finding 删除不影响 append-only 历史（无 FK 级联）
        with conn:
            conn.execute("DELETE FROM findings WHERE id = ?", (fid,))
        assert conn.execute("SELECT COUNT(*) AS n FROM finding_status_history").fetchone()["n"] == 1
    finally:
        conn.close()
