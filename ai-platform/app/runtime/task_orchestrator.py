"""A1-02：manager 级任务编排（ARTEX ``server/manager.go`` 对照）。

ARTEX 的 ``Manager`` 管三件 AIAS 之前散落的事：

1. **任务生命周期**：任务句柄、置顶/分类/元数据、暂停/排队（admission，FIFO 时间戳）、
   首次运行盖章（first_run_at + deadline_at）、终态 CAS（done/failed/timeout 谁先写谁赢）。
2. **删除两阶段**：任务文件先 ``rename`` 进同盘 staging，数据库/元数据操作成功后再真删
   （``safe_rmtree``），失败则逆序恢复原路径；不会因为中途失败留下半删状态。
3. **触发事件**：worker 完成/finding/目标增删改/取消都记进任务级待处理队列，planner 下一轮
   ``drain_triggers`` 一次取走（debounce 语义；同一批 set_goals 只算一条）。

与 ARTEX 的差异（如实记录）
==========================

* AIAS 的任务状态以 **backend Java TaskRuntime 为准**；本编排器是 worker 侧的
  admission/控制缓存（worker 每 tick 用 ``sync_view`` 同步 backend 视图），不是第二个
  任务数据库。暂停/排队标志与 backend 不同步时，worker 以本编排器为准跳过执行。
* 持久化存储可选（``AIAS_TASK_ORCHESTRATOR_DB``）：默认进程内；给 SQLite 路径后，
  暂停/排队/LLM 链等控制状态跨重启保留。backend 任务状态仍是最终事实来源。
* 文件删除的 staging 使用 ``app.common.safe_rmtree``（唯一删除入口）；不使用裸
  rmtree 调用（SAFE_RMTREE 门禁）。
"""
from __future__ import annotations

import contextlib
import json
import logging
import os
import sqlite3
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Mapping, Optional, Protocol

from app.broadcast import get_broadcaster
from app.common.fs import safe_rmtree

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------- 常量
TERMINAL_STATUSES = frozenset({"done", "stopped", "failed", "timeout", "cancelled"})
VALID_QUEUE_MODES = ("bootstrap", "resume")
DEFAULT_CONCURRENCY_LIMIT = 5
DEFAULT_WORKERS = 3
_DEFAULT_STARTUP = 1000.0


# ---------------------------------------------------------------- 异常
class TaskOrchestratorError(RuntimeError):
    """编排器错误基类。"""


class TaskNotFound(TaskOrchestratorError, LookupError):
    def __init__(self, task_id: str):
        self.task_id = str(task_id)
        super().__init__(f"task {self.task_id} not found")


class TaskLifecycleConflict(TaskOrchestratorError):
    """状态/队列 CAS 失败：调用方必须重新读取，不得把冲突当成功。"""


class InvalidQueueMode(TaskOrchestratorError, ValueError):
    pass


class TaskFileStageError(TaskOrchestratorError):
    pass


def is_terminal_status(status: str | None) -> bool:
    return str(status or "").strip().lower() in TERMINAL_STATUSES


# ---------------------------------------------------------------- 时间/视图
def _timestamp(value: Any, default: float = 0.0) -> float:
    """接受 epoch 秒/毫秒、ISO-8601 字符串（带 Z 或偏移）与 None。"""
    if value in (None, ""):
        return default
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        number = float(value)
        if number > 10_000_000_000:  # 毫秒
            number /= 1000.0
        return number
    text = str(value).strip()
    if not text:
        return default
    try:
        number = float(text)
        if number > 10_000_000_000:
            number /= 1000.0
        return number
    except ValueError:
        pass
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.timestamp()
    except ValueError:
        return default


def _first(mapping: Mapping[str, Any], *keys: str, default: Any = None) -> Any:
    for key in keys:
        if key in mapping and mapping[key] is not None:
            return mapping[key]
    return default


def _int_list(value: Any) -> list[int]:
    out: list[int] = []
    for item in value or []:
        try:
            out.append(int(item))
        except (TypeError, ValueError):
            continue
    return out


