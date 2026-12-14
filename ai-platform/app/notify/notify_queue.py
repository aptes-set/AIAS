"""通知队列后端抽象 + 三种实现（memory / sqlite / redis）+ 工厂降级。

## 这一层解决什么

``notify_store`` 已经有「事件扇出 → 投递行 → 租约 → 退避 → 死信」的完整语义，
但它只回答了**「这一行该不该发、什么时候能发」**，没有回答**「该先发哪一行」**，
也没有回答**「队列放在进程外」**。A6 台账点名的两个缺口正是后者：

    · 外部队列后端：原来只有 memory + sqlite，多 worker 部署只能共享同一个
      SQLite 文件（写得动，但那不是队列系统的用法）；
    · 投递优先级：见 ``notify_priority``。

于是这里定义一个**只谈「谁先出队」**的薄协议::

    enqueue(event) → QueueEntry
    dequeue(limit, *, now) → [QueueEntry]     # 出队即加租约
    ack(id) / nack(id, retry_at)
    depth() / depth_by_priority()
    purge_expired(now)                        # 回收过期租约（自愈）

三个实现：

    MemoryNotifyQueue    进程内字典；单测与单进程 worker 用，行为与其它两个对齐
    SqliteNotifyQueue    **复用 notify_store 的表与租约语义**（events/deliveries
                         同一份 DDL、同一套 state/lease_owner/lease_until/attempts），
                         不新造表；优先级落在 ``deliveries.context`` 的保留键
                         ``__priority__`` 上（不改表结构）
    ExternalNotifyQueue  Redis：``zset(每优先级一个) + hash(条目) + hash(租约)``；
                         连接不上 → **降级到 SQLite 并 warning 一次**，绝不让
                         通知线程因为 MQ 挂了而崩

## 降级口径（写死在代码里，不是口头约定）

1. 队列后端不可用（redis 连不上 / import 失败 / ping 超时） → 降级 sqlite；
2. ``AIAS_NOTIFY_QUEUE`` 未知值（``kafka`` 之类） → 回落 memory + warning；
3. 优先级映射缺失 → ``normal``（见 ``notify_priority``）；
4. ``AIAS_NOTIFY_PRIORITY=0`` → 全部 normal，出队退化为纯 FIFO（等价改动前）。

## 与重试/死信/租约的关系（重要，别在这里改语义）

优先级**只决定「先拿谁」**。一条投递失败后按 ``next_attempt_at`` 退避，退避没到点
就不在候选集里——高优先级不会把退避提前，也不会把死信捞回来。
``dequeue`` 一定先置 ``state='leased' + lease_owner + lease_until + attempts+1``，
两个 worker 抢同一行只有一个能成功（SQLite 靠 ``BEGIN IMMEDIATE`` + 条件 UPDATE 的
``rowcount``，Redis 靠 ``ZREM`` 的返回值），这才是「不重」的保证。
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Iterator, Mapping, Protocol, runtime_checkable

from app.notify import notify_store
from app.notify.notify_models import (
    ChannelConfig,
    ChannelKind,
    ConfigError,
    DeliveryState,
    NotifyEvent,
)
from app.notify.notify_priority import (
    PRIORITY_KEY,
    NotifyPriority,
    PriorityScheduler,
    count_by_priority,
    open_scheduler,
    priority_of,
    sort_key,
)

logger = logging.getLogger(__name__)

#: 队列后端选择开关：``memory``（默认） / ``sqlite`` / ``redis``。
QUEUE_ENV = "AIAS_NOTIFY_QUEUE"
#: Redis 连接串（``AIAS_NOTIFY_QUEUE=redis`` 时用）。
REDIS_URL_ENV = "AIAS_NOTIFY_REDIS_URL"
DEFAULT_REDIS_URL = "redis://127.0.0.1:6379/0"

QUEUE_KINDS = ("memory", "sqlite", "redis")
DEFAULT_QUEUE_KIND = "memory"

#: 队列自身条目使用的哨兵渠道 id（``channel_id`` 为空时的落点）。
#: 有了它，队列条目就是 ``deliveries`` 表里普通的一行，不必另建表。
QUEUE_CHANNEL = "__queue__"

#: 出队租约（秒）。与 notifier 的 ``DEFAULT_LEASE_SECONDS`` 同口径：
#: 必须明显大于单次投递超时（默认 10s），否则「还在发」会被判成「已经死了」。
DEFAULT_QUEUE_LEASE = 180.0

#: 一次出队最多看多少条候选（SQLite/Redis 都要有上界，否则大积压会把一次
#: 出队变成全表排序）。取 ``max(limit*20, 200)``：limit 越大窗口跟着放大，
#: 但永远有界。
CANDIDATE_WINDOW_MIN = 200
CANDIDATE_WINDOW_FACTOR = 20


def candidate_window(limit: int) -> int:
    return max(int(limit) * CANDIDATE_WINDOW_FACTOR, CANDIDATE_WINDOW_MIN)


# ------------------------------------------------------------------- 队列条目


@dataclass
class QueueEntry:
    """队列里的一条待投递条目。

    ``item_id`` 与 ``notify_store`` 的 ``delivery_id`` **同名**：当队列后端与
    store 指向同一份数据时（sqlite 后端 + 同一个 db 文件），``dequeue`` 拿到的
    条目可以直接 ``store.get(item_id)`` 取回完整投递——这样 notifier 不必知道
    队列里存的是谁，只认 id。
    """

    item_id: str
    event_id: str
    kind: str = ""
    priority: int = int(NotifyPriority.NORMAL)
    available_at: float = 0.0
    seq: int = 0
    channel_id: str = ""
    attempts: int = 0
    lease_owner: str = ""
    lease_until: float | None = None
    payload: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.item_id = str(self.item_id)
        self.event_id = str(self.event_id or "")
        self.kind = str(self.kind or "")
        self.priority = int(NotifyPriority.coerce(self.priority))
        self.available_at = float(self.available_at or 0.0)
        self.seq = int(self.seq)
        self.channel_id = str(self.channel_id or "")
        self.attempts = int(self.attempts)
        self.lease_owner = str(self.lease_owner or "")
        if self.lease_until is not None:
            self.lease_until = float(self.lease_until)
        self.payload = dict(self.payload or {})

    # ---------------------------------------------------------------- 租约

    def lease_live(self, now: float) -> bool:
        if self.lease_until is None:
            return False
        return float(now) < float(self.lease_until)

    @property
    def key(self) -> tuple[int, float, int]:
        """出队排序键：优先级 → 到点时间 → 入队序号（稳定）。"""
        return sort_key(self.priority, self.available_at, self.seq)

    def copy(self) -> "QueueEntry":
        return replace(self, payload=dict(self.payload))

    # ---------------------------------------------------------------- 序列化

    def to_record(self) -> dict[str, Any]:
        return {
            "item_id": self.item_id,
            "event_id": self.event_id,
            "kind": self.kind,
            "priority": int(self.priority),
            "available_at": float(self.available_at),
            "seq": int(self.seq),
            "channel_id": self.channel_id,
            "attempts": int(self.attempts),
            "lease_owner": self.lease_owner,
            "lease_until": self.lease_until,
            "payload": dict(self.payload),
        }

    @classmethod
    def from_record(cls, record: Mapping[str, Any] | str) -> "QueueEntry":
        data: Mapping[str, Any]
        if isinstance(record, str):
            data = json.loads(record or "{}")
        else:
            data = record
        return cls(
            item_id=str(data.get("item_id") or ""),
            event_id=str(data.get("event_id") or ""),
            kind=str(data.get("kind") or ""),
            priority=NotifyPriority.coerce(data.get("priority")),
            available_at=float(data.get("available_at") or 0.0),
            seq=int(data.get("seq") or 0),
            channel_id=str(data.get("channel_id") or ""),
            attempts=int(data.get("attempts") or 0),
            lease_owner=str(data.get("lease_owner") or ""),
            lease_until=None if data.get("lease_until") is None else float(data["lease_until"]),
            payload=dict(data.get("payload") or {}),
        )

    def to_json(self) -> str:
        return json.dumps(self.to_record(), ensure_ascii=False, sort_keys=True)


def entry_key(entry: QueueEntry) -> tuple[int, float, int]:
    return entry.key


def _resolve_priority(
    event: NotifyEvent | None = None,
    *,
    priority: Any = None,
    channel: ChannelConfig | None = None,
    scheduler: PriorityScheduler,
    kind: str = "",
) -> int:
    """解析一条条目的优先级。开关关闭时**一律 normal**（等价改动前行为）。"""
    if not scheduler.enabled:
        return int(NotifyPriority.NORMAL)
    if priority is not None:
        return int(NotifyPriority.coerce(priority))
    if event is not None:
        return int(priority_of(event, channel=channel))
    return int(priority_of(kind))


# ---------------------------------------------------------------------- 协议


@runtime_checkable
class NotifyQueue(Protocol):
    """队列后端的公共契约。**只谈排序/租约/记账，不谈怎么发。**

    实现可以额外暴露 ``binds(store)``（能否直接对某个 ``DeliveryStore`` 的行
    出队），notifier 用它决定「队列真的接管了出队」还是「只借它做排序参考」。
    """

    kind: str

    def enqueue(
        self,
        event: NotifyEvent,
        *,
        priority: Any = None,
        channel_id: str = "",
        now: float | None = None,
        available_at: float | None = None,
    ) -> QueueEntry:
        ...

    def dequeue(self, limit: int = 10, *, now: float | None = None,
                owner: str = "queue") -> list[QueueEntry]:
        ...

    def ack(self, item_id: str) -> bool:
        ...

    def nack(self, item_id: str, retry_at: float) -> bool:
        ...

    def depth(self) -> int:
        ...

    def depth_by_priority(self) -> dict[int, int]:
        ...

    def purge_expired(self, now: float | None = None) -> int:
        ...

    def binds(self, store: Any) -> bool:
        ...

    def close(self) -> None:
        ...


# ------------------------------------------------------------------ 内存实现


class MemoryNotifyQueue:
    """进程内队列。单进程 worker / 单测用；进程一死队列就没了，故不进生产。

    行为刻意与 SQLite 版逐点对齐：入队幂等（同一 ``event_id:channel`` 只有一条）、
    出队即加租约、``nack`` 只改 ``available_at`` 不清 attempts。
    """

    kind = "memory"

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.time,
        lease_seconds: float = DEFAULT_QUEUE_LEASE,
        scheduler: PriorityScheduler | None = None,
        starve_window: int | None = None,
        enabled: bool | None = None,
    ) -> None:
        self._clock = clock
        self.lease_seconds = float(lease_seconds)
        self.scheduler = scheduler or open_scheduler(enabled=enabled, window=starve_window,
                                                     clock=clock)
        self._lock = threading.RLock()
        self._entries: dict[str, QueueEntry] = {}
        self._seq = 0

    # ---------------------------------------------------------------- 内部

    def _now(self, now: float | None) -> float:
        return float(self._clock() if now is None else now)

    def _next_seq(self) -> int:
        self._seq += 1
        return self._seq

    def _copy(self, entry: QueueEntry) -> QueueEntry:
        return entry.copy()

    # ---------------------------------------------------------------- 入队/出队

    def enqueue(
        self,
        event: NotifyEvent,
        *,
        priority: Any = None,
        channel_id: str = "",
        now: float | None = None,
        available_at: float | None = None,
    ) -> QueueEntry:
        if not isinstance(event, NotifyEvent):
            raise ConfigError("enqueue 只接受 NotifyEvent")
        stamp = self._now(now)
        channel = channel_id or QUEUE_CHANNEL
        entry = QueueEntry(
            item_id=f"{event.event_id}:{channel}",
            event_id=event.event_id,
            kind=event.kind.value,
            priority=_resolve_priority(event, priority=priority, scheduler=self.scheduler),
            available_at=float(stamp if available_at is None else available_at),
            seq=0,
            channel_id=channel_id,
            payload={"event": event.to_record()},
        )
        with self._lock:
            existing = self._entries.get(entry.item_id)
            if existing is not None:
                # 幂等：同一 (event_id, channel) 重放不新增第二条
                return existing.copy()
            entry.seq = self._next_seq()
            self._entries[entry.item_id] = entry
            return entry.copy()

    def dequeue(self, limit: int = 10, *, now: float | None = None,
                owner: str = "queue") -> list[QueueEntry]:
        stamp = self._now(now)
        with self._lock:
            candidates = [
                entry for entry in self._entries.values()
                if float(entry.available_at) <= stamp and not entry.lease_live(stamp)
            ]
            chosen = self.scheduler.select(candidates, limit, key=entry_key)
            out: list[QueueEntry] = []
            for entry in chosen:
                entry.lease_owner = str(owner)
                entry.lease_until = stamp + self.lease_seconds
                entry.attempts += 1
                out.append(entry.copy())
            return out

    def ack(self, item_id: str) -> bool:
        with self._lock:
            return self._entries.pop(str(item_id), None) is not None

    def nack(self, item_id: str, retry_at: float) -> bool:
        with self._lock:
            entry = self._entries.get(str(item_id))
            if entry is None:
                return False
            entry.available_at = float(retry_at)
            entry.lease_owner = ""
            entry.lease_until = None
            return True

    # ---------------------------------------------------------------- 观测

    def depth(self) -> int:
        return sum(self.depth_by_priority().values())

    def depth_by_priority(self) -> dict[int, int]:
        """``depth`` 口径 = **现在就能出队**的条目（已被租走的不算）。

        在途（in-flight）的条目不在这里看：它们已经离开队列，属于投递中的
        租约，去向看 ``store.stats()['leased']``。三个后端统一这个口径，
        否则「同一队列换成 redis 水位就变」会被当成 bug 查半天。
        """
        stamp = self._now(None)
        with self._lock:
            available = [entry for entry in self._entries.values()
                         if not entry.lease_live(stamp)]
            return count_by_priority(available, key=entry_key)

    def purge_expired(self, now: float | None = None) -> int:
        """把租约过期的条目放回可出队状态（自愈）——不清 attempts，也不删条目。"""
        stamp = self._now(now)
        released = 0
        with self._lock:
            for entry in self._entries.values():
                if entry.lease_until is None or entry.lease_live(stamp):
                    continue
                entry.lease_owner = ""
                entry.lease_until = None
                released += 1
        return released

    def snapshot(self) -> list[dict[str, Any]]:
        with self._lock:
            return [entry.to_record() for entry in self._entries.values()]

    def binds(self, store: Any) -> bool:
        """内存队列的条目在进程内，不能代表 store 里的行——不接管出队。"""
        return False

    def close(self) -> None:  # pragma: no cover - 内存版无资源
        with self._lock:
            self._entries.clear()


# ---------------------------------------------------------------- SQLite 实现

_CLAIMABLE_SQL = "('queued','failed')"


def _queue_ddl() -> str:
    """复用 ``notify_store`` 的建表语句：队列行就是 deliveries 表里的行。

    刻意不在这里重写一份 DDL——两份 schema 一旦分叉，就会出现「store 写的行
    队列读不到」这种最难查的故障。``CREATE TABLE IF NOT EXISTS`` 保证重复执行无副作用。
    """
    ddl = getattr(notify_store, "_SQLITE_DDL", "")
    if not ddl:  # pragma: no cover - 只会在 notify_store 被重构时触发
        raise ConfigError("notify_store 未提供建表语句，SQLite 队列无法复用表结构")
    return ddl


def _context_priority(raw: Any) -> int | None:
    """从 ``deliveries.context`` 里读回优先级（入队时写进去的保留键）。"""
    if raw in (None, ""):
        return None
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return None
    if not isinstance(data, Mapping):
        return None
    value = data.get(PRIORITY_KEY)
    if value in (None, ""):
        return None
    return int(NotifyPriority.coerce(value))


class SqliteNotifyQueue:
    """SQLite 队列：**复用 notify_store 的表与租约**，跨进程共享同一个文件。

    两条实现要点：

    1. 出队顺序 = 优先级 → ``next_attempt_at`` → ``created_at`` → ``delivery_id``。
       因为价格/时间都写在行里，SQL 只能保证「按时间」；优先级要先在候选窗口里
       读出来，再在 Python 侧走 ``PriorityScheduler`` 选出 ``limit`` 条，最后
       在同一个 ``BEGIN IMMEDIATE`` 事务里逐条条件 UPDATE 加租约。
       条件 UPDATE 的 ``rowcount != 1`` 就是「这一行被别人抢走了」，跳过即可——
       这正是 store 里 ``claim_realtime_deliveries`` 用的同一套手法。
    2. 优先级落盘在 ``context`` 的 ``__priority__`` 键（不改表结构）。由
       ``notifier.emit`` 写进去的投递行，``context`` 里没有这个键，就退回按
       ``event_kind`` 走映射表——映射缺失即 normal。
    """

    kind = "sqlite"

    def __init__(
        self,
        path: str = "",
        *,
        store: Any = None,
        clock: Callable[[], float] = time.time,
        lease_seconds: float = DEFAULT_QUEUE_LEASE,
        scheduler: PriorityScheduler | None = None,
        starve_window: int | None = None,
        enabled: bool | None = None,
        timeout: float = 10.0,
    ) -> None:
        resolved = str(path or "").strip()
        store_path = str(getattr(store, "path", "") or "")
        if store_path and (not resolved or resolved == ":memory:"):
            resolved = store_path
        if not resolved:
            resolved = (os.getenv("AIAS_NOTIFY_DB") or "").strip() or ":memory:"
        self.path = resolved
        self._clock = clock
        self.lease_seconds = float(lease_seconds)
        self.scheduler = scheduler or open_scheduler(enabled=enabled, window=starve_window,
                                                     clock=clock)
        self._lock = threading.RLock()
        if self.path != ":memory:":
            directory = os.path.dirname(os.path.abspath(self.path))
            if directory:
                os.makedirs(directory, exist_ok=True)
        self._conn = sqlite3.connect(self.path, timeout=float(timeout),
                                     check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        if self.path != ":memory:":
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.execute("PRAGMA busy_timeout=5000")
        self._conn.executescript(_queue_ddl())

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

    def _now(self, now: float | None) -> float:
        return float(self._clock() if now is None else now)

    # ---------------------------------------------------------------- 入队

    def enqueue(
        self,
        event: NotifyEvent,
        *,
        priority: Any = None,
        channel_id: str = "",
        now: float | None = None,
        available_at: float | None = None,
    ) -> QueueEntry:
        if not isinstance(event, NotifyEvent):
            raise ConfigError("enqueue 只接受 NotifyEvent")
        stamp = self._now(now)
        when = float(stamp if available_at is None else available_at)
        resolved = _resolve_priority(event, priority=priority, scheduler=self.scheduler)
        record = event.to_record()
        payload = json.loads(record["payload"] or "{}")
        payload["priority"] = int(resolved)
        record["payload"] = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        channel = channel_id or QUEUE_CHANNEL
        item_id = f"{event.event_id}:{channel}"
        context = json.dumps({PRIORITY_KEY: int(resolved)}, ensure_ascii=False)
        with self._tx() as cur:
            cur.execute(
                "INSERT OR IGNORE INTO events(event_id, kind, severity, task_id, finding_id, "
                "payload, created_at) VALUES (?,?,?,?,?,?,?)",
                (record["event_id"], record["kind"], record["severity"], record["task_id"],
                 record["finding_id"], record["payload"], float(record["created_at"])),
            )
            cur.execute(
                "INSERT OR IGNORE INTO deliveries(delivery_id, event_id, channel_id, "
                "channel_kind, event_kind, severity, task_id, finding_id, state, attempts, "
                "next_attempt_at, created_at, updated_at, dedupe_key, context) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (item_id, event.event_id, channel, ChannelKind.WEBHOOK.value,
                 event.kind.value, event.severity.value, event.task_id, event.finding_id,
                 DeliveryState.QUEUED.value, 0, when, stamp, stamp, event.dedupe_key(),
                 context),
            )
            row = cur.execute(
                "SELECT delivery_id, attempts, next_attempt_at, created_at FROM deliveries "
                "WHERE delivery_id = ?", (item_id,),
            ).fetchone()
        return QueueEntry(
            item_id=item_id,
            event_id=event.event_id,
            kind=event.kind.value,
            priority=resolved,
            available_at=float(row["next_attempt_at"] if row else when),
            seq=int(float(row["created_at"]) * 1_000_000) if row else int(stamp * 1_000_000),
            channel_id=channel_id,
            attempts=int(row["attempts"]) if row else 0,
            payload={"event": event.to_record()},
        )

    # ---------------------------------------------------------------- 出队

    @staticmethod
    def _entry_from_row(row: sqlite3.Row, rank: int) -> QueueEntry:
        priority = _context_priority(row["context"])
        if priority is None:
            priority = int(priority_of(str(row["event_kind"])))
        return QueueEntry(
            item_id=str(row["delivery_id"]),
            event_id=str(row["event_id"] or ""),
            kind=str(row["event_kind"] or ""),
            priority=priority,
            available_at=float(row["next_attempt_at"] or 0.0),
            # seq = 候选按 (next_attempt_at, created_at, delivery_id) 排完后的名次：
            # 跨进程稳定，且不需要额外列。
            seq=int(rank),
            channel_id=str(row["channel_id"] or ""),
            attempts=int(row["attempts"] or 0),
        )

    def dequeue(self, limit: int = 10, *, now: float | None = None,
                owner: str = "queue") -> list[QueueEntry]:
        stamp = self._now(now)
        limit = max(0, int(limit))
        if limit == 0:
            return []
        until = stamp + self.lease_seconds
        window = candidate_window(limit)
        claimed: list[QueueEntry] = []
        with self._tx() as cur:
            rows = cur.execute(
                f"SELECT delivery_id, event_id, channel_id, event_kind, attempts, "
                f"next_attempt_at, created_at, context FROM deliveries "
                f"WHERE state IN {_CLAIMABLE_SQL} AND next_attempt_at <= ? "
                f"ORDER BY next_attempt_at, created_at, delivery_id LIMIT ?",
                (stamp, window),
            ).fetchall()
            candidates = [self._entry_from_row(row, rank) for rank, row in enumerate(rows)]
            chosen = self.scheduler.select(candidates, limit, key=entry_key)
            for entry in chosen:
                cur.execute(
                    f"UPDATE deliveries SET state='leased', lease_owner=?, lease_until=?, "
                    f"attempts=attempts+1, updated_at=? "
                    f"WHERE delivery_id=? AND state IN {_CLAIMABLE_SQL} AND next_attempt_at <= ?",
                    (str(owner), until, stamp, entry.item_id, stamp),
                )
                if cur.rowcount != 1:
                    continue  # 被别的 worker 抢走了：跳过，不算本次出队
                attempt = cur.execute(
                    "SELECT attempts FROM deliveries WHERE delivery_id = ?",
                    (entry.item_id,),
                ).fetchone()["attempts"]
                cur.execute(
                    "INSERT INTO attempts(delivery_id, attempt, at, ok, status, latency_ms, "
                    "error, note) VALUES (?,?,?,?,?,?,?,?)",
                    (entry.item_id, int(attempt), stamp, 0, f"lease:{owner}", 0.0, "",
                     "leased"),
                )
                entry.attempts = int(attempt)
                entry.lease_owner = str(owner)
                entry.lease_until = until
                claimed.append(entry)
        return claimed

    # ---------------------------------------------------------------- 结果

    def ack(self, item_id: str) -> bool:
        stamp = self._now(None)
        with self._tx() as cur:
            cur.execute(
                "UPDATE deliveries SET state='sent', lease_owner=NULL, lease_until=NULL, "
                "sent_at=?, updated_at=? WHERE delivery_id=? "
                "AND state IN ('queued','failed','leased')",
                (stamp, stamp, str(item_id)),
            )
            return cur.rowcount == 1

    def nack(self, item_id: str, retry_at: float) -> bool:
        """放回队列并指定下次可出队时间（**不改 attempts**：尝试次数在入队/claim 时记）。"""
        stamp = self._now(None)
        with self._tx() as cur:
            cur.execute(
                "UPDATE deliveries SET state='queued', next_attempt_at=?, lease_owner=NULL, "
                "lease_until=NULL, updated_at=? WHERE delivery_id=? "
                "AND state IN ('queued','failed','leased')",
                (float(retry_at), stamp, str(item_id)),
            )
            return cur.rowcount == 1

    # ---------------------------------------------------------------- 观测

    def depth(self) -> int:
        with self._tx(immediate=False) as cur:
            return int(cur.execute(
                f"SELECT COUNT(*) AS n FROM deliveries WHERE state IN {_CLAIMABLE_SQL}"
            ).fetchone()["n"])

    def depth_by_priority(self) -> dict[int, int]:
        with self._tx(immediate=False) as cur:
            rows = cur.execute(
                f"SELECT event_kind, context FROM deliveries "
                f"WHERE state IN {_CLAIMABLE_SQL} LIMIT 10000"
            ).fetchall()
        out: dict[int, int] = {int(member): 0 for member in NotifyPriority}
        for row in rows:
            priority = _context_priority(row["context"])
            if priority is None:
                priority = int(priority_of(str(row["event_kind"] or "")))
            out[priority] = out.get(priority, 0) + 1
        return out

    def purge_expired(self, now: float | None = None) -> int:
        """回收过期租约（自愈）。attempts 保留，语义与 ``store.requeue_expired`` 一致。"""
        stamp = self._now(now)
        with self._tx() as cur:
            cur.execute(
                "UPDATE deliveries SET state='queued', lease_owner=NULL, lease_until=NULL, "
                "next_attempt_at=?, updated_at=? "
                "WHERE state='leased' AND lease_until IS NOT NULL AND lease_until < ?",
                (stamp, stamp, stamp),
            )
            return int(cur.rowcount or 0)

    def entry(self, item_id: str) -> QueueEntry | None:
        """单条查询（测试/运维用）。"""
        with self._tx(immediate=False) as cur:
            row = cur.execute(
                "SELECT delivery_id, event_id, channel_id, event_kind, attempts, "
                "next_attempt_at, created_at, context FROM deliveries WHERE delivery_id = ?",
                (str(item_id),),
            ).fetchone()
        return None if row is None else self._entry_from_row(row, 0)

    def binds(self, store: Any) -> bool:
        """是否与给定 store 共享同一份数据：同一个 SQLite 文件才算。"""
        if not isinstance(store, notify_store.SQLiteDeliveryStore):
            return False
        if self.path == ":memory:" or store.path == ":memory:":
            return False
        try:
            return os.path.abspath(self.path) == os.path.abspath(str(store.path))
        except (TypeError, ValueError):  # pragma: no cover - 路径非法
            return False

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except sqlite3.Error:  # pragma: no cover
                pass


# ----------------------------------------------------------------- Redis 实现


def redis_client(url: str = DEFAULT_REDIS_URL, *, timeout: float = 0.5) -> Any:
    """建一个 Redis 客户端并 ``PING`` 一次。

    **懒 import**：没装 ``redis`` 包也要能 import 本模块（否则通知线程在
    import 阶段就崩了）。连接/ping 失败直接抛，由 ``ExternalNotifyQueue``
    接住并降级——降级判断必须发生在真正建连之后，而不是「看环境变量猜」。
    """
    import redis  # noqa: PLC0415 - 懒 import：可选依赖
    client = redis.Redis.from_url(
        url, socket_connect_timeout=float(timeout), socket_timeout=float(timeout),
        decode_responses=True,
    )
    client.ping()
    return client


class ExternalNotifyQueue:
    """外部队列后端（Redis）。连不上就**降级到 SQLite**，并只 warning 一次。

    Redis 结构（三个 key 一组，便于用 redis-cli 直接看）::

        {prefix}:q:{priority}   zset  成员=item_id，score=available_at
        {prefix}:item           hash  item_id → 条目 JSON（含优先级/事件载荷）
        {prefix}:lease          hash  item_id → {"owner":…,"until":…}
        {prefix}:attempts       hash  item_id → 尝试次数
        {prefix}:seq            str   入队序号（INCR）

    出队流程：按优先级 0→3 扫各自的 zset 取候选 → ``PriorityScheduler`` 选
    ``limit`` 条 → 逐条 ``ZREM``（**返回值即抢锁结果**，两个 worker 只有一个
    拿到 1）→ 写租约 hash。``ack`` 删条目+租约，``nack`` 删租约后按 ``retry_at``
    重新 ``ZADD``。
    """

    def __init__(
        self,
        url: str | None = None,
        *,
        client: Any = None,
        key_prefix: str = "aias:notify",
        clock: Callable[[], float] = time.time,
        lease_seconds: float = DEFAULT_QUEUE_LEASE,
        scheduler: PriorityScheduler | None = None,
        starve_window: int | None = None,
        enabled: bool | None = None,
        fallback: Any = None,
        fallback_factory: Callable[[], Any] | None = None,
        connect_timeout: float = 0.5,
    ) -> None:
        self.url = url or (os.getenv(REDIS_URL_ENV) or "").strip() or DEFAULT_REDIS_URL
        self.key_prefix = str(key_prefix or "aias:notify").rstrip(":")
        self._clock = clock
        self.lease_seconds = float(lease_seconds)
        self.scheduler = scheduler or open_scheduler(enabled=enabled, window=starve_window,
                                                     clock=clock)
        self._client: Any = None
        self._fallback: Any = None
        self._degraded_reason = ""
        try:
            self._client = client if client is not None else redis_client(
                self.url, timeout=connect_timeout
            )
            if client is not None and hasattr(self._client, "ping"):
                self._client.ping()
        except Exception as exc:  # noqa: BLE001 - 外部后端不可用不是致命错误
            self._degraded_reason = f"{type(exc).__name__}: {exc}"
            self._client = None
            if fallback is not None:
                self._fallback = fallback
            elif fallback_factory is not None:
                try:
                    self._fallback = fallback_factory()
                except Exception as nested:  # noqa: BLE001 - 连降级都失败才最糟
                    logger.warning("通知队列降级失败，队列不可用：%r", nested)
                    self._fallback = MemoryNotifyQueue(clock=clock, scheduler=self.scheduler)
            else:
                self._fallback = MemoryNotifyQueue(clock=clock, scheduler=self.scheduler)
            logger.warning(
                "通知队列外部后端不可用（%s），降级到 %s 后端：%s",
                self.url, getattr(self._fallback, "kind", "memory"), self._degraded_reason,
            )

    # ---------------------------------------------------------------- 状态

    @property
    def degraded(self) -> bool:
        return self._client is None

    @property
    def degraded_reason(self) -> str:
        return self._degraded_reason

    @property
    def impl(self) -> Any:
        """真正干活的实现（降级后是 SQLite/内存队列）。"""
        return self._fallback if self.degraded else self

    @property
    def kind(self) -> str:
        if self.degraded:
            return str(getattr(self._fallback, "kind", "memory"))
        return "redis"

    # ---------------------------------------------------------------- key

    def _q(self, priority: int) -> str:
        return f"{self.key_prefix}:q:{int(priority)}"

    def _key(self, name: str) -> str:
        return f"{self.key_prefix}:{name}"

    def _now(self, now: float | None) -> float:
        return float(self._clock() if now is None else now)

    def _lease(self, item_id: str) -> dict[str, Any]:
        raw = self._client.hget(self._key("lease"), str(item_id))
        if not raw:
            return {}
        try:
            data = json.loads(raw)
        except (TypeError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    # ---------------------------------------------------------------- 入队/出队

    def enqueue(
        self,
        event: NotifyEvent,
        *,
        priority: Any = None,
        channel_id: str = "",
        now: float | None = None,
        available_at: float | None = None,
    ) -> QueueEntry:
        if self.degraded:
            return self._fallback.enqueue(event, priority=priority, channel_id=channel_id,
                                          now=now, available_at=available_at)
        if not isinstance(event, NotifyEvent):
            raise ConfigError("enqueue 只接受 NotifyEvent")
        stamp = self._now(now)
        when = float(stamp if available_at is None else available_at)
        resolved = _resolve_priority(event, priority=priority, scheduler=self.scheduler)
        channel = channel_id or QUEUE_CHANNEL
        item_id = f"{event.event_id}:{channel}"
        seq = int(self._client.incr(self._key("seq")))
        entry = QueueEntry(
            item_id=item_id,
            event_id=event.event_id,
            kind=event.kind.value,
            priority=resolved,
            available_at=when,
            seq=seq,
            channel_id=channel_id,
            payload={"event": event.to_record()},
        )
        self._client.hset(self._key("item"), item_id, entry.to_json())
        self._client.zadd(self._q(resolved), {item_id: when})
        return entry

    def dequeue(self, limit: int = 10, *, now: float | None = None,
                owner: str = "queue") -> list[QueueEntry]:
        if self.degraded:
            return self._fallback.dequeue(limit, now=now, owner=owner)
        stamp = self._now(now)
        limit = max(0, int(limit))
        if limit == 0:
            return []
        until = stamp + self.lease_seconds
        window = candidate_window(limit)
        candidates: list[QueueEntry] = []
        for priority in (int(NotifyPriority.CRITICAL), int(NotifyPriority.HIGH),
                         int(NotifyPriority.NORMAL), int(NotifyPriority.LOW)):
            ids = self._client.zrangebyscore(self._q(priority), "-inf", stamp,
                                             start=0, num=window)
            for item_id in ids or []:
                lease = self._lease(item_id)
                if lease and float(lease.get("until") or 0.0) > stamp:
                    continue  # 还在租约内
                raw = self._client.hget(self._key("item"), item_id)
                if not raw:
                    self._client.zrem(self._q(priority), item_id)
                    continue
                entry = QueueEntry.from_record(raw)
                entry.priority = int(priority)
                candidates.append(entry)
        chosen = self.scheduler.select(candidates, limit, key=entry_key)
        out: list[QueueEntry] = []
        for entry in chosen:
            # ZREM 的返回值就是抢锁结果：并发 worker 里只有一个拿到 1
            if int(self._client.zrem(self._q(entry.priority), entry.item_id) or 0) != 1:
                continue
            attempts = int(self._client.hincrby(self._key("attempts"), entry.item_id, 1) or 0)
            entry.attempts = attempts
            entry.lease_owner = str(owner)
            entry.lease_until = until
            self._client.hset(self._key("lease"), entry.item_id,
                              json.dumps({"owner": str(owner), "until": until}))
            out.append(entry)
        return out

    # ---------------------------------------------------------------- 结果

    def _priority_of_item(self, item_id: str) -> int | None:
        raw = self._client.hget(self._key("item"), str(item_id))
        if not raw:
            return None
        try:
            return int(QueueEntry.from_record(raw).priority)
        except (TypeError, ValueError):  # pragma: no cover - 脏数据
            return None

    def ack(self, item_id: str) -> bool:
        if self.degraded:
            return self._fallback.ack(item_id)
        item_id = str(item_id)
        priority = self._priority_of_item(item_id)
        self._client.hdel(self._key("lease"), item_id)
        self._client.hdel(self._key("attempts"), item_id)
        self._client.hdel(self._key("item"), item_id)
        if priority is not None:
            self._client.zrem(self._q(priority), item_id)
        return priority is not None

    def nack(self, item_id: str, retry_at: float) -> bool:
        if self.degraded:
            return self._fallback.nack(item_id, retry_at)
        item_id = str(item_id)
        priority = self._priority_of_item(item_id)
        if priority is None:
            return False
        self._client.hdel(self._key("lease"), item_id)
        self._client.zadd(self._q(priority), {item_id: float(retry_at)})
        return True

    # ---------------------------------------------------------------- 观测

    def depth(self) -> int:
        if self.degraded:
            return self._fallback.depth()
        return sum(self.depth_by_priority().values())

    def depth_by_priority(self) -> dict[int, int]:
        if self.degraded:
            return self._fallback.depth_by_priority()
        return {
            int(member): int(self._client.zcard(self._q(int(member))) or 0)
            for member in NotifyPriority
        }

    def purge_expired(self, now: float | None = None) -> int:
        if self.degraded:
            return self._fallback.purge_expired(now)
        stamp = self._now(now)
        released = 0
        for item_id, raw in (self._client.hgetall(self._key("lease")) or {}).items():
            try:
                lease = json.loads(raw)
            except (TypeError, ValueError):
                lease = {}
            until = float(lease.get("until") or 0.0)
            if until and until <= stamp:
                self._client.hdel(self._key("lease"), item_id)
                priority = self._priority_of_item(item_id)
                if priority is not None:
                    self._client.zadd(self._q(priority), {item_id: stamp})
                released += 1
        return released

    def binds(self, store: Any) -> bool:
        if self.degraded:
            return bool(getattr(self._fallback, "binds", lambda _s: False)(store))
        # Redis 管的是自己的条目，不代表 store 里的行：不接管 store 出队
        return False

    def close(self) -> None:
        if self._fallback is not None:
            close = getattr(self._fallback, "close", None)
            if callable(close):
                close()
        client = self._client
        if client is not None:
            close = getattr(client, "close", None)
            if callable(close):  # pragma: no cover - 真实 redis 客户端
                try:
                    close()
                except Exception:  # noqa: BLE001 - 关闭失败不影响结果
                    pass


# --------------------------------------------------------------------- 工厂


def open_notify_queue(
    kind: str | None = None,
    *,
    path: str = "",
    store: Any = None,
    scheduler: PriorityScheduler | None = None,
    starve_window: int | None = None,
    redis_url: str | None = None,
    fallback_path: str = "",
    clock: Callable[[], float] = time.time,
) -> Any:
    """按 ``AIAS_NOTIFY_QUEUE``（``memory|sqlite|redis``，默认 memory）建队列。

    * 未设 → ``memory``；
    * 未知值 → 回落 ``memory`` 并 warning（配置写错不该让通知中心起不来）；
    * ``redis`` → 连不上**降级 sqlite**（降级在 ``ExternalNotifyQueue`` 内部完成，
      这里只把 sqlite 兜底工厂传进去）。

    ``path`` 是 sqlite 后端的库文件；不传则读 ``AIAS_NOTIFY_DB``，都没有就用
    ``:memory:``（单进程/测试场景）。Redis 降级优先用 ``fallback_path``。
    """
    name = str(kind if kind is not None else (os.getenv(QUEUE_ENV) or "")).strip().lower()
    if not name:
        name = DEFAULT_QUEUE_KIND
    if name not in QUEUE_KINDS:
        logger.warning("%s=%r 不是已知队列后端（可选：%s），回落 %s",
                       QUEUE_ENV, name, "|".join(QUEUE_KINDS), DEFAULT_QUEUE_KIND)
        name = DEFAULT_QUEUE_KIND

    if name == "memory":
        return MemoryNotifyQueue(clock=clock, scheduler=scheduler,
                                 starve_window=starve_window)
    if name == "sqlite":
        return SqliteNotifyQueue(path, store=store, clock=clock, scheduler=scheduler,
                                 starve_window=starve_window)

    # redis：兜底后端**按需**创建（健康时不该白开一个 sqlite 连接）
    def _fallback() -> SqliteNotifyQueue:
        return SqliteNotifyQueue(fallback_path or path or "", store=store, clock=clock,
                                 scheduler=scheduler, starve_window=starve_window)

    return ExternalNotifyQueue(
        redis_url, clock=clock, scheduler=scheduler, starve_window=starve_window,
        fallback_factory=_fallback,
    )


__all__ = [
    "CANDIDATE_WINDOW_FACTOR",
    "CANDIDATE_WINDOW_MIN",
    "DEFAULT_QUEUE_KIND",
    "DEFAULT_QUEUE_LEASE",
    "DEFAULT_REDIS_URL",
    "ExternalNotifyQueue",
    "MemoryNotifyQueue",
    "NotifyQueue",
    "QUEUE_CHANNEL",
    "QUEUE_ENV",
    "QUEUE_KINDS",
    "REDIS_URL_ENV",
    "QueueEntry",
    "SqliteNotifyQueue",
    "candidate_window",
    "entry_key",
    "open_notify_queue",
    "redis_client",
]
