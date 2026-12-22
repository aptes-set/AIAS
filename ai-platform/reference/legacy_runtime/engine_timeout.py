"""S8-07（ARTEX A1 组）：引擎级墙钟超时收尾链。

语义以 ARTEX ``server/engine_timeout.go`` 为准，落在 AIAS 的三处差异上：

1. ARTEX 用「每任务一个定时 goroutine + 到点驱动」；AIAS 的 worker 是 tick 循环，
   所以这里把定时器换成**可被 tick 反复调用的幂等扫描**（``watchdog_scan``）：
   每轮 tick 扫一次，到点就走收尾链，没到点什么都不做。
2. ARTEX 有 ``settling``/``inflight``/``deadline``/``stamped``/``coordStarted`` 五张
   进程内表；这里收敛成一个 ``TimeoutChain``（每任务一份 ``SettleState``），
   并额外把「已定终态」这个标记落进 ``TerminalStore``（内存 / SQLite 双实现），
   这样**跨重启也不会把同一个任务收尾两次**。
3. ARTEX 的终态是 ``done``/``timeout``；AIAS 的 ``TaskState`` 只有
   ``done``/``stopped``/``failed`` 三个终态（backend TaskState.terminal()），
   所以 ``timeout`` 映射成 ``stopped`` + 原因码 ``wall_clock_exhausted``。

收尾链分四阶段（与 ARTEX ``settleTask`` 一一对应，顺序不可换）::

    settling  →  drain  →  verdict  →  terminal
    （停发新意图）  （等在跑 worker）  （终局判定）  （定终态 + 原因码）

三条硬约束
==========

**幂等**：同一任务重复触发只收尾一次。两道闸门——进程内 ``SettleState.finalized``
与存储侧 ``TerminalStore.claim()``（SQLite 用 ``UNIQUE(task_id)`` + ``INSERT OR
IGNORE``，是真正的跨进程 CAS）。第二个到达的调用者拿到 ``already_finalized``，
不会再写一次终态、不会再多发一条事件。

**超时不是崩溃**：drain 期间到达的 intent 结果照样记账（``record_result`` 记进
``results_during_drain``，事件 ``result_accounted``）；收尾**之后**才到的结果一律
丢弃并计数（``late_results`` + 事件 ``late_result_dropped``）——"晚到的成功"不能
把一个已经定成 stopped 的任务改回 running，但也绝不能悄悄扔掉，账要留着。

**终局判定不是"再跑一轮"**：``final_verdict`` 只读**已采集的证据**
（``VerdictEvidence``，由注入的 evidence provider 从 task_context / 证据摘要给出），
不产出新 intent、不调工具。目标是「有证据说明已达成」→ ``done``；否则按
「被卡住 / 有证据但未达成 / 根本没有证据」给出三种原因码。

时钟与副作用全部可注入：``clock``（当前时间）、``sleeper``（等待）、``inflight``
（在跑计数）、``evidence``（证据视图）、``cancel``（硬停）、``finalize``（写回终态）。
单测因此**不需要 sleep 真实时间**，也不需要 mock 被测对象本身。
"""
from __future__ import annotations

import asyncio
import inspect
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
from typing import Any, Awaitable, Callable, Iterable, Iterator, Mapping, Optional, Sequence

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------- 环境变量
ENV_WALL_CLOCK_SEC = "AIAS_TASK_WALL_CLOCK_SEC"
ENV_DRAIN_GRACE_SEC = "AIAS_TASK_DRAIN_GRACE_SEC"
ENV_DRAIN_POLL_SEC = "AIAS_TASK_DRAIN_POLL_SEC"
ENV_HARD_STOP_WAIT_SEC = "AIAS_TASK_HARD_STOP_WAIT_SEC"
ENV_MAX_DRAIN_POLLS = "AIAS_TASK_MAX_DRAIN_POLLS"
ENV_TERMINAL_DB = "AIAS_TASK_TIMEOUT_DB"

# 0 = 该任务没有墙钟预算（ARTEX: ``TimeoutSeconds <= 0`` 就不起定时器）。
# 也正因为默认是 0，worker 接上本模块后**未配置时行为与现在完全一致**。
DEFAULT_WALL_CLOCK_SEC = 0.0
DEFAULT_DRAIN_GRACE_SEC = 90.0      # 等在跑 worker 优雅收尾的上限（ARTEX settleDrainGrace）
DEFAULT_DRAIN_POLL_SEC = 0.5        # drain 轮询间隔（ARTEX 500ms）
DEFAULT_HARD_STOP_WAIT_SEC = 3.0    # 硬 cancel 之后再给 worker 落库的时间（ARTEX 3s）
DEFAULT_MAX_DRAIN_POLLS = 600       # 轮询次数上限：注入时钟下的死循环保险
MAX_WALL_CLOCK_SEC = float(366 * 24 * 3600)

TERMINAL_STATUSES = ("done", "stopped", "failed")


# ---------------------------------------------------------------- 数值/环境


def _env_float(name: str, default: float, *, minimum: float = 0.0) -> float:
    """环境变量 → 有下界的浮点；写错/越界不静默接受（告警后回落默认值）。"""
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return float(default)
    try:
        value = float(str(raw).strip())
    except (TypeError, ValueError):
        logger.warning("%s=%r is not a number, fall back to %s", name, raw, default)
        return float(default)
    if value < minimum:
        logger.warning("%s=%r below minimum %s, fall back to %s", name, raw, minimum, default)
        return float(default)
    return value


def _env_int(name: str, default: int, *, minimum: int = 0) -> int:
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return int(default)
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        logger.warning("%s=%r is not an integer, fall back to %s", name, raw, default)
        return int(default)
    if value < minimum:
        logger.warning("%s=%r below minimum %s, fall back to %s", name, raw, minimum, default)
        return int(default)
    return value


def _checked_float(value: Any, name: str, minimum: float = 0.0,
                   maximum: float = MAX_WALL_CLOCK_SEC) -> float:
    """浮点参数必须落在 [minimum, maximum]：越界直接抛，不静默夹到边界。"""
    if isinstance(value, bool):
        raise TypeError(f"{name} must be a number, got bool")
    try:
        out = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a number, got {value!r}") from exc
    if out != out:  # NaN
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


async def _maybe_await(value: Any) -> Any:
    """同步回调与协程回调都能接（``finalize`` / ``execute`` / ``evidence`` 都可能异步）。"""
    if inspect.isawaitable(value):
        return await value
    return value


# ---------------------------------------------------------------- 枚举/异常


class SettlePhase(str, Enum):
    """收尾链的位置；状态迁移只准沿 ``IDLE→SETTLING→DRAIN→VERDICT→TERMINAL`` 前进。"""

    IDLE = "idle"
    SETTLING = "settling"        # 不再下发新 intent
    DRAIN = "drain"              # 等在跑 worker 结束（带 drain 超时）
    VERDICT = "verdict"          # 终局 planner 判定（只读证据）
    TERMINAL = "terminal"        # 终态已写回


PHASE_ORDER: tuple[str, ...] = (SettlePhase.IDLE.value, SettlePhase.SETTLING.value,
                                SettlePhase.DRAIN.value, SettlePhase.VERDICT.value,
                                SettlePhase.TERMINAL.value)


