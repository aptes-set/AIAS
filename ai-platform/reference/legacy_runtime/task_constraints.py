"""A9-04：任务级操作约束（ARTEX ``constraints_api.go`` 对照）。

操作约束是"allow/deny"两类自然语言提示（例如 "允许爆破登录" / "禁止修改生产数据"），
不是授权系统：它只作为 planner/worker 的提示上下文，不能覆盖现有规则与范围。

本模块提供：

* **per-task CRUD**：``list_constraints`` / ``add_constraint`` / ``update_constraint`` /
  ``delete_constraint``；允许 allow 在前、deny 在后排序；空文本与非法 kind 拒绝；
  人工与 agent（``origin``）写同一张表。
* **可选持久化**：JSON 原子落盘（``AIAS_TASK_CONSTRAINTS_PATH``，默认
  ``data/task_constraints.json``）；坏文件按空库启动。
* **注入开关**：``constraints_inject_planner`` / ``constraints_inject_worker`` 两个
  runtime setting（默认都开）；``render_for_task(task_id, role)`` 只在对应开关打开
  且有约束时返回提示段，否则返回空串（对旧行为零影响）。
* **不是权限**：提示段明确标注"仅提示、不覆盖规则"；deny 不能绕过 roe/scope 检查。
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
from typing import Any, Callable

from app.runtime.runtime_settings import get_runtime_settings

logger = logging.getLogger(__name__)

ENV_CONSTRAINTS_PATH = "AIAS_TASK_CONSTRAINTS_PATH"
TASK_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")
MAX_CONSTRAINT_TEXT = 2000
MAX_CONSTRAINTS_PER_TASK = 200
KINDS = ("allow", "deny")


class ConstraintError(ValueError):
    code = "CONSTRAINT_ERROR"


class ConstraintNotFound(ConstraintError):
    code = "CONSTRAINT_NOT_FOUND"


class ConstraintLimitError(ConstraintError):
    code = "CONSTRAINT_LIMIT"


@dataclass
class Constraint:
    id: int
    task_id: str
    kind: str
    text: str
    origin: str = "human"
    created_at: float = 0.0
    updated_at: float = 0.0

    def to_dict(self, *, public: bool = True) -> dict[str, Any]:
        data = asdict(self)
        if public:
            data["id"] = str(self.id)
            data["ts"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.created_at or 0))
        return data

    @classmethod
    def from_dict(cls, raw: dict[str, Any], task_id: str) -> "Constraint":
        return cls(
            id=int(raw.get("id") or 0), task_id=str(raw.get("task_id") or task_id),
            kind=str(raw.get("kind") or "deny"), text=str(raw.get("text") or ""),
            origin=str(raw.get("origin") or "human"),
            created_at=float(raw.get("created_at") or 0.0),
            updated_at=float(raw.get("updated_at") or 0.0))


def normalize_kind(kind: Any) -> str:
    text = str(kind or "").strip().lower()
    if text not in KINDS:
        raise ConstraintError("kind 必须是 allow 或 deny")
    return text


def _check_text(text: Any) -> str:
    value = " ".join(str(text or "").split()).strip()
    if not value:
        raise ConstraintError("约束内容不能为空")
    if len(value) > MAX_CONSTRAINT_TEXT:
        raise ConstraintError(f"约束内容最多 {MAX_CONSTRAINT_TEXT} 个字符")
    return value


def _atomic_write(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".task_constraints.", dir=str(path.parent))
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


class ConstraintStore:
    """任务约束存储（线程安全；可选 JSON 原子持久化）。"""

    def __init__(self, *, path: str | os.PathLike[str] | None = None,
                 clock: Callable[[], float] | None = None) -> None:
        self._clock = clock or time.time
        self._path = Path(path).expanduser() if path else self._default_path()
        self._lock = threading.RLock()
        self._tasks: dict[str, dict[str, Any]] = {}
        self._load()

    @staticmethod
    def _default_path() -> Path:
        override = (os.getenv(ENV_CONSTRAINTS_PATH) or "").strip()
        if override:
            return Path(override).expanduser()
        return Path(__file__).resolve().parents[2] / "data" / "task_constraints.json"

    def _load(self) -> None:
        if not self._path.exists():
            return
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            logger.warning("constraints store %s unreadable: %s", self._path, exc)
            return
        for task_id, bucket in (raw.get("tasks") or {}).items():
            if not isinstance(bucket, dict):
                continue
            rows = [Constraint.from_dict(item, str(task_id))
                    for item in bucket.get("constraints") or [] if isinstance(item, dict)]
            self._tasks[str(task_id)] = {
                "next_id": max(int(bucket.get("next_id") or 1), max([r.id for r in rows] or [0]) + 1),
                "constraints": rows,
            }

    def _save_locked(self) -> None:
        payload = {
            "version": 1,
            "tasks": {
                task_id: {
                    "next_id": int(bucket["next_id"]),
                    "constraints": [c.to_dict(public=False) for c in bucket["constraints"]],
                }
                for task_id, bucket in self._tasks.items()
            },
        }
        try:
            _atomic_write(self._path, payload)
        except OSError as exc:
            logger.warning("constraints save failed: %s", exc)

    @staticmethod
    def _check_task_id(task_id: Any) -> str:
        text = str(task_id or "").strip()
        if not TASK_ID_RE.match(text):
            raise ConstraintError("invalid task id")
        return text

    def list_constraints(self, task_id: str) -> list[dict[str, Any]]:
        key = self._check_task_id(task_id)
        with self._lock:
            rows = list(self._tasks.get(key, {}).get("constraints") or [])
        rows.sort(key=lambda c: (0 if c.kind == "allow" else 1, c.id))
        return [c.to_dict() for c in rows]

    def add_constraint(self, task_id: str, kind: str, text: str,
                       *, origin: str = "human") -> dict[str, Any]:
        key = self._check_task_id(task_id)
        clean_kind = normalize_kind(kind)
        clean_text = _check_text(text)
        with self._lock:
            bucket = self._tasks.setdefault(key, {"next_id": 1, "constraints": []})
            if len(bucket["constraints"]) >= MAX_CONSTRAINTS_PER_TASK:
                raise ConstraintLimitError(
                    f"a task allows at most {MAX_CONSTRAINTS_PER_TASK} constraints")
            now = float(self._clock())
            cid = int(bucket["next_id"])
            bucket["next_id"] = cid + 1
            item = Constraint(id=cid, task_id=key, kind=clean_kind, text=clean_text,
                              origin=str(origin or "human"), created_at=now, updated_at=now)
            bucket["constraints"].append(item)
            self._save_locked()
            return item.to_dict()

    def update_constraint(self, task_id: str, constraint_id: int, kind: str,
                          text: str) -> dict[str, Any]:
        key = self._check_task_id(task_id)
        clean_kind = normalize_kind(kind)
        clean_text = _check_text(text)
        with self._lock:
            bucket = self._tasks.get(key)
            if bucket is None:
                raise ConstraintNotFound(f"constraint {constraint_id} not found")
            for item in bucket["constraints"]:
                if int(item.id) == int(constraint_id):
                    item.kind = clean_kind
                    item.text = clean_text
                    item.updated_at = float(self._clock())
                    self._save_locked()
                    return item.to_dict()
        raise ConstraintNotFound(f"constraint {constraint_id} not found")

    def delete_constraint(self, task_id: str, constraint_id: int) -> bool:
        key = self._check_task_id(task_id)
        with self._lock:
            bucket = self._tasks.get(key)
            if bucket is None:
                raise ConstraintNotFound(f"constraint {constraint_id} not found")
            before = len(bucket["constraints"])
            bucket["constraints"] = [c for c in bucket["constraints"]
                                     if int(c.id) != int(constraint_id)]
            if len(bucket["constraints"]) == before:
                raise ConstraintNotFound(f"constraint {constraint_id} not found")
            self._save_locked()
            return True

    def clear_task(self, task_id: str) -> int:
        key = self._check_task_id(task_id)
        with self._lock:
            bucket = self._tasks.pop(key, None)
            count = len(bucket["constraints"]) if bucket else 0
            if bucket:
                self._save_locked()
            return count

    def render_for_task(self, task_id: str, role: str = "worker") -> str:
        """按注入开关返回提示段；没有约束/开关关闭时返回空串。"""
        role_key = "planner" if str(role or "").lower().startswith("plan") else "worker"
        setting_key = f"constraints_inject_{role_key}"
        if not get_runtime_settings().get_bool(setting_key, True):
            return ""
        rows = self.list_constraints(task_id)
        if not rows:
            return ""
        lines = [
            "【操作约束】以下是用户/agent 为本任务设置的操作约束，只是提示上下文，"
            "不构成授权，也不能覆盖既有规则、scope 或 roe 检查：",
        ]
        for kind, label in (("allow", "允许"), ("deny", "禁止")):
            items = [row for row in rows if row["kind"] == kind]
            if not items:
                continue
            lines.append(f"{label}（{kind}）：")
            lines.extend(f"- {row['text']}" for row in items)
        return "\n".join(lines)


# ---------------------------------------------------------------- 单例
_LOCK = threading.RLock()
_DEFAULT: ConstraintStore | None = None


def get_task_constraint_store() -> ConstraintStore:
    global _DEFAULT
    with _LOCK:
        if _DEFAULT is None:
            _DEFAULT = ConstraintStore()
        return _DEFAULT


def set_task_constraint_store(store: ConstraintStore | None) -> ConstraintStore | None:
    global _DEFAULT
    with _LOCK:
        old = _DEFAULT
        _DEFAULT = store
        return old


def reset_task_constraint_store() -> None:
    global _DEFAULT
    with _LOCK:
        _DEFAULT = None


__all__ = [
    "Constraint", "ConstraintError", "ConstraintLimitError", "ConstraintNotFound",
    "ConstraintStore", "ENV_CONSTRAINTS_PATH", "KINDS", "MAX_CONSTRAINTS_PER_TASK",
    "get_task_constraint_store", "normalize_kind", "reset_task_constraint_store",
    "set_task_constraint_store",
]
