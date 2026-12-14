"""投递存储：内存实现与 SQLite 实现，共享同一套租约语义。

S8-01 的核心难点不是「把消息发出去」，而是**不丢不重**：
  · 不丢：进程在 send 中途崩溃，这条投递必须还能被捡回来重发；
  · 不重：崩溃重投不能变成「发送方崩一次、用户收到两条」的循环。

解法是 ARTEX 用的那套：**出队即加租约**（claim → leased + lease_until）。
  · ``claim_realtime_deliveries(owner, lease_seconds, limit)`` 在一个事务里
    选行 + 置 leased + 记 owner/到期时间 + attempts+1。两个 owner 并发 claim
    同一行，只有一个能成功——这是「不重」的全部保证，所以它必须是原子的。
  · ``requeue_expired(now)`` 把租约过期的行放回队列（attempts 保留）。
    这是「不丢」的兜底，也是唯一的自愈入口。
  · ``recover_crash(owner)`` 是主动版：进程重启时把自己名下的租约一次性释放，
    不必等到租约自然过期（默认 3 分钟，等于一次真实事故的时长）。

``attempts`` 在 **claim 时**就 +1（而不是发送后），这样「每崩溃一次算一次尝试」，
毒消息不会因为一直崩而无限重投——它在第 max_attempts 次崩溃后进死信。
代价是「崩溃那次本来可能还没发」会被计成一次尝试，这个偏差偏向保守，可以接受。

两个实现的行为必须逐点一致（tests/test_notify.py 用同一套参数化用例跑两边）。
SQLite 版不是「更真实的版本」，它是**跨进程**版本；内存版供单进程/单测使用。
"""

from __future__ import annotations

import os
import sqlite3
import threading
import time
from abc import ABC, abstractmethod
from contextlib import contextmanager
from typing import Any, Iterable, Iterator, Mapping

from app.notify.notify_models import (
    CLAIMABLE_STATES,
    ChannelConfig,
    Delivery,
    DeliveryAttempt,
    DeliveryState,
    NotifyEvent,
    RetryPolicy,
    DEFAULT_RETRY_POLICY,
)
from app.notify.notify_templates import build_context


def now_or(now: float | None) -> float:
    """统一时钟入口：``None`` 表示取墙钟。

    所有写方法都接受 ``now``，而不是内部直接 ``time.time()``——单测要用
    注入时钟验证「退避 1s 后可重试」，不允许靠 sleep 等真实时间。
    """
    return float(time.time() if now is None else now)


def plan_failure(
    delivery: Delivery,
    *,
    retryable: bool,
    policy: RetryPolicy | None,
    now: float,
    error: str,
) -> tuple[DeliveryState, float, str]:
    """失败后该往哪儿走：``(新状态, next_attempt_at, last_error)``。

    这是两个 store 共用的**唯一**决策点：把「可重试但耗尽」与
    「不可重试」都收敛到 dead_letter，中间状态只有 failed。
    放在模块级而不是各自方法里，是为了让两种存储不可能分叉。
    """
    effective = policy or DEFAULT_RETRY_POLICY
    message = (error or "").strip() or "unknown error"
    if not retryable:
        return DeliveryState.DEAD_LETTER, float(now), f"{message}（不可重试）"
    if not effective.can_retry(delivery.attempts):
        return (DeliveryState.DEAD_LETTER, float(now),
                f"{message}（已重试 {delivery.attempts} 次，转死信）")
    delay = effective.backoff_delay(delivery.attempts)
    return (DeliveryState.FAILED, float(now) + delay,
            f"{message}（{delay:g}s 后重试）")


def audit_entry(
    *,
    action: str,
    result: str,
    at: float,
    delivery: Delivery | None = None,
    latency_ms: float = 0.0,
    error: str = "",
    attempt: int = 0,
    channel_id: str = "",
    channel_kind: str = "",
    event_id: str = "",
    event_kind: str = "",
    detail: str = "",
) -> dict[str, Any]:
    """构造审计行。字段固定，两个存储写同一份。

    审计的用途是回答「这条通知到底发没发、发给谁、花了多久、为什么失败」，
    所以五个必须有：渠道、事件、结果、耗时、尝试次数。
    """
    return {
        "at": float(at),
        "action": str(action),
        "result": str(result),
        "delivery_id": delivery.delivery_id if delivery else "",
        "channel_id": channel_id or (delivery.channel_id if delivery else ""),
        "channel_kind": channel_kind or (delivery.channel_kind.value if delivery else ""),
        "event_id": event_id or (delivery.event_id if delivery else ""),
        "event_kind": event_kind or (delivery.event_kind.value if delivery else ""),
        "latency_ms": float(latency_ms),
        "error": str(error),
        "attempt": int(attempt or (delivery.attempts if delivery else 0)),
        "detail": str(detail),
    }


# ---------------------------------------------------------------------- 抽象层


