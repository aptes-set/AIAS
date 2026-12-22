"""S8-07（ARTEX A1 组）：统一 tick 调度器。

ARTEX 的 ``server/scheduler.go`` 是一个 **5 秒一次的 tick 循环**：每轮
``reconcileConcurrency()`` + ``step()``，``step()`` 里按固定顺序 fire 各类触发器，
并且把"已经触发过谁"落进 ``sched_state``（watermark / fired 集合）——重启不会把历史
事件重放一遍。AIAS 的 worker 本来就是一 tick 一轮（``RuntimeWorker.tick``），差的
只是"这一 tick 到底该派谁"这件事没有统一入口：顺序由后端返回顺序决定、租约、
预算、空转、心跳各自散落。

本模块把这一层补齐，四件事：

1. **统一挑任务**（``pick_task``）：优先级（越大越先）+ 可用租约 + 未超预算，
   过滤条件全部给原因码；排序**确定性**（同分按 task_id），同一份输入永远同一个顺序。
2. **一次 tick 的入口**（``dispatch_next``）：pick → 抢租约 → 交给执行回调 → 记账。
   没有可跑任务时返回 ``outcome=empty`` 的空结果，**不抛异常**（tick 循环不能被
   "今天没活"打断）。
3. **状态持久化**（``DispatchStateStore``：内存 + SQLite 双实现，语义逐点一致）：
   记录 ``running/done/failed`` + 派发租约 ``lease_until``。"已派发"不是永久的
   ——派发租约还活着时拒绝再次派发（跨重启也一样），租约到期/被判 stale 后自动
   可再派发。这就是 ARTEX watermark 在本场景的等价物：**不重放，但也不饿死**。
4. **存储错误分类 + 空转判定 + 心跳**：唯一约束冲突 / 外键冲突 / 锁竞争 / 序列化
   失败算**可重试**（多半是并发竞态，退避再来一次就好）；约束非法值 / 表或列不存在 /
   权限不足 / 未知异常算**不可重试**（再重试只会把毒消息投无限次）。
   连续 k 次没有进展 → 标记 stagnation 并交给超时链（``TimeoutChain.note_stagnation``）。

时钟、等待、租约、执行体全部可注入：单测不 sleep 真实时间，也不 mock 被测对象。
"""
from __future__ import annotations

import asyncio
import logging
import os
import sqlite3
import threading
import time
from abc import ABC, abstractmethod
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Iterable, Iterator, Mapping, Optional

from reference.legacy_runtime.engine_timeout import (
    CREATED_AT_KEYS,
    DeadlineConfig,
    ReasonCode,
    TaskDeadline,
    TimeoutChain,
    VerdictEvidence,
    WatchdogReport,
    _maybe_await,
    open_terminal_store,
    parse_timestamp,
    task_id_of,
)
from app.runtime.intent_lease import InMemoryLeaseStore, IntentLease

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------- 环境变量
ENV_ENGINE_TICK = "AIAS_ENGINE_TICK"                       # 0/off → 完全回退旧行为
ENV_DISPATCH_STATE_DB = "AIAS_DISPATCH_STATE_DB"           # 空 → 内存；给路径 → SQLite
ENV_HEARTBEAT_SEC = "AIAS_DISPATCH_HEARTBEAT_SEC"
ENV_STAGNATION_K = "AIAS_DISPATCH_STAGNATION_K"
ENV_MAX_RETRY = "AIAS_DISPATCH_MAX_RETRY"
ENV_RETRY_BACKOFF_SEC = "AIAS_DISPATCH_RETRY_BACKOFF_SEC"
ENV_DISPATCH_LEASE_SEC = "AIAS_DISPATCH_LEASE_SEC"

DISPATCH_LEASE_PREFIX = "runtime:dispatch:"
DEFAULT_HEARTBEAT_SEC = 30.0
DEFAULT_STAGNATION_K = 3
DEFAULT_MAX_RETRY = 3
DEFAULT_RETRY_BACKOFF_SEC = 2.0
DEFAULT_DISPATCH_LEASE_SEC = 60.0
DEFAULT_MAX_PER_TICK = 1
FALSE_WORDS = ("0", "", "false", "off", "no")

# 只有这两个状态可以被派发（waiting_* 是等人，终态是结束）。
RUNNABLE_STATES = ("planning", "running")
# 人工接管类任务永远不自动派发（与 worker 的 `mode == "login"` 跳过一致）。
HUMAN_HANDOFF_MODES = ("login",)
PROGRESS_STAMP_KEYS = ("updatedAt", "updated_at", "lastActiveAt", "last_active_at")


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return bool(default)
    return str(raw).strip().lower() not in FALSE_WORDS


def _env_float(name: str, default: float, *, minimum: float = 0.0) -> float:
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return float(default)
    try:
        value = float(str(raw).strip())
    except (TypeError, ValueError):
        logger.warning("%s=%r is not a number, fall back to %s", name, raw, default)
        return float(default)
    return value if value >= minimum else float(default)


def _env_int(name: str, default: int, *, minimum: int = 0) -> int:
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return int(default)
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        logger.warning("%s=%r is not an integer, fall back to %s", name, raw, default)
        return int(default)
    return value if value >= minimum else int(default)


def _checked_float(value: Any, name: str, minimum: float = 0.0,
                   maximum: float = 366 * 24 * 3600.0) -> float:
    if isinstance(value, bool):
        raise TypeError(f"{name} must be a number, got bool")
    try:
        out = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a number, got {value!r}") from exc
    if out != out:
        raise ValueError(f"{name} must be a number, got NaN")
    if out < minimum or out > maximum:
        raise ValueError(f"{name} must be within [{minimum}, {maximum}], got {out}")
    return out


def _checked_int(value: Any, name: str, low: int, high: int) -> int:
    if isinstance(value, bool):
        raise TypeError(f"{name} must be an int, got bool")
    try:
        out = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be an int, got {value!r}") from exc
    if out < low or out > high:
        raise ValueError(f"{name} must be within [{low}, {high}], got {out}")
    return out


# ---------------------------------------------------------------- 枚举


class DispatchOutcome(str, Enum):
    """一次 ``dispatch_next`` 的结局（空结果也是正常结局，不是异常）。"""

    DISPATCHED = "dispatched"      # 真的派出去并执行成功
    EMPTY = "empty"                # 没有可跑任务（正常空闲）
    SKIPPED = "skipped"            # 选中了但存储说"已经派过/退避中"
    LEASE_LOST = "lease_lost"      # 两个 owner 抢同一任务，这个没抢到
    RETRY = "retry"                # 执行失败但可重试，已退避
    FAILED = "failed"              # 执行失败且不可重试（或重试耗尽）


class DispatchRecordState(str, Enum):
    """派发记录状态：``running`` 带租约，``done``/``failed`` 之后立即可再派。"""

    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    ABANDONED = "abandoned"


class StoreErrorClass(str, Enum):
    RETRYABLE = "retryable"
    NON_RETRYABLE = "non_retryable"


# ---------------------------------------------------------------- 配置


