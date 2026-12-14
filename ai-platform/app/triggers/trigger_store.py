"""触发器的持久化：CRUD + 已触发集合 + 触发流水。

**为什么「已触发集合」是独立的一张表而不是 ``last_fire`` 一个字段。**
ARTEX 的定时触发器只有一个 ``last_fire``（db/triggers.go:31），够用是因为它只做
「间隔型」条件；而 finding / goal / tool_call 这三类是**事件驱动**的：事件本身没有
「时间水位」可记——两条 finding 可能在同一毫秒入库，``last_fire`` 无法区分
「这条 finding 已经算过了」和「这条 finding 来得比上次触发早」。所以这里给每个
「(任务, 触发器, 槽位) 组合」记一行，主键就是去重 key：

    INSERT OR IGNORE INTO trigger_fired(key, ...) VALUES (...)

``mark_fired`` 返回「这次是不是真的新插入的」（SQLite 看 ``rowcount``，内存版看
dict 是否已有），服务层只在返回 True 时才真的起任务。这一条把幂等性从
「调用方记得查重」变成了「存储层保证唯一」——重启、并发、重复评估都不会
重复触发，而这三件事在长跑任务里一定会发生。

三个实现要点：

* **内存版与 SQLite 版共用同一份公开逻辑**（都继承 ``TriggerStore``，只有
  若干原语不同），测试用同一套参数化用例跑两边，行为分叉立刻红。
* **重启不重复触发**靠的是 SQLite 文件持久化，不是靠内存 dict：服务重启后
  ``fired`` 表还在，同一个 key 的 ``mark_fired`` 依然返回 False。
* **update 走「读-改-校验-写」**，校验复用 ``Trigger.validate()``，避免
  两条写入路径（建/改）漂移出两套规则。
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
import time
from abc import ABC, abstractmethod
from contextlib import contextmanager
from typing import Any, Iterator, Mapping

from app.triggers.trigger_models import (
    Trigger,
    TriggerError,
    TriggerFiring,
    TriggerKind,
    TriggerNotFound,
    TriggerSpecError,
)

logger = logging.getLogger(__name__)

#: 内存里保留多少条触发流水（磁盘版由 SQL 查询的 limit 控制，不设硬上限）。
MAX_MEMORY_FIRINGS = 2000


def now_or(now: float | None) -> float:
    """统一时钟入口：``None`` 取墙钟。测试注入时钟，不 sleep。"""
    return float(time.time() if now is None else now)


class TriggerStore(ABC):
    """触发器存储接口。公开方法都在基类，子类只实现存储原语。"""

    # ------------------------------------------------------------ 原语

    @abstractmethod
    def _save(self, trigger: Trigger) -> Trigger:
        """整行写入（已存在则覆盖）。"""

    @abstractmethod
    def _load(self, trigger_id: str) -> Trigger | None:
        """按 id 取，没有返回 None。"""

    @abstractmethod
    def _delete(self, trigger_id: str) -> bool:
        """删除，返回删除前是否存在。"""

    @abstractmethod
    def _all(self) -> list[Trigger]:
        """全部触发器（按创建时间、id 稳定排序）。"""

    @abstractmethod
    def _insert_fired(self, key: str, trigger_id: str, at: float) -> bool:
        """插入去重 key；已存在返回 False（必须是原子的）。"""

    @abstractmethod
    def _has_fired(self, key: str) -> bool:
        """key 是否已触发过。"""

    @abstractmethod
    def _list_fired(self, trigger_id: str | None, limit: int) -> list[dict[str, Any]]:
        """已触发 key 列表（新的在前）。"""

    @abstractmethod
    def _clear_fired(self, trigger_id: str | None) -> int:
        """清空已触发集合（全部或某个触发器），返回删除条数。"""

    @abstractmethod
    def _append_firing(self, firing: TriggerFiring) -> None:
        """追加一条触发流水。"""

    @abstractmethod
    def _list_firings(self, trigger_id: str | None, limit: int) -> list[TriggerFiring]:
        """触发流水（新的在前）。"""

    @abstractmethod
    def _lock(self) -> Any:
        """返回一个可 with 的锁对象。"""

    # ------------------------------------------------------------ CRUD

    def create(self, trigger: Trigger) -> Trigger:
        """新建。id 重复视为冲突（不静默覆盖）。"""
        trigger.validate()
        with self._lock():
            if self._load(trigger.trigger_id) is not None:
                raise TriggerError(f"触发器 {trigger.trigger_id} 已存在")
            saved = self._save(trigger)
        logger.info("触发器已创建 id=%s kind=%s name=%s",
                    saved.trigger_id, saved.kind.value, saved.name)
        return saved

    def get(self, trigger_id: str) -> Trigger:
        """取一个触发器；不存在抛 ``TriggerNotFound``（路由层回 404）。"""
        with self._lock():
            found = self._load(str(trigger_id or ""))
        if found is None:
            raise TriggerNotFound(f"触发器不存在：{trigger_id}")
        return found

    def find(self, trigger_id: str) -> Trigger | None:
        """取一个触发器，不存在返回 None（服务层内部用，不抛）。"""
        with self._lock():
            return self._load(str(trigger_id or ""))

    def update(self, trigger_id: str, patch: Mapping[str, Any]) -> Trigger:
        """局部更新。``patch`` 里出现未知字段直接报错，避免「写了但没生效」。"""
        current = self.get(trigger_id)
        data = current.to_dict()
        known = set(data)
        unknown = [key for key in patch if key not in known]
        if unknown:
            raise TriggerSpecError(
                f"未知字段 {unknown}：可更新字段为 {sorted(known)}"
            )
        for key, value in patch.items():
            if key in ("trigger_id", "created_at"):
                continue  # 身份与创建时间不可改
            if key == "kind":
                data[key] = TriggerKind.parse(value).value
            elif key == "spec":
                data[key] = dict(value or {})
            else:
                data[key] = value
        candidate = Trigger.from_dict(data)
        candidate.updated_at = now_or(None)
        candidate.validate()
        with self._lock():
            saved = self._save(candidate)
        logger.info("触发器已更新 id=%s fields=%s", saved.trigger_id, sorted(patch))
        return saved

    def delete(self, trigger_id: str) -> bool:
        """删除触发器（已触发 key 由调用方决定是否一起清）。"""
        with self._lock():
            removed = self._delete(str(trigger_id or ""))
        if removed:
            logger.info("触发器已删除 id=%s", trigger_id)
        return removed

    def list(self, *, enabled: bool | None = None, kind: TriggerKind | str | None = None,
             task_id: str | None = None) -> list[Trigger]:
        """按条件列触发器。"""
        parsed_kind = TriggerKind.parse(kind) if kind is not None else None
        with self._lock():
            items = self._all()
        out = []
        for item in items:
            if enabled is not None and bool(item.enabled) != bool(enabled):
                continue
            if parsed_kind is not None and item.kind is not parsed_kind:
                continue
            if task_id is not None and item.task_id != task_id:
                continue
            out.append(item)
        return out

    def list_enabled(self) -> list[Trigger]:
        """所有启用的触发器（评估入口）。"""
        return self.list(enabled=True)

    # ------------------------------------------------------------ 已触发集合

    def mark_fired(self, key: str, *, trigger_id: str = "",
                   at: float | None = None) -> bool:
        """登记「这个 key 已经触发过」。返回 True 表示**本次是新的**。

        服务层只在 True 时起任务——这是「重启不重复触发」的唯一保证。
        """
        if not key:
            raise TriggerError("mark_fired 需要非空 key")
        with self._lock():
            return self._insert_fired(key, trigger_id, now_or(at))

    def is_fired(self, key: str) -> bool:
        with self._lock():
            return self._has_fired(key)

    def list_fired(self, trigger_id: str | None = None,
                   limit: int = 200) -> list[dict[str, Any]]:
        with self._lock():
            return self._list_fired(trigger_id, int(limit))

    def clear_fired(self, trigger_id: str | None = None) -> int:
        """清空已触发集合（手工「重新武装」某个触发器时用）。"""
        with self._lock():
            removed = self._clear_fired(trigger_id)
        if removed:
            logger.info("已触发集合已清空 trigger=%s removed=%s",
                        trigger_id or "*", removed)
        return removed

    # ------------------------------------------------------------ 触发流水 + 记账

    def record_firing(self, firing: TriggerFiring) -> TriggerFiring:
        """写一条触发流水（审计用；总是追加，不去重）。"""
        with self._lock():
            self._append_firing(firing)
        return firing

    def list_firings(self, trigger_id: str | None = None,
                     limit: int = 50) -> list[TriggerFiring]:
        with self._lock():
            return self._list_firings(trigger_id, int(limit))

    def touch(self, trigger_id: str, *, at: float | None = None) -> Trigger:
        """记一次「真的触发了」：``last_fire`` 前移、``fire_count`` +1。

        与 ``mark_fired`` 的区别：``mark_fired`` 是**幂等凭据**（一件事只能记一次），
        ``touch`` 是**计数**（同一件事可能因为人工重试再触一次）。
        """
        stamp = now_or(at)
        trigger = self.get(trigger_id)
        trigger.last_fire = stamp
        trigger.fire_count = int(trigger.fire_count) + 1
        trigger.updated_at = stamp
        with self._lock():
            return self._save(trigger)

    def close(self) -> None:  # pragma: no cover - 内存版无需清理
        """释放资源。"""


# ------------------------------------------------------------------ 内存实现


class MemoryTriggerStore(TriggerStore):
    """进程内实现。给单测与单进程演示用。"""

    def __init__(self) -> None:
        self._triggers: dict[str, Trigger] = {}
        self._fired: dict[str, dict[str, Any]] = {}
        self._firings: list[TriggerFiring] = []
        self._mutex = threading.RLock()

    def _lock(self) -> Any:
        return self._mutex

    def _save(self, trigger: Trigger) -> Trigger:
        self._triggers[trigger.trigger_id] = Trigger.from_dict(trigger.to_dict())
        return self._triggers[trigger.trigger_id]

    def _load(self, trigger_id: str) -> Trigger | None:
        found = self._triggers.get(trigger_id)
        return Trigger.from_dict(found.to_dict()) if found is not None else None

    def _delete(self, trigger_id: str) -> bool:
        return self._triggers.pop(trigger_id, None) is not None

    def _all(self) -> list[Trigger]:
        items = [Trigger.from_dict(item.to_dict()) for item in self._triggers.values()]
        items.sort(key=lambda item: (item.created_at, item.trigger_id))
        return items

    def _insert_fired(self, key: str, trigger_id: str, at: float) -> bool:
        if key in self._fired:
            return False
        self._fired[key] = {"key": key, "trigger_id": trigger_id, "at": float(at)}
        return True

    def _has_fired(self, key: str) -> bool:
        return key in self._fired

    def _list_fired(self, trigger_id: str | None, limit: int) -> list[dict[str, Any]]:
        rows = [dict(row) for row in self._fired.values()
                if trigger_id is None or row["trigger_id"] == trigger_id]
        rows.sort(key=lambda row: row["at"], reverse=True)
        return rows[: max(0, limit)]

    def _clear_fired(self, trigger_id: str | None) -> int:
        if trigger_id is None:
            removed = len(self._fired)
            self._fired.clear()
            return removed
        keys = [key for key, row in self._fired.items() if row["trigger_id"] == trigger_id]
        for key in keys:
            self._fired.pop(key, None)
        return len(keys)

    def _append_firing(self, firing: TriggerFiring) -> None:
        self._firings.append(firing)
        if len(self._firings) > MAX_MEMORY_FIRINGS:
            self._firings = self._firings[-MAX_MEMORY_FIRINGS:]

    def _list_firings(self, trigger_id: str | None, limit: int) -> list[TriggerFiring]:
        rows = [item for item in self._firings
                if trigger_id is None or item.trigger_id == trigger_id]
        rows = list(reversed(rows))
        return rows[: max(0, limit)]


# ------------------------------------------------------------------ SQLite 实现

_SQLITE_DDL = """
CREATE TABLE IF NOT EXISTS triggers (
    trigger_id       TEXT PRIMARY KEY,
    name             TEXT NOT NULL,
    kind             TEXT NOT NULL,
    spec             TEXT NOT NULL DEFAULT '{}',
    url              TEXT NOT NULL DEFAULT '',
    hint             TEXT NOT NULL DEFAULT '',
    mode             TEXT NOT NULL DEFAULT 'auto',
    user_id          INTEGER NOT NULL DEFAULT 0,
    task_id          TEXT NOT NULL DEFAULT '',
    message          TEXT NOT NULL DEFAULT '',
    enabled          INTEGER NOT NULL DEFAULT 1,
    cooldown_seconds REAL NOT NULL DEFAULT 0,
    created_at       REAL NOT NULL,
    updated_at       REAL NOT NULL,
    last_fire        REAL,
    fire_count       INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_triggers_enabled ON triggers(enabled);

-- 已触发集合：主键即去重 key，INSERT OR IGNORE 是幂等的物理实现。
CREATE TABLE IF NOT EXISTS trigger_fired (
    key        TEXT PRIMARY KEY,
    trigger_id TEXT NOT NULL DEFAULT '',
    at         REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_fired_trigger ON trigger_fired(trigger_id);

CREATE TABLE IF NOT EXISTS trigger_firings (
    firing_id       TEXT PRIMARY KEY,
    trigger_id      TEXT NOT NULL,
    key             TEXT NOT NULL,
    at              REAL NOT NULL,
    reason          TEXT NOT NULL DEFAULT '',
    spawned_task_id TEXT NOT NULL DEFAULT '',
    task_id         TEXT NOT NULL DEFAULT '',
    message         TEXT NOT NULL DEFAULT '',
    error           TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_firings_trigger ON trigger_firings(trigger_id, at);
"""

_COLUMNS = ("trigger_id", "name", "kind", "spec", "url", "hint", "mode", "user_id",
            "task_id", "message", "enabled", "cooldown_seconds", "created_at",
            "updated_at", "last_fire", "fire_count")


class SQLiteTriggerStore(TriggerStore):
    """SQLite 实现：跨进程共享，重启后已触发集合仍在。

    用 ``BEGIN IMMEDIATE`` 串行化写事务（与 notify_store 同款理由）：
    ``INSERT OR IGNORE`` 本身是原子的，但「插入 + 读回是否新插入」如果不是
    同一个事务，两个进程可能都读到「我插入了」。这里 ``rowcount`` 在
    同一个 cursor 上取，天然一致。
    """

    def __init__(self, path: str = ":memory:", *, timeout: float = 10.0) -> None:
        self.path = path
        if path != ":memory:":
            directory = os.path.dirname(os.path.abspath(path))
            if directory:
                os.makedirs(directory, exist_ok=True)
        self._mutex = threading.RLock()
        self._conn = sqlite3.connect(path, timeout=timeout, check_same_thread=False,
                                     isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.execute("PRAGMA busy_timeout=5000")
        self._conn.executescript(_SQLITE_DDL)

    def _lock(self) -> Any:
        return self._mutex

    @contextmanager
    def _tx(self, immediate: bool = True) -> Iterator[sqlite3.Cursor]:
        with self._mutex:
            cursor = self._conn.cursor()
            try:
                cursor.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
                yield cursor
                cursor.execute("COMMIT")
            except BaseException:
                try:
                    cursor.execute("ROLLBACK")
                except sqlite3.Error:  # pragma: no cover
                    pass
                raise
            finally:
                cursor.close()

    def _row_to_trigger(self, row: sqlite3.Row) -> Trigger:
        data = dict(row)
        try:
            data["spec"] = json.loads(data.get("spec") or "{}")
        except json.JSONDecodeError:  # pragma: no cover - 坏行只影响自己
            data["spec"] = {}
        data["enabled"] = bool(data.get("enabled"))
        return Trigger.from_dict(data)

    # ---------------------------------------------------------- 原语

    def _save(self, trigger: Trigger) -> Trigger:
        payload = trigger.to_dict()
        payload["spec"] = json.dumps(payload["spec"], ensure_ascii=False, sort_keys=True)
        payload["enabled"] = 1 if payload["enabled"] else 0
        placeholders = ", ".join("?" for _ in _COLUMNS)
        updates = ", ".join(f"{col}=excluded.{col}" for col in _COLUMNS
                            if col != "trigger_id")
        sql = (f"INSERT INTO triggers({', '.join(_COLUMNS)}) VALUES ({placeholders}) "
               f"ON CONFLICT(trigger_id) DO UPDATE SET {updates}")
        with self._tx() as cur:
            cur.execute(sql, [payload[col] for col in _COLUMNS])
        return trigger

    def _load(self, trigger_id: str) -> Trigger | None:
        with self._lock():
            row = self._conn.execute(
                "SELECT * FROM triggers WHERE trigger_id=?", (trigger_id,)).fetchone()
        return self._row_to_trigger(row) if row is not None else None

    def _delete(self, trigger_id: str) -> bool:
        with self._tx() as cur:
            cur.execute("DELETE FROM triggers WHERE trigger_id=?", (trigger_id,))
            return cur.rowcount > 0

    def _all(self) -> list[Trigger]:
        with self._lock():
            rows = self._conn.execute(
                "SELECT * FROM triggers ORDER BY created_at, trigger_id").fetchall()
        return [self._row_to_trigger(row) for row in rows]

    def _insert_fired(self, key: str, trigger_id: str, at: float) -> bool:
        with self._tx() as cur:
            cur.execute(
                "INSERT OR IGNORE INTO trigger_fired(key, trigger_id, at) VALUES (?,?,?)",
                (key, trigger_id, float(at)))
            return cur.rowcount > 0

    def _has_fired(self, key: str) -> bool:
        with self._lock():
            row = self._conn.execute(
                "SELECT 1 FROM trigger_fired WHERE key=?", (key,)).fetchone()
        return row is not None

    def _list_fired(self, trigger_id: str | None, limit: int) -> list[dict[str, Any]]:
        sql = "SELECT key, trigger_id, at FROM trigger_fired"
        args: list[Any] = []
        if trigger_id is not None:
            sql += " WHERE trigger_id=?"
            args.append(trigger_id)
        sql += " ORDER BY at DESC LIMIT ?"
        args.append(max(0, int(limit)))
        with self._lock():
            rows = self._conn.execute(sql, args).fetchall()
        return [dict(row) for row in rows]

    def _clear_fired(self, trigger_id: str | None) -> int:
        with self._tx() as cur:
            if trigger_id is None:
                cur.execute("DELETE FROM trigger_fired")
            else:
                cur.execute("DELETE FROM trigger_fired WHERE trigger_id=?", (trigger_id,))
            return cur.rowcount

    def _append_firing(self, firing: TriggerFiring) -> None:
        data = firing.to_dict()
        with self._tx() as cur:
            cur.execute(
                "INSERT OR REPLACE INTO trigger_firings(firing_id, trigger_id, key, at, "
                "reason, spawned_task_id, task_id, message, error) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (data["firing_id"], data["trigger_id"], data["key"], data["at"],
                 data["reason"], data["spawned_task_id"], data["task_id"],
                 data["message"], data["error"]))

    def _list_firings(self, trigger_id: str | None, limit: int) -> list[TriggerFiring]:
        sql = "SELECT * FROM trigger_firings"
        args: list[Any] = []
        if trigger_id is not None:
            sql += " WHERE trigger_id=?"
            args.append(trigger_id)
        sql += " ORDER BY at DESC LIMIT ?"
        args.append(max(0, int(limit)))
        with self._lock():
            rows = self._conn.execute(sql, args).fetchall()
        return [TriggerFiring.from_dict(dict(row)) for row in rows]

    def close(self) -> None:
        with self._mutex:
            try:
                self._conn.close()
            except sqlite3.Error:  # pragma: no cover
                pass


# ------------------------------------------------------------------ 工厂


def open_store(path: str | None = None) -> TriggerStore:
    """``None``/``":memory:"`` → 内存实现；其余路径 → SQLite 实现。"""
    if path is None:
        return MemoryTriggerStore()
    text = str(path).strip()
    if text in ("", ":memory:"):
        return MemoryTriggerStore()
    return SQLiteTriggerStore(text)


__all__ = [
    "MAX_MEMORY_FIRINGS",
    "MemoryTriggerStore",
    "SQLiteTriggerStore",
    "TriggerStore",
    "now_or",
    "open_store",
]
