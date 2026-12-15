"""A1-13：任务资产手动绑定（ARTEX server.go attach/detach 的 AIAS 对照）。

资产图里的 ``asset.task_ids`` 是 int 列表；真实任务 ID 可能是 UUID 字符串，无法直接
写进该列表。本模块用 per-task JSON overlay 保存人工绑定（task_id 字符串 → asset_id
int 列表），由 ``task_views.coverage_graph/list_task_assets`` 在读取时合并，不修改
资产图本身的归属字段。绑定与解绑都是幂等的，删除最后一个绑定时返回 False。
"""
from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable, Mapping

logger = logging.getLogger(__name__)

ENV_BINDING_PATH = "AIAS_TASK_ASSET_BINDINGS_PATH"
TASK_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")
MAX_BINDINGS_PER_TASK = 500


class TaskAssetError(ValueError):
    code = "TASK_ASSET_INVALID"


def _check_task_id(task_id: Any) -> str:
    text = str(task_id or "").strip()
    if not TASK_ID_RE.match(text):
        raise TaskAssetError("invalid task id")
    return text


def _check_asset_ids(asset_ids: Any) -> list[int]:
    if not isinstance(asset_ids, (list, tuple, set)):
        raise TaskAssetError("asset_ids 必须是数组")
    out: list[int] = []
    for item in asset_ids:
        try:
            value = int(item)
        except (TypeError, ValueError) as exc:
            raise TaskAssetError(f"invalid asset id: {item!r}") from exc
        if value <= 0:
            raise TaskAssetError(f"asset id 必须 > 0: {item!r}")
        if value not in out:
            out.append(value)
    return out


def _atomic_write(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".task_asset_bindings.", dir=str(path.parent))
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


class TaskAssetStore:
    """任务资产绑定 overlay 存储（线程安全；JSON 原子持久化）。"""

    def __init__(self, *, path: str | os.PathLike[str] | None = None,
                 clock: Callable[[], float] | None = None) -> None:
        self._clock = clock or time.time
        self._path = Path(path).expanduser() if path else self._default_path()
        self._lock = threading.RLock()
        self._tasks: dict[str, list[int]] = {}
        self._load()
        self._file_stamp = self._stat()

    @staticmethod
    def _default_path() -> Path:
        override = (os.getenv(ENV_BINDING_PATH) or "").strip()
        if override:
            return Path(override).expanduser()
        return (Path(__file__).resolve().parents[2] / "data" /
                "task_asset_bindings.json")

    def _stat(self) -> tuple[int, int] | None:
        try:
            info = self._path.stat()
        except OSError:
            return None
        return int(info.st_mtime_ns), int(info.st_size)

    def _load(self) -> bool:
        parsed: dict[str, list[int]] = {}
        if self._path.exists():
            try:
                raw = json.loads(self._path.read_text(encoding="utf-8"))
            except Exception as exc:  # noqa: BLE001
                logger.warning("task asset binding store %s unreadable: %s", self._path, exc)
                return False
            for task_id, values in (raw.get("tasks") or {}).items():
                if not isinstance(values, list):
                    continue
                try:
                    parsed[_check_task_id(task_id)] = sorted(_check_asset_ids(values))
                except TaskAssetError:
                    continue
        self._tasks = parsed
        return True

    def _refresh_locked(self) -> None:
        stamp = self._stat()
        if stamp == self._file_stamp:
            return
        if self._load():
            self._file_stamp = stamp

    def _save_locked(self) -> None:
        _atomic_write(self._path, {"version": 1, "tasks": {
            task_id: sorted(ids) for task_id, ids in self._tasks.items()}})
        self._file_stamp = self._stat()

    def list_bindings(self, task_id: str) -> list[int]:
        clean = _check_task_id(task_id)
        with self._lock:
            self._refresh_locked()
            return sorted(self._tasks.get(clean, []))

    def attach(self, task_id: str, asset_ids: Any) -> list[int]:
        clean = _check_task_id(task_id)
        ids = _check_asset_ids(asset_ids)
        with self._lock:
            self._refresh_locked()
            current = set(self._tasks.get(clean, []))
            merged = sorted(current | set(ids))
            if len(merged) > MAX_BINDINGS_PER_TASK:
                raise TaskAssetError(f"每个任务最多绑定 {MAX_BINDINGS_PER_TASK} 个资产")
            if merged != sorted(current):
                self._tasks[clean] = merged
                self._save_locked()
            return list(self._tasks.get(clean, []))

    def detach(self, task_id: str, asset_id: int) -> bool:
        clean = _check_task_id(task_id)
        try:
            target = int(asset_id)
        except (TypeError, ValueError) as exc:
            raise TaskAssetError(f"invalid asset id: {asset_id!r}") from exc
        with self._lock:
            self._refresh_locked()
            current = self._tasks.get(clean, [])
            if target not in current:
                return False
            self._tasks[clean] = [aid for aid in current if aid != target]
            if not self._tasks[clean]:
                self._tasks.pop(clean, None)
            self._save_locked()
            return True

    @property
    def path(self) -> Path:
        return self._path


_LOCK = threading.RLock()
_STORE: TaskAssetStore | None = None


def get_task_asset_store() -> TaskAssetStore:
    global _STORE
    with _LOCK:
        if _STORE is None:
            _STORE = TaskAssetStore()
        return _STORE


def set_task_asset_store(store: TaskAssetStore | None) -> TaskAssetStore | None:
    global _STORE
    with _LOCK:
        old = _STORE
        _STORE = store
        return old


def reset_task_asset_store() -> None:
    global _STORE
    with _LOCK:
        _STORE = None


__all__ = ["MAX_BINDINGS_PER_TASK", "TaskAssetError", "TaskAssetStore",
           "get_task_asset_store", "reset_task_asset_store", "set_task_asset_store"]
