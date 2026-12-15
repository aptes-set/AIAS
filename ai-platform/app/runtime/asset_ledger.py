"""任务运行时资产图的 SQLite 持久层（单节点部署的权威快照）。

共享进程 ``AssetGraph`` 的每次真实变更都会触发回调，把整图 JSON 快照写入
SQLite；进程启动/``get_asset_graph`` 冷启动时从同一份快照恢复。这样 worker
重启不会把 traffic/enrich/API/pivot 已经写进图的资产全部丢掉。

边界：这是本地共享文件库，按单机/单 worker 进程设计；多副本同时写同一
SQLite 时仍是最后写入者覆盖，跨主机需要后端每任务账本/outbox（见修复路线）。
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Mapping

ENV_ASSET_LEDGER_DB = "AIAS_ASSET_LEDGER_DB"


def default_path() -> Path:
    override = (os.getenv(ENV_ASSET_LEDGER_DB) or "").strip()
    if override:
        return Path(override).expanduser()
    return Path(__file__).resolve().parents[2] / "data" / "asset_ledger.sqlite3"


class AssetLedgerStore:
    """单槽位整图快照；写事务原子提交，读取返回完整 dict。"""

    def __init__(self, path: str | os.PathLike[str] | None = None) -> None:
        self.path = Path(path).expanduser() if path else default_path()
        self._memory = str(self.path) == ":memory:"
        self._lock = threading.RLock()
        if not self._memory:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(
            ":memory:" if self._memory else str(self.path),
            timeout=30.0, check_same_thread=False,
        )
        if not self._memory:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS asset_graph_snapshot ("
            "id INTEGER PRIMARY KEY CHECK (id = 1), "
            "payload TEXT NOT NULL, version INTEGER NOT NULL, updated_at REAL NOT NULL)"
        )
        self._conn.commit()

    def load(self) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT payload FROM asset_graph_snapshot WHERE id = 1"
            ).fetchone()
        if not row:
            return None
        try:
            payload = json.loads(row[0])
        except (TypeError, ValueError):
            return None
        return payload if isinstance(payload, dict) else None

    def save(self, payload: Mapping[str, Any]) -> int:
        blob = json.dumps(dict(payload), ensure_ascii=False, separators=(",", ":"))
        with self._lock:
            self._conn.execute(
                "INSERT INTO asset_graph_snapshot(id, payload, version, updated_at) "
                "VALUES (1, ?, 1, ?) "
                "ON CONFLICT(id) DO UPDATE SET payload=excluded.payload, "
                "version=asset_graph_snapshot.version + 1, updated_at=excluded.updated_at",
                (blob, time.time()),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT version FROM asset_graph_snapshot WHERE id = 1"
            ).fetchone()
        return int(row[0]) if row else 0

    def clear(self) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM asset_graph_snapshot")
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except sqlite3.Error:
                pass


_LOCK = threading.RLock()
_STORE: AssetLedgerStore | None = None


def get_asset_ledger_store() -> AssetLedgerStore:
    global _STORE
    with _LOCK:
        if _STORE is None:
            _STORE = AssetLedgerStore()
        return _STORE


def configure_asset_ledger_store(store: AssetLedgerStore | None = None,
                                 path: str | os.PathLike[str] | None = None) -> AssetLedgerStore:
    global _STORE
    with _LOCK:
        if _STORE is not None:
            _STORE.close()
        _STORE = store if store is not None else AssetLedgerStore(path)
        return _STORE


def reset_asset_ledger_store() -> None:
    global _STORE
    with _LOCK:
        if _STORE is not None:
            _STORE.close()
        _STORE = None


__all__ = [
    "AssetLedgerStore",
    "ENV_ASSET_LEDGER_DB",
    "configure_asset_ledger_store",
    "default_path",
    "get_asset_ledger_store",
    "reset_asset_ledger_store",
]
