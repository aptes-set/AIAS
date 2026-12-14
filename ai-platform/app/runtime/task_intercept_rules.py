"""A4-04：任务级人工拦截规则（ARTEX server.go intercept-rules 的 AIAS 对照）。

规则按 task_id 归属，只对该任务生效：action=block 拦截 / allow 允许白名单；kind 复用
资产级规则的 asset / asset_type / company；pattern 支持等值与 * ? 通配；enabled 可
toggle。存储是 per-task JSON 原子小账本；判定被 ApprovalPolicy 的干预前置层读取，
命中 block 时在进入危险分级/审批前直接拒绝（fail-closed）。

边界：allow 只表示"任务规则不拦截"，不绕过危险分级/审批（沿用资产级策略 allow→继续
原链的语义）；规则不写 InterceptAudit；过期字段暂未提供。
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

from app.intercept.asset_intercept import (
    TARGET_KIND_ASSET,
    TARGET_KIND_ASSET_TYPE,
    TARGET_KIND_COMPANY,
    _asset_targets,
    _company_targets,
    _match_text,
    asset_view,
    normalize_asset_type,
)

logger = logging.getLogger(__name__)

ENV_RULE_PATH = "AIAS_TASK_INTERCEPT_RULES_PATH"
TASK_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")
ACTIONS = frozenset({"block", "allow"})
TARGET_KINDS = frozenset({TARGET_KIND_ASSET, TARGET_KIND_ASSET_TYPE, TARGET_KIND_COMPANY})
SPECIFICITY = {TARGET_KIND_ASSET: 3, TARGET_KIND_ASSET_TYPE: 2, TARGET_KIND_COMPANY: 1}
MAX_RULES = 300
MAX_PATTERN = 2048
MAX_NOTE = 1000


class TaskInterceptRuleError(ValueError):
    code = "TASK_INTERCEPT_RULE_INVALID"


class TaskInterceptRuleNotFound(TaskInterceptRuleError):
    code = "TASK_INTERCEPT_RULE_NOT_FOUND"


@dataclass
class TaskInterceptRule:
    id: int
    task_id: str
    enabled: bool
    action: str
    kind: str
    pattern: str
    note: str = ""
    created_at: float = 0.0
    updated_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "TaskInterceptRule":
        return cls(
            id=int(raw.get("id") or 0), task_id=str(raw.get("task_id") or ""),
            enabled=bool(raw.get("enabled", True)),
            action=str(raw.get("action") or "block"),
            kind=str(raw.get("kind") or TARGET_KIND_ASSET),
            pattern=str(raw.get("pattern") or ""),
            note=str(raw.get("note") or ""),
            created_at=float(raw.get("created_at") or 0.0),
            updated_at=float(raw.get("updated_at") or 0.0))


def _check_task_id(task_id: Any) -> str:
    text = str(task_id or "").strip()
    if not TASK_ID_RE.match(text):
        raise TaskInterceptRuleError("invalid task id")
    return text


def _check_action(action: Any) -> str:
    value = str(action or "block").strip().lower()
    if value not in ACTIONS:
        raise TaskInterceptRuleError("action 必须是 block 或 allow")
    return value


def _check_kind(kind: Any) -> str:
    value = str(kind or TARGET_KIND_ASSET).strip().lower()
    if value not in TARGET_KINDS:
        raise TaskInterceptRuleError(f"kind 必须是 {sorted(TARGET_KINDS)} 之一")
    return value


def _check_pattern(pattern: Any) -> str:
    value = str(pattern or "").strip()
    if not value:
        raise TaskInterceptRuleError("pattern 不能为空")
    if len(value) > MAX_PATTERN:
        raise TaskInterceptRuleError(f"pattern 最多 {MAX_PATTERN} 个字符")
    return value


def _atomic_write(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".task_intercept_rules.", dir=str(path.parent))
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


class TaskInterceptRuleStore:
    """任务级拦截规则存储（线程安全；JSON 原子持久化）。"""

    def __init__(self, *, path: str | os.PathLike[str] | None = None,
                 clock: Callable[[], float] | None = None) -> None:
        self._clock = clock or time.time
        self._path = Path(path).expanduser() if path else self._default_path()
        self._lock = threading.RLock()
        self._tasks: dict[str, dict[str, Any]] = {}
        self._load()

    @staticmethod
    def _default_path() -> Path:
        override = (os.getenv(ENV_RULE_PATH) or "").strip()
        if override:
            return Path(override).expanduser()
        return (Path(__file__).resolve().parents[2] / "data" /
                "task_intercept_rules.json")

    def _load(self) -> None:
        if not self._path.exists():
            return
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            logger.warning("task intercept rules %s unreadable: %s", self._path, exc)
            return
        for task_id, bucket in (raw.get("tasks") or {}).items():
            if not isinstance(bucket, dict):
                continue
            rows = [TaskInterceptRule.from_dict(item) for item in bucket.get("rules") or []
                    if isinstance(item, dict)]
            self._tasks[str(task_id)] = {
                "next_id": max(int(bucket.get("next_id") or 1),
                               max([r.id for r in rows] or [0]) + 1),
                "rules": rows,
            }

    def _save_locked(self) -> None:
        _atomic_write(self._path, {"version": 1, "tasks": {
            task_id: {"next_id": bucket["next_id"],
                      "rules": [r.to_dict() for r in bucket["rules"]]}
            for task_id, bucket in self._tasks.items()}})

    def list_rules(self, task_id: str) -> list[TaskInterceptRule]:
        clean = _check_task_id(task_id)
        with self._lock:
            bucket = self._tasks.get(clean)
            return list(bucket["rules"]) if bucket else []

    def create(self, task_id: str, *, action: str = "block", kind: str = "asset",
               pattern: str, note: str = "", enabled: bool = True) -> TaskInterceptRule:
        clean = _check_task_id(task_id)
        rule_action = _check_action(action)
        rule_kind = _check_kind(kind)
        rule_pattern = _check_pattern(pattern)
        text = str(note or "")[:MAX_NOTE]
        with self._lock:
            bucket = self._tasks.setdefault(clean, {"next_id": 1, "rules": []})
            if len(bucket["rules"]) >= MAX_RULES:
                raise TaskInterceptRuleError(f"每个任务最多 {MAX_RULES} 条拦截规则")
            now = float(self._clock())
            rule = TaskInterceptRule(id=int(bucket["next_id"]), task_id=clean,
                                     enabled=bool(enabled), action=rule_action,
                                     kind=rule_kind, pattern=rule_pattern, note=text,
                                     created_at=now, updated_at=now)
            bucket["next_id"] = rule.id + 1
            bucket["rules"].append(rule)
            self._save_locked()
            return rule

    def update(self, task_id: str, rule_id: int, *, action: str | None = None,
               kind: str | None = None, pattern: str | None = None,
               note: str | None = None, enabled: bool | None = None) -> TaskInterceptRule:
        clean = _check_task_id(task_id)
        with self._lock:
            bucket = self._tasks.get(clean)
            rule = next((r for r in (bucket["rules"] if bucket else [])
                         if r.id == int(rule_id)), None)
            if rule is None:
                raise TaskInterceptRuleNotFound(f"rule {rule_id} not found in task {clean}")
            if action is not None:
                rule.action = _check_action(action)
            if kind is not None:
                rule.kind = _check_kind(kind)
            if pattern is not None:
                rule.pattern = _check_pattern(pattern)
            if note is not None:
                rule.note = str(note)[:MAX_NOTE]
            if enabled is not None:
                rule.enabled = bool(enabled)
            rule.updated_at = float(self._clock())
            self._save_locked()
            return rule

    def delete(self, task_id: str, rule_id: int) -> bool:
        clean = _check_task_id(task_id)
        with self._lock:
            bucket = self._tasks.get(clean)
            if not bucket:
                return False
            before = len(bucket["rules"])
            bucket["rules"] = [r for r in bucket["rules"] if r.id != int(rule_id)]
            if len(bucket["rules"]) == before:
                return False
            self._save_locked()
            return True

    def toggle(self, task_id: str, rule_id: int) -> TaskInterceptRule:
        clean = _check_task_id(task_id)
        with self._lock:
            bucket = self._tasks.get(clean)
            rule = next((r for r in (bucket["rules"] if bucket else [])
                         if r.id == int(rule_id)), None)
            if rule is None:
                raise TaskInterceptRuleNotFound(f"rule {rule_id} not found in task {clean}")
            rule.enabled = not rule.enabled
            rule.updated_at = float(self._clock())
            self._save_locked()
            return rule

    def match(self, task_id: str, target: Any) -> TaskInterceptRule | None:
        """按规则具体度（asset > asset_type > company）与最新 id 选命中规则。"""
        view = asset_view(target)
        try:
            rules = self.list_rules(task_id)
        except TaskInterceptRuleError:
            return None
        hits: list[TaskInterceptRule] = []
        for rule in rules:
            if not rule.enabled:
                continue
            if rule.kind == TARGET_KIND_ASSET:
                matched = _match_text(rule.pattern, _asset_targets(view))
            elif rule.kind == TARGET_KIND_ASSET_TYPE:
                asset_type = normalize_asset_type(view.get("type"))
                matched = bool(asset_type) and asset_type == normalize_asset_type(rule.pattern)
            else:
                matched = _match_text(rule.pattern, _company_targets(view))
            if matched:
                hits.append(rule)
        if not hits:
            return None
        return max(hits, key=lambda r: (SPECIFICITY.get(r.kind, 0), r.id))

    @property
    def path(self) -> Path:
        return self._path


_LOCK = threading.RLock()
_STORE: TaskInterceptRuleStore | None = None


def get_task_intercept_rule_store() -> TaskInterceptRuleStore:
    global _STORE
    with _LOCK:
        if _STORE is None:
            _STORE = TaskInterceptRuleStore()
        return _STORE


def set_task_intercept_rule_store(store: TaskInterceptRuleStore | None
                                  ) -> TaskInterceptRuleStore | None:
    global _STORE
    with _LOCK:
        old = _STORE
        _STORE = store
        return old


def reset_task_intercept_rule_store() -> None:
    global _STORE
    with _LOCK:
        _STORE = None


def evaluate_task_intercept(task_id: str, target: Any) -> TaskInterceptRule | None:
    """供 ApprovalPolicy 调用：返回命中的任务级规则（None = 无规则）。"""
    if not str(task_id or "").strip():
        return None
    return get_task_intercept_rule_store().match(str(task_id), target)


__all__ = ["ACTIONS", "TaskInterceptRule", "TaskInterceptRuleError",
           "TaskInterceptRuleNotFound", "TaskInterceptRuleStore",
           "evaluate_task_intercept", "get_task_intercept_rule_store",
           "reset_task_intercept_rule_store", "set_task_intercept_rule_store"]