@dataclass
class DispatchConfig:
    """统一 tick 调度器的参数（默认值保证"没配置"≈ 现状）。

    - ``enabled``：``AIAS_ENGINE_TICK=0`` 时 worker 完全不经过本模块。
    - ``heartbeat_sec``：心跳节拍；超过就是 stale（巡检/报告用它判"调度器还活着吗"）。
    - ``stagnation_k``：连续 k 次无进展 → 标记 stagnation 并交给超时链。
    - ``max_retry``/``retry_backoff_sec``：可重试错误的重试次数与退避。
    - ``dispatch_lease_ttl``：派发租约时长（跨重启时这段时间内不重复派发）。
    - ``max_per_tick``：一次 tick 最多派几个。
    - ``state_db``：空 → 内存实现；给路径 → SQLite（跨重启保留"已派发"）。
    """

    enabled: bool = True
    heartbeat_sec: float = DEFAULT_HEARTBEAT_SEC
    stagnation_k: int = DEFAULT_STAGNATION_K
    max_retry: int = DEFAULT_MAX_RETRY
    retry_backoff_sec: float = DEFAULT_RETRY_BACKOFF_SEC
    dispatch_lease_ttl: float = DEFAULT_DISPATCH_LEASE_SEC
    max_per_tick: int = DEFAULT_MAX_PER_TICK
    state_db: str = ""

    def __post_init__(self) -> None:
        self.heartbeat_sec = _checked_float(self.heartbeat_sec, "heartbeat_sec", 0.0, 86400.0)
        self.stagnation_k = _checked_int(self.stagnation_k, "stagnation_k", 1, 1000)
        self.max_retry = _checked_int(self.max_retry, "max_retry", 0, 100)
        self.retry_backoff_sec = _checked_float(self.retry_backoff_sec,
                                                "retry_backoff_sec", 0.0, 86400.0)
        self.dispatch_lease_ttl = _checked_float(self.dispatch_lease_ttl,
                                                "dispatch_lease_ttl", 0.0, 86400.0)
        self.max_per_tick = _checked_int(self.max_per_tick, "max_per_tick", 1, 1000)
        self.state_db = str(self.state_db or "")

    @classmethod
    def from_env(cls, **overrides: Any) -> "DispatchConfig":
        base: dict[str, Any] = {
            "enabled": _env_bool(ENV_ENGINE_TICK, True),
            "heartbeat_sec": _env_float(ENV_HEARTBEAT_SEC, DEFAULT_HEARTBEAT_SEC),
            "stagnation_k": _env_int(ENV_STAGNATION_K, DEFAULT_STAGNATION_K, minimum=1),
            "max_retry": _env_int(ENV_MAX_RETRY, DEFAULT_MAX_RETRY),
            "retry_backoff_sec": _env_float(ENV_RETRY_BACKOFF_SEC, DEFAULT_RETRY_BACKOFF_SEC),
            "dispatch_lease_ttl": _env_float(ENV_DISPATCH_LEASE_SEC,
                                             DEFAULT_DISPATCH_LEASE_SEC),
            "state_db": (os.getenv(ENV_DISPATCH_STATE_DB, "") or "").strip(),
        }
        base.update(overrides)
        return cls(**base)

    def as_dict(self) -> dict[str, Any]:
        return {"enabled": self.enabled, "heartbeat_sec": self.heartbeat_sec,
                "stagnation_k": self.stagnation_k, "max_retry": self.max_retry,
                "retry_backoff_sec": self.retry_backoff_sec,
                "dispatch_lease_ttl": self.dispatch_lease_ttl,
                "max_per_tick": self.max_per_tick, "state_db": self.state_db}


# ---------------------------------------------------------------- 候选任务


@dataclass(frozen=True)
class DispatchCandidate:
    """一个"可被派发"的任务视图（纯数据；pick_task 只读它，不碰后端）。"""

    task_id: str
    priority: int = 0
    created_at: float = 0.0
    state: str = "running"
    mode: str = ""
    wall_clock_remaining: Optional[float] = None
    budget: Mapping[str, Any] = field(default_factory=dict)
    settling: bool = False
    payload: Mapping[str, Any] = field(default_factory=dict, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "task_id", str(self.task_id))
        object.__setattr__(self, "state", str(self.state or "running").strip().lower())
        object.__setattr__(self, "mode", str(self.mode or "").strip().lower())
        object.__setattr__(self, "priority", int(self.priority or 0))
        object.__setattr__(self, "created_at", float(self.created_at or 0.0))

    # ------------------------------------------------------------ 构造
    @classmethod
    def from_task(cls, task: Any, *, now: Optional[float] = None,
                  config: Optional[DispatchConfig] = None,
                  deadlines: Optional[Mapping[str, TaskDeadline]] = None) -> "DispatchCandidate":
        """任务视图 → 候选。认 ``taskId``/``priority``/``createdAt``/``timeoutSeconds``。"""
        tid = task_id_of(task)
        if not tid:
            raise ValueError(f"task has no id: {task!r}")
        data = task if isinstance(task, Mapping) else {}
        priority = 0
        for key in ("priority", "dispatchPriority", "dispatch_priority"):
            if data.get(key) not in (None, ""):
                try:
                    priority = int(data.get(key))
                    break
                except (TypeError, ValueError):
                    logger.warning("task %s priority %r unparsable, use 0", tid, data.get(key))
        created = 0.0
        for key in CREATED_AT_KEYS:
            parsed = parse_timestamp(data.get(key), default=None)
            if parsed is not None:
                created = parsed
                break
        clock_now = float(time.time() if now is None else now)
        remaining: Optional[float] = None
        stamped = (deadlines or {}).get(tid)
        if stamped is not None and stamped.active:
            remaining = stamped.remaining(clock_now)
        elif (data.get("timeoutSeconds") not in (None, "")
              or data.get("wallClockSec") not in (None, "")):
            derived = TaskDeadline.from_task(task, config=DeadlineConfig(), now=clock_now)
            if derived is not None and derived.active:
                remaining = derived.remaining(clock_now)
        budget = data.get("budget") if isinstance(data.get("budget"), Mapping) else {}
        return cls(task_id=tid, priority=priority, created_at=created,
                   state=str(data.get("state") or data.get("taskState") or "running"),
                   mode=str(data.get("mode") or ""),
                   wall_clock_remaining=remaining, budget=dict(budget or {}),
                   payload=dict(data))

    def budget_exhausted(self) -> str:
        """预算是否已烧穿；返回原因串（空串 = 还有额度）。"""
        for key, label in (("tokens_remaining", "tokens"), ("steps_remaining", "steps"),
                           ("seconds_remaining", "seconds")):
            raw = self.budget.get(key)
            if raw is None:
                continue
            try:
                if float(raw) <= 0:
                    return f"{label}_exhausted"
            except (TypeError, ValueError):
                logger.warning("task %s budget.%s=%r unparsable, ignore",
                               self.task_id, key, raw)
        return ""

    def as_dict(self) -> dict[str, Any]:
        return {"task_id": self.task_id, "priority": self.priority,
                "created_at": self.created_at, "state": self.state, "mode": self.mode,
                "wall_clock_remaining": self.wall_clock_remaining,
                "budget": dict(self.budget or {}), "settling": self.settling}


@dataclass(frozen=True)
class PickDecision:
    """``pick_task`` 的结论：选中的候选 + 为什么跳过其它 + 检查了几个。"""

    candidate: Optional[DispatchCandidate]
    examined: int
    skipped: tuple[tuple[str, str], ...] = ()
    reason: str = ""

    @property
    def task_id(self) -> str:
        return self.candidate.task_id if self.candidate is not None else ""

    @property
    def picked(self) -> bool:
        return self.candidate is not None

    def skipped_ids(self) -> tuple[str, ...]:
        return tuple(tid for tid, _ in self.skipped)

    def as_dict(self) -> dict[str, Any]:
        return {"task_id": self.task_id, "picked": self.picked, "examined": self.examined,
                "reason": self.reason,
                "skipped": [{"task_id": t, "reason": r} for t, r in self.skipped]}


@dataclass(frozen=True)
class DispatchResult:
    """``dispatch_next`` 的结论；``outcome=empty`` 也是成功返回（不抛）。"""

    dispatched: bool
    outcome: str
    task_id: str = ""
    reason: str = ""
    attempt: int = 0
    examined: int = 0
    picked_priority: int = 0

    def __bool__(self) -> bool:
        return bool(self.dispatched)

    def as_dict(self) -> dict[str, Any]:
        return {"dispatched": self.dispatched, "outcome": self.outcome,
                "task_id": self.task_id, "reason": self.reason,
                "attempt": self.attempt, "examined": self.examined,
                "picked_priority": self.picked_priority}


# ---------------------------------------------------------------- 存储错误分类


@dataclass(frozen=True)
class StoreErrorVerdict:
    """一次存储错误的分类结论：类别 + 细码 + 明细 + 是否可重试。"""

    cls: str
    code: str
    detail: str = ""

    @property
    def retryable(self) -> bool:
        return self.cls == StoreErrorClass.RETRYABLE.value

    def as_dict(self) -> dict[str, Any]:
        return {"class": self.cls, "code": self.code, "detail": self.detail,
                "retryable": self.retryable}


# 唯一冲突 / 外键冲突为什么算可重试：它们几乎总是"另一个 writer 已经写了"（幂等）或
# "父行还没提交"（顺序）。重试一次就自洽；当成不可重试会把正常并发判成故障。
RETRYABLE_SQLSTATE = {
    "23505": "unique_violation",
    "23503": "foreign_key_violation",
    "40001": "serialization_failure",
    "40P01": "deadlock_detected",
    "08000": "connection_exception",
    "08003": "connection_does_not_exist",
    "08006": "connection_failure",
    "57P01": "admin_shutdown",
    "55P03": "lock_not_available",
    "53300": "too_many_connections",
}
# 这些是"你写错了"：再重试一万次也一样，必须让人看见。
NON_RETRYABLE_SQLSTATE = {
    "23502": "not_null_violation",
    "23514": "check_violation",
    "42P01": "undefined_table",
    "42703": "undefined_column",
    "42601": "syntax_error",
    "42501": "insufficient_privilege",
    "22P02": "invalid_text_representation",
}