# ---------------------------------------------------------------- 任务记录
@dataclass
class TaskRecord:
    """可持久化的任务控制记录（backend TaskView 的超集）。"""

    task_id: str
    name: str = ""
    goal: str = ""
    description: str = ""
    target: str = ""
    mode: str = "auto"
    status: str = "created"
    paused: bool = False
    queued: bool = False
    queued_at_ns: int = 0
    queue_mode: str = ""
    created_at: float = 0.0
    updated_at: float = 0.0
    completed_at: float = 0.0
    first_run_at: float = 0.0
    deadline_at: float = 0.0
    timeout_seconds: int = 0
    plan_heartbeat_seconds: int = 600
    pinned_at: float = 0.0
    category_id: str | None = None
    category_name: str = ""
    llm_profile_id: int | None = None
    llm_profile_ids: list[int] = field(default_factory=list)
    active_llm_profile_id: int | None = None
    llm_chain_revision: int = 0
    llm_failover_state: str = ""
    llm_failover_reason: str = ""
    source_task_ids: list[int] = field(default_factory=list)
    company_ids: list[int] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "TaskRecord":
        data = dict(raw or {})
        known = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        extra = {k: v for k, v in data.items() if k not in known}
        kwargs = {k: v for k, v in data.items() if k in known}
        if extra and "extra" not in kwargs:
            kwargs["extra"] = extra
        rec = cls(**kwargs)
        rec.task_id = str(rec.task_id)
        rec.status = str(rec.status or "created")
        rec.llm_profile_ids = _int_list(rec.llm_profile_ids)
        rec.source_task_ids = _int_list(rec.source_task_ids)
        rec.company_ids = _int_list(rec.company_ids)
        for name in ("created_at", "updated_at", "completed_at", "first_run_at",
                     "deadline_at", "pinned_at"):
            setattr(rec, name, _timestamp(getattr(rec, name)))
        try:
            rec.llm_profile_id = int(rec.llm_profile_id) if rec.llm_profile_id is not None else None
            rec.active_llm_profile_id = (
                int(rec.active_llm_profile_id) if rec.active_llm_profile_id is not None else None)
        except (TypeError, ValueError):
            rec.llm_profile_id = rec.active_llm_profile_id = None
        rec.paused = bool(rec.paused)
        rec.queued = bool(rec.queued)
        rec.queued_at_ns = int(rec.queued_at_ns or 0)
        rec.queue_mode = str(rec.queue_mode or "")
        rec.timeout_seconds = max(0, int(rec.timeout_seconds or 0))
        rec.plan_heartbeat_seconds = max(0, int(rec.plan_heartbeat_seconds or 0))
        rec.llm_chain_revision = max(0, int(rec.llm_chain_revision or 0))
        if "extra" in kwargs and not isinstance(rec.extra, dict):
            rec.extra = dict(kwargs.get("extra") or {})
        return rec

    @classmethod
    def from_view(cls, view: Mapping[str, Any]) -> "TaskRecord":
        """从 backend ``TaskView``（camelCase）或 snake_case 字典建记录。"""
        if not isinstance(view, Mapping):
            raise ValueError("task view must be a mapping")
        task_id = str(_first(view, "taskId", "task_id", "id", default="") or "").strip()
        if not task_id:
            raise ValueError("task view needs taskId/task_id/id")
        raw = {
            "task_id": task_id,
            "name": str(_first(view, "name", default="") or ""),
            "goal": str(_first(view, "goal", default="") or ""),
            "description": str(_first(view, "description", default="") or ""),
            "target": str(_first(view, "target", "url", default="") or ""),
            "mode": str(_first(view, "mode", default="auto") or "auto"),
            "status": str(_first(view, "state", "status", default="created") or "created"),
            "paused": bool(_first(view, "paused", default=False)),
            "queued": bool(_first(view, "queued", default=False)),
            "queued_at_ns": _first(view, "queuedAtNs", "queued_at_ns", default=0) or 0,
            "queue_mode": str(_first(view, "queueMode", "queue_mode", default="") or ""),
            "created_at": _first(view, "createdAt", "created_at", default=0),
            "updated_at": _first(view, "updatedAt", "updated_at", default=0),
            "completed_at": _first(view, "completedAt", "completed_at", default=0),
            "first_run_at": _first(view, "firstRunAt", "first_run_at", default=0),
            "deadline_at": _first(view, "deadlineAt", "deadline_at", default=0),
            "timeout_seconds": _first(view, "timeoutSeconds", "timeout_seconds", default=0),
            "plan_heartbeat_seconds": _first(
                view, "planHeartbeatSeconds", "plan_heartbeat_seconds", default=600),
            "pinned_at": _first(view, "pinnedAt", "pinned_at", default=0),
            "category_id": _first(view, "categoryId", "category_id"),
            "category_name": str(_first(view, "categoryName", "category_name", default="") or ""),
            "llm_profile_id": _first(view, "llmProfileId", "llm_profile_id"),
            "llm_profile_ids": _first(view, "llmProfileIds", "llm_profile_ids", default=[]),
            "active_llm_profile_id": _first(
                view, "activeLlmProfileId", "active_llm_profile_id"),
            "llm_chain_revision": _first(view, "llmChainRevision", "llm_chain_revision", default=0),
            "llm_failover_state": str(_first(
                view, "llmFailoverState", "llm_failover_state", default="") or ""),
            "llm_failover_reason": str(_first(
                view, "llmFailoverReason", "llm_failover_reason", default="") or ""),
            "source_task_ids": _first(view, "sourceTaskIds", "source_task_ids", default=[]),
            "company_ids": _first(view, "companyIds", "company_ids", default=[]),
        }
        return cls.from_dict(raw)


