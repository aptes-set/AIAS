"""任务探索图的 SQLite 快照持久层（单节点部署的权威落盘）。

``ExplorationGraph`` 本身仍是纯内存对象；本模块按 task_id 保存整图 JSON 快照。
服务层 ``ReasoningRuntime._graph_for`` 在内存无图时从这里恢复，并在图每次
真实变更后（``ExplorationGraph.set_on_change`` 钩子）原子 upsert 回同一行。
这样同进程新建 ``ReasoningRuntime`` 或 worker 进程替换后，意图前沿、租约/
fencing、证据/发现血缘都能接着用。

边界：本地共享文件库，按单机/单 worker 进程设计；多副本同时写同一 SQLite 时
仍是最后写入者覆盖（每次写整份任务快照），跨主机需要后端每任务账本/outbox。
时钟边界：快照保存的是图内注入时钟产生的原始时间戳；默认 ``time.monotonic``
在不同进程/重启之间不可比，跨进程恢复租约判活时应使用可比的时钟注入或
启动时显式 ``reset_running_intents`` / ``expire_stale_intents``。
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Iterable, Mapping

ENV_EXPLORATION_DB = "AIAS_EXPLORATION_DB"
TABLE = "exploration_graph_snapshots"


def default_path() -> Path:
    override = (os.getenv(ENV_EXPLORATION_DB) or "").strip()
    if override:
        return Path(override).expanduser()
    return Path(__file__).resolve().parents[2] / "data" / "exploration_graphs.sqlite3"


class ExplorationStore:
    """按 task_id 的整图快照槽位；写事务原子提交，读取返回完整 dict。"""

    def __init__(self, path: str | os.PathLike[str] | None = None) -> None:
        raw = str(path) if path is not None else None
        self._memory = raw == ":memory:"
        self.path = Path(raw).expanduser() if raw and not self._memory else (
            Path(":memory:") if self._memory else default_path())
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
            f"CREATE TABLE IF NOT EXISTS {TABLE} ("
            "task_id TEXT PRIMARY KEY, "
            "payload TEXT NOT NULL, "
            "version INTEGER NOT NULL, "
            "updated_at REAL NOT NULL)"
        )
        self._conn.commit()

    @staticmethod
    def _key(task_id: Any) -> str:
        key = str(task_id or "").strip()
        if not key:
            raise ValueError("task_id must be non-empty")
        return key

    def load(self, task_id: Any) -> dict[str, Any] | None:
        """Return the stored snapshot for ``task_id`` (None when absent/corrupt)."""
        key = self._key(task_id)
        with self._lock:
            row = self._conn.execute(
                f"SELECT payload FROM {TABLE} WHERE task_id = ?", (key,)
            ).fetchone()
        if not row:
            return None
        try:
            payload = json.loads(row[0])
        except (TypeError, ValueError):
            return None
        return payload if isinstance(payload, dict) else None

    def save(self, task_id: Any, payload: Mapping[str, Any]) -> int:
        """Atomically upsert one task snapshot; returns the new row version."""
        key = self._key(task_id)
        if not isinstance(payload, Mapping):
            raise ValueError("exploration snapshot must be a mapping")
        blob = json.dumps(dict(payload), ensure_ascii=False, sort_keys=True,
                          separators=(",", ":"))
        with self._lock:
            with self._conn:
                self._conn.execute(
                    f"INSERT INTO {TABLE}(task_id, payload, version, updated_at) "
                    "VALUES (?, ?, 1, ?) "
                    "ON CONFLICT(task_id) DO UPDATE SET payload=excluded.payload, "
                    f"version={TABLE}.version + 1, updated_at=excluded.updated_at",
                    (key, blob, time.time()),
                )
                row = self._conn.execute(
                    f"SELECT version FROM {TABLE} WHERE task_id = ?", (key,)
                ).fetchone()
        return int(row[0]) if row else 0

    def delete(self, task_id: Any) -> bool:
        """Remove one task snapshot; True when a row existed."""
        key = self._key(task_id)
        with self._lock:
            with self._conn:
                cursor = self._conn.execute(
                    f"DELETE FROM {TABLE} WHERE task_id = ?", (key,))
        return bool(cursor.rowcount)

    def task_ids(self) -> list[str]:
        """Sorted task ids currently holding a snapshot."""
        with self._lock:
            rows = self._conn.execute(
                f"SELECT task_id FROM {TABLE} ORDER BY task_id").fetchall()
        return [str(row[0]) for row in rows]

    def version(self, task_id: Any) -> int:
        """Current version for ``task_id`` (0 when absent)."""
        key = self._key(task_id)
        with self._lock:
            row = self._conn.execute(
                f"SELECT version FROM {TABLE} WHERE task_id = ?", (key,)
            ).fetchone()
        return int(row[0]) if row else 0

    def clear(self, task_ids: Iterable[Any] | None = None) -> None:
        """Delete every snapshot, or only the given task ids."""
        with self._lock:
            with self._conn:
                if task_ids is None:
                    self._conn.execute(f"DELETE FROM {TABLE}")
                else:
                    for task_id in task_ids:
                        try:
                            key = self._key(task_id)
                        except ValueError:
                            continue
                        self._conn.execute(
                            f"DELETE FROM {TABLE} WHERE task_id = ?", (key,))

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except sqlite3.Error:
                pass


#: Alias kept next to the module's other public names.
ExplorationGraphStore = ExplorationStore

_LOCK = threading.RLock()
_STORE: ExplorationStore | None = None


def get_exploration_store() -> ExplorationStore:
    global _STORE
    with _LOCK:
        if _STORE is None:
            _STORE = ExplorationStore()
        return _STORE


def configure_exploration_store(
    store: ExplorationStore | None = None,
    path: str | os.PathLike[str] | None = None,
) -> ExplorationStore:
    """Replace the process singleton (test injection / explicit reconfiguration)."""
    global _STORE
    with _LOCK:
        if _STORE is not None:
            _STORE.close()
        _STORE = store if store is not None else ExplorationStore(path)
        return _STORE


def reset_exploration_store() -> None:
    global _STORE
    with _LOCK:
        if _STORE is not None:
            _STORE.close()
        _STORE = None


__all__ = [
    "ENV_EXPLORATION_DB",
    "ExplorationGraphStore",
    "ExplorationStore",
    "configure_exploration_store",
    "default_path",
    "get_exploration_store",
    "reset_exploration_store",
]