class DeliveryStore(ABC):
    """投递队列的存储接口。所有实现都要满足下面这份契约。"""

    # ---------------------------------------------------------------- 事件

    @abstractmethod
    def save_event(self, event: NotifyEvent) -> None:
        """幂等写入事件（event_id 为主键，重复写不新增）。"""

    @abstractmethod
    def get_event(self, event_id: str) -> NotifyEvent | None:
        """读回事件（用于重投时恢复上下文）。"""

    # ---------------------------------------------------------------- 队列

    @abstractmethod
    def enqueue(
        self,
        event: NotifyEvent,
        config: ChannelConfig,
        *,
        dedupe_key: str = "",
        context: Mapping[str, Any] | None = None,
        now: float | None = None,
    ) -> Delivery:
        """为「事件 × 渠道」建一条 queued 投递。

        ``context`` 是模板上下文快照：不给就从 event 现场构造。
        快照必须**在此刻**冻结——事件对象比投递活得短，重投时不能再依赖它。
        """

    @abstractmethod
    def claim_realtime_deliveries(
        self,
        owner: str,
        lease_seconds: float,
        limit: int = 10,
        *,
        now: float | None = None,
    ) -> list[Delivery]:
        """原子出队并加租约：同一行同时只可能被一个 owner 拿到。"""

    @abstractmethod
    def requeue_expired(self, *, now: float | None = None,
                        max_attempts: int | None = None) -> int:
        """把租约过期的 leased 行放回队列，返回处理条数（自愈重投入口）。"""

    @abstractmethod
    def recover_crash(self, owner: str, *, now: float | None = None) -> int:
        """主动释放某个 owner 名下所有租约（进程重启时调用）。"""

    # ---------------------------------------------------------------- 结果

    @abstractmethod
    def mark_sent(self, delivery_id: str, *, latency_ms: float = 0.0,
                  status: str = "ok", now: float | None = None,
                  response: str = "") -> Delivery | None:
        """标记成功（终态 sent），并记一次 ok 的 attempt。"""

    @abstractmethod
    def mark_failed(self, delivery_id: str, error: str, *,
                    retryable: bool = True, policy: RetryPolicy | None = None,
                    now: float | None = None, status: str = "") -> Delivery | None:
        """标记一次失败：可重试且未耗尽 → failed（带退避），否则 → dead_letter。"""

    @abstractmethod
    def mark_dead_letter(self, delivery_id: str, error: str, *,
                         now: float | None = None, status: str = "") -> Delivery | None:
        """直接进死信（不可重试、租约毒化、渠道被删等）。"""

    # ---------------------------------------------------------------- 查询

    @abstractmethod
    def get(self, delivery_id: str) -> Delivery | None:
        """按 id 取投递（不存在返回 None）。"""

    @abstractmethod
    def list_deliveries(self, *, state: DeliveryState | str | None = None,
                        channel_id: str | None = None,
                        limit: int = 100) -> list[Delivery]:
        """按状态/渠道列投递，created_at 升序。"""

    @abstractmethod
    def attempts(self, delivery_id: str) -> list[DeliveryAttempt]:
        """某条投递的全部尝试记录。"""

    @abstractmethod
    def record_audit(self, entry: Mapping[str, Any]) -> None:
        """写一条审计。"""

    @abstractmethod
    def audit_log(self, limit: int = 100) -> list[dict[str, Any]]:
        """按时间倒序读审计。"""

    @abstractmethod
    def stats(self) -> dict[str, int]:
        """队列统计（按状态计数 + attempts/audit 行数）。"""

    def close(self) -> None:  # pragma: no cover - 内存版无需清理
        """释放资源。默认空实现。"""


# ------------------------------------------------------------------ 内存实现