# ---------------------------------------------------------------- 存储
class TaskStore(Protocol):
    def load(self) -> list[TaskRecord]: ...
    def save(self, record: TaskRecord) -> None: ...
    def delete(self, task_id: str) -> None: ...


class MemoryTaskStore:
    """进程内存储；读写都做拷贝，避免外部改到持久层快照。"""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._rows: dict[str, dict[str, Any]] = {}

    def load(self) -> list[TaskRecord]:
        with self._lock:
            return [TaskRecord.from_dict(v) for v in self._rows.values()]

    def save(self, record: TaskRecord) -> None:
        with self._lock:
            self._rows[record.task_id] = record.to_dict()

    def delete(self, task_id: str) -> None:
        with self._lock:
            self._rows.pop(str(task_id), None)


class SQLiteTaskStore:
    """SQLite 存储：表 ``task_control`` (task_id PK, payload JSON)。"""

    def __init__(self, path: str | os.PathLike[str]) -> None:
        raw = str(path or "").strip()
        if not raw:
            raise ValueError("sqlite path must be non-empty")
        self.path = Path(raw)
        if self.path.parent and str(self.path.parent) not in ("", "."):
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS task_control ("
            "task_id TEXT PRIMARY KEY, payload TEXT NOT NULL, updated_at REAL NOT NULL)")
        self._conn.commit()

    def load(self) -> list[TaskRecord]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT payload FROM task_control ORDER BY updated_at DESC").fetchall()
        out: list[TaskRecord] = []
        for (payload,) in rows:
            try:
                out.append(TaskRecord.from_dict(json.loads(payload)))
            except Exception as exc:  # noqa: BLE001 - 坏行跳过但保留其余任务
                logger.warning("skip malformed task_control row: %s", exc)
        return out

    def save(self, record: TaskRecord) -> None:
        payload = json.dumps(record.to_dict(), ensure_ascii=False, default=str)
        with self._lock:
            self._conn.execute(
                "INSERT INTO task_control(task_id, payload, updated_at) VALUES (?,?,?) "
                "ON CONFLICT(task_id) DO UPDATE SET payload=excluded.payload, "
                "updated_at=excluded.updated_at",
                (record.task_id, payload, float(record.updated_at or 0.0)),
            )
            self._conn.commit()

    def delete(self, task_id: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM task_control WHERE task_id=?", (str(task_id),))
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()


# ---------------------------------------------------------------- 两阶段文件删除
def _safe_task_fragment(task_id: str) -> str:
    text = str(task_id or "").strip()
    if not text or text in (".", "..") or any(ch in text for ch in ("/", "\\", ":", "\x00")):
        raise ValueError(f"unsafe task id for file staging: {task_id!r}")
    if ".." in text:
        raise ValueError(f"unsafe task id for file staging: {task_id!r}")
    return text


@dataclass
class StagedMove:
    source: Path
    staged: Path


@dataclass
class TaskFileStage:
    """任务文件的两阶段删除：stage（rename）→ commit（safe_rmtree）/ rollback（逆序恢复）。"""

    stage_dir: Path | None
    parent: Path
    moves: list[StagedMove] = field(default_factory=list)
    deleted: bool = False
    done: bool = False

    def commit(self) -> bool:
        if self.done:
            return True
        if self.stage_dir is None:
            self.done = True
            return True
        ok = safe_rmtree(
            self.stage_dir,
            require_prefix=True,
            prefixes=("task-",),
            must_be_under=(self.parent,),
        )
        if ok:
            self.done = True
            return True
        return False

    def rollback(self) -> None:
        if self.done:
            return
        errors: list[str] = []
        for move in reversed(self.moves):
            if move.source.exists() or move.source.is_symlink():
                errors.append(f"restore destination exists: {move.source}")
                continue
            try:
                move.source.parent.mkdir(parents=True, exist_ok=True)
                os.replace(move.staged, move.source)
            except OSError as exc:  # pragma: no cover - 平台相关
                errors.append(f"restore {move.source}: {exc}")
        if self.stage_dir is not None and self.stage_dir.exists():
            safe_rmtree(
                self.stage_dir,
                require_prefix=True,
                prefixes=("task-",),
                must_be_under=(self.parent,),
            )
        self.done = True
        if errors:
            raise TaskFileStageError("; ".join(errors))


def _stage_targets(data_dir: Path, task_id: str, exploration_id: int | None) -> list[Path]:
    targets: list[Path] = []
    task_dir = data_dir / "tasks" / _safe_task_fragment(task_id)
    if task_dir.exists() or task_dir.is_symlink():
        targets.append(task_dir)
    if exploration_id is not None:
        transcript_dir = data_dir / "transcripts"
        if transcript_dir.is_dir():
            prefix = f"exp{int(exploration_id)}-"
            for entry in sorted(transcript_dir.iterdir(), key=lambda p: p.name):
                if not entry.name.startswith(prefix):
                    continue
                if entry.is_dir() or entry.name.endswith(".jsonl"):
                    targets.append(entry)
    return targets


def stage_task_files(data_dir: str | os.PathLike[str], task_id: str,
                     exploration_id: int | None = None) -> TaskFileStage:
    """把任务 workspace 与归属 transcripts 原子移进同盘 staging 目录。

    任何一次 rename 失败都会把已移动的成员逆序恢复，再抛 ``TaskFileStageError``。
    返回的 stage 未 commit 前原路径不存在；调用方必须显式 commit 或 rollback。
    """
    base = Path(data_dir).expanduser()
    if not str(base).strip():
        raise ValueError("data_dir must be non-empty")
    base = base.resolve()
    targets = _stage_targets(base, task_id, exploration_id)
    if not targets:
        return TaskFileStage(stage_dir=None, parent=base / ".delete-staging",
                             deleted=False, done=True)

    parent = base / ".delete-staging"
    parent.mkdir(parents=True, exist_ok=True)
    stage_dir = Path(os.path.join(str(parent), f"task-{_safe_task_fragment(task_id)}-{uuid.uuid4().hex[:12]}"))
    stage_dir.mkdir(mode=0o700)
    stage = TaskFileStage(stage_dir=stage_dir, parent=parent)
    try:
        for index, source in enumerate(targets):
            staged = stage_dir / f"{index}-{source.name}"
            os.replace(source, staged)
            stage.moves.append(StagedMove(source=source, staged=staged))
    except Exception as exc:  # noqa: BLE001 - 统一恢复后抛领域错误
        try:
            stage.rollback()
        except TaskFileStageError as restore_exc:
            raise TaskFileStageError(
                f"stage task files failed ({exc}); restore failed: {restore_exc}") from exc
        raise TaskFileStageError(f"stage task files failed: {exc}") from exc
    stage.deleted = True
    return stage


def delete_task_files(data_dir: str | os.PathLike[str], task_id: str,
                      exploration_id: int | None = None) -> bool:
    """一步式删除（内部仍走两阶段）；失败时原文件恢复并抛错。"""
    stage = stage_task_files(data_dir, task_id, exploration_id)
    deleted = stage.deleted
    if not stage.commit():
        raise TaskFileStageError(f"could not purge staged files for task {task_id}")
    return deleted


# ---------------------------------------------------------------- 编排器
class TaskOrchestrator:
    """manager 级任务编排：生命周期、admission、队列、删除、触发事件。"""

    def __init__(self, *, store: TaskStore | None = None,
                 clock: Callable[[], float] | None = None,
                 monotonic_ns: Callable[[], int] | None = None,
                 workers: int = DEFAULT_WORKERS,
                 concurrency_limit: int = DEFAULT_CONCURRENCY_LIMIT) -> None:
        self._store = store or MemoryTaskStore()
        self._clock = clock or time.time
        self._monotonic_ns = monotonic_ns or time.monotonic_ns
        self._lock = threading.RLock()
        self._tasks: dict[str, TaskRecord] = {}
        self._active = ""
        self._triggers: dict[str, list[dict[str, Any]]] = {}
        self._file_lock = threading.RLock()
        self._workers = max(1, int(workers))
        self._concurrency_limit = max(1, int(concurrency_limit))
        for record in self._store.load():
            self._tasks[record.task_id] = record
        if self._tasks and not self._active:
            self._active = self._newest_id()

    # ------------------------------------------------------------ 内部
    def _newest_id(self) -> str:
        if not self._tasks:
            return ""
        newest = max(self._tasks.values(), key=lambda r: (r.created_at, r.task_id))
        return newest.task_id

    def _save(self, record: TaskRecord) -> TaskRecord:
        record.updated_at = float(self._clock())
        self._tasks[record.task_id] = record
        self._store.save(record)
        return record

    def _require(self, task_id: str) -> TaskRecord:
        key = str(task_id or "")
        record = self._tasks.get(key)
        if record is None:
            raise TaskNotFound(key)
        return record

    # ------------------------------------------------------------ 查询
    def get(self, task_id: str) -> TaskRecord | None:
        with self._lock:
            return self._tasks.get(str(task_id or ""))

    def require(self, task_id: str) -> TaskRecord:
        with self._lock:
            return self._require(task_id)

    def list_tasks(self) -> list[TaskRecord]:
        with self._lock:
            rows = list(self._tasks.values())
        rows.sort(key=self._sort_key, reverse=True)
        return rows

    @staticmethod
    def _sort_key(record: TaskRecord) -> tuple[int, float, int, str]:
        try:
            numeric = int(str(record.task_id))
        except (TypeError, ValueError):
            numeric = 0
        return (1 if record.pinned_at > 0 else 0, record.pinned_at, numeric, record.task_id)

    def active_task(self) -> TaskRecord | None:
        with self._lock:
            return self._tasks.get(self._active)

    def set_active(self, task_id: str) -> bool:
        with self._lock:
            if str(task_id) not in self._tasks:
                return False
            self._active = str(task_id)
            return True

    def resolve_task(self, task_id: str) -> TaskRecord | None:
        if not task_id or task_id == "active":
            return self.active_task()
        return self.get(task_id)

    def stats(self) -> dict[str, Any]:
        """A1-06：任务编排面的可观测快照（状态分布/暂停/排队/终态/LLM 链耗尽）。"""
        with self._lock:
            by_status: dict[str, int] = {}
            for record in self._tasks.values():
                key = str(record.status or "unknown")
                by_status[key] = by_status.get(key, 0) + 1
            return {
                "total": len(self._tasks),
                "by_status": by_status,
                "paused": sum(1 for r in self._tasks.values() if r.paused),
                "queued": sum(1 for r in self._tasks.values() if r.queued),
                "terminal": sum(1 for r in self._tasks.values()
                                if is_terminal_status(r.status)),
                "pinned": sum(1 for r in self._tasks.values() if r.pinned_at > 0),
                "active": self._active or None,
                "llm_chain_exhausted": sum(
                    1 for r in self._tasks.values()
                    if r.llm_profile_ids and r.active_llm_profile_id is None),
                "pending_triggers": sum(len(v) for v in self._triggers.values()),
                "workers": self._workers,
                "concurrency_limit": self._concurrency_limit,
            }

    # ------------------------------------------------------------ 同步 backend 视图
    def sync_view(self, view: Mapping[str, Any]) -> TaskRecord:
        """把 backend 任务视图并入控制记录；保留本地 paused/queued 控制位。"""
        incoming = TaskRecord.from_view(view)
        explicit_paused = any(k in view for k in ("paused", "Paused"))
        explicit_queued = any(k in view for k in ("queued", "Queued"))
        with self._lock:
            existing = self._tasks.get(incoming.task_id)
            if existing is None:
                record = incoming
                if not record.created_at:
                    record.created_at = float(self._clock())
                self._save(record)
                if not self._active:
                    self._active = record.task_id
                return record
            # backend 是任务内容/状态的权威；控制位在 backend 没显式给时保留本地值。
            existing.name = incoming.name or existing.name
            existing.goal = incoming.goal or existing.goal
            existing.description = incoming.description or existing.description
            existing.target = incoming.target or existing.target
            existing.mode = incoming.mode or existing.mode
            existing.status = incoming.status or existing.status
            existing.created_at = incoming.created_at or existing.created_at
            existing.timeout_seconds = incoming.timeout_seconds or existing.timeout_seconds
            existing.plan_heartbeat_seconds = (
                incoming.plan_heartbeat_seconds or existing.plan_heartbeat_seconds)
            existing.pinned_at = incoming.pinned_at or existing.pinned_at
            existing.category_id = incoming.category_id or existing.category_id
            existing.category_name = incoming.category_name or existing.category_name
            if incoming.llm_profile_ids:
                existing.llm_profile_ids = list(incoming.llm_profile_ids)
            if incoming.llm_profile_id is not None:
                existing.llm_profile_id = incoming.llm_profile_id
            if incoming.active_llm_profile_id is not None:
                existing.active_llm_profile_id = incoming.active_llm_profile_id
            existing.llm_chain_revision = max(
                existing.llm_chain_revision, incoming.llm_chain_revision)
            existing.llm_failover_state = (
                incoming.llm_failover_state or existing.llm_failover_state)
            existing.llm_failover_reason = (
                incoming.llm_failover_reason or existing.llm_failover_reason)
            if incoming.source_task_ids:
                existing.source_task_ids = list(incoming.source_task_ids)
            if incoming.company_ids:
                existing.company_ids = list(incoming.company_ids)
            if explicit_paused:
                existing.paused = incoming.paused
                if existing.paused:
                    existing.queued = False
                    existing.queued_at_ns = 0
            if explicit_queued:
                existing.queued = incoming.queued
            if is_terminal_status(existing.status):
                existing.paused = False
                existing.queued = False
                existing.queued_at_ns = 0
                existing.queue_mode = ""
                if not existing.completed_at:
                    existing.completed_at = float(self._clock())
            self._save(existing)
            if not self._active:
                self._active = existing.task_id
            return existing

    def filter_runnable(self, views: Iterable[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
        """同步一批 backend 视图并过滤掉本编排器认为不可执行的任务（保序）。"""
        out: list[Mapping[str, Any]] = []
        for view in views:
            if not isinstance(view, Mapping):
                continue
            try:
                record = self.sync_view(view)
            except Exception as exc:  # noqa: BLE001 - 视图坏不应该拖垮整轮 tick
                logger.warning("orchestrator skip bad task view: %s", exc)
                continue
            if record.paused or record.queued or is_terminal_status(record.status):
                continue
            out.append(view)
        return out

    def is_runnable(self, task_id: str) -> bool:
        with self._lock:
            record = self._tasks.get(str(task_id or ""))
            if record is None:
                return True
            return not (record.paused or record.queued or is_terminal_status(record.status))

    # ------------------------------------------------------------ 元数据/分类
    def update_metadata(self, task_id: str, *, name: str | None = None,
                        pinned_at: float | int | None = None,
                        description: str | None = None,
                        goal: str | None = None) -> TaskRecord:
        with self._lock:
            record = self._require(task_id)
            if name is not None:
                record.name = str(name)
            if pinned_at is not None:
                record.pinned_at = _timestamp(pinned_at)
            if description is not None:
                record.description = str(description)
            if goal is not None:
                record.goal = str(goal)
            return self._save(record)

    def set_category(self, task_id: str, category_id: str | None,
                     category_name: str = "") -> TaskRecord:
        with self._lock:
            record = self._require(task_id)
            record.category_id = str(category_id) if category_id is not None else None
            record.category_name = str(category_name or "")
            return self._save(record)

    def rename_category(self, category_id: str, name: str) -> int:
        changed = 0
        with self._lock:
            for record in self._tasks.values():
                if record.category_id == str(category_id):
                    record.category_name = str(name)
                    self._save(record)
                    changed += 1
        return changed

    def delete_category(self, category_id: str) -> int:
        changed = 0
        with self._lock:
            for record in self._tasks.values():
                if record.category_id == str(category_id):
                    record.category_id = None
                    record.category_name = ""
                    self._save(record)
                    changed += 1
        return changed

    # ------------------------------------------------------------ 暂停 / admission / 队列
    def set_paused(self, task_id: str, paused: bool) -> TaskRecord:
        with self._lock:
            record = self._require(task_id)
            record.paused = bool(paused)
            if paused:
                record.queued = False
                record.queued_at_ns = 0
            return self._save(record)

    def apply_pause(self, task_id: str) -> TaskRecord:
        """用户暂停：清 queued/queued_at，保留 queue_mode（与 ARTEX ApplyTaskPause 一致）。"""
        with self._lock:
            record = self._require(task_id)
            if record.paused or is_terminal_status(record.status):
                raise TaskLifecycleConflict(
                    f"task {record.task_id} is unavailable for pause (status={record.status}, paused={record.paused})")
            record.paused = True
            record.queued = False
            record.queued_at_ns = 0
            return self._save(record)

    def apply_admission(self, task_id: str, expected_status: str, status: str,
                        queued: bool, mode: str = "",
                        preserve_position: bool = False) -> TaskRecord:
        """原子的 admission 写入：状态/暂停/排队时间必须一起变，不能只写一半。"""
        if queued and mode not in VALID_QUEUE_MODES:
            raise InvalidQueueMode(f"invalid queue mode {mode!r}")
        with self._lock:
            record = self._require(task_id)
            if record.status != str(expected_status):
                raise TaskLifecycleConflict(
                    f"task {task_id} lifecycle changed before admission "
                    f"(expected status {expected_status!r}, got {record.status!r})")
            old_mode = record.queue_mode
            was_queued = record.queued
            record.status = str(status)
            record.paused = False
            record.queued = bool(queued)
            if record.queued:
                if not (preserve_position and was_queued):
                    record.queued_at_ns = int(self._monotonic_ns())
                if (preserve_position and was_queued and old_mode == "bootstrap") or mode == "bootstrap":
                    record.queue_mode = "bootstrap"
                else:
                    record.queue_mode = "resume"
            else:
                record.queued_at_ns = 0
                record.queue_mode = ""
            if is_terminal_status(record.status):
                if not record.completed_at:
                    record.completed_at = float(self._clock())
            else:
                record.completed_at = 0.0
            return self._save(record)

    def enqueue_task(self, task_id: str, mode: str = "resume") -> TaskRecord:
        if mode not in VALID_QUEUE_MODES:
            raise InvalidQueueMode(f"invalid queue mode {mode!r}")
        with self._lock:
            record = self._require(task_id)
            was_queued = record.queued
            record.queued = True
            if not was_queued:
                record.queued_at_ns = int(self._monotonic_ns())
            if record.queue_mode == "bootstrap" or mode == "bootstrap":
                record.queue_mode = "bootstrap"
            else:
                record.queue_mode = "resume"
            return self._save(record)

    def dequeue_task(self, task_id: str, clear_mode: bool = True) -> TaskRecord:
        with self._lock:
            record = self._require(task_id)
            record.queued = False
            record.queued_at_ns = 0
            if clear_mode:
                record.queue_mode = ""
            return self._save(record)

    def queue_order(self) -> list[TaskRecord]:
        """排队中的任务按 FIFO（queued_at_ns 小→大，其次 task_id）排列。"""
        with self._lock:
            rows = [r for r in self._tasks.values() if r.queued and not r.paused
                    and not is_terminal_status(r.status)]
        rows.sort(key=lambda r: (r.queued_at_ns or 0, r.task_id))
        return rows

    def concurrency_limit(self) -> tuple[bool, int]:
        with self._lock:
            enabled = self._concurrency_limit > 0
            return enabled, self._concurrency_limit

    def set_concurrency(self, enabled: bool, limit: int) -> None:
        with self._lock:
            self._concurrency_limit = max(1, int(limit)) if enabled else 0

    def workers(self) -> int:
        with self._lock:
            return self._workers

    def set_workers(self, count: int) -> None:
        if int(count) <= 0:
            raise ValueError("workers must be > 0")
        with self._lock:
            self._workers = int(count)

    # ------------------------------------------------------------ 首次运行/终态
    def stamp_first_run(self, task_id: str) -> float:
        """首次真正执行时盖章；幂等。返回 deadline（0=不限时）。"""
        with self._lock:
            record = self._require(task_id)
            if record.first_run_at <= 0:
                record.first_run_at = float(self._clock())
            if record.timeout_seconds > 0:
                if record.deadline_at <= 0:
                    record.deadline_at = record.first_run_at + record.timeout_seconds
            else:
                record.deadline_at = 0.0
            self._save(record)
            return record.deadline_at

    def set_status_guarded(self, task_id: str, status: str) -> bool:
        """只有 terminal 状态可用；先写者赢，后者返回 False（不做第二次覆盖）。"""
        if not is_terminal_status(status):
            raise ValueError("guarded status must be terminal")
        with self._lock:
            record = self._require(task_id)
            if is_terminal_status(record.status):
                return False
            record.status = str(status)
            record.completed_at = float(self._clock())
            record.paused = False
            record.queued = False
            record.queued_at_ns = 0
            record.queue_mode = ""
            self._save(record)
            return True

    def set_status(self, task_id: str, status: str) -> TaskRecord:
        with self._lock:
            record = self._require(task_id)
            record.status = str(status)
            if is_terminal_status(status):
                if not record.completed_at:
                    record.completed_at = float(self._clock())
                record.paused = False
                record.queued = False
                record.queued_at_ns = 0
                record.queue_mode = ""
            else:
                record.completed_at = 0.0
            return self._save(record)

    # ------------------------------------------------------------ LLM 链状态
    def replace_llm_profiles(self, task_id: str, profile_ids: Iterable[int],
                             active_profile_id: int | None = None, *,
                             revision: int | None = None) -> TaskRecord:
        ids = _int_list(profile_ids)
        with self._lock:
            record = self._require(task_id)
            current = int(record.llm_chain_revision)
            if revision is None:
                new_revision = current + 1
            else:
                new_revision = int(revision)
                if new_revision < current:
                    raise TaskLifecycleConflict(
                        f"stale LLM chain revision {new_revision} < {current}")
            record.llm_profile_ids = ids
            record.llm_profile_id = ids[0] if ids else None
            if active_profile_id is not None:
                active = int(active_profile_id)
                if active not in ids and ids:
                    raise ValueError("active profile must be in profile_ids")
                record.active_llm_profile_id = active
            else:
                record.active_llm_profile_id = record.llm_profile_id
            record.llm_chain_revision = new_revision
            record.llm_failover_state = ""
            record.llm_failover_reason = ""
            return self._save(record)

    def note_llm_failover(self, task_id: str, state: str, reason: str = "",
                          revision: int | None = None) -> TaskRecord:
        with self._lock:
            record = self._require(task_id)
            if revision is not None and int(revision) < record.llm_chain_revision:
                raise TaskLifecycleConflict("stale LLM failover revision")
            record.llm_failover_state = str(state or "")
            record.llm_failover_reason = str(reason or "")
            return self._save(record)

    def set_active_llm_profile(self, task_id: str, profile_id: int | None, *,
                               state: str = "", reason: str = "",
                               revision: int | None = None) -> TaskRecord:
        """推进任务 LLM 链的 active 指针（None = 链耗尽）；不清空 profile_ids。"""
        with self._lock:
            record = self._require(task_id)
            if revision is not None and int(revision) < record.llm_chain_revision:
                raise TaskLifecycleConflict("stale LLM chain revision")
            if profile_id is not None:
                pid = int(profile_id)
                if record.llm_profile_ids and pid not in record.llm_profile_ids:
                    raise ValueError("active profile must be in profile_ids")
                record.active_llm_profile_id = pid
            else:
                record.active_llm_profile_id = None
            record.llm_failover_state = str(state or "")
            record.llm_failover_reason = str(reason or "")
            return self._save(record)

    # ------------------------------------------------------------ 触发事件
    def _trigger(self, task_id: str, event: dict[str, Any]) -> None:
        with self._lock:
            record = self._require(task_id)
            event = {"task_id": record.task_id, "ts": float(self._clock()), **event}
            self._triggers.setdefault(record.task_id, []).append(event)
        # A9-02：同一个事件同时推给 SSE 订阅者（非阻塞，丢包计数）；存储账在 _triggers。
        try:
            get_broadcaster().publish(record.task_id, event)
        except Exception as exc:  # noqa: BLE001 - 直播故障不得破坏主流程
            logger.warning("broadcast publish failed for %s: %s", record.task_id, exc)

    def notify_done(self, task_id: str, intent_id: Any = None, summary: str = "") -> None:
        if intent_id in (None, "", 0):
            return
        self._trigger(task_id, {"kind": "done", "intent_id": intent_id, "detail": summary})

    def notify_finding(self, task_id: str, intent_id: Any = None, summary: str = "") -> None:
        self._trigger(task_id, {"kind": "finding", "intent_id": intent_id, "detail": summary})

    def notify_goal(self, task_id: str, texts: Iterable[str]) -> None:
        goals = [str(t) for t in texts if str(t).strip()]
        if goals:
            self._trigger(task_id, {"kind": "goal", "goals": goals})

    def notify_hint(self, task_id: str, texts: Iterable[str]) -> None:
        hints = [str(t) for t in texts if str(t).strip()]
        if hints:
            self._trigger(task_id, {"kind": "hint", "hints": hints})

    def notify_goal_deleted(self, task_id: str, text: str) -> None:
        text = str(text or "").strip()
        if text:
            self._trigger(task_id, {"kind": "goal_deleted", "detail": text})

    def notify_goal_edited(self, task_id: str, old_text: str, new_text: str) -> None:
        new_text = str(new_text or "").strip()
        if new_text:
            self._trigger(task_id, {"kind": "goal_edited",
                                    "old_goal": str(old_text or "").strip(), "new_goal": new_text})

    def notify_cancelled(self, task_id: str, intent_id: Any, summary: str = "",
                         reason: str = "") -> None:
        if intent_id in (None, "", 0):
            return
        self._trigger(task_id, {"kind": "cancelled", "intent_id": intent_id,
                                "summary": summary, "detail": reason})

    def pending_triggers(self, task_id: str) -> int:
        with self._lock:
            return len(self._triggers.get(str(task_id or ""), []))

    def drain_triggers(self, task_id: str) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._triggers.pop(str(task_id or ""), []))

    # ------------------------------------------------------------ 删除任务句柄/文件
    def delete_task(self, task_id: str, *, data_dir: str | os.PathLike[str] | None = None,
                    exploration_id: int | None = None,
                    stage_files: bool = False) -> bool:
        key = str(task_id or "")
        stage: TaskFileStage | None = None
        if stage_files and data_dir:
            stage = stage_task_files(data_dir, key, exploration_id)
        try:
            with self._lock:
                record = self._tasks.pop(key, None)
                if record is None:
                    if stage is not None:
                        stage.rollback()
                    return False
                self._store.delete(key)
                self._triggers.pop(key, None)
                if self._active == key:
                    self._active = self._newest_id()
                for other in self._tasks.values():
                    numeric = int(record.task_id) if str(record.task_id).lstrip("-").isdigit() else None
                    if numeric is not None and numeric in other.source_task_ids:
                        other.source_task_ids = [x for x in other.source_task_ids if x != numeric]
                        self._save(other)
        except Exception:
            if stage is not None:
                stage.rollback()
            raise
        if stage is not None and not stage.commit():
            raise TaskFileStageError(f"staged files for task {key} were not purged")
        return True


# ---------------------------------------------------------------- 默认单例
_LOCK = threading.RLock()
_DEFAULT: TaskOrchestrator | None = None


def _default_store() -> TaskStore:
    path = (os.getenv("AIAS_TASK_ORCHESTRATOR_DB", "") or "").strip()
    if path:
        return SQLiteTaskStore(path)
    return MemoryTaskStore()


def get_task_orchestrator() -> TaskOrchestrator:
    """进程级编排器：worker、HTTP 控制路由共用；给环境变量时落 SQLite。"""
    global _DEFAULT
    with _LOCK:
        if _DEFAULT is None:
            _DEFAULT = TaskOrchestrator(store=_default_store())
        return _DEFAULT


def set_task_orchestrator(orchestrator: TaskOrchestrator | None) -> TaskOrchestrator | None:
    global _DEFAULT
    with _LOCK:
        old = _DEFAULT
        _DEFAULT = orchestrator
        return old


def reset_task_orchestrator() -> None:
    global _DEFAULT
    with _LOCK:
        _DEFAULT = None


__all__ = [
    "DEFAULT_CONCURRENCY_LIMIT", "DEFAULT_WORKERS", "InvalidQueueMode", "MemoryTaskStore",
    "SQLiteTaskStore", "StagedMove", "TERMINAL_STATUSES", "TaskFileStage",
    "TaskFileStageError", "TaskLifecycleConflict", "TaskNotFound", "TaskOrchestrator",
    "TaskOrchestratorError", "TaskRecord", "TaskStore", "VALID_QUEUE_MODES",
    "delete_task_files", "get_task_orchestrator", "is_terminal_status",
    "reset_task_orchestrator", "set_task_orchestrator", "stage_task_files",
]
