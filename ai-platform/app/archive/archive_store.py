"""归档索引存储：内存实现与 SQLite 实现，语义逐点一致。

为什么需要一个「索引」而不是直接扫目录
------------------------------------
包文件里已经有 ``manifest.json`` 了，看上去索引是冗余的。三个理由让它不冗余：

  1. **状态**。一个包可能正在写（``archiving``）、写失败了（``failed``）、正在被
     恢复（``restoring``）。这些信息只属于「系统」而不属于「包」——包一旦写成
     就不会再变（整包 sha256 是它的身份），状态却会来回变。
  2. **成本**。列表页要显示 200 个归档的事件数/大小，扫目录意味着打开 200 个 zip
     读清单；索引行把这些字段一次性摊平。
  3. **配额**。配额判断要在**写包之前**做（否则先写 300 MB 再发现超配额）。
     只有索引行能在写之前回答「现在一共占了多少」。

两份实现必须逐点一致（``tests/test_archive.py`` 用同一套参数化用例跑两边）。
SQLite 版不是「更真实的版本」，它是**跨进程**版本：API 进程写、worker 进程读、
重启后还在。内存版供单进程与单测使用。

一个刻意的取舍：列表按 ``created_at`` **倒序**（新的在前）。归档列表的读者是
「找刚才那个包的人」，不是「按时间顺序回放的人」；两种存储用同一个排序，
否则参数化用例在分页边界上会立刻分叉。
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from abc import ABC, abstractmethod
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Iterable, Iterator, Mapping

from app.archive.archive_models import (
    ERR_IO,
    ArchiveError,
    ArchiveState,
    normalize_archive_id,
    normalize_task_id,
    now_or,
)

# --------------------------------------------------------------------- 记录


@dataclass
class ArchiveRecord:
    """索引行：一个归档包在系统里的全部元数据。

    字段分三类：

      · 身份：``archive_id`` / ``task_id`` / ``package_path`` / ``package_sha256``
      · 内容：``entry_count`` / ``event_count`` / ``original_size`` / ``compressed_size``
      · 生命周期：``state`` / ``created_at`` / ``updated_at`` / ``restored_at`` / ``error``

    ``source_task_ids`` 是**依赖**（本任务由哪些任务派生而来）。批量恢复要靠它
    做拓扑排序：先恢复被依赖的任务，否则恢复出来的任务会指向一个还不存在的任务。
    """

    archive_id: str
    task_id: str
    state: ArchiveState = ArchiveState.QUEUED
    created_at: float = 0.0
    updated_at: float = 0.0
    label: str = ""
    package_path: str = ""
    package_sha256: str = ""
    original_size: int = 0
    compressed_size: int = 0
    entry_count: int = 0
    event_count: int = 0
    tree_nodes: int = 0
    format_version: int = 1
    source_task_ids: list[str] = field(default_factory=list)
    error: str = ""
    restored_at: float = 0.0
    warnings: list[str] = field(default_factory=list)

    # ---------------------------------------------------------------- 序列化

    def to_record(self) -> dict[str, Any]:
        """摊平成「一行」：列表字段序列化成 JSON 文本，时间统一成 float。

        存储层只认标量，这样 SQLite 的列与内存的 dict 用同一份字段表，
        不存在「内存多存了一个字段、SQLite 忘了建列」这种隐性分叉。
        """
        return {
            "archive_id": str(self.archive_id),
            "task_id": str(self.task_id),
            "state": self.state.value if isinstance(self.state, ArchiveState)
            else str(self.state),
            "created_at": float(self.created_at),
            "updated_at": float(self.updated_at),
            "label": str(self.label),
            "package_path": str(self.package_path),
            "package_sha256": str(self.package_sha256),
            "original_size": int(self.original_size),
            "compressed_size": int(self.compressed_size),
            "entry_count": int(self.entry_count),
            "event_count": int(self.event_count),
            "tree_nodes": int(self.tree_nodes),
            "format_version": int(self.format_version),
            "source_task_ids": json.dumps(list(self.source_task_ids), ensure_ascii=False),
            "error": str(self.error),
            "restored_at": float(self.restored_at),
            "warnings": json.dumps(list(self.warnings), ensure_ascii=False),
        }

    @classmethod
    def from_record(cls, raw: Mapping[str, Any]) -> "ArchiveRecord":
        """从一行还原。容忍额外字段（不同版本的 DDL 共存时不能炸）。"""
        def _list(value: Any) -> list[str]:
            if value is None or value == "":
                return []
            if isinstance(value, (list, tuple)):
                return [str(item) for item in value]
            try:
                parsed = json.loads(str(value))
            except (TypeError, ValueError):
                return []
            return [str(item) for item in parsed] if isinstance(parsed, list) else []

        return cls(
            archive_id=str(raw["archive_id"]),
            task_id=str(raw["task_id"]),
            state=ArchiveState.coerce(raw.get("state") or ArchiveState.QUEUED)
            or ArchiveState.QUEUED,
            created_at=float(raw.get("created_at") or 0.0),
            updated_at=float(raw.get("updated_at") or 0.0),
            label=str(raw.get("label") or ""),
            package_path=str(raw.get("package_path") or ""),
            package_sha256=str(raw.get("package_sha256") or ""),
            original_size=int(raw.get("original_size") or 0),
            compressed_size=int(raw.get("compressed_size") or 0),
            entry_count=int(raw.get("entry_count") or 0),
            event_count=int(raw.get("event_count") or 0),
            tree_nodes=int(raw.get("tree_nodes") or 0),
            format_version=int(raw.get("format_version") or 1),
            source_task_ids=_list(raw.get("source_task_ids")),
            error=str(raw.get("error") or ""),
            restored_at=float(raw.get("restored_at") or 0.0),
            warnings=_list(raw.get("warnings")),
        )

    # ---------------------------------------------------------------- 视图

    def summary(self) -> dict[str, Any]:
        """列表响应体（不含包路径与整包哈希）。"""
        return {
            "archive_id": self.archive_id,
            "task_id": self.task_id,
            "state": self.state.value,
            "label": self.label,
            "created_at": float(self.created_at),
            "updated_at": float(self.updated_at),
            "restored_at": float(self.restored_at),
            "event_count": int(self.event_count),
            "entry_count": int(self.entry_count),
            "tree_nodes": int(self.tree_nodes),
            "original_size": int(self.original_size),
            "compressed_size": int(self.compressed_size),
            "source_task_ids": list(self.source_task_ids),
            "error": self.error,
            "warnings": list(self.warnings),
        }

    def detail(self) -> dict[str, Any]:
        """详情响应体：在摘要之上补包路径与整包哈希（排障要看这两样）。"""
        return {**self.summary(),
                "package_path": self.package_path,
                "package_sha256": self.package_sha256,
                "format_version": int(self.format_version)}

    def touch(self, *, now: float | None = None,
              state: ArchiveState | None = None, error: str | None = None) -> None:
        """就地更新随时间变的字段（状态/错误）。"""
        stamp = now_or(now)
        self.updated_at = stamp
        if state is not None:
            self.state = state
        if error is not None:
            self.error = str(error)


def _normalize_record(record: ArchiveRecord) -> ArchiveRecord:
    """入库前归一化 ID 并补齐时间戳。

    ID 归一化放在存储层而不是只放在 service 层：内存版与 SQLite 版都会走这里，
    于是「某个入口忘了校验」的 bug 会在**两种存储**上同时暴露，
    而不是只在生产用的 SQLite 上。
    """
    record.archive_id = normalize_archive_id(record.archive_id)
    record.task_id = normalize_task_id(record.task_id)
    record.state = ArchiveState.coerce(record.state) or ArchiveState.QUEUED
    record.source_task_ids = [normalize_task_id(item)
                              for item in record.source_task_ids]
    if not record.created_at:
        record.created_at = now_or(None)
    if not record.updated_at:
        record.updated_at = record.created_at
    return record


# --------------------------------------------------------------------- 抽象层


class ArchiveStore(ABC):
    """归档索引的存储接口。所有实现都要满足下面这份契约。"""

    @abstractmethod
    def save(self, record: ArchiveRecord) -> ArchiveRecord:
        """按 ``archive_id`` 幂等写入（存在则整行覆盖）。"""

    @abstractmethod
    def get(self, archive_id: str) -> ArchiveRecord | None:
        """按 ID 取行（不存在返回 ``None``）。"""

    @abstractmethod
    def list_archives(self, *, state: ArchiveState | str | None = None,
                      task_id: str | None = None,
                      limit: int = 100) -> list[ArchiveRecord]:
        """按状态/任务列归档，``created_at`` 倒序。"""

    @abstractmethod
    def delete(self, archive_id: str) -> bool:
        """删行，返回是否真的删掉了（``False`` = 本来就没有）。"""

    @abstractmethod
    def stats(self) -> dict[str, int]:
        """统计：按状态计数 + 总量/字节数。"""

    def close(self) -> None:  # pragma: no cover - 内存版无需清理
        """释放资源。默认空实现。"""


# ------------------------------------------------------------------ 内存实现


class MemoryArchiveStore(ArchiveStore):
    """进程内实现。

    对外一律返回 ``ArchiveRecord`` 的**快照**（``from_record(to_record())``）：
    调用方改返回值不能悄悄改到索引，行为才与 SQLite 版（行的拷贝）一致。
    """

    def __init__(self, *, clock: Any = None) -> None:
        self._lock = threading.RLock()
        self._rows: dict[str, ArchiveRecord] = {}
        self._clock = clock

    # ---------------------------------------------------------------- 内部

    @staticmethod
    def _snapshot(record: ArchiveRecord) -> ArchiveRecord:
        return ArchiveRecord.from_record(record.to_record())

    # ---------------------------------------------------------------- 写

    def save(self, record: ArchiveRecord) -> ArchiveRecord:
        row = _normalize_record(self._snapshot(record))
        with self._lock:
            self._rows[row.archive_id] = row
        return self._snapshot(row)

    # ---------------------------------------------------------------- 读

    def get(self, archive_id: str) -> ArchiveRecord | None:
        key = normalize_archive_id(archive_id)
        with self._lock:
            row = self._rows.get(key)
            return None if row is None else self._snapshot(row)

    def list_archives(self, *, state: ArchiveState | str | None = None,
                      task_id: str | None = None,
                      limit: int = 100) -> list[ArchiveRecord]:
        target = ArchiveState.coerce(state) if state is not None else None
        want_task = normalize_task_id(task_id) if task_id else None
        with self._lock:
            rows = [
                row for row in self._rows.values()
                if (target is None or row.state is target)
                and (want_task is None or row.task_id == want_task)
            ]
            # 与 SQLite 的 ORDER BY created_at DESC, archive_id DESC 逐字对齐：
            # 时间相同靠 ID 兜底，否则同一毫秒内导出的两个包在两边顺序不同。
            rows.sort(key=lambda item: (float(item.created_at), item.archive_id),
                      reverse=True)
            return [self._snapshot(row) for row in rows[: max(0, int(limit))]]

    def delete(self, archive_id: str) -> bool:
        key = normalize_archive_id(archive_id)
        with self._lock:
            return self._rows.pop(key, None) is not None

    def stats(self) -> dict[str, int]:
        with self._lock:
            counts = {state.value: 0 for state in ArchiveState}
            total_bytes = 0
            for row in self._rows.values():
                counts[row.state.value] += 1
                total_bytes += int(row.compressed_size)
            counts["total"] = len(self._rows)
            counts["compressed_bytes"] = total_bytes
            return counts

    def close(self) -> None:
        with self._lock:
            self._rows.clear()


# ------------------------------------------------------------------ SQLite 实现

_SQLITE_DDL = """
CREATE TABLE IF NOT EXISTS archives (
    archive_id       TEXT PRIMARY KEY,
    task_id          TEXT NOT NULL,
    state            TEXT NOT NULL,
    created_at       REAL NOT NULL DEFAULT 0,
    updated_at       REAL NOT NULL DEFAULT 0,
    label            TEXT NOT NULL DEFAULT '',
    package_path     TEXT NOT NULL DEFAULT '',
    package_sha256   TEXT NOT NULL DEFAULT '',
    original_size    INTEGER NOT NULL DEFAULT 0,
    compressed_size  INTEGER NOT NULL DEFAULT 0,
    entry_count      INTEGER NOT NULL DEFAULT 0,
    event_count      INTEGER NOT NULL DEFAULT 0,
    tree_nodes       INTEGER NOT NULL DEFAULT 0,
    format_version   INTEGER NOT NULL DEFAULT 1,
    source_task_ids  TEXT NOT NULL DEFAULT '[]',
    error            TEXT NOT NULL DEFAULT '',
    restored_at      REAL NOT NULL DEFAULT 0,
    warnings         TEXT NOT NULL DEFAULT '[]'
);

