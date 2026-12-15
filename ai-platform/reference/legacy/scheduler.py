"""S2.5-03：并行调度器（1 planner + N worker，N 默认 3）。

单 tick 循环只能一步一步串着跑：一个 intent 卡在等 LLM/网络，后面 9 个全排队。
并行调度器把"决定做什么"和"真的去做"拆成两类协程：

- **planner（只扩节点，不下场执行）**：读前沿/图，决定本轮往 backlog 投哪些
  intent。它不执行任何 intent —— 不调工具、不落证据、不写账。扩节点永远只有
  一份（``planner_slots=1``），不会因为 N 个 worker 同时扩而把同一意图投 N 次。
- **worker（N 个，默认 3）**：从 backlog 取 intent → CAS 抢执行权 → 执行 → 释放。
  抢不到就"下一个"，不重试、不阻塞别人。

三条硬约束（对应验收用例）
--------------------------
1. **同一 intent 只被执行一次**：执行权靠 CAS 抢（``intent_lease`` 的
   ``runtime:intent:<id>``，或外部注入的现成 ``claim_intent``，语义不改）。
   CAS 失败 → 换下一个 intent，绝不"抢失败也干一遍"。
2. **一个 worker 崩了不拖垮别的**：``execute`` 抛异常只记在该 worker 的 failed
   上，协程继续下一轮；其它 worker 完全不知情。
3. **真并发**：N 个 worker 协程真的同时停在 ``await`` 上（执行是 IO/LLM 等待），
   不是"配了 N 但串行跑"。用例用峰值并发断言这一点。

职责边界
--------
======== ==================================== ====================================
角色     做                                    不做
======== ==================================== ====================================
planner  读前沿、扩节点、往 backlog 投意图     执行 intent / 抢执行权 / 写证据
worker   取意图、抢执行权、执行、释放租约      改图前沿 / 决定要不要有新节点
======== ==================================== ====================================

只用标准库 ``asyncio``：``create_task`` 起协程，``Semaphore`` 限制在跑的数量，
``Queue`` 做 backlog 与事件回流。
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Awaitable, Callable, Dict, Iterable, List, Optional, Set, Tuple

from app.runtime.intent_lease import DEFAULT_LEASE_TTL, IntentLease

logger = logging.getLogger(__name__)

MIN_WORKERS = 1
MAX_WORKERS = 32
DEFAULT_MAX_WORKERS = 3
DEFAULT_PLANNER_SLOTS = 1
MIN_PLANNER_SLOTS = 1
MAX_PLANNER_SLOTS = 1          # planner 只扩节点：多份会把节点重复扩一遍
DEFAULT_POLL_INTERVAL = 0.05
DEFAULT_INTENT_LEASE_TTL = float(DEFAULT_LEASE_TTL)
DEFAULT_QUEUE_MAXSIZE = 0      # 0 = 不设上限（backlog 长度由 planner 决定）
DEFAULT_REPLAN_LIMIT = 1       # planner 轮数上限；0 = 长跑一直扩


class WorkerPhase(str, Enum):
    """worker 协程状态（只用于可观测，不参与调度决策）。"""

    IDLE = "idle"
    BUSY = "busy"
    STOPPED = "stopped"


class IntentOutcome(str, Enum):
    """一个 intent 在本 worker 手里的结局。"""

    DONE = "done"                # 执行成功
    FAILED = "failed"            # execute 抛异常（只算这一个意图失败）
    SKIPPED = "skipped"          # CAS 抢不到执行权 → 下一个
    LEASE_LOST = "lease_lost"    # 续租失败 = 执行权已丢，结果按无效处理


def _checked_int(value: Any, name: str, low: int, high: int) -> int:
    """整数参数必须在 [low, high]：越界直接抛，不静默夹到边界。"""
    if isinstance(value, bool):
        raise TypeError(f"{name} must be an int, got bool")
    try:
        out = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be an int, got {value!r}") from exc
    if out < low or out > high:
        raise ValueError(f"{name} must be within [{low}, {high}], got {out}")
    return out


def _checked_float(value: Any, name: str, minimum: float) -> float:
    if isinstance(value, bool):
        raise TypeError(f"{name} must be a number, got bool")
    try:
        out = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a number, got {value!r}") from exc
    if out < minimum:
        raise ValueError(f"{name} must be >= {minimum}, got {out}")
    return out


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        logger.warning("%s=%r is not an integer, fall back to %s", name, raw, default)
        return default


@dataclass
class SchedulerConfig:
    """调度参数：N 可配、有下限 1 / 上限 32 校验。

    - ``max_workers``：worker 协程数，默认 3；越界（0 / 33）抛 ``ValueError``
    - ``planner_slots``：planner 并发槽，固定 1（只扩节点，多份会重复扩）
    - ``poll_interval``：worker 取不到任务时的空转间隔（秒）
    - ``intent_lease_ttl``：intent 租约 TTL（秒）；续租失败即视为丢失
    - ``queue_maxsize``：backlog 上限（0 = 不设上限）
    - ``replan_limit``：planner 最多跑几轮（默认 1；0 = 长跑一直扩）
    """

    max_workers: int = DEFAULT_MAX_WORKERS
    planner_slots: int = DEFAULT_PLANNER_SLOTS
    poll_interval: float = DEFAULT_POLL_INTERVAL
    intent_lease_ttl: float = DEFAULT_INTENT_LEASE_TTL
    queue_maxsize: int = DEFAULT_QUEUE_MAXSIZE
    replan_limit: int = DEFAULT_REPLAN_LIMIT

    def __post_init__(self) -> None:
        self.max_workers = _checked_int(self.max_workers, "max_workers",
                                        MIN_WORKERS, MAX_WORKERS)
        self.planner_slots = _checked_int(self.planner_slots, "planner_slots",
                                          MIN_PLANNER_SLOTS, MAX_PLANNER_SLOTS)
        self.poll_interval = _checked_float(self.poll_interval, "poll_interval", 0.0)
        self.intent_lease_ttl = _checked_float(self.intent_lease_ttl,
                                               "intent_lease_ttl", 0.001)
        self.queue_maxsize = _checked_int(self.queue_maxsize, "queue_maxsize", 0, 100_000)
        self.replan_limit = _checked_int(self.replan_limit, "replan_limit", 0, 1_000_000)

    @classmethod
    def from_env(cls, **overrides: Any) -> "SchedulerConfig":
        """环境变量 → 配置（``RUNTIME_MAX_WORKERS`` / ``RUNTIME_INTENT_LEASE_SECONDS``）。"""
        base: Dict[str, Any] = {
            "max_workers": _env_int("RUNTIME_MAX_WORKERS", DEFAULT_MAX_WORKERS),
            "intent_lease_ttl": _env_int("RUNTIME_INTENT_LEASE_SECONDS",
                                         int(DEFAULT_INTENT_LEASE_TTL)),
        }
        base.update(overrides)
        return cls(**base)


@dataclass(frozen=True)
class ScheduledIntent:
    """backlog 里的一个待执行意图：id 是 CAS 抢取的键，payload 是执行入参。"""

    intent_id: str
    payload: Any = None

    def __str__(self) -> str:
        return f"intent({self.intent_id})"


@dataclass
class WorkerStat:
    """单个 worker 的计数：已处理 / 失败 / 抢不到 / 租约丢失。"""

    name: str
    processed: int = 0
    failed: int = 0
    skipped: int = 0
    lease_lost: int = 0
    phase: WorkerPhase = WorkerPhase.IDLE
    current: str = ""

    def as_dict(self) -> dict:
        return {"name": self.name, "processed": self.processed, "failed": self.failed,
                "skipped": self.skipped, "lease_lost": self.lease_lost,
                "phase": self.phase.value, "current": self.current}


@dataclass
class SchedulerStats:
    """整体计数：``workers`` 每 worker 一份（禁得住"哪个 worker 在偷懒"的追问）。"""

    max_workers: int = DEFAULT_MAX_WORKERS
    planner_slots: int = DEFAULT_PLANNER_SLOTS
    workers: List[WorkerStat] = field(default_factory=list)
    queued: int = 0
    events: int = 0
    planned: int = 0
    dispatched: int = 0
    planner_rounds: int = 0

    @property
    def processed(self) -> int:
        return sum(w.processed for w in self.workers)

    @property
    def failed(self) -> int:
        return sum(w.failed for w in self.workers)

    @property
    def skipped(self) -> int:
        return sum(w.skipped for w in self.workers)

    @property
    def lease_lost(self) -> int:
        return sum(w.lease_lost for w in self.workers)

    def as_dict(self) -> dict:
        return {"max_workers": self.max_workers, "planner_slots": self.planner_slots,
                "workers": [w.as_dict() for w in self.workers],
                "processed": self.processed, "failed": self.failed,
                "skipped": self.skipped, "lease_lost": self.lease_lost,
                "queued": self.queued, "events": self.events,
                "planned": self.planned, "dispatched": self.dispatched,
                "planner_rounds": self.planner_rounds}


ExecuteFn = Callable[[ScheduledIntent], Awaitable[Any]]
PlanFn = Callable[[], Awaitable[Iterable[Any]]]
ClaimFn = Callable[[str, str, float], Any]


def _as_intent(item: Any) -> ScheduledIntent:
    """str / dict / ScheduledIntent → ScheduledIntent（外部投喂什么都能收）。"""
    if isinstance(item, ScheduledIntent):
        return item
    if isinstance(item, dict):
        raw = item.get("intent_id") or item.get("intentId") or item.get("id")
        if raw is None or not str(raw).strip():
            raise ValueError(f"intent dict needs intent_id/id: {item!r}")
        return ScheduledIntent(str(raw).strip(), item)
    text = str(item or "").strip()
    if not text:
        raise ValueError("intent id must be non-empty")
    return ScheduledIntent(text)


class ParallelScheduler:
    """1 planner + N worker：planner 扩节点，worker 抢执行权真并发执行。"""

    def __init__(self, *, execute: ExecuteFn, config: Optional[SchedulerConfig] = None,
                 plan: Optional[PlanFn] = None, claim: Optional[ClaimFn] = None,
                 lease: Any = None, intents: Optional[Iterable[Any]] = None,
                 name: str = "sched") -> None:
        if execute is None or not callable(execute):
            raise ValueError("execute must be a callable returning an awaitable")
        self.config = config or SchedulerConfig()
        self.name = str(name or "sched")
        self._execute = execute
        self._plan_fn = plan
        self._claim_fn = claim          # 现成 CAS 抢取（如 ExplorationGraph.claim_intent）
        self._lease = lease             # IntentLease；None → 懒建内存实现
        self._queue: asyncio.Queue = asyncio.Queue(maxsize=self.config.queue_maxsize)
        self._events: asyncio.Queue = asyncio.Queue()      # 事件回流（不阻塞 worker）
        self._semaphore = asyncio.Semaphore(self.config.max_workers)
        self._planner_gate = asyncio.Semaphore(self.config.planner_slots)
        self._stats: Dict[str, WorkerStat] = {
            f"{self.name}-w{i}": WorkerStat(name=f"{self.name}-w{i}")
            for i in range(1, self.config.max_workers + 1)}
        self._seen: Set[str] = set()
        self._tasks: List[asyncio.Task] = []
        self._planner_task: Optional[asyncio.Task] = None
        self._started = False
        self._stopping = False
        self._intake_closed = False
        self._planner_rounds = 0
        self._dispatched = 0
        self._planned = 0
        self._first_plan = asyncio.Event()
        for item in (intents or ()):
            self.submit(item)

    # ------------------------------------------------------------ backlog
    def submit(self, item: Any) -> bool:
        """投一个意图；重复 id 直接丢（planner 扩节点会重复看到同一节点）。"""
        intent = _as_intent(item)
        if intent.intent_id in self._seen:
            return False
        self._seen.add(intent.intent_id)
        self._queue.put_nowait(intent)
        self._dispatched += 1
        return True

    def pending(self) -> int:
        return self._queue.qsize()

    # ------------------------------------------------------------ 执行权
    def _get_lease(self) -> IntentLease:
        if self._lease is None:
            from app.runtime.intent_lease import InMemoryLeaseStore

            self._lease = IntentLease(InMemoryLeaseStore(),
                                      intent_ttl=self.config.intent_lease_ttl)
        return self._lease

    async def _claim(self, intent: ScheduledIntent, holder: str) -> Tuple[bool, str]:
        """抢执行权：外部 CAS（若有）→ intent 租约（``runtime:intent:<id>``）。

        外部 ``claim``（例如 ``ExplorationGraph.claim_intent``）是**进程内**状态机抢占，
        语义原样复用、不改它；跨 worker 的那把锁由 ``intent lease`` 负责，执行结束
        只释放 intent 租约，图里的状态由调用方自己的状态机推进。
        """
        if self._claim_fn is not None:
            out = self._claim_fn(intent.intent_id, holder, self.config.intent_lease_ttl)
            if asyncio.iscoroutine(out):
                out = await out
            granted = bool(getattr(out, "granted", out))
            if not granted:
                return False, str(getattr(out, "reason", "") or "claim_lost")
        result = await self._get_lease().acquire_intent(
            intent.intent_id, holder, ttl=self.config.intent_lease_ttl)
        return bool(result.ok), result.reason

    async def _release(self, intent: ScheduledIntent, holder: str) -> None:
        try:
            await self._get_lease().release_intent(intent.intent_id, holder)
        except Exception as exc:  # noqa: BLE001 释放失败只影响 TTL 到期时间
            logger.warning("scheduler %s release lease %s failed: %s",
                           self.name, intent.intent_id, exc)

    # ------------------------------------------------------------ 事件回流
    def _emit(self, intent_id: str, outcome: IntentOutcome, **detail: Any) -> None:
        try:
            self._events.put_nowait({"intent_id": intent_id, "outcome": outcome.value,
                                     "ts": time.time(), **detail})
        except asyncio.QueueFull:  # pragma: no cover - 无上限队列不会满
            logger.warning("scheduler %s event queue full, drop %s", self.name, intent_id)

    def drain_events(self) -> List[dict]:
        out: List[dict] = []
        while True:
            try:
                out.append(self._events.get_nowait())
            except asyncio.QueueEmpty:
                return out

    # ------------------------------------------------------------ planner
    async def _plan_once(self) -> int:
        """跑一轮 planner：只往 backlog 投意图，绝不执行。"""
        if self._plan_fn is None:
            return 0
        try:
            produced = await self._plan_fn()
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 planner 崩了不能让 worker 陪葬
            logger.warning("scheduler %s planner failed: %s", self.name, exc)
            return 0
        added = 0
        for item in (produced or ()):
            try:
                added += 1 if self.submit(item) else 0
            except ValueError as exc:
                logger.warning("scheduler %s drops bad intent %r: %s", self.name, item, exc)
        self._planned += added
        return added

    async def _planner_loop(self) -> None:
        """planner 协程：``planner_slots`` 恒为 1 → 扩节点永远只有一份。"""
        while not self._stopping and not self._intake_closed:
            async with self._planner_gate:
                added = await self._plan_once()
            self._planner_rounds += 1
            self._first_plan.set()
            if self.config.replan_limit and self._planner_rounds >= self.config.replan_limit:
                self._intake_closed = True      # 单轮计划：扩完就关 intake，worker 收尾
                break
            if not added:
                await asyncio.sleep(self.config.poll_interval)

    # ------------------------------------------------------------ worker
    async def _run_one(self, intent: ScheduledIntent, stat: WorkerStat) -> None:
        """抢执行权 → 执行 → 释放；抢不到就记 skipped 交给别人（不重试）。"""
        granted, reason = await self._claim(intent, stat.name)
        if not granted:
            stat.skipped += 1
            self._emit(intent.intent_id, IntentOutcome.SKIPPED, reason=reason)
            logger.debug("scheduler %s skips %s: %s", self.name, intent.intent_id, reason)
            return
        try:
            result = await self._execute(intent)
            stat.processed += 1
            self._emit(intent.intent_id, IntentOutcome.DONE, result=result)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 一个意图炸了不影响别的意图/别的 worker
            stat.failed += 1
            self._emit(intent.intent_id, IntentOutcome.FAILED,
                       error=f"{type(exc).__name__}: {exc}"[:300])
            logger.warning("scheduler %s worker %s failed on %s: %s",
                           self.name, stat.name, intent.intent_id, exc)
        finally:
            await self._release(intent, stat.name)

    async def _worker_loop(self, stat: WorkerStat) -> None:
        """worker 协程：取意图 → （信号量内）执行；取不到就短睡再看。"""
        while not self._stopping:
            try:
                intent = await asyncio.wait_for(
                    self._queue.get(), timeout=max(self.config.poll_interval, 0.001))
            except asyncio.TimeoutError:
                continue
            try:
                stat.phase = WorkerPhase.BUSY
                stat.current = intent.intent_id
                async with self._semaphore:
                    await self._run_one(intent, stat)
            finally:
                stat.current = ""
                stat.phase = WorkerPhase.IDLE
                self._queue.task_done()

    # ------------------------------------------------------------ 生命周期
    async def start(self) -> None:
        """起 1 个 planner + N 个 worker 协程（``asyncio.create_task``）。"""
        if self._started:
            return
        self._started = True
        self._stopping = False
        if self._plan_fn is None:
            self._first_plan.set()          # 没有 planner：backlog 就是全部工作量
        self._planner_task = asyncio.create_task(
            self._planner_loop(), name=f"{self.name}-planner")
        self._tasks = [self._planner_task]
        for stat in self._stats.values():
            stat.phase = WorkerPhase.IDLE
            self._tasks.append(asyncio.create_task(
                self._worker_loop(stat), name=f"{self.name}-{stat.name}"))
        logger.info("scheduler %s started: planner=1 workers=%s",
                    self.name, self.config.max_workers)

    async def run(self) -> SchedulerStats:
        """跑完一轮：planner 扩一轮 → 等 backlog 清空 → 优雅停机。"""
        await self.start()
        await self._first_plan.wait()
        await self._queue.join()
        await self.shutdown()
        return self.stats()

    async def shutdown(self) -> None:
        """优雅停机：先关 intake，再取消协程并等收尾（不留 pending task）。"""
        self._intake_closed = True
        self._stopping = True
        tasks = [t for t in [self._planner_task, *self._tasks] if t is not None]
        for task in tasks:
            if not task.done():
                task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks = []
        self._planner_task = None
        self._started = False
        for stat in self._stats.values():
            stat.phase = WorkerPhase.STOPPED
            stat.current = ""
        logger.info("scheduler %s stopped: processed=%s failed=%s skipped=%s",
                    self.name, self.stats().processed, self.stats().failed,
                    self.stats().skipped)

    # ------------------------------------------------------------ 统计
    def stats(self) -> SchedulerStats:
        """每 worker 的已处理/失败数 + 整体计数（可观测，不用猜）。"""
        workers = [WorkerStat(name=s.name, processed=s.processed, failed=s.failed,
                              skipped=s.skipped, lease_lost=s.lease_lost,
                              phase=s.phase, current=s.current)
                   for s in self._stats.values()]
        return SchedulerStats(
            max_workers=self.config.max_workers,
            planner_slots=self.config.planner_slots,
            workers=workers,
            queued=self._queue.qsize(),
            events=self._events.qsize(),
            planned=self._planned,
            dispatched=self._dispatched,
            planner_rounds=self._planner_rounds,
        )


__all__ = [
    "DEFAULT_MAX_WORKERS", "DEFAULT_POLL_INTERVAL", "MAX_WORKERS", "MIN_WORKERS",
    "IntentOutcome", "ParallelScheduler", "SchedulerConfig", "SchedulerStats",
    "ScheduledIntent", "WorkerPhase", "WorkerStat",
]
