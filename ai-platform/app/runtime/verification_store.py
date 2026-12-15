"""验证记录持久层：本地 SQLite，键 = ``task_id + finding_key``，写入原子。

独立 Verifier 的结论必须可回溯：生产闸门（``app.runtime.verification_gate``）在
``Verifier.write_back`` 之后把整条记录落到这里，确认 POST 之前先落库。存储只用标准库
``sqlite3``，不引入外部依赖。

路径解析优先级：
1. 环境变量 ``AIAS_VERIFICATION_DB``；
2. 环境变量 ``VERIFICATION_DB_PATH``（兼容别名）；
3. 默认 ``ai-platform/data/verifications.sqlite3``。

每次 ``save`` 都用单条 ``INSERT ... ON CONFLICT DO UPDATE`` 在事务里提交，重复写同一
``(task_id, finding_key)`` 幂等覆盖（保留首次 ``created_at``）。读操作返回
``record_json`` 反序列化后的完整记录。
"""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

__all__ = [
    "DEFAULT_DB_ENV",
    "FALLBACK_DB_ENV",
    "VerificationStore",
    "default_verification_db_path",
]

DEFAULT_DB_ENV = "AIAS_VERIFICATION_DB"
FALLBACK_DB_ENV = "VERIFICATION_DB_PATH"
_DB_FILENAME = "verifications.sqlite3"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def default_verification_db_path() -> Path:
    """解析验证库路径：env 覆盖优先，否则 ``ai-platform/data/verifications.sqlite3``。"""
    for name in (DEFAULT_DB_ENV, FALLBACK_DB_ENV):
        raw = (os.getenv(name) or "").strip()
        if raw:
            return Path(raw).expanduser()
    # app/runtime/verification_store.py -> ai-platform/data/
    return Path(__file__).resolve().parents[2] / "data" / _DB_FILENAME


class VerificationStore:
    """验证记录存储。路径可显式注入，便于测试隔离。"""

    def __init__(self, path: str | os.PathLike[str] | None = None) -> None:
        self.path = Path(path).expanduser() if path is not None else default_verification_db_path()

    # ---------------------------------------------------------------- 内部
    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 30000")
        return conn

    @staticmethod
    def _ensure_schema(conn: sqlite3.Connection) -> None:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS verification_records (
                task_id TEXT NOT NULL,
                finding_key TEXT NOT NULL,
                finding_id TEXT NOT NULL DEFAULT '',
                group_id TEXT NOT NULL DEFAULT '',
                title TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT '',
                verdict TEXT NOT NULL DEFAULT '',
                confidence REAL,
                evidence_ref TEXT NOT NULL DEFAULT '',
                backend_finding_id TEXT NOT NULL DEFAULT '',
                record_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (task_id, finding_key)
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_verification_task_updated "
            "ON verification_records (task_id, updated_at DESC)"
        )

    @staticmethod
    def _key(record: Mapping[str, Any]) -> tuple[str, str]:
        task_id = str(record.get("task_id") or "").strip()
        finding_key = str(record.get("finding_key") or record.get("finding_id") or "").strip()
        if not task_id:
            raise ValueError("验证记录缺少 task_id")
        if not finding_key:
            raise ValueError("验证记录缺少 finding_key/finding_id")
        return task_id, finding_key

    @staticmethod
    def _float_or_none(value: Any) -> float | None:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        return float(value)

    # ---------------------------------------------------------------- 写
    def save(self, record: Mapping[str, Any]) -> dict[str, Any]:
        """原子 upsert 一条记录，返回规范化后的完整记录（含时间戳）。"""
        if not isinstance(record, Mapping):
            raise ValueError(f"验证记录必须是映射，收到 {type(record).__name__}")
        task_id, finding_key = self._key(record)
        payload = dict(record)
        payload["task_id"] = task_id
        payload["finding_key"] = finding_key
        now = _now()
        with self._connect() as conn:
            self._ensure_schema(conn)
            row = conn.execute(
                "SELECT created_at FROM verification_records "
                "WHERE task_id = ? AND finding_key = ?",
                (task_id, finding_key),
            ).fetchone()
            created = (str(row["created_at"]) if row is not None
                       else str(payload.get("created_at") or now))
            payload["created_at"] = created
            payload["updated_at"] = now
            blob = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
            params = (
                task_id,
                finding_key,
                str(payload.get("finding_id") or finding_key),
                str(payload.get("group_id") or ""),
                str(payload.get("title") or ""),
                str(payload.get("status") or ""),
                str(payload.get("verdict") or ""),
                self._float_or_none(payload.get("confidence")),
                str(payload.get("evidence_ref") or ""),
                str(payload.get("backend_finding_id") or ""),
                blob,
                created,
                now,
            )
            conn.execute(
                """
                INSERT INTO verification_records (
                    task_id, finding_key, finding_id, group_id, title, status,
                    verdict, confidence, evidence_ref, backend_finding_id,
                    record_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(task_id, finding_key) DO UPDATE SET
                    finding_id = excluded.finding_id,
                    group_id = excluded.group_id,
                    title = excluded.title,
                    status = excluded.status,
                    verdict = excluded.verdict,
                    confidence = excluded.confidence,
                    evidence_ref = excluded.evidence_ref,
                    backend_finding_id = excluded.backend_finding_id,
                    record_json = excluded.record_json,
                    updated_at = excluded.updated_at
                """,
                params,
            )
        return payload

    # ---------------------------------------------------------------- 读
    def get(self, task_id: str, finding_key: str) -> dict[str, Any] | None:
        if not str(task_id or "").strip() or not str(finding_key or "").strip():
            return None
        with self._connect() as conn:
            self._ensure_schema(conn)
            row = conn.execute(
                "SELECT record_json FROM verification_records "
                "WHERE task_id = ? AND finding_key = ?",
                (str(task_id), str(finding_key)),
            ).fetchone()
        if row is None:
            return None
        try:
            loaded = json.loads(row["record_json"])
        except (TypeError, ValueError):
            return None
        return loaded if isinstance(loaded, dict) else None

    def list_for_task(self, task_id: str, *, limit: int = 100) -> list[dict[str, Any]]:
        """按更新时间倒序列出某任务的验证记录。"""
        try:
            cap = max(1, min(int(limit), 1000))
        except (TypeError, ValueError):
            cap = 100
        with self._connect() as conn:
            self._ensure_schema(conn)
            rows = conn.execute(
                "SELECT record_json FROM verification_records "
                "WHERE task_id = ? ORDER BY updated_at DESC, finding_key ASC LIMIT ?",
                (str(task_id), cap),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            try:
                loaded = json.loads(row["record_json"])
            except (TypeError, ValueError):
                continue
            if isinstance(loaded, dict):
                out.append(loaded)
        return out

    def count(self, task_id: str | None = None) -> int:
        with self._connect() as conn:
            self._ensure_schema(conn)
            if task_id is None:
                row = conn.execute("SELECT COUNT(*) AS n FROM verification_records").fetchone()
            else:
                row = conn.execute(
                    "SELECT COUNT(*) AS n FROM verification_records WHERE task_id = ?",
                    (str(task_id),),
                ).fetchone()
        return int(row["n"] if row is not None else 0)