-- 列表页的主查询：按创建时间倒序 + 可选的 state/task_id 过滤
CREATE INDEX IF NOT EXISTS idx_archives_created
    ON archives(created_at DESC, archive_id DESC);
CREATE INDEX IF NOT EXISTS idx_archives_task
    ON archives(task_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_archives_state
    ON archives(state, created_at DESC);
"""

_COLUMNS = (
    "archive_id", "task_id", "state", "created_at", "updated_at", "label",
    "package_path", "package_sha256", "original_size", "compressed_size",
    "entry_count", "event_count", "tree_nodes", "format_version",
    "source_task_ids", "error", "restored_at", "warnings",
)


class SQLiteArchiveStore(ArchiveStore):
    """SQLite 实现：WAL + BEGIN IMMEDIATE。

    ``BEGIN IMMEDIATE`` 而不是默认的 DEFERRED：写索引行的同时往往要读一遍总量做
    配额判断，DEFERRED 下两个导出请求可能都读到「还没超配额」然后一起写进去。
    IMMEDIATE 一开始就拿写锁，配额判断与写入在同一个临界区里。
    """

    def __init__(self, path: str = ":memory:", *, timeout: float = 10.0) -> None:
        self.path = path
        if path != ":memory:":
            directory = os.path.dirname(os.path.abspath(path))
            if directory:
                os.makedirs(directory, exist_ok=True)
        self._lock = threading.RLock()
        try:
            self._conn = sqlite3.connect(path, timeout=timeout,
                                         check_same_thread=False,
                                         isolation_level=None)
        except sqlite3.Error as exc:
            raise ArchiveError(ERR_IO, f"打开归档索引失败：{exc}",
                               detail={"path": path}) from exc
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.execute("PRAGMA busy_timeout=5000")
        self._conn.executescript(_SQLITE_DDL)

    # ---------------------------------------------------------------- 事务

    @contextmanager
    def _tx(self, immediate: bool = True) -> Iterator[sqlite3.Cursor]:
        with self._lock:
            cur = self._conn.cursor()
            try:
                cur.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
                yield cur
                cur.execute("COMMIT")
            except BaseException:
                try:
                    cur.execute("ROLLBACK")
                except sqlite3.Error:  # pragma: no cover - 已回滚
                    pass
                raise
            finally:
                cur.close()

    @staticmethod
    def _to_record(row: sqlite3.Row) -> ArchiveRecord:
        return ArchiveRecord.from_record({key: row[key] for key in _COLUMNS})

    # ---------------------------------------------------------------- 写

    def save(self, record: ArchiveRecord) -> ArchiveRecord:
        row = _normalize_record(ArchiveRecord.from_record(record.to_record()))
        values = tuple(row.to_record()[key] for key in _COLUMNS)
        columns = ", ".join(_COLUMNS)
        placeholders = ",".join("?" for _ in _COLUMNS)
        with self._tx() as cur:
            cur.execute(
                f"INSERT OR REPLACE INTO archives({columns}) VALUES ({placeholders})",
                values,
            )
        stored = self.get(row.archive_id)
        return stored if stored is not None else row

    # ---------------------------------------------------------------- 读

    def get(self, archive_id: str) -> ArchiveRecord | None:
        key = normalize_archive_id(archive_id)
        with self._tx(immediate=False) as cur:
            row = cur.execute("SELECT * FROM archives WHERE archive_id = ?",
                              (key,)).fetchone()
        return None if row is None else self._to_record(row)

    def list_archives(self, *, state: ArchiveState | str | None = None,
                      task_id: str | None = None,
                      limit: int = 100) -> list[ArchiveRecord]:
        clauses: list[str] = []
        params: list[Any] = []
        if state is not None:
            clauses.append("state = ?")
            params.append((ArchiveState.coerce(state) or ArchiveState.QUEUED).value)
        if task_id:
            clauses.append("task_id = ?")
            params.append(normalize_task_id(task_id))
        where = f"WHERE {' AND '.join(clauses)} " if clauses else ""
        with self._tx(immediate=False) as cur:
            rows = cur.execute(
                f"SELECT * FROM archives {where}"
                f"ORDER BY created_at DESC, archive_id DESC LIMIT ?",
                (*params, max(0, int(limit))),
            ).fetchall()
        return [self._to_record(row) for row in rows]

    def delete(self, archive_id: str) -> bool:
        key = normalize_archive_id(archive_id)
        with self._tx() as cur:
            cur.execute("DELETE FROM archives WHERE archive_id = ?", (key,))
            return cur.rowcount > 0

    def stats(self) -> dict[str, int]:
        with self._tx(immediate=False) as cur:
            counts = {state.value: 0 for state in ArchiveState}
            for row in cur.execute("SELECT state, COUNT(*) AS n FROM archives "
                                   "GROUP BY state"):
                counts[str(row["state"])] = int(row["n"])
            total = cur.execute("SELECT COUNT(*) AS n, "
                                "COALESCE(SUM(compressed_size), 0) AS b FROM archives"
                                ).fetchone()
            counts["total"] = int(total["n"])
            counts["compressed_bytes"] = int(total["b"])
        return counts

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except sqlite3.Error:  # pragma: no cover
                pass


def open_store(path: str | None = None) -> ArchiveStore:
    """按路径开 store：``None`` / ``":memory:"`` → 内存版，否则 SQLite。"""
    if not path or path == ":memory:":
        return MemoryArchiveStore()
    return SQLiteArchiveStore(path)


def total_bytes(records: Iterable[ArchiveRecord]) -> int:
    """一组索引行的压缩后总字节（配额判断的辅助函数）。"""
    return sum(int(record.compressed_size) for record in records)


__all__ = [
    "ArchiveRecord",
    "ArchiveStore",
    "MemoryArchiveStore",
    "SQLiteArchiveStore",
    "open_store",
    "total_bytes",
]