_SQLITE_RETRYABLE = (
    ("unique constraint failed", "unique_violation"),
    ("foreign key constraint failed", "foreign_key_violation"),
    ("database is locked", "lock_contention"),
    ("database table is locked", "lock_contention"),
    ("database is busy", "lock_contention"),
    ("disk i/o error", "io_error"),
)
_SQLITE_NON_RETRYABLE = (
    ("not null constraint failed", "not_null_violation"),
    ("check constraint failed", "check_violation"),
    ("no such table", "undefined_table"),
    ("no such column", "undefined_column"),
    ("syntax error", "syntax_error"),
    ("readonly database", "insufficient_privilege"),
)


def _sqlstate_of(exc: BaseException) -> str:
    """psycopg/asyncpg 的 sqlstate 放哪儿的都有，这里把常见位置都试一遍。"""
    for attr in ("pgcode", "sqlstate", "sql_state"):
        raw = getattr(exc, attr, None)
        if isinstance(raw, str) and raw.strip():
            return raw.strip().upper()
    args = getattr(exc, "args", ())
    if args and isinstance(args[0], str) and len(args[0]) == 5 and args[0].isalnum():
        return args[0].upper()
    return ""


def classify_store_error(exc: BaseException) -> StoreErrorVerdict:
    """存储/PG 错误 → (可重试?, 细码, 明细)。分类是**策略**，不是日志措辞：

    - 可重试：唯一冲突、外键冲突、锁竞争、序列化失败/死锁、连接类异常、超时；
    - 不可重试：NOT NULL/CHECK 违反、表/列不存在、语法错、权限不足；
    - 未知错误一律不可重试（fail-closed）：宁可让人看见，也不要无限重投毒消息。
    """
    if exc is None:  # pragma: no cover - 防御
        return StoreErrorVerdict(StoreErrorClass.NON_RETRYABLE.value, "unknown", "no exception")
    detail = f"{type(exc).__name__}: {exc}"[:300]
    state = _sqlstate_of(exc)
    if state in RETRYABLE_SQLSTATE:
        return StoreErrorVerdict(StoreErrorClass.RETRYABLE.value,
                                 RETRYABLE_SQLSTATE[state], detail)
    if state in NON_RETRYABLE_SQLSTATE:
        return StoreErrorVerdict(StoreErrorClass.NON_RETRYABLE.value,
                                 NON_RETRYABLE_SQLSTATE[state], detail)
    text = str(exc or "").lower()
    for needle, code in _SQLITE_RETRYABLE:
        if needle in text:
            return StoreErrorVerdict(StoreErrorClass.RETRYABLE.value, code, detail)
    for needle, code in _SQLITE_NON_RETRYABLE:
        if needle in text:
            return StoreErrorVerdict(StoreErrorClass.NON_RETRYABLE.value, code, detail)
    if isinstance(exc, sqlite3.IntegrityError) and "constraint" in text:
        # 没命中具体措辞的完整性错误：保守当成不可重试（数据本身不自洽）
        return StoreErrorVerdict(StoreErrorClass.NON_RETRYABLE.value,
                                 "integrity_error", detail)
    if isinstance(exc, (TimeoutError, asyncio.TimeoutError, ConnectionError)):
        return StoreErrorVerdict(StoreErrorClass.RETRYABLE.value, "transport", detail)
    if isinstance(exc, sqlite3.OperationalError):
        return StoreErrorVerdict(StoreErrorClass.RETRYABLE.value, "operational", detail)
    return StoreErrorVerdict(StoreErrorClass.NON_RETRYABLE.value, "unknown", detail)


def is_retryable_store_error(exc: BaseException) -> bool:
    return classify_store_error(exc).retryable


# ---------------------------------------------------------------- 派发状态存储


@dataclass(frozen=True)
class DispatchRecord:
    """一条派发记录：谁在跑、第几次、租约到什么时候、失败原因。"""

    task_id: str
    state: str = DispatchRecordState.PENDING.value
    attempts: int = 0
    holder: str = ""
    updated_at: float = 0.0
    lease_until: float = 0.0
    not_before: float = 0.0
    reason: str = ""

    @property
    def running(self) -> bool:
        return self.state == DispatchRecordState.RUNNING.value

    def live(self, now: float) -> bool:
        """租约还活着 = 这段时间里不许再派发同一个任务（含跨重启）。"""
        return self.running and float(self.lease_until) > float(now)

    def as_dict(self) -> dict[str, Any]:
        return {"task_id": self.task_id, "state": self.state, "attempts": self.attempts,
                "holder": self.holder, "updated_at": self.updated_at,
                "lease_until": self.lease_until, "not_before": self.not_before,
                "reason": self.reason}


class DispatchStateStore(ABC):
    """派发状态的持久化契约。两个实现必须逐点一致（测试用同一套参数化跑两边）。"""

    @abstractmethod
    def claim_dispatch(self, task_id: str, *, holder: str, at: float,
                       lease_seconds: float = 0.0) -> Optional[DispatchRecord]:
        """抢一个派发位；返回 None = 已被派发/租约还活着/还在退避。"""

    @abstractmethod
    def mark_done(self, task_id: str, *, at: float, reason: str = "") -> DispatchRecord:
        ...

    @abstractmethod
    def mark_failed(self, task_id: str, *, at: float, reason: str,
                    retry_at: float = 0.0, abandoned: bool = False) -> DispatchRecord:
        ...

    @abstractmethod
    def get(self, task_id: str) -> Optional[DispatchRecord]:
        ...

    @abstractmethod
    def records(self) -> dict[str, DispatchRecord]:
        ...

    def dispatched_ids(self) -> tuple[str, ...]:
        """已派发集合（落盘的那份）：重启后据此判断"谁已经派过"。"""
        return tuple(sorted(self.records()))

    def reset_stale(self, *, now: float, stale_after: float = 0.0) -> tuple[str, ...]:
        """把"租约早该过期/进程已死"的 running 记录放回可派发（自愈入口）。

        没有这一步，一次崩溃留下的 running 记录就会让该任务永远不再被派发。
        """
        cleared: list[str] = []
        for tid, record in self.records().items():
            if not record.running:
                continue
            if float(record.lease_until) + float(stale_after) <= float(now):
                self.mark_failed(tid, at=now, reason="stale_dispatch_reclaimed")
                cleared.append(tid)
        return tuple(cleared)

    def close(self) -> None:  # pragma: no cover - 内存版无需清理
        return None


class MemoryDispatchStateStore(DispatchStateStore):
    """进程内实现（单测 / 无 SQLite 时）。语义与 SQLite 版逐点一致。"""

    def __init__(self) -> None:
        self._records: dict[str, DispatchRecord] = {}
        self._lock = threading.RLock()

    def claim_dispatch(self, task_id: str, *, holder: str, at: float,
                       lease_seconds: float = 0.0) -> Optional[DispatchRecord]:
        tid = str(task_id)
        at = float(at)
        with self._lock:
            current = self._records.get(tid)
            if current is not None and current.live(at):
                return None
            if current is not None and float(current.not_before) > at:
                return None
            record = DispatchRecord(tid, DispatchRecordState.RUNNING.value,
                                    (current.attempts if current else 0) + 1,
                                    str(holder), at, at + float(lease_seconds), 0.0, "")
            self._records[tid] = record
            return record

    def mark_done(self, task_id: str, *, at: float, reason: str = "") -> DispatchRecord:
        tid = str(task_id)
        with self._lock:
            current = self._records.get(tid)
            record = DispatchRecord(tid, DispatchRecordState.DONE.value,
                                    current.attempts if current else 0,
                                    current.holder if current else "", float(at), 0.0, 0.0,
                                    str(reason))
            self._records[tid] = record
            return record

    def mark_failed(self, task_id: str, *, at: float, reason: str,
                    retry_at: float = 0.0, abandoned: bool = False) -> DispatchRecord:
        tid = str(task_id)
        with self._lock:
            current = self._records.get(tid)
            state = (DispatchRecordState.ABANDONED.value if abandoned
                     else DispatchRecordState.FAILED.value)
            record = DispatchRecord(tid, state, current.attempts if current else 0,
                                    current.holder if current else "", float(at), 0.0,
                                    float(retry_at), str(reason)[:300])
            self._records[tid] = record
            return record

    def get(self, task_id: str) -> Optional[DispatchRecord]:
        with self._lock:
            return self._records.get(str(task_id))

    def records(self) -> dict[str, DispatchRecord]:
        with self._lock:
            return dict(self._records)