class TerminalStatus(str, Enum):
    """AIAS 的终态口径（backend ``TaskState.terminal()``：done/stopped/failed）。"""

    DONE = "done"
    STOPPED = "stopped"
    FAILED = "failed"


class ReasonCode(str, Enum):
    """终态原因码。写进 ``TerminalRecord.reason`` 与 worker 的 finalize reason。"""

    WALL_CLOCK = "wall_clock_exhausted"
    DRAIN_TIMEOUT = "drain_timeout_forced"
    GOAL_MET = "final_verdict_goal_met"
    GOAL_UNMET = "final_verdict_goal_unmet"
    NO_EVIDENCE = "final_verdict_no_evidence"
    VERDICT_BLOCKED = "final_verdict_blocked"
    STAGNATION = "stagnation_exhausted"
    ALREADY_TERMINAL = "already_terminal"
    ALREADY_SETTLING = "already_settling"
    NO_DEADLINE = "no_deadline"
    NOT_EXPIRED = "deadline_not_reached"


class IllegalPhaseTransition(ValueError):
    """收尾链状态机不认这条迁移（坏状态迁移必须炸，不能静默跳过）。"""

    def __init__(self, task_id: str, source: Any, target: Any, detail: str = "") -> None:
        self.task_id = str(task_id)
        self.source = _phase_value(source)
        self.target = _phase_value(target)
        message = f"task {self.task_id}: illegal settle phase {self.source} -> {self.target}"
        if detail:
            message = f"{message} ({detail})"
        super().__init__(message)


def _phase_value(phase: Any) -> str:
    if isinstance(phase, SettlePhase):
        return phase.value
    return str(phase or "")


# ---------------------------------------------------------------- 配置


@dataclass
class DeadlineConfig:
    """墙钟超时参数。默认值刻意让"没配置"= 没有超时（行为与现状一致）。

    - ``wall_clock_sec``：任务创建时刻 + 这个预算 = 绝对截止点；``0`` 表示不设超时。
    - ``drain_grace_sec``：等在跑 worker 的上限，超过就硬 cancel（ARTEX 90s）。
    - ``drain_poll_sec``：drain 轮询间隔；``0`` 允许（只在注入 sleeper 时用）。
    - ``hard_stop_wait_sec``：硬 cancel 之后再等多久让 worker 落库（ARTEX 3s）。
    - ``max_drain_polls``：轮询次数上限，防止注入时钟下 while 循环不前进。
    """

    wall_clock_sec: float = DEFAULT_WALL_CLOCK_SEC
    drain_grace_sec: float = DEFAULT_DRAIN_GRACE_SEC
    drain_poll_sec: float = DEFAULT_DRAIN_POLL_SEC
    hard_stop_wait_sec: float = DEFAULT_HARD_STOP_WAIT_SEC
    max_drain_polls: int = DEFAULT_MAX_DRAIN_POLLS

    def __post_init__(self) -> None:
        self.wall_clock_sec = _checked_float(self.wall_clock_sec, "wall_clock_sec",
                                             0.0, MAX_WALL_CLOCK_SEC)
        self.drain_grace_sec = _checked_float(self.drain_grace_sec, "drain_grace_sec",
                                              0.0, MAX_WALL_CLOCK_SEC)
        self.drain_poll_sec = _checked_float(self.drain_poll_sec, "drain_poll_sec",
                                             0.0, 3600.0)
        self.hard_stop_wait_sec = _checked_float(self.hard_stop_wait_sec,
                                                 "hard_stop_wait_sec", 0.0, 3600.0)
        self.max_drain_polls = _checked_int(self.max_drain_polls, "max_drain_polls",
                                            0, 1_000_000)

    @property
    def enabled(self) -> bool:
        """有墙钟预算才谈超时（ARTEX: ``TimeoutSeconds <= 0`` → 不起协调器）。"""
        return float(self.wall_clock_sec) > 0.0

    @classmethod
    def from_env(cls, **overrides: Any) -> "DeadlineConfig":
        """``AIAS_TASK_WALL_CLOCK_SEC`` 等环境变量 → 配置；显式参数优先。"""
        base: dict[str, Any] = {
            "wall_clock_sec": _env_float(ENV_WALL_CLOCK_SEC, DEFAULT_WALL_CLOCK_SEC),
            "drain_grace_sec": _env_float(ENV_DRAIN_GRACE_SEC, DEFAULT_DRAIN_GRACE_SEC),
            "drain_poll_sec": _env_float(ENV_DRAIN_POLL_SEC, DEFAULT_DRAIN_POLL_SEC),
            "hard_stop_wait_sec": _env_float(ENV_HARD_STOP_WAIT_SEC,
                                             DEFAULT_HARD_STOP_WAIT_SEC),
            "max_drain_polls": _env_int(ENV_MAX_DRAIN_POLLS, DEFAULT_MAX_DRAIN_POLLS, minimum=1),
        }
        base.update(overrides)
        return cls(**base)

    def as_dict(self) -> dict[str, Any]:
        return {"wall_clock_sec": self.wall_clock_sec,
                "drain_grace_sec": self.drain_grace_sec,
                "drain_poll_sec": self.drain_poll_sec,
                "hard_stop_wait_sec": self.hard_stop_wait_sec,
                "max_drain_polls": self.max_drain_polls,
                "enabled": self.enabled}


def deadline_config_from_env(**overrides: Any) -> DeadlineConfig:
    """模块级便捷入口（worker 接线用；与 ``DeadlineConfig.from_env`` 同一份语义）。"""
    return DeadlineConfig.from_env(**overrides)


# ---------------------------------------------------------------- 时间解析


def parse_timestamp(raw: Any, *, default: Optional[float] = None) -> Optional[float]:
    """任务字段 → epoch 秒。接受 number / ``2026-12-14T13:45:21Z`` / ``... .123+08:00``。

    解析不了就返回 ``default``（**不猜**）：宁可把这个任务当成"刚创建"，也不要因为
    一个脏字段把它的截止点算到 1970 年然后立刻收尾。
    """
    if raw is None or raw == "":
        return default
    if isinstance(raw, bool):
        return default
    if isinstance(raw, (int, float)):
        value = float(raw)
        if value > 1e11:      # 毫秒时间戳
            value = value / 1000.0
        return value if value > 0 else default
    text = str(raw).strip()
    if not text:
        return default
    try:
        return float(text)
    except (TypeError, ValueError):
        pass
    candidate = text.replace("Z", "+00:00")
    try:
        from datetime import datetime

        return datetime.fromisoformat(candidate).timestamp()
    except (TypeError, ValueError):
        pass
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            from datetime import datetime

            return datetime.strptime(text, fmt).timestamp()
        except (TypeError, ValueError):
            continue
    logger.warning("task timestamp %r unparsable, keep default %s", raw, default)
    return default


TASK_ID_KEYS: tuple[str, ...] = ("taskId", "task_id", "id")
CREATED_AT_KEYS: tuple[str, ...] = ("createdAt", "created_at", "startedAt", "started_at")
PER_TASK_BUDGET_KEYS: tuple[str, ...] = ("wallClockSec", "wall_clock_sec", "timeoutSeconds",
                                         "timeout_seconds", "timeoutSec")


def task_id_of(task: Any) -> str:
    """dict / str → 任务 id（认任务视图的 ``taskId`` 与内部的 ``task_id``）。"""
    if isinstance(task, Mapping):
        for key in TASK_ID_KEYS:
            value = task.get(key)
            if value not in (None, ""):
                return str(value).strip()
        return ""
    return str(task or "").strip()