class MemoryDeliveryStore(DeliveryStore):
    """进程内实现。适合单进程 worker 与单测；进程一死队列就没了，故不进生产。

    内部一律存 ``Delivery`` 的**快照**（``from_record(to_record())``），
    对外也返回快照——这样调用方改返回值不会悄悄改到队列，
    行为才和 SQLite 版一致（那边本来就是行拷贝）。
    """

    def __init__(self, *, clock: Any = None) -> None:
        self._lock = threading.RLock()
        self._events: dict[str, NotifyEvent] = {}
        self._deliveries: dict[str, Delivery] = {}
        self._attempts: dict[str, list[DeliveryAttempt]] = {}
        self._audit: list[dict[str, Any]] = []
        self._clock = clock

    # ---------------------------------------------------------------- 内部

    @staticmethod
    def _snapshot(delivery: Delivery) -> Delivery:
        return Delivery.from_record(delivery.to_record())

    def _load(self, delivery_id: str) -> Delivery | None:
        stored = self._deliveries.get(delivery_id)
        if stored is None:
            return None
        snapshot = self._snapshot(stored)
        snapshot.history = [DeliveryAttempt.from_record(a.to_record())
                            for a in self._attempts.get(delivery_id, [])]
        return snapshot

    def _append_attempt(self, delivery_id: str, attempt: DeliveryAttempt) -> None:
        self._attempts.setdefault(delivery_id, []).append(attempt)

    # ---------------------------------------------------------------- 事件

    def save_event(self, event: NotifyEvent) -> None:
        with self._lock:
            self._events.setdefault(event.event_id, NotifyEvent.from_record(event.to_record()))

    def get_event(self, event_id: str) -> NotifyEvent | None:
        with self._lock:
            stored = self._events.get(event_id)
            return None if stored is None else NotifyEvent.from_record(stored.to_record())

    # ---------------------------------------------------------------- 队列

    def enqueue(self, event: NotifyEvent, config: ChannelConfig, *,
                dedupe_key: str = "", context: Mapping[str, Any] | None = None,
                now: float | None = None) -> Delivery:
        stamp = now_or(now)
        frozen = dict(context) if context is not None else build_context(event)
        delivery = Delivery(
            delivery_id=f"{event.event_id}:{config.channel_id}",
            event_id=event.event_id,
            channel_id=config.channel_id,
            channel_kind=config.kind,
            event_kind=event.kind,
            severity=event.severity,
            task_id=event.task_id,
            finding_id=event.finding_id,
            state=DeliveryState.QUEUED,
            attempts=0,
            next_attempt_at=stamp,
            created_at=stamp,
            updated_at=stamp,
            dedupe_key=dedupe_key or event.dedupe_key(),
            context=frozen,
        )
        with self._lock:
            # setdefault = 幂等入队：同一 (event_id, channel) 重放不产生第二条，
            # 与 SQLite 的 INSERT OR IGNORE 完全对应。
            self._deliveries.setdefault(delivery.delivery_id, self._snapshot(delivery))
            self._attempts.setdefault(delivery.delivery_id, [])
            stored = self._load(delivery.delivery_id)
        return stored if stored is not None else delivery

    def claim_realtime_deliveries(self, owner: str, lease_seconds: float,
                                  limit: int = 10, *,
                                  now: float | None = None) -> list[Delivery]:
        stamp = now_or(now)
        until = stamp + float(lease_seconds)
        claimed: list[Delivery] = []
        with self._lock:
            # 候选必须是「可见状态 + 退避到点」；排序与 SQLite 的 ORDER BY 一致
            candidates = [
                d for d in self._deliveries.values()
                if d.state.is_claimable and float(d.next_attempt_at) <= stamp
            ]
            candidates.sort(key=lambda d: (float(d.next_attempt_at), float(d.created_at),
                                           d.delivery_id))
            for row in candidates[: max(0, int(limit))]:
                row.state = DeliveryState.LEASED
                row.lease_owner = owner
                row.lease_until = until
                row.attempts += 1
                row.updated_at = stamp
                self._append_attempt(row.delivery_id, DeliveryAttempt(
                    attempt=row.attempts, at=stamp, ok=False, note="leased",
                    status=f"lease:{owner}",
                ))
                claimed.append(self._load(row.delivery_id))
        return [d for d in claimed if d is not None]

    def requeue_expired(self, *, now: float | None = None,
                        max_attempts: int | None = None) -> int:
        stamp = now_or(now)
        healed = 0
        with self._lock:
            for row in self._deliveries.values():
                if not row.lease_expired(stamp):
                    continue
                owner = row.lease_owner
                row.lease_owner = ""
                row.lease_until = None
                row.updated_at = stamp
                if max_attempts is not None and row.attempts >= int(max_attempts):
                    row.state = DeliveryState.DEAD_LETTER
                    # 文案必须与 SQLite 版逐字一致：两个 store 的行为差一个字，
                    # 运维看到的告警就会因存储不同而不同。
                    row.last_error = "租约过期（持有者可能已崩溃），重试次数已耗尽"
                    self._append_attempt(row.delivery_id, DeliveryAttempt(
                        attempt=row.attempts, at=stamp, ok=False, note="dead_letter",
                        error=row.last_error,
                    ))
                else:
                    row.state = DeliveryState.QUEUED
                    row.next_attempt_at = stamp
                    row.last_error = "租约过期（持有者可能已崩溃）"
                    self._append_attempt(row.delivery_id, DeliveryAttempt(
                        attempt=row.attempts, at=stamp, ok=False, note="lease_expired",
                        error=f"owner={owner}",
                    ))
                healed += 1
        return healed

    def recover_crash(self, owner: str, *, now: float | None = None) -> int:
        stamp = now_or(now)
        released = 0
        with self._lock:
            for row in self._deliveries.values():
                if row.state is not DeliveryState.LEASED or row.lease_owner != owner:
                    continue
                row.state = DeliveryState.QUEUED
                row.lease_owner = ""
                row.lease_until = None
                row.next_attempt_at = stamp
                row.last_error = "owner 重启，租约主动释放"
                row.updated_at = stamp
                self._append_attempt(row.delivery_id, DeliveryAttempt(
                    attempt=row.attempts, at=stamp, ok=False, note="recovered",
                    error=f"owner={owner}",
                ))
                released += 1
        return released

    # ---------------------------------------------------------------- 结果

    def mark_sent(self, delivery_id: str, *, latency_ms: float = 0.0,
                  status: str = "ok", now: float | None = None,
                  response: str = "") -> Delivery | None:
        stamp = now_or(now)
        with self._lock:
            row = self._deliveries.get(delivery_id)
            if row is None:
                return None
            row.state = DeliveryState.SENT
            row.lease_owner = ""
            row.lease_until = None
            row.sent_at = stamp
            row.updated_at = stamp
            row.latency_ms = float(latency_ms)
            row.last_error = ""
            self._append_attempt(row.delivery_id, DeliveryAttempt(
                attempt=row.attempts, at=stamp, ok=True, status=str(status),
                latency_ms=float(latency_ms), note="sent",
            ))
            return self._load(delivery_id)

    def mark_failed(self, delivery_id: str, error: str, *,
                    retryable: bool = True, policy: RetryPolicy | None = None,
                    now: float | None = None, status: str = "") -> Delivery | None:
        stamp = now_or(now)
        with self._lock:
            row = self._deliveries.get(delivery_id)
            if row is None:
                return None
            state, next_at, message = plan_failure(
                row, retryable=retryable, policy=policy, now=stamp, error=error
            )
            row.state = state
            row.next_attempt_at = next_at
            row.last_error = message
            row.lease_owner = ""
            row.lease_until = None
            row.updated_at = stamp
            row.latency_ms = 0.0
            self._append_attempt(row.delivery_id, DeliveryAttempt(
                attempt=row.attempts, at=stamp, ok=False, status=str(status),
                error=message, note="failed" if state is DeliveryState.FAILED else "dead_letter",
            ))
            return self._load(delivery_id)

    def mark_dead_letter(self, delivery_id: str, error: str, *,
                         now: float | None = None, status: str = "") -> Delivery | None:
        stamp = now_or(now)
        with self._lock:
            row = self._deliveries.get(delivery_id)
            if row is None:
                return None
            message = (error or "").strip() or "unknown error"
            row.state = DeliveryState.DEAD_LETTER
            row.last_error = message
            row.lease_owner = ""
            row.lease_until = None
            row.updated_at = stamp
            self._append_attempt(row.delivery_id, DeliveryAttempt(
                attempt=row.attempts, at=stamp, ok=False, status=str(status),
                error=message, note="dead_letter",
            ))
            return self._load(delivery_id)

    # ---------------------------------------------------------------- 查询

    def get(self, delivery_id: str) -> Delivery | None:
        with self._lock:
            return self._load(delivery_id)

    def list_deliveries(self, *, state: DeliveryState | str | None = None,
                        channel_id: str | None = None,
                        limit: int = 100) -> list[Delivery]:
        target = DeliveryState.coerce(state) if state is not None else None
        with self._lock:
            rows = [
                d for d in self._deliveries.values()
                if (target is None or d.state is target)
                and (channel_id is None or d.channel_id == channel_id)
            ]
            rows.sort(key=lambda d: (float(d.created_at), d.delivery_id))
            return [self._load(d.delivery_id) for d in rows[: max(0, int(limit))]]

    def attempts(self, delivery_id: str) -> list[DeliveryAttempt]:
        with self._lock:
            return [DeliveryAttempt.from_record(a.to_record())
                    for a in self._attempts.get(delivery_id, [])]

    def record_audit(self, entry: Mapping[str, Any]) -> None:
        with self._lock:
            self._audit.append(dict(entry))

    def audit_log(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            # 与 SQLite 版的 "ORDER BY at DESC, id DESC" 对齐：时间相同的行按
            # 写入顺序**倒序**（后写的先出），否则两个 store 的 audit_log()[0]
            # 会是不同的事件，参数化用例立刻分叉。
            indexed = list(enumerate(self._audit))
            indexed.sort(key=lambda pair: (float(pair[1].get("at") or 0.0), pair[0]),
                         reverse=True)
            return [dict(row) for _, row in indexed[: max(0, int(limit))]]

    def stats(self) -> dict[str, int]:
        with self._lock:
            counts = {state.value: 0 for state in DeliveryState}
            for row in self._deliveries.values():
                counts[row.state.value] += 1
            counts["total"] = len(self._deliveries)
            counts["attempts"] = sum(len(items) for items in self._attempts.values())
            counts["audit"] = len(self._audit)
            counts["events"] = len(self._events)
            return counts

    def close(self) -> None:
        with self._lock:
            self._deliveries.clear()
            self._attempts.clear()
            self._audit.clear()
            self._events.clear()


# ------------------------------------------------------------------ SQLite 实现

_SQLITE_DDL = """
CREATE TABLE IF NOT EXISTS events (
    event_id   TEXT PRIMARY KEY,
    kind       TEXT NOT NULL,
    severity   TEXT NOT NULL,
    task_id    TEXT NOT NULL DEFAULT '',
    finding_id TEXT NOT NULL DEFAULT '',
    payload    TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS deliveries (
    delivery_id     TEXT PRIMARY KEY,
    event_id        TEXT NOT NULL,
    channel_id      TEXT NOT NULL,
    channel_kind    TEXT NOT NULL,
    event_kind      TEXT NOT NULL,
    severity        TEXT NOT NULL,
    task_id         TEXT NOT NULL DEFAULT '',
    finding_id      TEXT NOT NULL DEFAULT '',
    state           TEXT NOT NULL,
    attempts        INTEGER NOT NULL DEFAULT 0,
    lease_owner     TEXT,
    lease_until     REAL,
    next_attempt_at REAL NOT NULL DEFAULT 0,
    last_error      TEXT NOT NULL DEFAULT '',
    created_at      REAL NOT NULL,
    updated_at      REAL NOT NULL,
    sent_at         REAL,
    latency_ms      REAL NOT NULL DEFAULT 0,
    dedupe_key      TEXT NOT NULL DEFAULT '',
    context         TEXT NOT NULL DEFAULT '{}'
);

-- 出队的主查询走这条索引：state + 退避时间
CREATE INDEX IF NOT EXISTS idx_deliveries_ready
    ON deliveries(state, next_attempt_at);
CREATE INDEX IF NOT EXISTS idx_deliveries_lease
    ON deliveries(state, lease_until);
CREATE INDEX IF NOT EXISTS idx_deliveries_event
    ON deliveries(event_id);

CREATE TABLE IF NOT EXISTS attempts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    delivery_id TEXT NOT NULL,
    attempt     INTEGER NOT NULL,
    at          REAL NOT NULL,
    ok          INTEGER NOT NULL DEFAULT 0,
    status      TEXT NOT NULL DEFAULT '',
    latency_ms  REAL NOT NULL DEFAULT 0,
    error       TEXT NOT NULL DEFAULT '',
    note        TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_attempts_delivery ON attempts(delivery_id, id);

CREATE TABLE IF NOT EXISTS audit (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    at           REAL NOT NULL,
    action       TEXT NOT NULL,
    result       TEXT NOT NULL DEFAULT '',
    delivery_id  TEXT NOT NULL DEFAULT '',
    channel_id   TEXT NOT NULL DEFAULT '',
    channel_kind TEXT NOT NULL DEFAULT '',
    event_id     TEXT NOT NULL DEFAULT '',
    event_kind   TEXT NOT NULL DEFAULT '',
    latency_ms   REAL NOT NULL DEFAULT 0,
    error        TEXT NOT NULL DEFAULT '',
    attempt      INTEGER NOT NULL DEFAULT 0,
    detail       TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_audit_at ON audit(at);
"""

_DELIVERY_COLUMNS = (
    "delivery_id", "event_id", "channel_id", "channel_kind", "event_kind", "severity",
    "task_id", "finding_id", "state", "attempts", "lease_owner", "lease_until",
    "next_attempt_at", "last_error", "created_at", "updated_at", "sent_at",
    "latency_ms", "dedupe_key", "context",
)


class SQLiteDeliveryStore(DeliveryStore):
    """SQLite 实现：WAL + BEGIN IMMEDIATE，跨进程共享同一个队列文件。

    为什么用 ``BEGIN IMMEDIATE``：SQLite 默认的事务是 DEFERRED，读的时候不加写锁，
    两个进程可能都读到同一批候选行再各自 UPDATE，于是**重复投递**。
    IMMEDIATE 一开始就拿写锁，把「选行 + 置租约」关进同一个临界区——
    这才是「两个 owner 同时 claim，同一行只被一个拿到」的真保障。
    """

    def __init__(self, path: str = ":memory:", *, timeout: float = 10.0) -> None:
        self.path = path
        if path != ":memory:":
            directory = os.path.dirname(os.path.abspath(path))
            if directory:
                os.makedirs(directory, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(path, timeout=timeout, check_same_thread=False,
                                     isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.execute("PRAGMA busy_timeout=5000")
        self._conn.executescript(_SQLITE_DDL)

    # ---------------------------------------------------------------- 事务

    @contextmanager
    def _tx(self, immediate: bool = True) -> Iterator[sqlite3.Cursor]:
        """写事务：BEGIN IMMEDIATE → yield cursor → COMMIT / ROLLBACK。"""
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

    def _row_to_delivery(self, row: sqlite3.Row,
                         history: Iterable[DeliveryAttempt] = ()) -> Delivery:
        record = {key: row[key] for key in _DELIVERY_COLUMNS}
        record["history"] = [a.to_record() for a in history]
        return Delivery.from_record(record)

    def _load(self, cur: sqlite3.Cursor, delivery_id: str) -> Delivery | None:
        row = cur.execute("SELECT * FROM deliveries WHERE delivery_id = ?",
                          (delivery_id,)).fetchone()
        if row is None:
            return None
        history = self._attempts_with(cur, delivery_id)
        return self._row_to_delivery(row, history)

    @staticmethod
    def _attempts_with(cur: sqlite3.Cursor, delivery_id: str) -> list[DeliveryAttempt]:
        rows = cur.execute(
            "SELECT attempt, at, ok, status, latency_ms, error, note FROM attempts "
            "WHERE delivery_id = ? ORDER BY id", (delivery_id,)
        ).fetchall()
        return [DeliveryAttempt.from_record(dict(row)) for row in rows]

    @staticmethod
    def _log_attempt(cur: sqlite3.Cursor, delivery_id: str,
                     attempt: DeliveryAttempt) -> None:
        cur.execute(
            "INSERT INTO attempts(delivery_id, attempt, at, ok, status, latency_ms, error, note) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (delivery_id, attempt.attempt, attempt.at, 1 if attempt.ok else 0,
             attempt.status, attempt.latency_ms, attempt.error, attempt.note),
        )

    # ---------------------------------------------------------------- 事件

    def save_event(self, event: NotifyEvent) -> None:
        record = event.to_record()
        with self._tx() as cur:
            cur.execute(
                "INSERT OR IGNORE INTO events(event_id, kind, severity, task_id, finding_id, "
                "payload, created_at) VALUES (?,?,?,?,?,?,?)",
                (record["event_id"], record["kind"], record["severity"], record["task_id"],
                 record["finding_id"], record["payload"], record["created_at"]),
            )

    def get_event(self, event_id: str) -> NotifyEvent | None:
        with self._tx(immediate=False) as cur:
            row = cur.execute("SELECT * FROM events WHERE event_id = ?",
                              (event_id,)).fetchone()
        return None if row is None else NotifyEvent.from_record(dict(row))

    # ---------------------------------------------------------------- 队列

    def enqueue(self, event: NotifyEvent, config: ChannelConfig, *,
                dedupe_key: str = "", context: Mapping[str, Any] | None = None,
                now: float | None = None) -> Delivery:
        stamp = now_or(now)
        frozen = dict(context) if context is not None else build_context(event)
        delivery = Delivery(
            delivery_id=f"{event.event_id}:{config.channel_id}",
            event_id=event.event_id,
            channel_id=config.channel_id,
            channel_kind=config.kind,
            event_kind=event.kind,
            severity=event.severity,
            task_id=event.task_id,
            finding_id=event.finding_id,
            state=DeliveryState.QUEUED,
            attempts=0,
            next_attempt_at=stamp,
            created_at=stamp,
            updated_at=stamp,
            dedupe_key=dedupe_key or event.dedupe_key(),
            context=frozen,
        )
        record = {key: delivery.to_record()[key] for key in _DELIVERY_COLUMNS}
        columns = ", ".join(_DELIVERY_COLUMNS)
        placeholders = ",".join("?" for _ in _DELIVERY_COLUMNS)
        with self._tx() as cur:
            cur.execute(
                f"INSERT OR IGNORE INTO deliveries({columns}) VALUES ({placeholders})",
                tuple(record[key] for key in _DELIVERY_COLUMNS),
            )
        return delivery

    def claim_realtime_deliveries(self, owner: str, lease_seconds: float,
                                  limit: int = 10, *,
                                  now: float | None = None) -> list[Delivery]:
        stamp = now_or(now)
        until = stamp + float(lease_seconds)
        state_clause = ",".join("?" for _ in CLAIMABLE_STATES)
        params = [s.value for s in CLAIMABLE_STATES]
        claimed_ids: list[str] = []
        with self._tx() as cur:
            rows = cur.execute(
                f"SELECT delivery_id FROM deliveries "
                f"WHERE state IN ({state_clause}) AND next_attempt_at <= ? "
                f"ORDER BY next_attempt_at, created_at, delivery_id LIMIT ?",
                (*params, stamp, max(0, int(limit))),
            ).fetchall()
            for row in rows:
                delivery_id = row["delivery_id"]
                # 条件里再带一次 state：即使有人并发改过，这里也不会二次加租约
                cur.execute(
                    f"UPDATE deliveries SET state='leased', lease_owner=?, lease_until=?, "
                    f"attempts=attempts+1, updated_at=? "
                    f"WHERE delivery_id=? AND state IN ({state_clause})",
                    (owner, until, stamp, delivery_id, *params),
                )
                if cur.rowcount != 1:
                    continue
                attempt = cur.execute(
                    "SELECT attempts FROM deliveries WHERE delivery_id=?",
                    (delivery_id,),
                ).fetchone()["attempts"]
                self._log_attempt(cur, delivery_id, DeliveryAttempt(
                    attempt=int(attempt), at=stamp, ok=False, note="leased",
                    status=f"lease:{owner}",
                ))
                claimed_ids.append(delivery_id)
            out = [self._load(cur, delivery_id) for delivery_id in claimed_ids]
        return [item for item in out if item is not None]

    def requeue_expired(self, *, now: float | None = None,
                        max_attempts: int | None = None) -> int:
        stamp = now_or(now)
        healed = 0
        with self._tx() as cur:
            rows = cur.execute(
                "SELECT delivery_id, attempts, lease_owner FROM deliveries "
                "WHERE state='leased' AND lease_until IS NOT NULL AND lease_until < ?",
                (stamp,),
            ).fetchall()
            for row in rows:
                delivery_id = row["delivery_id"]
                attempts = int(row["attempts"])
                owner = row["lease_owner"] or ""
                if max_attempts is not None and attempts >= int(max_attempts):
                    message = "租约过期（持有者可能已崩溃），重试次数已耗尽"
                    cur.execute(
                        "UPDATE deliveries SET state='dead_letter', lease_owner=NULL, "
                        "lease_until=NULL, last_error=?, updated_at=? WHERE delivery_id=?",
                        (message, stamp, delivery_id),
                    )
                    self._log_attempt(cur, delivery_id, DeliveryAttempt(
                        attempt=attempts, at=stamp, ok=False, note="dead_letter",
                        error=message,
                    ))
                else:
                    message = "租约过期（持有者可能已崩溃）"
                    cur.execute(
                        "UPDATE deliveries SET state='queued', lease_owner=NULL, "
                        "lease_until=NULL, next_attempt_at=?, last_error=?, updated_at=? "
                        "WHERE delivery_id=?",
                        (stamp, message, stamp, delivery_id),
                    )
                    self._log_attempt(cur, delivery_id, DeliveryAttempt(
                        attempt=attempts, at=stamp, ok=False, note="lease_expired",
                        error=f"owner={owner}",
                    ))
                healed += 1
        return healed

    def recover_crash(self, owner: str, *, now: float | None = None) -> int:
        stamp = now_or(now)
        with self._tx() as cur:
            rows = cur.execute(
                "SELECT delivery_id, attempts FROM deliveries "
                "WHERE state='leased' AND lease_owner=?",
                (owner,),
            ).fetchall()
            for row in rows:
                delivery_id = row["delivery_id"]
                cur.execute(
                    "UPDATE deliveries SET state='queued', lease_owner=NULL, lease_until=NULL, "
                    "next_attempt_at=?, last_error=?, updated_at=? WHERE delivery_id=?",
                    (stamp, "owner 重启，租约主动释放", stamp, delivery_id),
                )
                self._log_attempt(cur, delivery_id, DeliveryAttempt(
                    attempt=int(row["attempts"]), at=stamp, ok=False, note="recovered",
                    error=f"owner={owner}",
                ))
        return len(rows)

    # ---------------------------------------------------------------- 结果

    def mark_sent(self, delivery_id: str, *, latency_ms: float = 0.0,
                  status: str = "ok", now: float | None = None,
                  response: str = "") -> Delivery | None:
        stamp = now_or(now)
        with self._tx() as cur:
            row = cur.execute("SELECT attempts FROM deliveries WHERE delivery_id=?",
                              (delivery_id,)).fetchone()
            if row is None:
                return None
            cur.execute(
                "UPDATE deliveries SET state='sent', lease_owner=NULL, lease_until=NULL, "
                "sent_at=?, updated_at=?, latency_ms=?, last_error='' WHERE delivery_id=?",
                (stamp, stamp, float(latency_ms), delivery_id),
            )
            self._log_attempt(cur, delivery_id, DeliveryAttempt(
                attempt=int(row["attempts"]), at=stamp, ok=True, status=str(status),
                latency_ms=float(latency_ms), note="sent", error=response[:200],
            ))
            return self._load(cur, delivery_id)

    def mark_failed(self, delivery_id: str, error: str, *,
                    retryable: bool = True, policy: RetryPolicy | None = None,
                    now: float | None = None, status: str = "") -> Delivery | None:
        stamp = now_or(now)
        with self._tx() as cur:
            current = self._load(cur, delivery_id)
            if current is None:
                return None
            state, next_at, message = plan_failure(
                current, retryable=retryable, policy=policy, now=stamp, error=error
            )
            cur.execute(
                "UPDATE deliveries SET state=?, next_attempt_at=?, last_error=?, "
                "lease_owner=NULL, lease_until=NULL, updated_at=?, latency_ms=0 "
                "WHERE delivery_id=?",
                (state.value, next_at, message, stamp, delivery_id),
            )
            self._log_attempt(cur, delivery_id, DeliveryAttempt(
                attempt=current.attempts, at=stamp, ok=False, status=str(status),
                error=message,
                note="failed" if state is DeliveryState.FAILED else "dead_letter",
            ))
            return self._load(cur, delivery_id)

    def mark_dead_letter(self, delivery_id: str, error: str, *,
                         now: float | None = None, status: str = "") -> Delivery | None:
        stamp = now_or(now)
        message = (error or "").strip() or "unknown error"
        with self._tx() as cur:
            current = self._load(cur, delivery_id)
            if current is None:
                return None
            cur.execute(
                "UPDATE deliveries SET state='dead_letter', last_error=?, lease_owner=NULL, "
                "lease_until=NULL, updated_at=? WHERE delivery_id=?",
                (message, stamp, delivery_id),
            )
            self._log_attempt(cur, delivery_id, DeliveryAttempt(
                attempt=current.attempts, at=stamp, ok=False, status=str(status),
                error=message, note="dead_letter",
            ))
            return self._load(cur, delivery_id)

    # ---------------------------------------------------------------- 查询

    def get(self, delivery_id: str) -> Delivery | None:
        with self._tx(immediate=False) as cur:
            return self._load(cur, delivery_id)

    def list_deliveries(self, *, state: DeliveryState | str | None = None,
                        channel_id: str | None = None,
                        limit: int = 100) -> list[Delivery]:
        clauses: list[str] = []
        params: list[Any] = []
        if state is not None:
            clauses.append("state = ?")
            params.append(DeliveryState.coerce(state).value)
        if channel_id is not None:
            clauses.append("channel_id = ?")
            params.append(channel_id)
        where = f"WHERE {' AND '.join(clauses)} " if clauses else ""
        with self._tx(immediate=False) as cur:
            rows = cur.execute(
                f"SELECT * FROM deliveries {where}ORDER BY created_at, delivery_id LIMIT ?",
                (*params, max(0, int(limit))),
            ).fetchall()
            return [self._row_to_delivery(row, self._attempts_with(cur, row["delivery_id"]))
                    for row in rows]

    def attempts(self, delivery_id: str) -> list[DeliveryAttempt]:
        with self._tx(immediate=False) as cur:
            return self._attempts_with(cur, delivery_id)

    def record_audit(self, entry: Mapping[str, Any]) -> None:
        with self._tx() as cur:
            cur.execute(
                "INSERT INTO audit(at, action, result, delivery_id, channel_id, channel_kind, "
                "event_id, event_kind, latency_ms, error, attempt, detail) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (float(entry.get("at") or 0.0), str(entry.get("action") or ""),
                 str(entry.get("result") or ""), str(entry.get("delivery_id") or ""),
                 str(entry.get("channel_id") or ""), str(entry.get("channel_kind") or ""),
                 str(entry.get("event_id") or ""), str(entry.get("event_kind") or ""),
                 float(entry.get("latency_ms") or 0.0), str(entry.get("error") or ""),
                 int(entry.get("attempt") or 0), str(entry.get("detail") or "")),
            )

    def audit_log(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._tx(immediate=False) as cur:
            rows = cur.execute(
                "SELECT at, action, result, delivery_id, channel_id, channel_kind, event_id, "
                "event_kind, latency_ms, error, attempt, detail FROM audit "
                "ORDER BY at DESC, id DESC LIMIT ?",
                (max(0, int(limit)),),
            ).fetchall()
        return [dict(row) for row in rows]

    def stats(self) -> dict[str, int]:
        with self._tx(immediate=False) as cur:
            counts = {state.value: 0 for state in DeliveryState}
            for row in cur.execute("SELECT state, COUNT(*) AS n FROM deliveries GROUP BY state"):
                counts[str(row["state"])] = int(row["n"])
            counts["total"] = int(cur.execute(
                "SELECT COUNT(*) AS n FROM deliveries").fetchone()["n"])
            counts["attempts"] = int(cur.execute(
                "SELECT COUNT(*) AS n FROM attempts").fetchone()["n"])
            counts["audit"] = int(cur.execute(
                "SELECT COUNT(*) AS n FROM audit").fetchone()["n"])
            counts["events"] = int(cur.execute(
                "SELECT COUNT(*) AS n FROM events").fetchone()["n"])
        return counts

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except sqlite3.Error:  # pragma: no cover
                pass


def open_store(path: str | None = None) -> DeliveryStore:
    """按路径开 store：``None`` / ":memory:" → 内存版，否则 SQLite。"""
    if not path or path == ":memory:":
        return MemoryDeliveryStore()
    return SQLiteDeliveryStore(path)


__all__ = [
    "DeliveryStore",
    "MemoryDeliveryStore",
    "SQLiteDeliveryStore",
    "open_store",
    "audit_entry",
    "now_or",
    "plan_failure",
]