_SQLITE_DDL = """
CREATE TABLE IF NOT EXISTS dispatch_state (
    task_id     TEXT PRIMARY KEY,
    state       TEXT NOT NULL,
    attempts    INTEGER NOT NULL DEFAULT 0,
    holder      TEXT NOT NULL DEFAULT '',
    updated_at  REAL NOT NULL DEFAULT 0,
    lease_until REAL NOT NULL DEFAULT 0,
    not_before  REAL NOT NULL DEFAULT 0,
    reason      TEXT NOT NULL DEFAULT ''
);
"""


class SQLiteDispatchStateStore(DispatchStateStore):
    """SQLite 实现：``BEGIN IMMEDIATE`` 把"读-裁决-写"关进一个临界区。

    为什么必须 IMMEDIATE：DEFERRED 事务在读到"没有记录"时不加写锁，两个进程就会
    同时判定"可以派发"然后各写一条 —— 等于派发两次。IMMEDIATE 一开始就拿写锁。
    """

    def __init__(self, path: str = ":memory:", *, timeout: float = 10.0) -> None:
        self.path = str(path or ":memory:")
        if self.path != ":memory:":
            directory = os.path.dirname(os.path.abspath(self.path))
            if directory:
                os.makedirs(directory, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, timeout=timeout, check_same_thread=False,
                                     isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.execute("PRAGMA busy_timeout=5000")
        self._conn.executescript(_SQLITE_DDL)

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
    def _row(row: Any) -> DispatchRecord:
        return DispatchRecord(str(row["task_id"]), str(row["state"]), int(row["attempts"]),
                              str(row["holder"]), float(row["updated_at"]),
                              float(row["lease_until"]), float(row["not_before"]),
                              str(row["reason"]))

    def _load(self, cur: sqlite3.Cursor, task_id: str) -> Optional[DispatchRecord]:
        row = cur.execute("SELECT * FROM dispatch_state WHERE task_id = ?",
                          (str(task_id),)).fetchone()
        return self._row(row) if row is not None else None

    def _write(self, cur: sqlite3.Cursor, record: DispatchRecord) -> None:
        cur.execute(
            "INSERT INTO dispatch_state(task_id, state, attempts, holder, updated_at, "
            "lease_until, not_before, reason) VALUES (?,?,?,?,?,?,?,?) "
            "ON CONFLICT(task_id) DO UPDATE SET state=excluded.state, "
            "attempts=excluded.attempts, holder=excluded.holder, "
            "updated_at=excluded.updated_at, lease_until=excluded.lease_until, "
            "not_before=excluded.not_before, reason=excluded.reason",
            (record.task_id, record.state, record.attempts, record.holder,
             record.updated_at, record.lease_until, record.not_before, record.reason))

    def claim_dispatch(self, task_id: str, *, holder: str, at: float,
                       lease_seconds: float = 0.0) -> Optional[DispatchRecord]:
        tid = str(task_id)
        at = float(at)
        with self._tx() as cur:
            current = self._load(cur, tid)
            if current is not None and current.live(at):
                return None
            if current is not None and float(current.not_before) > at:
                return None
            record = DispatchRecord(tid, DispatchRecordState.RUNNING.value,
                                    (current.attempts if current else 0) + 1, str(holder), at,
                                    at + float(lease_seconds), 0.0, "")
            self._write(cur, record)
            return record

    def mark_done(self, task_id: str, *, at: float, reason: str = "") -> DispatchRecord:
        tid = str(task_id)
        with self._tx() as cur:
            current = self._load(cur, tid)
            record = DispatchRecord(tid, DispatchRecordState.DONE.value,
                                    current.attempts if current else 0,
                                    current.holder if current else "", float(at), 0.0, 0.0,
                                    str(reason))
            self._write(cur, record)
            return record

    def mark_failed(self, task_id: str, *, at: float, reason: str,
                    retry_at: float = 0.0, abandoned: bool = False) -> DispatchRecord:
        tid = str(task_id)
        with self._tx() as cur:
            current = self._load(cur, tid)
            state = (DispatchRecordState.ABANDONED.value if abandoned
                     else DispatchRecordState.FAILED.value)
            record = DispatchRecord(tid, state, current.attempts if current else 0,
                                    current.holder if current else "", float(at), 0.0,
                                    float(retry_at), str(reason)[:300])
            self._write(cur, record)
            return record

    def get(self, task_id: str) -> Optional[DispatchRecord]:
        with self._tx(immediate=False) as cur:
            return self._load(cur, str(task_id))

    def records(self) -> dict[str, DispatchRecord]:
        with self._tx(immediate=False) as cur:
            rows = cur.execute("SELECT * FROM dispatch_state").fetchall()
        return {str(row["task_id"]): self._row(row) for row in rows}

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except sqlite3.Error:  # pragma: no cover - 已关闭
                pass


def open_dispatch_store(path: Optional[str] = None) -> DispatchStateStore:
    """``AIAS_DISPATCH_STATE_DB`` 为空 → 内存；给了路径 → SQLite（跨重启保留状态）。"""
    target = (path if path is not None else os.getenv(ENV_DISPATCH_STATE_DB, "")) or ""
    target = str(target).strip()
    if not target:
        return MemoryDispatchStateStore()
    logger.info("dispatch scheduler: state -> sqlite %s", target)
    return SQLiteDispatchStateStore(target)


# ---------------------------------------------------------------- 挑选


def _as_candidate(item: Any, *, now: Optional[float],
                  config: Optional[DispatchConfig],
                  deadlines: Optional[Mapping[str, TaskDeadline]]) -> DispatchCandidate:
    if isinstance(item, DispatchCandidate):
        return item
    return DispatchCandidate.from_task(item, now=now, config=config, deadlines=deadlines)


def _as_id_set(value: Any) -> set[str]:
    if value is None:
        return set()
    if isinstance(value, Mapping):
        return {str(k) for k in value}
    return {str(v) for v in value}


def pick_task(
    candidates: Iterable[Any], *,
    now: Optional[float] = None,
    busy: Iterable[str] = (),
    settling: Iterable[str] = (),
    leased: Optional[Mapping[str, Any]] = None,
    store: Optional[DispatchStateStore] = None,
    config: Optional[DispatchConfig] = None,
    deadlines: Optional[Mapping[str, TaskDeadline]] = None,
) -> PickDecision:
    """按**优先级 + 可用租约 + 未超预算**挑下一个可执行任务（确定性排序）。

    过滤顺序固定，因此"为什么没派它"永远有同一个答案：

    1. ``not_runnable``：状态不在 ``planning/running``（waiting_*/终态）；
    2. ``human_handoff``：``mode=login``（人工接管，与 worker 的跳过一致）；
    3. ``busy``：本进程正在跑这个任务（``worker.active``）；
    4. ``settling``：正在收尾（不再下发新 intent）；
    5. ``lease_held``：租约在别人手里；
    6. ``dispatch_in_flight``：落盘记录显示租约还活着（跨重启的"已派发"）；
    7. ``retry_backoff``：上次失败还在退避窗口内；
    8. ``wall_clock_exhausted``：墙钟预算已耗尽（该交给超时链，不是重新派发）；
    9. ``<dim>_exhausted``：token/步数/秒数预算烧穿。

    排序键 ``(-priority, created_at, task_id)``：优先级大的先跑；同优先级先来先跑；
    同一时刻来的按 id —— **同一份输入永远同一个顺序**（tick 可复现）。
    """
    at = float(time.time() if now is None else now)
    cfg = config or DispatchConfig()
    busy_ids = _as_id_set(busy)
    settling_ids = _as_id_set(settling)
    leased_ids = _as_id_set(leased)
    ordered = sorted(
        (_as_candidate(item, now=at, config=cfg, deadlines=deadlines) for item in candidates),
        key=lambda c: (-int(c.priority), float(c.created_at), str(c.task_id)),
    )
    skipped: list[tuple[str, str]] = []
    for candidate in ordered:
        if candidate.state not in RUNNABLE_STATES:
            skipped.append((candidate.task_id, "not_runnable"))
            continue
        if candidate.mode in HUMAN_HANDOFF_MODES:
            skipped.append((candidate.task_id, "human_handoff"))
            continue
        if candidate.task_id in busy_ids:
            skipped.append((candidate.task_id, "busy"))
            continue
        if candidate.settling or candidate.task_id in settling_ids:
            skipped.append((candidate.task_id, "settling"))
            continue
        if candidate.task_id in leased_ids:
            skipped.append((candidate.task_id, "lease_held"))
            continue
        if store is not None:
            record = store.get(candidate.task_id)
            if record is not None and record.live(at):
                skipped.append((candidate.task_id, "dispatch_in_flight"))
                continue
            if record is not None and float(record.not_before) > at:
                skipped.append((candidate.task_id, "retry_backoff"))
                continue
        if candidate.wall_clock_remaining is not None and candidate.wall_clock_remaining <= 0:
            skipped.append((candidate.task_id, "wall_clock_exhausted"))
            continue
        exhausted = candidate.budget_exhausted()
        if exhausted:
            skipped.append((candidate.task_id, exhausted))
            continue
        return PickDecision(candidate, examined=len(ordered), skipped=tuple(skipped),
                            reason="picked")
    return PickDecision(None, examined=len(ordered), skipped=tuple(skipped),
                        reason="no_candidate" if not ordered else "all_skipped")


# ---------------------------------------------------------------- 派发


def dispatch_lease_key(task_id: Any) -> str:
    """派发级租约键：``runtime:dispatch:<task>``（与 intent 租约是两个命名空间）。"""
    text = str(task_id or "").strip()
    if not text:
        raise ValueError("task_id must be non-empty")
    return f"{DISPATCH_LEASE_PREFIX}{text}"


async def dispatch_next(
    candidates: Iterable[Any], *,
    execute: Callable[[DispatchCandidate], Any],
    lease: Any = None,
    store: Optional[DispatchStateStore] = None,
    config: Optional[DispatchConfig] = None,
    clock: Callable[[], float] = time.time,
    holder: str = "",
    busy: Iterable[str] = (),
    settling: Iterable[str] = (),
    leased: Optional[Mapping[str, Any]] = None,
    deadlines: Optional[Mapping[str, TaskDeadline]] = None,
    sleeper: Optional[Callable[[float], Any]] = None,
    on_event: Optional[Callable[[dict[str, Any]], None]] = None,
) -> DispatchResult:
    """**一次 tick 的入口**：pick → 抢租约 → 交给执行回调 → 记账。

    没有可跑任务时返回 ``DispatchResult(dispatched=False, outcome="empty")``，
    **不抛异常**：tick 循环"今天没活"是正常状态，不是故障。

    两个 owner 抢同一任务时：租约 CAS 只有一方拿到，输的一方拿
    ``outcome="lease_lost"`` 直接返回（不重试、不自旋，与 ARTEX 的 skip 语义一致）。
    """
    cfg = config or DispatchConfig()
    at = float(clock())

    def emit(kind: str, **detail: Any) -> None:
        payload = {"kind": kind, "at": at, "holder": holder}
        payload.update(detail)
        if on_event is not None:
            try:
                on_event(payload)
            except Exception as exc:  # noqa: BLE001 事件消费者炸了不影响派发
                logger.warning("dispatch event consumer failed: %s", exc)

    decision = pick_task(candidates, now=at, busy=busy, settling=settling, leased=leased,
                         store=store, config=cfg, deadlines=deadlines)
    if not decision.picked:
        emit("no_candidate", examined=decision.examined, reason=decision.reason,
             skipped=[{"task_id": t, "reason": r} for t, r in decision.skipped])
        return DispatchResult(False, DispatchOutcome.EMPTY.value, reason=decision.reason,
                              examined=decision.examined)
    candidate = decision.candidate
    assert candidate is not None  # 前面已判 picked
    tid = candidate.task_id

    # ① 落盘抢派发位（跨重启不重复派发；可重试的存储错误在这里退避重试）
    record: Optional[DispatchRecord] = None
    if store is not None:
        attempt = 0
        while True:
            try:
                record = store.claim_dispatch(tid, holder=holder, at=at,
                                              lease_seconds=cfg.dispatch_lease_ttl)
                break
            except Exception as exc:  # noqa: BLE001 分类后决定重试还是放弃
                verdict = classify_store_error(exc)
                emit("store_error", task_id=tid, attempt=attempt, **verdict.as_dict())
                if not verdict.retryable or attempt >= cfg.max_retry:
                    logger.warning("dispatch %s store claim failed (%s): %s",
                                   tid, verdict.code, exc)
                    return DispatchResult(False, DispatchOutcome.FAILED.value, task_id=tid,
                                          reason=f"store_error:{verdict.code}",
                                          attempt=attempt, examined=decision.examined)
                attempt += 1
                await _sleep_backoff(cfg.retry_backoff_sec * attempt, sleeper)
        if record is None:
            emit("skip_dispatched", task_id=tid)
            return DispatchResult(False, DispatchOutcome.SKIPPED.value, task_id=tid,
                                  reason="already_dispatched", examined=decision.examined)

    # ② 抢派发租约（两个 owner 只有一个拿到）
    if lease is not None:
        try:
            claim = await _maybe_await(
                lease.acquire_lease(dispatch_lease_key(tid), holder,
                                    ttl=cfg.dispatch_lease_ttl))
        except Exception as exc:  # noqa: BLE001 租约故障 fail-open（与 worker 一致）
            logger.warning("dispatch lease for %s failed, fail-open: %s", tid, exc)
            claim = None
        granted = bool(getattr(claim, "granted", claim)) if claim is not None else True
        if not granted:
            if store is not None:
                store.mark_failed(tid, at=at, reason="lease_held")
            emit("lease_lost", task_id=tid,
                 previous=str(getattr(claim, "previous_holder", "") or ""))
            return DispatchResult(False, DispatchOutcome.LEASE_LOST.value, task_id=tid,
                                  reason="lease_held",
                                  attempt=int(record.attempts) if record else 0,
                                  examined=decision.examined)

    # ③ 交给执行回调（同步/异步都支持）+ 记账
    try:
        await _maybe_await(execute(candidate))
    except Exception as exc:  # noqa: BLE001 执行失败要分类，不能让 tick 炸掉
        verdict = classify_store_error(exc)
        attempts = int(record.attempts) if record else 1
        retry = verdict.retryable and attempts <= cfg.max_retry
        if store is not None:
            store.mark_failed(tid, at=at, reason=f"{verdict.code}: {exc}",
                              retry_at=at + (cfg.retry_backoff_sec * attempts if retry else 0.0),
                              abandoned=not retry)
        emit("execute_failed", task_id=tid, retryable=verdict.retryable,
             code=verdict.code, attempt=attempts, error=f"{type(exc).__name__}: {exc}"[:300])
        logger.warning("dispatch %s execute failed (%s, retry=%s): %s",
                       tid, verdict.code, retry, exc)
        return DispatchResult(False,
                              DispatchOutcome.RETRY.value if retry else DispatchOutcome.FAILED.value,
                              task_id=tid, reason=f"{verdict.code}: {exc}"[:300],
                              attempt=attempts, examined=decision.examined,
                              picked_priority=candidate.priority)
    if store is not None:
        store.mark_done(tid, at=at)
    emit("dispatched", task_id=tid, priority=candidate.priority,
         attempt=int(record.attempts) if record else 1, examined=decision.examined)
    return DispatchResult(True, DispatchOutcome.DISPATCHED.value, task_id=tid,
                          reason="dispatched", attempt=int(record.attempts) if record else 1,
                          examined=decision.examined, picked_priority=candidate.priority)


async def _sleep_backoff(seconds: float, sleeper: Optional[Callable[[float], Any]]) -> None:
    """退避等待：注入 sleeper 时完全走替身（单测不 sleep 真实时间）。"""
    span = max(0.0, float(seconds))
    if sleeper is not None:
        await _maybe_await(sleeper(span))
        return
    if span > 0:
        await asyncio.sleep(span)


# ---------------------------------------------------------------- 心跳/空转


@dataclass
class Heartbeat:
    """心跳节拍：调度器还活着吗？（巡检/报告读 ``age`` 与 ``stale``）"""

    interval: float = DEFAULT_HEARTBEAT_SEC
    started_at: float = 0.0
    last_beat: float = 0.0
    beats: int = 0

    def beat(self, now: float) -> bool:
        """打一拍；返回"这一拍是否需要打"（距上次不足 interval → False，不刷屏）。"""
        at = float(now)
        if not self.beats:
            # 第一拍：不能用 ``not self.last_beat`` 判"从没打过"——时钟从 0 起步时
            # last_beat 也是 0（falsy），会把"间隔内不刷拍"整条逻辑跳过。
            self.started_at = self.started_at or at
            self.last_beat = at
            self.beats = 1
            return True
        if at - float(self.last_beat) < float(self.interval):
            return False
        self.last_beat = at
        self.beats += 1
        return True

    def age(self, now: float) -> float:
        if not self.beats:
            return float("inf")
        return max(0.0, float(now) - float(self.last_beat))

    def stale(self, now: float) -> bool:
        return self.age(now) > float(self.interval)

    def as_dict(self, now: Optional[float] = None) -> dict[str, Any]:
        data = {"interval": self.interval, "started_at": self.started_at,
                "last_beat": self.last_beat, "beats": self.beats}
        if now is not None:
            data["age"] = self.age(now)
            data["stale"] = self.stale(now)
        return data


@dataclass
class StagnationState:
    """思考空转计数：连续 k 次没有进展 → stagnation（交给超时链，不自己终止）。"""

    task_id: str
    consecutive: int = 0
    triggers: int = 0
    last_progress_at: float = 0.0
    last_stamp: float = 0.0
    hint: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {"task_id": self.task_id, "consecutive": self.consecutive,
                "triggers": self.triggers, "last_progress_at": self.last_progress_at,
                "last_stamp": self.last_stamp, "hint": self.hint}


@dataclass
class DispatchStats:
    """结构化统计（全量计数，不给"看起来差不多"的结论）。"""

    name: str = "dispatch"
    enabled: bool = True
    ticks: int = 0
    dispatched: int = 0
    skipped: int = 0
    empty: int = 0
    lease_lost: int = 0
    failed: int = 0
    retried: int = 0
    retryable_errors: int = 0
    non_retryable_errors: int = 0
    stagnations: int = 0
    settled: int = 0
    events: int = 0
    heartbeat: dict[str, Any] = field(default_factory=dict)
    records: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {"name": self.name, "enabled": self.enabled, "ticks": self.ticks,
                "dispatched": self.dispatched, "skipped": self.skipped,
                "empty": self.empty, "lease_lost": self.lease_lost,
                "failed": self.failed, "retried": self.retried,
                "retryable_errors": self.retryable_errors,
                "non_retryable_errors": self.non_retryable_errors,
                "stagnations": self.stagnations, "settled": self.settled,
                "events": self.events, "heartbeat": dict(self.heartbeat),
                "records": self.records}


@dataclass(frozen=True)
class TickReport:
    """一次 ``TickScheduler.tick`` 的完整结论（心跳 + 派发 + 空转 + 收尾）。"""

    at: float
    heartbeat: dict[str, Any]
    dispatch: DispatchResult
    stagnations: tuple[dict[str, Any], ...] = ()
    timeouts: Optional[WatchdogReport] = None

    @property
    def settled_ids(self) -> tuple[str, ...]:
        return self.timeouts.settled_ids if self.timeouts is not None else ()

    def as_dict(self) -> dict[str, Any]:
        return {"at": self.at, "heartbeat": dict(self.heartbeat),
                "dispatch": self.dispatch.as_dict(),
                "stagnations": [dict(s) for s in self.stagnations],
                "timeouts": self.timeouts.as_dict() if self.timeouts is not None else None}


# ---------------------------------------------------------------- 调度器


class TickScheduler:
    """统一 tick 调度器：心跳 + 空转 + 派发 + （可选）超时扫描，全部可注入时钟。"""

    def __init__(self, *, config: Optional[DispatchConfig] = None, clock=None,
                 store: Optional[DispatchStateStore] = None, lease: Any = None,
                 timeout: Optional[TimeoutChain] = None, holder: str = "",
                 name: str = "dispatch", sleeper: Optional[Callable[[float], Any]] = None,
                 execute: Optional[Callable[[DispatchCandidate], Any]] = None,
                 escalate: Optional[Callable[[str, dict[str, Any]], Any]] = None,
                 event_limit: int = 2000) -> None:
        self.config = config or DispatchConfig()
        self.name = str(name or "dispatch")
        self._clock = clock or time.time
        self._store = store if store is not None else MemoryDispatchStateStore()
        self._lease = lease
        self.chain = timeout
        self.holder = str(holder or f"{self.name}:local")
        self._sleeper = sleeper
        self._execute = execute
        self._escalate = escalate
        self._events: deque[dict[str, Any]] = deque(maxlen=max(1, int(event_limit)))
        self._lock = threading.RLock()
        self.heartbeat_state = Heartbeat(interval=self.config.heartbeat_sec)
        self._stagnation: dict[str, StagnationState] = {}
        self._stats = DispatchStats(name=self.name, enabled=self.config.enabled)

    # ------------------------------------------------------------ 基础设施
    def now(self) -> float:
        return float(self._clock())

    @property
    def store(self) -> DispatchStateStore:
        return self._store

    def _emit(self, payload: dict[str, Any]) -> None:
        self._events.append(dict(payload))

    def drain_events(self) -> list[dict[str, Any]]:
        """取走事件流（与 ``ParallelScheduler.drain_events`` 同构：不阻塞、取完即空）。"""
        out: list[dict[str, Any]] = []
        while True:
            try:
                out.append(self._events.popleft())
            except IndexError:
                return out

    # ------------------------------------------------------------ 心跳
    def heartbeat(self, *, now: Optional[float] = None) -> dict[str, Any]:
        at = float(self.now() if now is None else now)
        beat = self.heartbeat_state.beat(at)
        if beat:
            self._stats.heartbeat = self.heartbeat_state.as_dict(at)
            self._emit({"kind": "heartbeat", "at": at,
                        "beats": self.heartbeat_state.beats})
        return self.heartbeat_state.as_dict(at)

    def heartbeat_stale(self, *, now: Optional[float] = None) -> bool:
        at = float(self.now() if now is None else now)
        return self.heartbeat_state.stale(at)

    # ------------------------------------------------------------ 空转
    def stagnation(self, task_id: Any) -> StagnationState:
        tid = str(task_id)
        with self._lock:
            state = self._stagnation.get(tid)
            if state is None:
                state = StagnationState(task_id=tid)
                self._stagnation[tid] = state
            return state

    def note_progress(self, task_id: Any, *, progressed: bool,
                      stamp: Optional[float] = None,
                      now: Optional[float] = None) -> StagnationState:
        """记一次"有没有进展"；连续 ``stagnation_k`` 次没有 → 标记 stagnation。

        标记之后**不自己终止任务**（终止只能由墙钟链来做），而是把任务交给
        ``TimeoutChain.note_stagnation``：链会算它离截止点还有多远、是否需要提前
        进入 drain 宽限。没接超时链时就只记录 + 发事件（可观测但不越权）。
        """
        at = float(self.now() if now is None else now)
        state = self.stagnation(task_id)
        triggered = False
        with self._lock:
            if stamp is not None:
                fresh = float(stamp) > float(state.last_stamp)
                state.last_stamp = max(float(state.last_stamp), float(stamp))
                if fresh:
                    progressed = True
            if progressed:
                state.consecutive = 0
                state.last_progress_at = at
                state.hint = ""
            else:
                state.consecutive += 1
            limit = int(self.config.stagnation_k)
            triggered = (state.consecutive >= limit and state.consecutive % limit == 0)
            if triggered:
                state.triggers += 1
                state.hint = (f"连续 {state.consecutive} 次没有进展：换假设/换机制/换工具族；"
                              "任务不终止，超时链接管判定")
                self._stats.stagnations += 1
        if triggered:
            handoff: dict[str, Any] = {"task_id": state.task_id,
                                       "consecutive": state.consecutive,
                                       "triggers": state.triggers, "hint": state.hint}
            if self.chain is not None:
                try:
                    handoff.update(self.chain.note_stagnation(
                        state.task_id, consecutive=state.consecutive, now=at))
                except Exception as exc:  # noqa: BLE001 交接失败不改判定结果
                    logger.warning("stagnation handoff to timeout chain failed for %s: %s",
                                   state.task_id, exc)
            if self._escalate is not None:
                try:
                    self._escalate(state.task_id, handoff)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("stagnation escalate callback failed: %s", exc)
            self._emit({"kind": "stagnation", "at": at, **handoff})
        return state

    def stagnation_state(self, task_id: Any) -> dict[str, Any]:
        return self.stagnation(task_id).as_dict()

    # ------------------------------------------------------------ 派发
    async def dispatch_next(self, candidates: Iterable[Any], *,
                            execute: Optional[Callable[[DispatchCandidate], Any]] = None,
                            now: Optional[float] = None,
                            busy: Iterable[str] = (),
                            settling: Iterable[str] = (),
                            leased: Optional[Mapping[str, Any]] = None,
                            deadlines: Optional[Mapping[str, TaskDeadline]] = None,
                            lease: Any = None,
                            ) -> DispatchResult:
        """调度器自己的派发入口：把记账、事件、统计都接上（薄封装）。"""
        runner = execute if execute is not None else self._execute
        if runner is None:
            raise ValueError("dispatch requires an execute callback")
        result = await dispatch_next(
            candidates, execute=runner,
            lease=lease if lease is not None else self._lease,
            store=self._store, config=self.config, clock=self._clock, holder=self.holder,
            busy=busy, settling=settling, leased=leased, deadlines=deadlines,
            sleeper=self._sleeper, on_event=self._emit)
        with self._lock:
            if result.outcome == DispatchOutcome.DISPATCHED.value:
                self._stats.dispatched += 1
            elif result.outcome == DispatchOutcome.EMPTY.value:
                self._stats.empty += 1
            elif result.outcome == DispatchOutcome.SKIPPED.value:
                self._stats.skipped += 1
            elif result.outcome == DispatchOutcome.LEASE_LOST.value:
                self._stats.lease_lost += 1
            elif result.outcome == DispatchOutcome.RETRY.value:
                self._stats.retried += 1
                self._stats.retryable_errors += 1
            elif result.outcome == DispatchOutcome.FAILED.value:
                self._stats.failed += 1
                self._stats.non_retryable_errors += 1
        return result

    async def tick(self, candidates: Iterable[Any], *,
                   execute: Optional[Callable[[DispatchCandidate], Any]] = None,
                   now: Optional[float] = None,
                   busy: Iterable[str] = (),
                   settling: Iterable[str] = (),
                   leased: Optional[Mapping[str, Any]] = None,
                   deadlines: Optional[Mapping[str, TaskDeadline]] = None,
                   progress: Optional[Mapping[str, bool]] = None,
                   tasks: Optional[Iterable[Any]] = None,
                   scan_timeouts: bool = False) -> TickReport:
        """一次 tick：心跳 → 空转 → 派发 →（可选）超时扫描。"""
        at = float(self.now() if now is None else now)
        with self._lock:
            self._stats.ticks += 1
        beat = self.heartbeat(now=at)
        stagnations: list[dict[str, Any]] = []
        for tid, moved in (progress or {}).items():
            state = self.note_progress(tid, progressed=bool(moved), now=at)
            stagnations.append(state.as_dict())
        result = await self.dispatch_next(candidates, execute=execute, now=at, busy=busy,
                                          settling=settling, leased=leased,
                                          deadlines=deadlines)
        timeouts: Optional[WatchdogReport] = None
        if scan_timeouts and self.chain is not None:
            timeouts = await self.chain.watchdog_scan(now=at, tasks=tasks)
            with self._lock:
                self._stats.settled += len(timeouts.settled)
        return TickReport(at=at, heartbeat=beat, dispatch=result,
                          stagnations=tuple(stagnations), timeouts=timeouts)

    # ------------------------------------------------------------ 统计
    def stats(self) -> dict[str, Any]:
        with self._lock:
            data = self._stats.as_dict()
        data["heartbeat"] = self.heartbeat_state.as_dict(self.now())
        data["records"] = len(self._store.records())
        data["events"] = len(self._events)
        data["stagnations_per_task"] = {tid: st.as_dict()
                                        for tid, st in self._stagnation.items()}
        data["config"] = self.config.as_dict()
        data["dispatched_ids"] = list(self._store.dispatched_ids())
        return data


# ---------------------------------------------------------------- worker 接线


def _progress_stamp(task: Any) -> Optional[float]:
    """任务视图里的"最后更新时间"（判空转用；没有就返回 None，不猜）。"""
    if not isinstance(task, Mapping):
        return None
    for key in PROGRESS_STAMP_KEYS:
        parsed = parse_timestamp(task.get(key), default=None)
        if parsed is not None:
            return parsed
    return None


class EngineTick:
    """``RuntimeWorker.tick`` 的引擎侧接线对象（墙钟收尾 + 统一派发）。

    设计取舍（写清楚，免得被当成为接线而接线）：

    - **收尾是硬效果**：``watchdog_scan`` 判定到点的任务会真的调
      ``client.finalize(task_id, reason=...)`` 写回终态，并且**从本 tick 的任务
      列表里摘掉**（不再给它下发新 intent）。墙钟预算默认 0（``AIAS_TASK_WALL_CLOCK_SEC``
      未配置），所以这个效果默认不发生 —— 这就是"未配置时行为等价于当前"。
    - **派发是排序 + 闸门**：``dispatch_next`` 决定本 tick 的处理顺序（优先级高/
      先来/按 id），收尾中或已定终态的任务不进列表；被其它 owner 拿走租约、
      预算烧穿等情况的处理仍由原有的循环自己判（它本来就会跳过），所以
      **不会因为引擎层多判一次而少跑一个任务**。
    - **空转不终止**：stagnation 只标记 + 交给超时链，真正终止只发生在墙钟到点。
    """

    def __init__(self, worker: Any, *, clock=None) -> None:
        self.worker = worker
        self.clock = clock or time.time
        self.config = DispatchConfig.from_env()
        self.deadline_config = DeadlineConfig.from_env()
        self.terminal_store = open_terminal_store()
        self.dispatch_store = open_dispatch_store()
        self.chain = TimeoutChain(config=self.deadline_config, clock=self.clock,
                                  store=self.terminal_store, finalize=self._finalize,
                                  inflight=self._inflight, evidence=self._evidence,
                                  cancel=self._cancel, name="worker-timeout")
        self.scheduler = TickScheduler(config=self.config, clock=self.clock,
                                       store=self.dispatch_store, lease=None,
                                       timeout=self.chain, holder=self._holder(),
                                       name="worker-dispatch", execute=self._admit)
        self._lease_obj: Any = None
        self._last_stamp: dict[str, float] = {}
        self._admitted: list[str] = []
        self._tick_count = 0

    # ------------------------------------------------------------ 回调
    def _holder(self) -> str:
        return str(getattr(self.worker, "worker_id", "") or "worker")

    async def _finalize(self, task_id: str, status: str, reason: str) -> bool:
        """写回终态：走 backend 的 finalize 端点（幂等；终态已定则直接返回）。

        reason 里带上引擎侧的机器可读原因码
        （``engine_timeout:wall_clock_exhausted:<verdict_reason>:<status>``），
        这样报告/审计不用去翻日志就知道"为什么停的"、是哪一类超时、结论是什么。
        """
        client = getattr(self.worker, "client", None)
        finalizer = getattr(client, "finalize", None)
        text = f"engine_timeout:{ReasonCode.WALL_CLOCK.value}:{reason}:{status}"
        if finalizer is None:
            logger.warning("engine timeout: worker client has no finalize, task=%s reason=%s",
                           task_id, text)
            return False
        try:
            await _maybe_await(finalizer(task_id, text))
        except Exception as exc:  # noqa: BLE001 写终态失败要留痕，不阻断 tick
            logger.warning("engine timeout: finalize %s failed: %s", task_id, exc)
            return False
        logger.info("engine timeout: task %s finalized status=%s reason=%s",
                    task_id, status, reason)
        return True

    async def _cancel(self, task_id: str) -> bool:
        """硬停：drain 超时后让该任务的在跑 run 尽快收尾（尽力而为）。"""
        cancel = getattr(self.worker, "cancel_task", None)
        if callable(cancel):
            await _maybe_await(cancel(task_id))
            return True
        logger.warning("engine timeout: task %s drain forced, no cancel hook on worker",
                       task_id)
        return False

    def _inflight(self, task_id: str) -> int:
        active = getattr(self.worker, "active", None)
        return 1 if isinstance(active, (set, frozenset, list)) and task_id in active else 0

    async def _evidence(self, task_id: str) -> VerdictEvidence:
        """终局判定读的证据视图：从 task_context 已存上下文里抽（读不到就空）。"""
        client = getattr(self.worker, "client", None)
        getter = getattr(client, "get_context", None)
        if getter is None:
            return VerdictEvidence()
        try:
            data = await _maybe_await(getter(task_id))
        except Exception as exc:  # noqa: BLE001 读不到证据 → 按"没有证据"判，不炸链
            logger.warning("engine timeout: evidence read for %s failed: %s", task_id, exc)
            return VerdictEvidence()
        context = data.get("context") if isinstance(data, Mapping) else {}
        return VerdictEvidence.from_context(context or {})

    async def _admit(self, candidate: DispatchCandidate) -> dict[str, Any]:
        """派发执行体：把任务记成"本 tick 已准入"。

        这里**不**调 ``chain.begin_operation()``：准入只是一次排序裁决，真正的
        "在跑名额"由 worker 的 ``active`` 集合代表（``_inflight`` 就读它），否则
        每 tick 记一次在跑却没人减，drain 永远等不到 0。结果记账走
        ``record_result``（见下），与在跑计数是两件事。
        """
        self._admitted.append(candidate.task_id)
        return {"task_id": candidate.task_id, "priority": candidate.priority}

    def record_result(self, task_id: str, *, intent_id: Any = "", outcome: str = "step",
                      ok: bool = True, detail: Optional[Mapping[str, Any]] = None,
                      now: Optional[float] = None) -> Any:
        """把一步执行结果交给收尾链记账（worker 的 tick 每步调一次）。

        - 正常跑：记 ``result_accounted``；
        - 正在 drain：照样记（**超时不是崩溃**，账不能丢）；
        - 已经收尾：丢弃 + 计数 + 事件 ``late_result_dropped``。
        """
        return self.chain.record_result(task_id, intent_id=intent_id, outcome=outcome,
                                        ok=ok, detail=detail, now=now)

    async def _lease(self) -> Any:
        """复用 worker 的租约句柄（两级租约第二级同一套 store）；没有就内存实现。"""
        if self._lease_obj is not None:
            return self._lease_obj
        handle = getattr(self.worker, "_lease_handle", None)
        lease = None
        if callable(handle):
            try:
                lease = await _maybe_await(handle())
            except Exception as exc:  # noqa: BLE001 没有 redis → fail-open 用内存租约
                logger.warning("engine dispatch lease handle failed, use memory: %s", exc)
                lease = None
        self._lease_obj = lease if lease is not None else IntentLease(InMemoryLeaseStore())
        self.scheduler._lease = self._lease_obj  # 注入到调度器（同一把锁）
        return self._lease_obj

    # ------------------------------------------------------------ 一次引擎 tick
    async def run(self, tasks: Optional[Iterable[Any]]) -> list[dict]:
        """跑一次引擎 tick，返回**本 tick 该按什么顺序处理哪些任务**。"""
        listed = [t for t in (tasks or []) if isinstance(t, Mapping)]
        if not self.config.enabled:
            return list(tasks or [])
        at = float(self.now())
        self._tick_count += 1
        self._admitted = []
        self.scheduler.heartbeat(now=at)

        # ① 超时收尾（墙钟预算为 0 时是纯登记 + 空扫描）
        settled: set[str] = set()
        if self.deadline_config.enabled:
            report = await self.chain.watchdog_scan(now=at, tasks=listed)
            settled = set(report.settled_ids)
        # ①b 已定终态的任务（上一次 tick / 上一个进程写的）一个都不许再下发：
        # 落库标记是唯一权威，不依赖"这次扫描有没有新收尾"。
        for task in listed:
            tid = task_id_of(task)
            if tid and self.terminal_store.get(tid) is not None:
                settled.add(tid)
        settling = {tid for tid in self.chain.known_tasks() if self.chain.is_settling(tid)}

        # ② 空转判定（读任务自带的 updatedAt，没有任何进展就交棒给超时链）
        progress: dict[str, bool] = {}
        for task in listed:
            tid = task_id_of(task)
            if not tid:
                continue
            stamp = _progress_stamp(task)
            moved = True if stamp is None else stamp > self._last_stamp.get(tid, 0.0)
            if stamp is not None:
                self._last_stamp[tid] = max(stamp, self._last_stamp.get(tid, 0.0))
            progress[tid] = moved
            self.scheduler.note_progress(tid, progressed=moved, now=at)

        # ③ 统一派发：按优先级/租约/预算排序，真交给执行回调（准入）
        deadlines = self.chain.deadlines()
        candidates: list[DispatchCandidate] = []
        for task in listed:
            tid = task_id_of(task)
            if not tid or tid in settled or tid in settling:
                continue
            try:
                candidate = DispatchCandidate.from_task(task, now=at, config=self.config,
                                                        deadlines=deadlines)
            except ValueError as exc:
                logger.warning("engine dispatch skips malformed task: %s", exc)
                continue
            candidates.append(_with_settling(candidate, tid in settling))
        lease = await self._lease()
        busy = set(getattr(self.worker, "active", set()) or set())
        while True:
            pending = [c for c in candidates if c.task_id not in self._admitted]
            if not pending:
                break
            result = await self.scheduler.dispatch_next(
                pending, execute=self._admit, now=at, busy=busy, settling=settling,
                deadlines=deadlines, lease=lease)
            if not result.dispatched:
                break

        # ④ 组装本 tick 的任务顺序：准入的在前（派发顺序），其余保持原顺序；
        #    已定终态 / 正在收尾的一个都不留（这才是"不再下发新 intent"）。
        ordered: list[dict] = []
        for tid in self._admitted:
            for task in listed:
                if task_id_of(task) == tid:
                    ordered.append(task)
                    break
        for task in listed:
            tid = task_id_of(task)
            if tid in settled or tid in settling or tid in self._admitted:
                continue
            ordered.append(task)
        return ordered

    def now(self) -> float:
        return float(self.clock())

    def stats(self) -> dict[str, Any]:
        return {"engine_tick": {"ticks": self._tick_count,
                                "enabled": self.config.enabled,
                                "dispatch": self.scheduler.stats(),
                                "timeout": self.chain.stats(),
                                "admitted": list(getattr(self, "_admitted", []))}}


def _with_settling(candidate: DispatchCandidate, settling: bool) -> DispatchCandidate:
    """给候选打上"正在收尾"标记（frozen dataclass 用替换而不是改字段）。"""
    if candidate.settling == bool(settling):
        return candidate
    return DispatchCandidate(task_id=candidate.task_id, priority=candidate.priority,
                             created_at=candidate.created_at, state=candidate.state,
                             mode=candidate.mode,
                             wall_clock_remaining=candidate.wall_clock_remaining,
                             budget=candidate.budget, settling=bool(settling),
                             payload=candidate.payload)


def bind_engine_tick(worker: Any, *, clock=None) -> EngineTick:
    """给 worker 挂一个引擎 tick 对象（进程内缓存；测试换 worker 就换对象）。"""
    engine = getattr(worker, "_s8_07_engine", None)
    if isinstance(engine, EngineTick):
        return engine
    engine = EngineTick(worker, clock=clock)
    setattr(worker, "_s8_07_engine", engine)
    return engine


async def engine_tick(worker: Any, tasks: Optional[Iterable[Any]] = None) -> list[dict]:
    """worker.tick 的引擎入口：``AIAS_ENGINE_TICK=0`` 时原样返回。

    任何内部异常都降级成"按原顺序返回"：引擎层是新加的收尾/派发通道，**不许**
    因为自己的 bug 让既有的推理 tick 停摆（降级要看得见，所以打 warning）。
    """
    listed = list(tasks or [])
    if not _env_bool(ENV_ENGINE_TICK, True):
        return listed
    try:
        engine = bind_engine_tick(worker)
        return await engine.run(listed)
    except Exception as exc:  # noqa: BLE001 降级：引擎 tick 失败不许拖垮推理 tick
        logger.warning("engine tick degraded to legacy ordering: %s: %s",
                       type(exc).__name__, exc)
        return listed


__all__ = [
    "DEFAULT_DISPATCH_LEASE_SEC",
    "DEFAULT_HEARTBEAT_SEC",
    "DEFAULT_MAX_RETRY",
    "DEFAULT_STAGNATION_K",
    "DISPATCH_LEASE_PREFIX",
    "DispatchCandidate",
    "DispatchConfig",
    "DispatchOutcome",
    "DispatchRecord",
    "DispatchRecordState",
    "DispatchResult",
    "DispatchStateStore",
    "DispatchStats",
    "ENV_DISPATCH_STATE_DB",
    "ENV_ENGINE_TICK",
    "ENV_HEARTBEAT_SEC",
    "ENV_STAGNATION_K",
    "EngineTick",
    "Heartbeat",
    "MemoryDispatchStateStore",
    "PickDecision",
    "RUNNABLE_STATES",
    "SQLiteDispatchStateStore",
    "StagnationState",
    "StoreErrorClass",
    "StoreErrorVerdict",
    "TickReport",
    "TickScheduler",
    "bind_engine_tick",
    "classify_store_error",
    "dispatch_lease_key",
    "dispatch_next",
    "engine_tick",
    "is_retryable_store_error",
    "open_dispatch_store",
    "pick_task",
]
