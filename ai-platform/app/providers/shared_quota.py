"""B10-01：跨进程共享的 provider 配额账本（SQLite WAL）。

ProviderPool 默认进程内记账；配置 `AIAS_PROVIDER_QUOTA_DB`（或显式传入
`shared_quota_path`）后，acquire 前从 SQLite 同步 key 的 requests/tokens 窗口，
acquire 记一次 requests，report_success 记 tokens。多个进程（哪怕各自持有
ProviderPool）因此共享同一份 rpm/token 配额，全部用尽时仍返回 QUEUED + ETA。

只存计数与窗口起点，不存密钥；写入用 `BEGIN IMMEDIATE` 保证并发递增。
"""
from __future__ import annotations

import os
import sqlite3
import threading
from pathlib import Path
from typing import Any

ENV_QUOTA_PATH = "AIAS_PROVIDER_QUOTA_DB"
DEFAULT_RETENTION = 7 * 24 * 3600.0


class SharedQuotaLedger:
    def __init__(self, path: str | os.PathLike[str] | None = None,
                 *, retention: float = DEFAULT_RETENTION) -> None:
        raw = path or (os.getenv(ENV_QUOTA_PATH) or "").strip()
        self.path = Path(raw).expanduser() if raw else None
        self.retention = float(retention)
        self._lock = threading.RLock()
        self._conn: sqlite3.Connection | None = None
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._init()

    def _connect(self) -> sqlite3.Connection:
        if self._conn is None:
            assert self.path is not None
            conn = sqlite3.connect(str(self.path), timeout=10.0, isolation_level=None)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA busy_timeout=10000")
            self._conn = conn
        return self._conn

    def _init(self) -> None:
        with self._lock:
            conn = self._connect()
            conn.execute("""
                CREATE TABLE IF NOT EXISTS provider_quota (
                    key_id TEXT PRIMARY KEY,
                    requests INTEGER NOT NULL DEFAULT 0,
                    rpm_start REAL NOT NULL DEFAULT 0,
                    tokens INTEGER NOT NULL DEFAULT 0,
                    token_start REAL NOT NULL DEFAULT 0,
                    updated_at REAL NOT NULL DEFAULT 0
                )
            """)

    def snapshot(self, key_id: str, *, now: float, rpm_period: float,
                 token_period: float) -> dict[str, float]:
        if self.path is None:
            return {"requests": 0, "rpm_start": 0.0, "tokens": 0,
                    "token_start": 0.0}
        with self._lock:
            conn = self._connect()
            row = conn.execute(
                "SELECT requests, rpm_start, tokens, token_start FROM provider_quota "
                "WHERE key_id = ?", (str(key_id),)).fetchone()
            if row is None:
                return {"requests": 0, "rpm_start": 0.0, "tokens": 0, "token_start": 0.0}
            requests, rpm_start = int(row["requests"]), float(row["rpm_start"])
            tokens, token_start = int(row["tokens"]), float(row["token_start"])
            changed = False
            if rpm_start and now - rpm_start >= rpm_period:
                requests, rpm_start, changed = 0, 0.0, True
            if token_start and now - token_start >= token_period:
                tokens, token_start, changed = 0, 0.0, True
            if changed:
                conn.execute(
                    "UPDATE provider_quota SET requests=?, rpm_start=?, tokens=?, "
                    "token_start=?, updated_at=? WHERE key_id=?",
                    (requests, rpm_start, tokens, token_start, now, str(key_id)))
            return {"requests": requests, "rpm_start": rpm_start,
                    "tokens": tokens, "token_start": token_start}

    def record_request(self, key_id: str, *, now: float, rpm_period: float) -> None:
        if self.path is None:
            return
        with self._lock:
            conn = self._connect()
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute(
                    "SELECT requests, rpm_start FROM provider_quota WHERE key_id=?",
                    (str(key_id),)).fetchone()
                requests = int(row["requests"]) if row else 0
                start = float(row["rpm_start"]) if row else 0.0
                if start and now - start >= rpm_period:
                    requests, start = 0, 0.0
                if requests == 0:
                    start = now
                requests += 1
                conn.execute(
                    "INSERT INTO provider_quota(key_id, requests, rpm_start, updated_at) "
                    "VALUES (?,?,?,?) ON CONFLICT(key_id) DO UPDATE SET "
                    "requests=excluded.requests, rpm_start=excluded.rpm_start, "
                    "updated_at=excluded.updated_at",
                    (str(key_id), requests, start, now))
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise

    def record_tokens(self, key_id: str, *, tokens: int, now: float,
                      token_period: float) -> None:
        if self.path is None or int(tokens) <= 0:
            return
        with self._lock:
            conn = self._connect()
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute(
                    "SELECT tokens, token_start FROM provider_quota WHERE key_id=?",
                    (str(key_id),)).fetchone()
                used = int(row["tokens"]) if row else 0
                start = float(row["token_start"]) if row else 0.0
                if start and now - start >= token_period:
                    used, start = 0, 0.0
                if used == 0:
                    start = now
                used += int(tokens)
                conn.execute(
                    "INSERT INTO provider_quota(key_id, tokens, token_start, updated_at) "
                    "VALUES (?,?,?,?) ON CONFLICT(key_id) DO UPDATE SET "
                    "tokens=excluded.tokens, token_start=excluded.token_start, "
                    "updated_at=excluded.updated_at",
                    (str(key_id), used, start, now))
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise

    def reset(self, key_id: str | None = None) -> None:
        if self.path is None:
            return
        with self._lock:
            conn = self._connect()
            if key_id:
                conn.execute("DELETE FROM provider_quota WHERE key_id=?", (str(key_id),))
            else:
                conn.execute("DELETE FROM provider_quota")

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None


__all__ = ["ENV_QUOTA_PATH", "SharedQuotaLedger"]