def _per_task_budget(task: Any) -> Optional[float]:
    if not isinstance(task, Mapping):
        return None
    for key in PER_TASK_BUDGET_KEYS:
        if task.get(key) not in (None, ""):
            raw = task.get(key)
            try:
                return max(0.0, float(raw))
            except (TypeError, ValueError):
                logger.warning("task %s budget %r unparsable, ignore", task_id_of(task), raw)
                return None
    return None


# ---------------------------------------------------------------- 截止点


@dataclass(frozen=True)
class TaskDeadline:
    """一个任务的绝对墙钟截止点：``created_at + budget_sec``。

    ``budget_sec <= 0`` 表示该任务没有超时；``deadline_at`` 仍然算出来（便于展示），
    但 ``expired()`` 永远 False —— 与 ARTEX ``taskDeadline() == 0`` 同义。
    """

    task_id: str
    created_at: float
    budget_sec: float = DEFAULT_WALL_CLOCK_SEC

    def __post_init__(self) -> None:
        object.__setattr__(self, "task_id", str(self.task_id))
        object.__setattr__(self, "created_at", float(self.created_at))
        object.__setattr__(self, "budget_sec", float(self.budget_sec))

    @property
    def deadline_at(self) -> float:
        return float(self.created_at) + float(self.budget_sec)

    @property
    def active(self) -> bool:
        return float(self.budget_sec) > 0.0

    def remaining(self, now: float) -> float:
        """剩余秒数；没有预算 → ``inf``（永不耗尽），已过期 → 0.0（不为负）。"""
        if not self.active:
            return float("inf")
        return max(0.0, self.deadline_at - float(now))

    def expired(self, now: float) -> bool:
        return bool(self.active) and float(now) >= self.deadline_at

    def as_dict(self) -> dict[str, Any]:
        return {"task_id": self.task_id, "created_at": self.created_at,
                "budget_sec": self.budget_sec, "deadline_at": self.deadline_at,
                "active": self.active}

    @classmethod
    def from_task(cls, task: Any, *, config: Optional[DeadlineConfig] = None,
                  now: Optional[float] = None,
                  default_created_at: Optional[float] = None) -> Optional["TaskDeadline"]:
        """任务视图 → 截止点。**只读字段，不猜**：

        - 预算：任务自带 ``timeoutSeconds``/``wallClockSec`` 优先，否则用配置；
        - 创建时刻：``createdAt`` 优先；没有就用 ``default_created_at``（通常是"首次
          看到它的时刻"，与 ARTEX ``stampFirstRun`` 的首次盖章同义）。
        """
        tid = task_id_of(task)
        if not tid:
            return None
        clock_now = float(time.time() if now is None else now)
        budget = _per_task_budget(task)
        if budget is None:
            budget = float((config or DeadlineConfig()).wall_clock_sec)
        created: Optional[float] = None
        if isinstance(task, Mapping):
            for key in CREATED_AT_KEYS:
                created = parse_timestamp(task.get(key), default=None)
                if created is not None:
                    break
        if created is None:
            created = float(default_created_at if default_created_at is not None else clock_now)
        return cls(task_id=tid, created_at=created, budget_sec=budget)


# ---------------------------------------------------------------- 终局判定


@dataclass(frozen=True)
class VerdictEvidence:
    """终局判定能看的全部输入：**已经采集到的证据**（不产生新 intent、不调工具）。"""

    goal_met: bool = False
    evidence_ids: tuple[str, ...] = ()
    findings: int = 0
    blocked_reason: str = ""
    summary: str = ""
    context: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "evidence_ids",
                           tuple(str(x) for x in (self.evidence_ids or ()) if str(x).strip()))
        object.__setattr__(self, "findings", max(0, int(self.findings or 0)))
        object.__setattr__(self, "blocked_reason", str(self.blocked_reason or "").strip())
        object.__setattr__(self, "summary", str(self.summary or "").strip())

    @property
    def evidence_count(self) -> int:
        return len(self.evidence_ids) + int(self.findings)

    @property
    def has_evidence(self) -> bool:
        return self.evidence_count > 0

    def as_dict(self) -> dict[str, Any]:
        return {"goal_met": self.goal_met, "evidence_count": self.evidence_count,
                "findings": self.findings, "blocked_reason": self.blocked_reason,
                "summary": self.summary}

    @classmethod
    def from_context(cls, context: Any) -> "VerdictEvidence":
        """从 ``task_context.context`` 之类的已存上下文里抽证据视图（容错读）。"""
        data = context if isinstance(context, Mapping) else {}
        goal_met = bool(data.get("goal_met") or data.get("goalMet") or False)
        evidence: list[str] = []
        for key in ("evidence_ids", "evidenceIds", "evidence"):
            raw = data.get(key)
            if isinstance(raw, (list, tuple)):
                evidence.extend(str(item) for item in raw if str(item or "").strip())
        findings = 0
        for key in ("findings", "finding_count", "findingCount"):
            raw = data.get(key)
            if isinstance(raw, (list, tuple)):
                findings = max(findings, len(raw))
            elif raw not in (None, ""):
                try:
                    findings = max(findings, int(raw))
                except (TypeError, ValueError):
                    continue
        return cls(goal_met=goal_met, evidence_ids=tuple(evidence), findings=findings,
                   blocked_reason=str(data.get("blocked_reason") or ""),
                   summary=str(data.get("summary") or ""),
                   context=dict(data) if isinstance(data, Mapping) else {})


@dataclass(frozen=True)
class FinalVerdict:
    """终局判定结果：目标是否达成 + 终态 + 原因码（+ 全部命中的码，便于审计）。"""

    task_id: str
    met: bool
    status: str
    reason: str
    codes: tuple[str, ...] = ()
    evidence_count: int = 0
    decided_at: float = 0.0
    summary: str = ""

    @property
    def terminal(self) -> bool:
        return self.status in TERMINAL_STATUSES

    def as_dict(self) -> dict[str, Any]:
        return {"task_id": self.task_id, "met": self.met, "status": self.status,
                "reason": self.reason, "codes": list(self.codes),
                "evidence_count": self.evidence_count, "decided_at": self.decided_at,
                "summary": self.summary}


