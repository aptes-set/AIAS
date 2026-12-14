"""A1-01：引擎控制面（ARTEX ``server/engine.go`` 对照）。

AIAS 的推理 worker 原来是"一 tick 一 step"的无状态循环：没有任务级暂停/删除屏障，
没有"上一次真正有活动是什么时候"的心跳，也没有把"只思考、不动手"的空转回合续跑。
本模块把这些引擎级语义收拢成一个小而完整的控制面，并接到 worker / reasoner 的真实
调用链上（不是只给测试用的旁路实现）。

对齐的 ARTEX 接口组
===================

* **任务级屏障**：``pause`` / ``resume`` / ``begin_delete`` / ``abort_delete`` /
  ``is_paused`` / ``is_deleting`` / ``can_run``。暂停与删除期间 worker 不得开始新的
  step；删除屏障安装后连 ``resume`` 也不得放行（与 ARTEX 相同，避免清理过程中
  planner 重新进入）。
* **活动心跳**：``touch`` / ``last_activity`` / ``begin_llm_call`` / ``end_llm_call`` /
  ``active_llm_calls`` / ``next_planner_round``。有 LLM 调用在跑与"循环活着但空闲"
  是两件事，分开记才能让 UI/调度器看出真实状态。
* **错误分类**：``is_fk_violation`` / ``drop_reason`` / ``bump_drop`` /
  ``is_retryable_model_error``。数据库外键/唯一冲突导致的"活动写丢"要按原因计数，
  不靠 raw error 文本 grep；模型错误只有在"外部抖动、任务路由器没接管"时才可重试。
* **空转回合**：``is_thinking_only_turn`` / ``observe_empty_turn`` / ``EMPTY_TURN_NUDGE``。
  模型一轮只吐思考、不吐正文也不调工具时，补一条"直接执行下一步"的提醒；每个
  intent 的续跑次数有上限，模型真正产出一轮后额度刷新。

状态全部在进程内（与 ARTEX 的 ``sync.Map`` 一致），worker 可多实例部署时由 leader /
intent 两层租约决定谁在跑；控制面只负责单实例内的并发安全。锁内不做 I/O、不调用
外部回调；取消回调与状态变更分开执行，避免回调重入死锁。
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Iterable, Mapping, Optional

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------- 常量
MODEL_ERROR_RETRIES = 2
DEFAULT_EMPTY_TURN_NUDGES = 2
DEFAULT_HEARTBEAT_SEC = 30.0

#: ARTEX ``engine.go`` 的空转续跑指令，保持语义一致。
EMPTY_TURN_NUDGE = (
    "【空转提醒】你上一轮只输出了思考过程，既没有给出正文回复，也没有调用任何工具，"
    "这一轮等于没有产出。请直接执行你刚才想好的下一步：要么调用工具，要么给出结论文字。"
    "不要重复思考。"
)

#: 可能代表"已产出"的字段（DecisionFrame 与通用 assistant message 都覆盖）。
_ACTION_KEYS = (
    "content", "text", "tool_calls", "tool_uses", "tool", "tools", "next_action",
    "options", "decision", "current_hypothesis", "claim", "frame", "action",
    "choices", "message",
)
_THOUGHT_KEYS = (
    "reasoning", "reasoning_content", "thinking", "thought", "thoughts",
    "reasoning_text", "analysis",
)
_TASK_ROUTER_MARKERS = (
    "insufficient_quota", "quota_exceeded", "quota exhausted",
    "task router", "llm chain exhausted", "chain_exhausted",
)
_CREDENTIAL_MARKERS = (
    "401", "403", "invalid_api_key", "invalid api key", "authentication",
    "unauthorized", "no permission for model",
)


class EngineControlError(RuntimeError):
    """控制面拒绝某次状态迁移（调用方不得把它当成功）。"""


class EngineErrorKind(str, Enum):
    """worker 异常 / 活动写失败的稳定分类码。"""

    CREDENTIALS = "credentials"
    RETRYABLE_MODEL = "retryable_model"
    FK_VIOLATION = "fk_violation"
    UNIQUE_VIOLATION = "unique_violation"
    STORAGE = "storage"
    TASK_ROUTER = "task_router"
    NON_RETRYABLE = "non_retryable"


# ---------------------------------------------------------------- 基础工具
def preview(text: Any, limit: int = 160) -> str:
    """把多行摘要压成一行，供日志/事件使用；按字符数截断（不拆代理对）。"""
    collapsed = " ".join(str(text or "").replace("\r", " ").replace("\n", " ").split())
    if limit <= 0:
        return ""
    if len(collapsed) <= limit:
        return collapsed
    return collapsed[:limit] + "…"


def _iter_chain(exc: BaseException | None) -> Iterable[BaseException]:
    """遍历异常链（cause / context），带 visited 防止自引用。"""
    seen: set[int] = set()
    current = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        yield current
        current = current.__cause__ or current.__context__


def _first_str(obj: Any, *names: str) -> str:
    for name in names:
        value = getattr(obj, name, None)
        if isinstance(value, str) and value:
            return value
    return ""


def _sqlstate(exc: BaseException | None) -> str:
    """PostgreSQL SQLSTATE / psycopg pgcode / SQLite extended code。"""
    if exc is None:
        return ""
    for item in _iter_chain(exc):
        for name in ("sqlstate", "pgcode"):
            value = _first_str(item, name)
            if value:
                return value
        code = getattr(item, "code", None)
        if isinstance(code, str) and len(code) == 5 and code.isalnum():
            return code
    return ""


def _sqlite_errorcode(exc: BaseException | None) -> int | None:
    import sqlite3

    if exc is None:
        return None
    for item in _iter_chain(exc):
        if isinstance(item, sqlite3.Error):
            code = getattr(item, "sqlite_errorcode", None)
            if isinstance(code, int):
                return code
    return None


def _looks_like_foreign_key(message: str) -> bool:
    low = message.lower()
    return "foreign key constraint" in low or "foreign key violation" in low


def _looks_like_unique(message: str) -> bool:
    low = message.lower()
    return "unique constraint" in low or "duplicate key" in low or "unique violation" in low


def is_fk_violation(exc: BaseException | None) -> bool:
    """是否外键冲突（PostgreSQL 23503；SQLite 19 的 extended code 787）。"""
    if exc is None:
        return False
    if _sqlstate(exc) == "23503":
        return True
    code = _sqlite_errorcode(exc)
    if code is not None and (code & 0xFF) == 19 and code == 787:
        return True
    return any(_looks_like_foreign_key(str(item)) for item in _iter_chain(exc))


def drop_reason(exc: BaseException | str | None) -> str:
    """活动/证据写失败的分组键：同一原因聚合计数，日志里不靠 raw error 文本。"""
    if isinstance(exc, str):
        text = exc.strip()
        if not text:
            return "write_error"
        if _looks_like_foreign_key(text):
            return "fk_violation(23503,父exploration不存在)"
        if _looks_like_unique(text):
            return "unique_violation(23505)"
        return text
    if exc is None:
        return "write_error"
    state = _sqlstate(exc)
    if state == "23503" or is_fk_violation(exc):
        return "fk_violation(23503,父exploration不存在)"
    if state == "23505":
        return "unique_violation(23505)"
    if state:
        return f"pg_error({state})"
    code = _sqlite_errorcode(exc)
    if code is not None:
        base = code & 0xFF
        if base == 19 and code in (1555, 2067, 2579):
            return f"unique_violation(sqlite:{code})"
        if base == 19 and code == 787:
            return "fk_violation(sqlite:787)"
        return f"sqlite_error({code})"
    return "write_error"


def _http_status(exc: BaseException) -> int | None:
    for item in _iter_chain(exc):
        for attr in ("status_code", "status", "http_status"):
            value = getattr(item, attr, None)
            if isinstance(value, int) and 100 <= value <= 599:
                return value
        response = getattr(item, "response", None)
        if response is not None:
            value = getattr(response, "status_code", None)
            if isinstance(value, int):
                return value
    return None


def _is_credentials(exc: BaseException) -> bool:
    try:
        from .llm_errors import is_credentials_error

        if is_credentials_error(exc):
            return True
    except Exception:  # noqa: BLE001 - 导入失败时退回本模块的保守判定
        pass
    for item in _iter_chain(exc):
        name = type(item).__name__.lower()
        if "credential" in name or "auth" in name and "error" in name:
            return True
        text = str(item).lower()
        if any(marker in text for marker in _CREDENTIAL_MARKERS):
            return True
        if _http_status(item) in (401, 403):
            return True
    return False


def is_task_router_error(exc: BaseException | str | None) -> bool:
    """是否已被任务级路由器处理（配额耗尽/链耗尽），不得整段重放。"""
    if exc is None:
        return False
    texts = [str(exc)] if isinstance(exc, str) else [str(x) for x in _iter_chain(exc)]
    return any(marker in text.lower() for text in texts for marker in _TASK_ROUTER_MARKERS)


def is_retryable_model_error(exc: BaseException | str | None) -> bool:
    """ARTEX ``retryableWorkerModelError`` 的 Python 版。

    只重试"外部模型抖动"：超时、连接错误、429/5xx。凭据错误、4xx 协议错误以及
    任务路由器已接管的配额/链耗尽都返回 False —— 再跑一遍只会烧配额或重复计费。
    """
    if exc is None:
        return False
    if isinstance(exc, str):
        reason = exc.strip().lower()
        if reason in ("model_error", "model error", "provider_error"):
            return True
        return False
    if _is_credentials(exc) or is_task_router_error(exc):
        return False
    status = _http_status(exc)
    if status is not None:
        return status in (408, 409, 425, 429) or status >= 500
    for item in _iter_chain(exc):
        name = type(item).__name__.lower()
        if any(token in name for token in ("timeout", "connecterror", "connectionerror",
                                           "remoteprotocolerror", "readerror", "networkerror")):
            return True
        module = type(item).__module__ or ""
        if module.startswith("httpx") or module.startswith("httpcore"):
            return True
        text = str(item).lower()
        if "model_error" in text or "model error" in text:
            return True
    return False


def classify_worker_error(exc: BaseException | None) -> EngineErrorKind:
    """worker 侧异常 → 稳定分类码；顺序固定，先判已被接管的错误。"""
    if exc is None:
        return EngineErrorKind.NON_RETRYABLE
    if _is_credentials(exc):
        return EngineErrorKind.CREDENTIALS
    if is_task_router_error(exc):
        return EngineErrorKind.TASK_ROUTER
    if is_fk_violation(exc):
        return EngineErrorKind.FK_VIOLATION
    if _sqlstate(exc) == "23505" or _looks_like_unique(str(exc)):
        return EngineErrorKind.UNIQUE_VIOLATION
    if _sqlstate(exc):
        return EngineErrorKind.STORAGE
    if is_retryable_model_error(exc):
        return EngineErrorKind.RETRYABLE_MODEL
    return EngineErrorKind.NON_RETRYABLE


# ---------------------------------------------------------------- 空转回合
def _meaningful(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, tuple, set, dict)):
        return bool(value)
    return True


def is_thinking_only_turn(turn: Any) -> bool:
    """最近一轮 assistant 是否"只思考、没有正文也没有工具调用"。

    支持三种真实输入形态：
    1. ARTEX/OpenAI 风格的 assistant message 列表（取最后一条 assistant）；
    2. LLM message dict（``content`` / ``tool_calls`` / ``reasoning_content``）；
    3. AIAS ``LLMClient.parse_json`` 的返回值（空响应 → ``{}``）。
    """
    if turn is None:
        return True
    if isinstance(turn, str):
        return not turn.strip()
    if isinstance(turn, (list, tuple)):
        for item in reversed(turn):
            if not isinstance(item, Mapping):
                continue
            if str(item.get("role") or "").lower() not in ("", "assistant"):
                continue
            return is_thinking_only_turn(item)
        return False
    if not isinstance(turn, Mapping):
        return not bool(turn)

    if not turn:
        return True

    has_action = False
    for key in _ACTION_KEYS:
        if key in turn and _meaningful(turn.get(key)):
            # OpenAI tool_calls 为空列表不算产出；reasoning_content 不属于动作字段。
            has_action = True
            break
    if has_action:
        return False

    if any(_meaningful(turn.get(key)) for key in _THOUGHT_KEYS):
        return True

    # 没有任何动作字段、也没有任何非空内容 → 空回复（content="" / tool_calls=[]）。
    if not any(_meaningful(value) for key, value in turn.items()
               if str(key).lower() not in {"role", "id", "model"}):
        return True

    # 只有未知的 thought-ish 字段（例如 provider 返回 {"analysis": ...}）也算空转；
    # 其余有内容但无动作字段的响应仍交给下游 schema 校验，避免误报。
    keys = {str(k).lower() for k in turn}
    if keys and keys <= set(_THOUGHT_KEYS) | {"role", "id", "model", "usage"}:
        return True
    return False


# ---------------------------------------------------------------- 状态
@dataclass
class TaskEngineState:
    """单个任务的引擎状态；只由 ``EngineControl`` 加锁读写。"""

    started: bool = False
    paused: bool = False
    deleting: bool = False
    stopped: bool = False
    last_activity: float = 0.0
    active_llm_calls: int = 0
    planner_round: int = 0
    drop_total: int = 0
    drop_counts: dict[str, int] = field(default_factory=dict)
    empty_turns: int = 0
    nudges: int = 0
    exec_generation: int = 0
    cancel: Optional[Callable[[str], None]] = None

    def as_dict(self, task_id: str, now: float) -> dict[str, Any]:
        return {
            "task_id": task_id,
            "started": self.started,
            "paused": self.paused,
            "deleting": self.deleting,
            "stopped": self.stopped,
            "last_activity": self.last_activity,
            "idle_seconds": max(0.0, now - self.last_activity) if self.last_activity else None,
            "active_llm_calls": self.active_llm_calls,
            "planner_round": self.planner_round,
            "drop_total": self.drop_total,
            "drop_counts": dict(self.drop_counts),
            "empty_turns": self.empty_turns,
            "nudges": self.nudges,
        }


class EngineControl:
    """进程内引擎控制面（线程安全；不持有 asyncio 事件循环）。"""

    def __init__(self, *, clock: Callable[[], float] | None = None,
                 empty_turn_nudges: int = DEFAULT_EMPTY_TURN_NUDGES,
                 heartbeat_sec: float = DEFAULT_HEARTBEAT_SEC) -> None:
        if isinstance(empty_turn_nudges, bool) or int(empty_turn_nudges) < 0:
            raise ValueError("empty_turn_nudges must be >= 0")
        if float(heartbeat_sec) <= 0:
            raise ValueError("heartbeat_sec must be > 0")
        self._clock = clock or time.time
        self.empty_turn_nudges = int(empty_turn_nudges)
        self.heartbeat_sec = float(heartbeat_sec)
        self._lock = threading.RLock()
        self._states: dict[str, TaskEngineState] = {}

    # ------------------------------------------------------------ 内部
    def _state(self, task_id: str, *, create: bool = True) -> TaskEngineState | None:
        key = str(task_id or "")
        if not key:
            raise ValueError("task_id must be non-empty")
        state = self._states.get(key)
        if state is None and create:
            state = TaskEngineState()
            self._states[key] = state
        return state

    # ------------------------------------------------------------ 生命周期/屏障
    def start(self, task_id: str) -> bool:
        """幂等启动：已启动或处于删除屏障时返回 False（与 ARTEX Run 对齐）。"""
        with self._lock:
            state = self._state(task_id)
            assert state is not None
            if state.deleting or state.started:
                return False
            state.started = True
            state.stopped = False
            state.last_activity = self._clock()
            return True

    def stop_task(self, task_id: str) -> None:
        """任务永久停止并清理状态（删除完成/进程内回收时调用）。"""
        key = str(task_id or "")
        with self._lock:
            state = self._states.pop(key, None)
            if state is not None:
                state.stopped = True
                state.deleting = True
                state.paused = True
                state.started = False
                state.cancel = None

    def can_run(self, task_id: str) -> bool:
        """worker 开始新 step 前的闸门：暂停/删除/停止任一成立都拒绝。"""
        with self._lock:
            state = self._states.get(str(task_id or ""))
            if state is None:
                return True
            return not (state.paused or state.deleting or state.stopped)

    def pause(self, task_id: str, cause: str = "paused") -> bool:
        """暂停任务并在有在跑执行体时请求取消；返回是否由未暂停变为暂停。"""
        callback: Callable[[str], None] | None = None
        with self._lock:
            state = self._state(task_id)
            assert state is not None
            changed = not state.paused
            state.paused = True
            callback = state.cancel
        if callback is not None:
            self._invoke_cancel(callback, cause)
        return changed

    def resume(self, task_id: str) -> bool:
        """解除用户暂停；删除屏障安装期间拒绝放行（返回 False）。"""
        with self._lock:
            state = self._state(task_id)
            assert state is not None
            if state.deleting:
                return False
            was = state.paused
            state.paused = False
            state.stopped = False
            state.last_activity = self._clock()
            return was

    def begin_delete(self, task_id: str) -> bool:
        """安装删除屏障（幂等）：标记 deleting+paused 并取消在跑执行体。"""
        callback: Callable[[str], None] | None = None
        with self._lock:
            state = self._state(task_id)
            assert state is not None
            if state.deleting:
                return False
            state.deleting = True
            state.paused = True
            callback = state.cancel
        if callback is not None:
            self._invoke_cancel(callback, "deleted")
        return True

    def abort_delete(self, task_id: str, keep_paused: bool = False) -> bool:
        """删除失败时撤销屏障；keep_paused=True 保留暂停（用户本来就是暂停态）。"""
        with self._lock:
            state = self._states.get(str(task_id or ""))
            if state is None or not state.deleting:
                return False
            state.deleting = False
            if not keep_paused:
                state.paused = False
                state.last_activity = self._clock()
            return True

    def is_paused(self, task_id: str) -> bool:
        with self._lock:
            state = self._states.get(str(task_id or ""))
            return bool(state and state.paused)

    def is_deleting(self, task_id: str) -> bool:
        with self._lock:
            state = self._states.get(str(task_id or ""))
            return bool(state and state.deleting)

    def is_started(self, task_id: str) -> bool:
        with self._lock:
            state = self._states.get(str(task_id or ""))
            return bool(state and state.started)

    # ------------------------------------------------------------ 心跳/活动
    def touch(self, task_id: str) -> None:
        with self._lock:
            state = self._state(task_id)
            assert state is not None
            state.last_activity = self._clock()

    def last_activity(self, task_id: str) -> float:
        with self._lock:
            state = self._states.get(str(task_id or ""))
            return float(state.last_activity) if state else 0.0

    def idle_seconds(self, task_id: str) -> float | None:
        with self._lock:
            state = self._states.get(str(task_id or ""))
            if state is None or not state.last_activity:
                return None
            return max(0.0, self._clock() - state.last_activity)

    def heartbeat_stale(self, task_id: str) -> bool:
        idle = self.idle_seconds(task_id)
        return idle is not None and idle > self.heartbeat_sec

    def begin_llm_call(self, task_id: str) -> int:
        with self._lock:
            state = self._state(task_id)
            assert state is not None
            state.active_llm_calls += 1
            state.last_activity = self._clock()
            return state.active_llm_calls

    def end_llm_call(self, task_id: str) -> int:
        with self._lock:
            state = self._states.get(str(task_id or ""))
            if state is None:
                return 0
            state.active_llm_calls = max(0, state.active_llm_calls - 1)
            state.last_activity = self._clock()
            return state.active_llm_calls

    def active_llm_calls(self, task_id: str) -> int:
        with self._lock:
            state = self._states.get(str(task_id or ""))
            return int(state.active_llm_calls) if state else 0

    def next_planner_round(self, task_id: str) -> int:
        with self._lock:
            state = self._state(task_id)
            assert state is not None
            state.planner_round += 1
            return state.planner_round

    # ------------------------------------------------------------ 执行取消
    def register_exec(self, task_id: str,
                      cancel: Callable[[str], None] | None) -> int:
        """登记当前执行体的取消回调，返回 generation；不清除已有回调。"""
        if cancel is not None and not callable(cancel):
            raise TypeError("cancel must be callable or None")
        with self._lock:
            state = self._state(task_id)
            assert state is not None
            state.exec_generation += 1
            if cancel is not None:
                state.cancel = cancel
            return state.exec_generation

    def clear_exec(self, task_id: str, generation: int | None = None) -> bool:
        """清除取消回调；传 generation 时只清除同一代（防止旧执行体清掉新回调）。"""
        with self._lock:
            state = self._states.get(str(task_id or ""))
            if state is None:
                return False
            if generation is not None and generation != state.exec_generation:
                return False
            state.cancel = None
            return True

    def cancel_exec(self, task_id: str, cause: str = "cancelled") -> bool:
        with self._lock:
            state = self._states.get(str(task_id or ""))
            callback = state.cancel if state else None
        if callback is None:
            return False
        self._invoke_cancel(callback, cause)
        return True

    @staticmethod
    def _invoke_cancel(callback: Callable[[str], None], cause: str) -> None:
        try:
            callback(cause)
        except Exception as exc:  # noqa: BLE001 - 取消回调故障不得破坏状态迁移
            logger.warning("engine cancel callback failed (%s): %s", cause, exc)

    # ------------------------------------------------------------ 写丢计数
    def bump_drop(self, task_id: str, exc_or_reason: BaseException | str | None) -> int:
        """记录一次活动写丢并返回该任务累计次数。"""
        reason = drop_reason(exc_or_reason)
        with self._lock:
            state = self._state(task_id)
            assert state is not None
            state.drop_total += 1
            state.drop_counts[reason] = state.drop_counts.get(reason, 0) + 1
            return state.drop_total

    def drop_counts(self, task_id: str) -> dict[str, int]:
        with self._lock:
            state = self._states.get(str(task_id or ""))
            return dict(state.drop_counts) if state else {}

    # ------------------------------------------------------------ 空转续跑
    def observe_empty_turn(self, task_id: str, turn: Any) -> bool:
        """观察一轮模型输出；返回 True 表示应该带提醒再试一次。

        * 非空转（真正有正文/工具调用/合法决策）→ 清空该任务的空转与续跑计数；
        * 空转且还没用满 ``empty_turn_nudges`` → 计数 +1，返回 True；
        * 空转但额度用尽 → 返回 False，由上层走 schema 校验/确定性兜底。
        """
        empty = is_thinking_only_turn(turn)
        with self._lock:
            state = self._state(task_id)
            assert state is not None
            if not empty:
                state.empty_turns = 0
                state.nudges = 0
                return False
            state.empty_turns += 1
            if state.nudges >= self.empty_turn_nudges:
                return False
            state.nudges += 1
            return True

    def empty_turn_stats(self, task_id: str) -> tuple[int, int]:
        with self._lock:
            state = self._states.get(str(task_id or ""))
            if state is None:
                return 0, 0
            return state.empty_turns, state.nudges

    # ------------------------------------------------------------ 观测
    def snapshot(self, task_id: str) -> dict[str, Any]:
        with self._lock:
            state = self._states.get(str(task_id or ""))
            if state is None:
                return {"task_id": str(task_id or ""), "known": False}
            data = state.as_dict(str(task_id), self._clock())
            data["known"] = True
            return data

    def known_tasks(self) -> list[str]:
        with self._lock:
            return sorted(self._states)

    def reset(self) -> None:
        with self._lock:
            self._states.clear()


# ---------------------------------------------------------------- 单例
_DEFAULT_LOCK = threading.Lock()
_DEFAULT_CONTROL: EngineControl | None = None


def get_engine_control() -> EngineControl:
    """进程级控制面：worker / reasoner / HTTP 控制路由共用同一份状态。"""
    global _DEFAULT_CONTROL
    with _DEFAULT_LOCK:
        if _DEFAULT_CONTROL is None:
            _DEFAULT_CONTROL = EngineControl()
        return _DEFAULT_CONTROL


def set_engine_control(control: EngineControl | None) -> EngineControl | None:
    """替换进程级控制面（测试/装配用）；返回旧实例。"""
    global _DEFAULT_CONTROL
    with _DEFAULT_LOCK:
        old = _DEFAULT_CONTROL
        _DEFAULT_CONTROL = control
        return old


__all__ = [
    "DEFAULT_EMPTY_TURN_NUDGES", "DEFAULT_HEARTBEAT_SEC", "EMPTY_TURN_NUDGE",
    "EngineControl", "EngineControlError", "EngineErrorKind",
    "MODEL_ERROR_RETRIES", "TaskEngineState", "classify_worker_error", "drop_reason",
    "get_engine_control", "is_fk_violation", "is_retryable_model_error",
    "is_task_router_error", "is_thinking_only_turn", "preview", "set_engine_control",
]
