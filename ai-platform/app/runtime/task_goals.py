"""A1-12：任务目标管理（ARTEX server.go goals 的 AIAS 对照）。

ARTEX 的任务页允许人工维护任务目标（列出/新增/修改/硬删除，新增/修改会复活任务）。
AIAS 之前没有独立的 per-task 目标存储；本模块提供任务隔离的 JSON 原子存储与 CRUD，
供 runtime 路由接线。目标状态 open/done/abandoned；删除是硬删除。

边界：本模块只负责目标事实的持久化与 CRUD；任务复活（把终态任务切回运行）由调用方/
编排器决定，这里不直接改任务状态。
"""
from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Mapping

logger = logging.getLogger(__name__)

ENV_GOAL_PATH = "AIAS_TASK_GOALS_PATH"
TASK_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")
GOAL_STATUSES = frozenset({"open", "done", "abandoned"})
MAX_GOALS = 200
MAX_GOAL_TEXT = 4096


class GoalError(ValueError):
    code = "GOAL_INVALID"


class GoalNotFound(GoalError):
    code = "GOAL_NOT_FOUND"


class GoalLimitError(GoalError):
    code = "GOAL_LIMIT"


@dataclass
class TaskGoal:
    id: int
    task_id: str
    text: str
    status: str = "open"
    origin: str = "manual"
    created_at: float = 0.0
    updated_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "TaskGoal":
        return cls(
            id=int(raw.get("id") or 0), task_id=str(raw.get("task_id") or ""),
            text=str(raw.get("text") or ""), status=str(raw.get("status") or "open"),
            origin=str(raw.get("origin") or "manual"),
            created_at=float(raw.get("created_at") or 0.0),
            updated_at=float(raw.get("updated_at") or 0.0))


def _check_task_id(task_id: Any) -> str:
    text = str(task_id or "").strip()
    if not TASK_ID_RE.match(text):
        raise GoalError("invalid task id")
    return text


def _check_text(text: Any) -> str:
    value = str(text or "").strip()
    if not value:
        raise GoalError("goal text 不能为空")
    if len(value) > MAX_GOAL_TEXT:
        raise GoalError(f"goal text 最多 {MAX_GOAL_TEXT} 个字符")
    return value


def _check_status(status: Any) -> str:
    value = str(status or "").strip().lower()
    if value not in GOAL_STATUSES:
        raise GoalError(f"status 必须是 {sorted(GOAL_STATUSES)} 之一")
    return value


def _atomic_write(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".task_goals.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass


class TaskGoalStore:
    """任务目标存储（线程安全；JSON 原子持久化）。"""

    def __init__(self, *, path: str | os.PathLike[str] | None = None,
                 clock: Callable[[], float] | None = None) -> None:
        self._clock = clock or time.time
        self._path = Path(path).expanduser() if path else self._default_path()
        self._lock = threading.RLock()
        self._tasks: dict[str, dict[str, Any]] = {}
        self._load()

    @staticmethod
    def _default_path() -> Path:
        override = (os.getenv(ENV_GOAL_PATH) or "").strip()
        if override:
            return Path(override).expanduser()
        return Path(__file__).resolve().parents[2] / "data" / "task_goals.json"

    def _load(self) -> None:
        if not self._path.exists():
            return
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            logger.warning("task goal store %s unreadable: %s", self._path, exc)
            return
        for task_id, bucket in (raw.get("tasks") or {}).items():
            if not isinstance(bucket, dict):
                continue
            rows = [TaskGoal.from_dict(item) for item in bucket.get("goals") or []
                    if isinstance(item, dict)]
            self._tasks[str(task_id)] = {
                "next_id": max(int(bucket.get("next_id") or 1),
                               max([row.id for row in rows] or [0]) + 1),
                "goals": rows,
            }

    def _save_locked(self) -> None:
        payload = {
            "version": 1,
            "tasks": {
                task_id: {"next_id": bucket["next_id"],
                          "goals": [row.to_dict() for row in bucket["goals"]]}
                for task_id, bucket in self._tasks.items()},
        }
        _atomic_write(self._path, payload)

    def list_goals(self, task_id: str) -> list[TaskGoal]:
        clean = _check_task_id(task_id)
        with self._lock:
            bucket = self._tasks.get(clean)
            return list(bucket["goals"]) if bucket else []

    def add_goal(self, task_id: str, text: str, *, status: str = "open",
                 origin: str = "manual") -> TaskGoal:
        clean = _check_task_id(task_id)
        body = _check_text(text)
        state = _check_status(status)
        source = str(origin or "manual").strip()[:32] or "manual"
        with self._lock:
            bucket = self._tasks.setdefault(clean, {"next_id": 1, "goals": []})
            if len(bucket["goals"]) >= MAX_GOALS:
                raise GoalLimitError(f"每个任务最多 {MAX_GOALS} 个目标")
            now = float(self._clock())
            goal = TaskGoal(id=int(bucket["next_id"]), task_id=clean, text=body,
                            status=state, origin=source, created_at=now, updated_at=now)
            bucket["next_id"] = goal.id + 1
            bucket["goals"].append(goal)
            self._save_locked()
            return goal

    def update_goal(self, task_id: str, goal_id: int, *, text: str | None = None,
                    status: str | None = None) -> TaskGoal:
        clean = _check_task_id(task_id)
        with self._lock:
            bucket = self._tasks.get(clean)
            goal = next((g for g in (bucket["goals"] if bucket else [])
                         if g.id == int(goal_id)), None)
            if goal is None:
                raise GoalNotFound(f"goal {goal_id} not found in task {clean}")
            if text is not None:
                goal.text = _check_text(text)
            if status is not None:
                goal.status = _check_status(status)
            goal.updated_at = float(self._clock())
            self._save_locked()
            return goal

    def delete_goal(self, task_id: str, goal_id: int) -> bool:
        clean = _check_task_id(task_id)
        with self._lock:
            bucket = self._tasks.get(clean)
            if not bucket:
                return False
            before = len(bucket["goals"])
            bucket["goals"] = [g for g in bucket["goals"] if g.id != int(goal_id)]
            if len(bucket["goals"]) == before:
                return False
            self._save_locked()
            return True

    @property
    def path(self) -> Path:
        return self._path


_LOCK = threading.RLock()
_STORE: TaskGoalStore | None = None


def get_task_goal_store() -> TaskGoalStore:
    global _STORE
    with _LOCK:
        if _STORE is None:
            _STORE = TaskGoalStore()
        return _STORE


def set_task_goal_store(store: TaskGoalStore | None) -> TaskGoalStore | None:
    global _STORE
    with _LOCK:
        old = _STORE
        _STORE = store
        return old


def reset_task_goal_store() -> None:
    with _LOCK:
        global _STORE
        _STORE = None


__all__ = ["GOAL_STATUSES", "GoalError", "GoalLimitError", "GoalNotFound", "TaskGoal",
           "TaskGoalStore", "get_task_goal_store", "reset_task_goal_store",
           "set_task_goal_store"]