def final_verdict(task_id: Any, *, evidence: Optional[VerdictEvidence] = None,
                  now: Optional[float] = None, drain_forced: bool = False,
                  wall_clock: bool = True) -> FinalVerdict:
    """终局 planner 判定：**只读已采集证据**，给出 (met, status, reason)。

    规则（顺序即优先级，越靠前越"确定"）：

    1. 证据说目标已达成 → ``done`` / ``final_verdict_goal_met``；
    2. 有明确的阻塞理由且完全没有证据 → ``failed`` / ``final_verdict_blocked``；
    3. drain 超时被硬停 → ``stopped`` / ``drain_timeout_forced``（不装作优雅收尾）；
    4. 有证据但未达成 → ``stopped`` / ``final_verdict_goal_unmet``；
    5. 什么都没采到 → ``stopped`` / ``final_verdict_no_evidence``。

    ``codes`` 永远列出**所有**命中的码（墙钟耗尽、drain 强停、判定结论），
    这样一个字段就能回答"为什么停的"，不用回头猜。
    """
    view = evidence if isinstance(evidence, VerdictEvidence) else VerdictEvidence()
    codes: list[str] = []
    if wall_clock:
        codes.append(ReasonCode.WALL_CLOCK.value)
    if drain_forced:
        codes.append(ReasonCode.DRAIN_TIMEOUT.value)

    if view.goal_met:
        codes.append(ReasonCode.GOAL_MET.value)
        status, reason = TerminalStatus.DONE.value, ReasonCode.GOAL_MET.value
    elif view.blocked_reason and not view.has_evidence:
        codes.append(ReasonCode.VERDICT_BLOCKED.value)
        status, reason = TerminalStatus.FAILED.value, ReasonCode.VERDICT_BLOCKED.value
    elif drain_forced:
        codes.append(ReasonCode.GOAL_UNMET.value if view.has_evidence
                     else ReasonCode.NO_EVIDENCE.value)
        status, reason = TerminalStatus.STOPPED.value, ReasonCode.DRAIN_TIMEOUT.value
    elif view.has_evidence:
        codes.append(ReasonCode.GOAL_UNMET.value)
        status, reason = TerminalStatus.STOPPED.value, ReasonCode.GOAL_UNMET.value
    else:
        codes.append(ReasonCode.NO_EVIDENCE.value)
        status, reason = TerminalStatus.STOPPED.value, ReasonCode.NO_EVIDENCE.value

    return FinalVerdict(task_id=str(task_id), met=bool(view.goal_met), status=status,
                        reason=reason, codes=tuple(codes),
                        evidence_count=view.evidence_count,
                        decided_at=float(time.time() if now is None else now),
                        summary=view.summary or view.blocked_reason)


# ---------------------------------------------------------------- 终态存储


@dataclass(frozen=True)
class TerminalRecord:
    """一个任务"已经收尾"的落库标记：终态 + 原因码 + 时刻。"""

    task_id: str
    status: str
    reason: str
    at: float
    codes: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {"task_id": self.task_id, "status": self.status, "reason": self.reason,
                "at": self.at, "codes": list(self.codes)}


class TerminalStore(ABC):
    """终态标记存储：``claim`` 必须是**原子 CAS**（两个进程只有一个能拿到）。"""

    @abstractmethod
    def claim(self, task_id: str, *, status: str, reason: str, at: float,
              codes: Iterable[str] = ()) -> bool:
        """抢占"首个收尾者"身份；返回 True 才允许写终态。"""

    @abstractmethod
    def get(self, task_id: str) -> Optional[TerminalRecord]:
        """读标记；没有收尾过 → None。"""

    @abstractmethod
    def forget(self, task_id: str) -> bool:
        """清标记（超时复活：任务被 resume 回 running 后允许再收尾一次）。"""

    @abstractmethod
    def all(self) -> dict[str, TerminalRecord]:
        """全部标记（统计/巡检用）。"""

    def close(self) -> None:  # pragma: no cover - 内存版无需清理
        return None


class MemoryTerminalStore(TerminalStore):
    """进程内实现：``dict`` + 锁；语义与 SQLite 版逐点一致。"""

    def __init__(self) -> None:
        self._records: dict[str, TerminalRecord] = {}
        self._lock = threading.RLock()

    def claim(self, task_id: str, *, status: str, reason: str, at: float,
              codes: Iterable[str] = ()) -> bool:
        tid = str(task_id)
        with self._lock:
            if tid in self._records:
                return False
            self._records[tid] = TerminalRecord(tid, str(status), str(reason),
                                                float(at), tuple(str(c) for c in codes))
            return True

    def get(self, task_id: str) -> Optional[TerminalRecord]:
        with self._lock:
            return self._records.get(str(task_id))

    def forget(self, task_id: str) -> bool:
        with self._lock:
            return self._records.pop(str(task_id), None) is not None

    def all(self) -> dict[str, TerminalRecord]:
        with self._lock:
            return dict(self._records)


_SQLITE_DDL = """
CREATE TABLE IF NOT EXISTS terminal_state (
    task_id   TEXT PRIMARY KEY,
    status    TEXT NOT NULL,
    reason    TEXT NOT NULL,
    codes     TEXT NOT NULL DEFAULT '',
    at        REAL NOT NULL
);
"""


class SQLiteTerminalStore(TerminalStore):
    """SQLite 实现：``UNIQUE(task_id)`` + ``INSERT OR IGNORE`` 就是跨进程 CAS。

    为什么不是"先 SELECT 再 INSERT"：那样两个进程会同时读到"没有标记"然后各写一次，
    收尾就不是幂等的了。``INSERT OR IGNORE`` 让数据库来裁决，``rowcount == 1``
    的那个调用者才是首个收尾者。重启后标记还在 → 不会重复收尾。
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
    def _row(row: Any) -> TerminalRecord:
        codes = tuple(x for x in str(row["codes"] or "").split(",") if x)
        return TerminalRecord(str(row["task_id"]), str(row["status"]), str(row["reason"]),
                              float(row["at"]), codes)

    def claim(self, task_id: str, *, status: str, reason: str, at: float,
              codes: Iterable[str] = ()) -> bool:
        tid = str(task_id)
        packed = ",".join(str(c) for c in codes)
        with self._tx() as cur:
            cur.execute(
                "INSERT OR IGNORE INTO terminal_state(task_id, status, reason, codes, at) "
                "VALUES (?,?,?,?,?)", (tid, str(status), str(reason), packed, float(at)))
            return int(cur.rowcount or 0) == 1

    def get(self, task_id: str) -> Optional[TerminalRecord]:
        with self._tx(immediate=False) as cur:
            row = cur.execute("SELECT * FROM terminal_state WHERE task_id = ?",
                              (str(task_id),)).fetchone()
        return self._row(row) if row is not None else None

    def forget(self, task_id: str) -> bool:
        with self._tx() as cur:
            cur.execute("DELETE FROM terminal_state WHERE task_id = ?", (str(task_id),))
            return int(cur.rowcount or 0) > 0

    def all(self) -> dict[str, TerminalRecord]:
        with self._tx(immediate=False) as cur:
            rows = cur.execute("SELECT * FROM terminal_state").fetchall()
        return {str(row["task_id"]): self._row(row) for row in rows}

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except sqlite3.Error:  # pragma: no cover - 已关闭
                pass


def open_terminal_store(path: Optional[str] = None) -> TerminalStore:
    """``AIAS_TASK_TIMEOUT_DB`` 为空 → 内存实现；给了路径 → SQLite（跨重启幂等）。"""
    target = (path if path is not None else os.getenv(ENV_TERMINAL_DB, "")) or ""
    target = str(target).strip()
    if not target:
        return MemoryTerminalStore()
    logger.info("engine timeout: terminal markers -> sqlite %s", target)
    return SQLiteTerminalStore(target)


# ---------------------------------------------------------------- 状态机


@dataclass
class SettleState:
    """一个任务的收尾状态机（ARTEX 五张表的 AIAS 收敛版）。

    字段解释：
    - ``phase``/``phase_history``：走到哪一阶段、按什么顺序走的（验收要看四阶段）。
    - ``inflight``：在跑 run 数（dispatch 侧 ``begin_operation``/``end_operation`` 维护）。
    - ``results_during_drain``：drain 期间到账的结果数（**超时不是崩溃**）。
    - ``late_results``：收尾之后才到、被丢弃的结果数（必须计数，不能悄悄扔）。
    - ``finalized``/``finalize_won``：本地幂等标记 / 是否抢到 CAS 写权。
    """

    task_id: str
    phase: SettlePhase = SettlePhase.IDLE
    phase_history: list[str] = field(default_factory=list)
    deadline: Optional[TaskDeadline] = None
    registered_at: float = 0.0
    settling_at: float = 0.0
    drain_started_at: float = 0.0
    drain_ended_at: float = 0.0
    verdict: Optional[FinalVerdict] = None
    terminal_at: float = 0.0
    status: str = ""
    reason: str = ""
    inflight: int = 0
    results_during_drain: int = 0
    late_results: int = 0
    finalized: bool = False
    finalize_won: bool = False
    attempts: int = 0
    stagnation: int = 0

    def __post_init__(self) -> None:
        self.task_id = str(self.task_id)
        if not self.phase_history:
            self.phase_history = [self.phase.value]

    # ------------------------------------------------------------ 迁移
    def can_advance(self, target: Any) -> bool:
        source = _phase_value(self.phase)
        dest = _phase_value(target)
        if dest == source:
            return True
        if dest not in PHASE_ORDER:
            return False
        return PHASE_ORDER.index(dest) == PHASE_ORDER.index(source) + 1

    def advance(self, target: Any, *, now: float = 0.0,
                allow_same: bool = True) -> "SettleState":
        """推进一格；不合法就抛 ``IllegalPhaseTransition``（坏迁移不许静默通过）。"""
        dest = _phase_value(target)
        if not self.can_advance(dest):
            raise IllegalPhaseTransition(self.task_id, self.phase, dest)
        if dest == _phase_value(self.phase):
            if not allow_same:
                raise IllegalPhaseTransition(self.task_id, self.phase, dest, "same phase")
            return self
        self.phase = SettlePhase(dest)
        self.phase_history.append(dest)
        if dest == SettlePhase.SETTLING.value:
            self.settling_at = float(now)
        elif dest == SettlePhase.DRAIN.value:
            self.drain_started_at = float(now)
        elif dest == SettlePhase.TERMINAL.value:
            self.terminal_at = float(now)
        return self

    @property
    def settling(self) -> bool:
        return _phase_value(self.phase) in (SettlePhase.SETTLING.value,
                                            SettlePhase.DRAIN.value,
                                            SettlePhase.VERDICT.value)

    def as_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "phase": _phase_value(self.phase),
            "phase_history": list(self.phase_history),
            "deadline": self.deadline.as_dict() if self.deadline else None,
            "settling": self.settling,
            "finalized": self.finalized,
            "finalize_won": self.finalize_won,
            "status": self.status,
            "reason": self.reason,
            "inflight": self.inflight,
            "results_during_drain": self.results_during_drain,
            "late_results": self.late_results,
            "attempts": self.attempts,
            "stagnation": self.stagnation,
            "verdict": self.verdict.as_dict() if self.verdict else None,
        }


# ---------------------------------------------------------------- 报告对象


@dataclass(frozen=True)
class DeadlineCheck:
    """``check_deadline`` 的返回值：过期否 + 剩余 + 原因码（未过期也带原因）。"""

    task_id: str
    expired: bool
    remaining: float
    deadline_at: float
    reason: str
    at: float

    def as_dict(self) -> dict[str, Any]:
        return {"task_id": self.task_id, "expired": self.expired,
                "remaining": self.remaining, "deadline_at": self.deadline_at,
                "reason": self.reason, "at": self.at}


@dataclass(frozen=True)
class ResultAccount:
    """一条 intent 结果的记账结论（收尾前/收尾中/收尾后三种命运）。"""

    task_id: str
    intent_id: str
    accepted: bool
    counted: bool
    dropped: bool
    phase: str
    reason: str

    def as_dict(self) -> dict[str, Any]:
        return {"task_id": self.task_id, "intent_id": self.intent_id,
                "accepted": self.accepted, "counted": self.counted,
                "dropped": self.dropped, "phase": self.phase, "reason": self.reason}


@dataclass(frozen=True)
class DrainReport:
    """drain 阶段小结：是否被迫硬停、等了多久、还剩几个在跑。"""

    task_id: str
    forced: bool
    waited: float
    polls: int
    remaining_inflight: int
    at: float

    def as_dict(self) -> dict[str, Any]:
        return {"task_id": self.task_id, "forced": self.forced, "waited": self.waited,
                "polls": self.polls, "remaining_inflight": self.remaining_inflight,
                "at": self.at}


@dataclass(frozen=True)
class SettleReport:
    """一次收尾尝试的完整结论。``finalized`` False 表示"这次没写终态"（幂等/竞态）。"""

    task_id: str
    finalized: bool
    already: bool
    status: str
    reason: str
    phase_history: tuple[str, ...] = ()
    drain: Optional[DrainReport] = None
    verdict: Optional[FinalVerdict] = None
    write_ok: bool = False
    late_results: int = 0
    results_during_drain: int = 0
    at: float = 0.0

    def as_dict(self) -> dict[str, Any]:
        return {"task_id": self.task_id, "finalized": self.finalized,
                "already": self.already, "status": self.status, "reason": self.reason,
                "phase_history": list(self.phase_history),
                "drain": self.drain.as_dict() if self.drain else None,
                "verdict": self.verdict.as_dict() if self.verdict else None,
                "write_ok": self.write_ok, "late_results": self.late_results,
                "results_during_drain": self.results_during_drain, "at": self.at}


@dataclass(frozen=True)
class WatchdogReport:
    """一次 watchdog 扫描的小结：登记了几个、到点几个、收尾几个、跳过几个。"""

    at: float
    registered: int
    checked: int
    expired: tuple[str, ...] = ()
    settled: tuple[SettleReport, ...] = ()
    skipped: tuple[tuple[str, str], ...] = ()

    @property
    def settled_ids(self) -> tuple[str, ...]:
        return tuple(r.task_id for r in self.settled)

    def as_dict(self) -> dict[str, Any]:
        return {"at": self.at, "registered": self.registered, "checked": self.checked,
                "expired": list(self.expired),
                "settled": [r.as_dict() for r in self.settled],
                "skipped": [{"task_id": t, "reason": r} for t, r in self.skipped]}


# ---------------------------------------------------------------- 收尾链


FinalizeFn = Callable[[str, str, str], Any]
"""``(task_id, status, reason) -> bool | Awaitable[bool]``：写回终态，True = 写成功。"""

InflightFn = Callable[[str], Any]
EvidenceFn = Callable[[str], Any]
CancelFn = Callable[[str], Any]
SleeperFn = Callable[[float], Any]


class TimeoutChain:
    """引擎级墙钟超时收尾链（ARTEX ``deadlineCoordinator`` + ``settleTask``）。

    典型用法（worker 的 tick 里每轮一次）::

        chain = TimeoutChain(config=DeadlineConfig.from_env(),
                             finalize=write_terminal,            # 写回终态
                             inflight=lambda tid: scheduler.inflight(tid),
                             evidence=lambda tid: read_evidence(tid))
        chain.register("task-1", created_at=created, now=now)       # 首次盖章
        if chain.check_deadline("task-1").expired:                  # 到点了吗
            report = await chain.watchdog_scan(now=now)             # 收尾（幂等）
    """

    def __init__(self, *, config: Optional[DeadlineConfig] = None, clock=None,
                 store: Optional[TerminalStore] = None, finalize: Optional[FinalizeFn] = None,
                 inflight: Optional[InflightFn] = None,
                 evidence: Optional[EvidenceFn] = None,
                 cancel: Optional[CancelFn] = None,
                 sleeper: Optional[SleeperFn] = None,
                 name: str = "engine-timeout",
                 event_limit: int = 2000) -> None:
        self.config = config or DeadlineConfig()
        self.name = str(name or "engine-timeout")
        self._clock = clock or time.time
        self._store = store if store is not None else MemoryTerminalStore()
        self._finalize = finalize
        self._inflight_fn = inflight
        self._evidence_fn = evidence
        self._cancel = cancel
        self._sleeper = sleeper
        self._states: dict[str, SettleState] = {}
        self._events: deque[dict[str, Any]] = deque(maxlen=max(1, int(event_limit)))
        self._lock = threading.RLock()
        self._settled_total = 0
        self._dropped_total = 0
        self._drained_total = 0
        self._scans = 0

    # ------------------------------------------------------------ 基础设施
    def now(self) -> float:
        return float(self._clock())

    @property
    def store(self) -> TerminalStore:
        return self._store

    def _state(self, task_id: Any) -> SettleState:
        tid = str(task_id)
        with self._lock:
            state = self._states.get(tid)
            if state is None:
                state = SettleState(task_id=tid)
                self._states[tid] = state
            return state

    def state(self, task_id: Any) -> Optional[SettleState]:
        with self._lock:
            return self._states.get(str(task_id))

    def states(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            return {tid: st.as_dict() for tid, st in self._states.items()}

    def _emit(self, kind: str, **detail: Any) -> None:
        payload = {"kind": str(kind), "at": self.now(), "chain": self.name}
        payload.update(detail)
        self._events.append(payload)
        logger.debug("engine timeout event: %s", payload)

    def drain_events(self) -> list[dict[str, Any]]:
        """取走事件流（与 ``ParallelScheduler.drain_events`` 同构，不阻塞）。"""
        out: list[dict[str, Any]] = []
        while True:
            try:
                out.append(self._events.popleft())
            except IndexError:
                return out

    async def _sleep(self, seconds: float) -> None:
        """等待；注入 ``sleeper`` 时完全走替身（单测因此不需要真 sleep）。"""
        span = max(0.0, float(seconds))
        if self._sleeper is not None:
            await _maybe_await(self._sleeper(span))
            return
        if span > 0:
            await asyncio.sleep(span)

    # ------------------------------------------------------------ 登记/期限
    def register(self, task_id: Any, *, created_at: Optional[float] = None,
                 budget_sec: Optional[float] = None,
                 now: Optional[float] = None) -> TaskDeadline:
        """首次盖章（幂等）：已有截止点就原样返回，绝不因为参数变化把预算改小。

        这一条对应 ARTEX ``stampFirstRun``：每个任务每个进程只盖一次章，重启后
        从任务自身的 ``createdAt`` 读回来（``TaskDeadline.from_task``）继续算。
        """
        tid = str(task_id or "").strip()
        if not tid:
            raise ValueError("task_id must be non-empty")
        at = float(self.now() if now is None else now)
        state = self._state(tid)
        with self._lock:
            if state.deadline is not None:
                return state.deadline
            created = float(created_at) if created_at is not None else at
            budget = (float(budget_sec) if budget_sec is not None
                      else float(self.config.wall_clock_sec))
            deadline = TaskDeadline(task_id=tid, created_at=created, budget_sec=budget)
            state.deadline = deadline
            state.registered_at = at
        self._emit("deadline_registered", task_id=tid, deadline=deadline.as_dict())
        return deadline

    def register_task(self, task: Any, *, now: Optional[float] = None) -> Optional[TaskDeadline]:
        """任务视图 → 登记（``taskId``/``createdAt``/``timeoutSeconds`` 都认）。"""
        deadline = TaskDeadline.from_task(task, config=self.config, now=now,
                                          default_created_at=self.now() if now is None else now)
        if deadline is None:
            return None
        existing = self.deadline(deadline.task_id)
        if existing is not None:
            return existing
        return self.register(deadline.task_id, created_at=deadline.created_at,
                             budget_sec=deadline.budget_sec, now=now)

    def deadline(self, task_id: Any) -> Optional[TaskDeadline]:
        with self._lock:
            state = self._states.get(str(task_id))
            return state.deadline if state else None

    def deadlines(self) -> dict[str, TaskDeadline]:
        with self._lock:
            return {tid: st.deadline for tid, st in self._states.items() if st.deadline}

    def known_tasks(self) -> list[str]:
        with self._lock:
            return list(self._states)

    def reset(self, task_id: Any) -> bool:
        """超时复活（ARTEX ``resetTimeoutRevival``）：清本地标记 + 清落库标记。

        什么时候用：后端把 timeout/stopped 的任务原子地改回 running 并重置了
        ``first_run_at``/``deadline_at``，下一个真实的 planner/worker 轮次要重新
        盖一次章、并且允许再超时一次。
        """
        tid = str(task_id)
        with self._lock:
            existed = self._states.pop(tid, None) is not None
        forgotten = self._store.forget(tid)
        if existed or forgotten:
            self._emit("deadline_reset", task_id=tid)
        return existed or forgotten

    def check_deadline(self, task_id: Any, *, now: Optional[float] = None) -> DeadlineCheck:
        """这个任务到点了吗？——纯计算，不改状态、不产生副作用。

        没有登记（或预算为 0）→ ``expired=False`` + ``reason=no_deadline``；
        没到点 → ``expired=False`` + ``reason=deadline_not_reached``；
        到点 → ``expired=True`` + ``reason=wall_clock_exhausted``。
        """
        tid = str(task_id)
        at = float(self.now() if now is None else now)
        deadline = self.deadline(tid)
        if deadline is None:
            return DeadlineCheck(tid, False, float("inf"), 0.0, ReasonCode.NO_DEADLINE.value, at)
        if not deadline.active:
            return DeadlineCheck(tid, False, float("inf"), 0.0, ReasonCode.NO_DEADLINE.value, at)
        remaining = deadline.remaining(at)
        if remaining > 0:
            return DeadlineCheck(tid, False, remaining, deadline.deadline_at,
                                 ReasonCode.NOT_EXPIRED.value, at)
        return DeadlineCheck(tid, True, 0.0, deadline.deadline_at,
                             ReasonCode.WALL_CLOCK.value, at)

    # ------------------------------------------------------------ 在跑计数
    def begin_operation(self, task_id: Any) -> bool:
        """登记一次"任务自有的在跑操作"；已经在收尾 → 拒绝（不再下发新工作）。"""
        tid = str(task_id)
        state = self._state(tid)
        with self._lock:
            if state.settling or state.finalized:
                return False
            state.inflight += 1
            return True

    def end_operation(self, task_id: Any) -> int:
        """结束一次在跑操作；返回剩余在跑数（不会掉到负数）。"""
        tid = str(task_id)
        state = self._state(tid)
        with self._lock:
            state.inflight = max(0, state.inflight - 1)
            return state.inflight

    def inflight(self, task_id: Any) -> int:
        if self._inflight_fn is not None:
            try:
                value = self._inflight_fn(str(task_id))
            except Exception as exc:  # noqa: BLE001 外部计数抖动不能拖垮收尾
                logger.warning("inflight provider failed for %s: %s", task_id, exc)
                value = None
            if value is not None:
                try:
                    return max(0, int(value))
                except (TypeError, ValueError):
                    logger.warning("inflight provider returned %r for %s", value, task_id)
        with self._lock:
            state = self._states.get(str(task_id))
            return int(state.inflight) if state else 0

    def can_dispatch(self, task_id: Any, *, now: Optional[float] = None) -> bool:
        """dispatch 侧的下发闸门：收尾中/已定终态/已过墙钟 → 一律不许再下发。"""
        tid = str(task_id)
        state = self.state(tid)
        if state is not None and (state.settling or state.finalized):
            return False
        if self._store.get(tid) is not None:
            return False
        return not self.check_deadline(tid, now=now).expired

    # ------------------------------------------------------------ 结果记账
    def record_result(self, task_id: Any, *, intent_id: Any = "", outcome: str = "done",
                      ok: bool = True, detail: Optional[Mapping[str, Any]] = None,
                      now: Optional[float] = None) -> ResultAccount:
        """一条 intent 结果的命运裁决：收尾前正常记账；drain 中照样记账；收尾后丢弃+计数。

        「超时不是崩溃」的全部要求就在这里：drain 期间到达的结果**不许**被当成
        噪声丢掉（否则 worker 白干、账目对不上）；而收尾之后的结果**必须**丢弃
        （否则 stopped 的任务会被一条晚到的成功改回 running），但丢弃要留痕。
        """
        tid = str(task_id)
        iid = str(intent_id or "")
        at = float(self.now() if now is None else now)
        state = self._state(tid)
        recorded = self._store.get(tid)
        if state.finalized or recorded is not None:
            with self._lock:
                state.late_results += 1
                self._dropped_total += 1
            self._emit("late_result_dropped", task_id=tid, intent_id=iid,
                       outcome=str(outcome), at=at, detail=dict(detail or {}))
            return ResultAccount(tid, iid, accepted=False, counted=False, dropped=True,
                                 phase=_phase_value(state.phase),
                                 reason="finalized" if state.finalized else "terminal_record")
        with self._lock:
            if state.settling:
                state.results_during_drain += 1
                self._drained_total += 1
        phase = _phase_value(state.phase)
        self._emit("result_accounted", task_id=tid, intent_id=iid, outcome=str(outcome),
                   ok=bool(ok), phase=phase, at=at, detail=dict(detail or {}))
        return ResultAccount(tid, iid, accepted=True, counted=True, dropped=False,
                             phase=phase,
                             reason="settling_drain" if state.settling else "running")

    def note_stagnation(self, task_id: Any, *, consecutive: int,
                        now: Optional[float] = None) -> dict[str, Any]:
        """空转交接：dispatch 判定"连续 k 次没有进展"后把任务交给超时链。

        这里**不直接收尾**：stagnation 只说明"没进展"，墙钟才是收尾的合法依据。
        只有截止点已经进入 drain 宽限期（``remaining <= drain_grace_sec``）时，
        ``escalated`` 才为 True —— 也就是说它很快就会被 watchdog 收掉，不需要
        在空转判定里另造一条终止通道。
        """
        tid = str(task_id)
        at = float(self.now() if now is None else now)
        state = self._state(tid)
        with self._lock:
            state.stagnation = max(int(state.stagnation), int(consecutive))
        check = self.check_deadline(tid, now=at)
        escalated = bool(check.expired) or (
            check.remaining != float("inf") and check.remaining <= self.config.drain_grace_sec)
        payload = {"task_id": tid, "consecutive": int(consecutive), "escalated": escalated,
                   "remaining": check.remaining, "phase": _phase_value(state.phase), "at": at}
        self._emit("stagnation_handoff", **payload)
        return payload

    # ------------------------------------------------------------ 收尾四阶段
    def mark_settling(self, task_id: Any, *, now: Optional[float] = None) -> bool:
        """翻 settling 开关；**只有第一个调用者拿到 True**（ARTEX ``markSettling``）。"""
        tid = str(task_id)
        at = float(self.now() if now is None else now)
        state = self._state(tid)
        with self._lock:
            if state.finalized or state.settling:
                return False
        state.advance(SettlePhase.SETTLING, now=at)
        self._emit("settling", task_id=tid, at=at)
        return True

    def is_settling(self, task_id: Any) -> bool:
        state = self.state(task_id)
        return bool(state and state.settling)

    async def drain(self, task_id: Any, *, now: Optional[float] = None) -> DrainReport:
        """阶段 ②：等在跑 worker 结束；超过 ``drain_grace_sec`` 就硬停（不无限等）。"""
        tid = str(task_id)
        state = self._state(tid)
        if _phase_value(state.phase) == SettlePhase.SETTLING.value:
            state.advance(SettlePhase.DRAIN, now=self.now() if now is None else float(now))
        elif not state.settling and not state.finalized:
            raise IllegalPhaseTransition(tid, state.phase, SettlePhase.DRAIN,
                                         "drain requires settling")
        started = float(self.now() if now is None else now)
        hard_stop = started + float(self.config.drain_grace_sec)
        polls = 0
        forced = False
        while True:
            remaining_inflight = self.inflight(tid)
            if remaining_inflight <= 0:
                break
            if polls >= int(self.config.max_drain_polls):
                forced = True
                logger.warning("engine timeout: task %s drain poll cap %s reached",
                               tid, self.config.max_drain_polls)
                break
            current = self.now()
            if current >= hard_stop:
                forced = True
                break
            polls += 1
            await self._sleep(min(float(self.config.drain_poll_sec), hard_stop - current))
        if forced:
            logger.warning("engine timeout: task %s drain timeout (%.1fs), hard stop",
                           tid, self.config.drain_grace_sec)
            self._emit("drain_forced", task_id=tid, inflight=self.inflight(tid))
            if self._cancel is not None:
                try:
                    await _maybe_await(self._cancel(tid))
                except Exception as exc:  # noqa: BLE001 硬停失败也要往下走（终态必须落）
                    logger.warning("engine timeout: cancel %s failed: %s", tid, exc)
            # 硬 cancel 之后再给 worker 一点时间把结果落库（ARTEX 3s）
            await self._sleep(float(self.config.hard_stop_wait_sec))
        ended = self.now()
        state.drain_ended_at = ended
        remaining = self.inflight(tid)
        report = DrainReport(tid, forced=forced, waited=max(0.0, ended - started),
                             polls=polls, remaining_inflight=remaining, at=ended)
        self._emit("drained", task_id=tid, forced=forced, waited=report.waited,
                   polls=polls, remaining=remaining)
        return report

    async def _collect_evidence(self, task_id: str) -> VerdictEvidence:
        """读证据视图；读不到就返回"空视图"（**不**伪造 ``blocked_reason``）。

        为什么不能把读失败写成 ``blocked_reason``：``blocked_reason`` 表示"任务本身
        被卡住了"，会把终态判成 ``failed``。一次 context API 抖动不该决定任务的生死，
        所以读失败只是"没有证据"，按 ``final_verdict_no_evidence`` 收尾（stopped）。
        """
        if self._evidence_fn is None:
            return VerdictEvidence()
        try:
            view = await _maybe_await(self._evidence_fn(task_id))
        except Exception as exc:  # noqa: BLE001 证据读不到 → 按"没有证据"判定，不炸链
            logger.warning("engine timeout: evidence for %s failed: %s", task_id, exc)
            return VerdictEvidence()
        if isinstance(view, VerdictEvidence):
            return view
        if isinstance(view, Mapping):
            return VerdictEvidence.from_context(view)
        return VerdictEvidence()

    async def settle(self, task_id: Any, *, now: Optional[float] = None,
                     evidence: Optional[VerdictEvidence] = None) -> SettleReport:
        """跑完整条收尾链（四阶段），**幂等**：第二次调用只会拿到 ``already``。"""
        tid = str(task_id)
        at = float(self.now() if now is None else now)
        state = self._state(tid)
        recorded = self._store.get(tid)
        if state.finalized or recorded is not None:
            status = recorded.status if recorded is not None else state.status
            reason = recorded.reason if recorded is not None else state.reason
            state.finalized = True
            if recorded is not None:
                state.status, state.reason = recorded.status, recorded.reason
            return SettleReport(tid, finalized=False, already=True, status=status or "stopped",
                                reason=reason or ReasonCode.ALREADY_TERMINAL.value,
                                phase_history=tuple(state.phase_history),
                                late_results=state.late_results,
                                results_during_drain=state.results_during_drain, at=at)
        if not self.mark_settling(tid, now=at):
            return SettleReport(tid, finalized=False, already=True, status=state.status,
                                reason=ReasonCode.ALREADY_SETTLING.value,
                                phase_history=tuple(state.phase_history),
                                late_results=state.late_results,
                                results_during_drain=state.results_during_drain, at=at)
        state.attempts += 1
        # 阶段 ② drain
        drained = await self.drain(tid, now=self.now())
        # 阶段 ③ 终局判定（只读证据）
        state.advance(SettlePhase.VERDICT, now=self.now())
        view = evidence if isinstance(evidence, VerdictEvidence) else None
        if view is None:
            view = await self._collect_evidence(tid)
        verdict = final_verdict(tid, evidence=view, now=self.now(),
                                drain_forced=drained.forced, wall_clock=True)
        state.verdict = verdict
        # 阶段 ④ 定终态：CAS 抢写权 → 写回终态 + 原因码
        won = self._store.claim(tid, status=verdict.status, reason=verdict.reason,
                                at=self.now(), codes=verdict.codes)
        write_ok = False
        if won and self._finalize is not None:
            try:
                write_ok = bool(await _maybe_await(self._finalize(tid, verdict.status,
                                                                 verdict.reason)))
            except Exception as exc:  # noqa: BLE001 写终态失败要留痕，但不回滚本地状态
                logger.warning("engine timeout: finalize %s failed: %s", tid, exc)
                self._emit("finalize_failed", task_id=tid, error=f"{type(exc).__name__}: {exc}")
        state.advance(SettlePhase.TERMINAL, now=self.now())
        with self._lock:
            state.finalized = True
            state.finalize_won = bool(won)
            state.status, state.reason = verdict.status, verdict.reason
            if won:
                self._settled_total += 1
        self._emit("settled", task_id=tid, status=verdict.status, reason=verdict.reason,
                   codes=list(verdict.codes), won=bool(won), write_ok=write_ok,
                   phases=list(state.phase_history), forced=drained.forced)
        return SettleReport(tid, finalized=True, already=not won, status=verdict.status,
                            reason=verdict.reason, phase_history=tuple(state.phase_history),
                            drain=drained, verdict=verdict, write_ok=write_ok,
                            late_results=state.late_results,
                            results_during_drain=state.results_during_drain,
                            at=self.now())

    async def watchdog_scan(self, *, now: Optional[float] = None,
                            tasks: Optional[Iterable[Any]] = None) -> WatchdogReport:
        """一次扫描（tick 里每轮调一次）：登记新任务 → 逐一看期限 → 到点的收尾。

        ``tasks`` 给了就顺手登记（``taskId``/``createdAt``/``timeoutSeconds``）；
        没给就只看已登记的任务 —— 重启后仍然靠已登记/已落库的截止点工作。
        """
        at = float(self.now() if now is None else now)
        registered = 0
        if tasks is not None:
            for task in tasks:
                before = len(self.deadlines())
                if self.register_task(task, now=at) is not None and len(self.deadlines()) > before:
                    registered += 1
        self._scans += 1
        checked = 0
        expired: list[str] = []
        settled: list[SettleReport] = []
        skipped: list[tuple[str, str]] = []
        for tid in list(self.deadlines()):
            checked += 1
            check = self.check_deadline(tid, now=at)
            if not check.expired:
                continue
            expired.append(tid)
            report = await self.settle(tid, now=at)
            if report.finalized:
                settled.append(report)
            else:
                skipped.append((tid, report.reason))
        if settled:
            logger.info("engine timeout: watchdog settled %s task(s): %s",
                        len(settled), [r.task_id for r in settled])
        return WatchdogReport(at=at, registered=registered, checked=checked,
                              expired=tuple(expired), settled=tuple(settled),
                              skipped=tuple(skipped))

    # ------------------------------------------------------------ 统计
    def stats(self) -> dict[str, Any]:
        """结构化统计（每任务相位 + 全链计数），供巡检/报告直接读。"""
        with self._lock:
            phases: dict[str, int] = {name: 0 for name in PHASE_ORDER}
            for state in self._states.values():
                phases[_phase_value(state.phase)] = phases.get(_phase_value(state.phase), 0) + 1
            return {
                "name": self.name,
                "config": self.config.as_dict(),
                "tasks": len(self._states),
                "registered": len(self.deadlines()),
                "phases": phases,
                "settling": sum(1 for st in self._states.values() if st.settling),
                "finalized": sum(1 for st in self._states.values() if st.finalized),
                "settled_total": self._settled_total,
                "results_during_drain": self._drained_total,
                "late_results_dropped": self._dropped_total,
                "scans": self._scans,
                "events": len(self._events),
                "terminal_records": len(self._store.all()),
            }


__all__ = [
    "CREATED_AT_KEYS",
    "DEFAULT_DRAIN_GRACE_SEC",
    "DEFAULT_DRAIN_POLL_SEC",
    "DEFAULT_HARD_STOP_WAIT_SEC",
    "DEFAULT_MAX_DRAIN_POLLS",
    "DEFAULT_WALL_CLOCK_SEC",
    "DeadlineCheck",
    "DeadlineConfig",
    "DrainReport",
    "ENV_DRAIN_GRACE_SEC",
    "ENV_DRAIN_POLL_SEC",
    "ENV_HARD_STOP_WAIT_SEC",
    "ENV_TERMINAL_DB",
    "ENV_WALL_CLOCK_SEC",
    "FinalVerdict",
    "IllegalPhaseTransition",
    "MemoryTerminalStore",
    "PHASE_ORDER",
    "ReasonCode",
    "ResultAccount",
    "SQLiteTerminalStore",
    "SettlePhase",
    "SettleReport",
    "SettleState",
    "TERMINAL_STATUSES",
    "TaskDeadline",
    "TerminalRecord",
    "TerminalStatus",
    "TerminalStore",
    "TimeoutChain",
    "VerdictEvidence",
    "WatchdogReport",
    "deadline_config_from_env",
    "final_verdict",
    "open_terminal_store",
    "parse_timestamp",
    "task_id_of",
]
