"""A1-07：任务覆盖度 / 覆盖图 / 任务 scope（ARTEX ``server.go`` 任务视图对照）。

ARTEX 的任务页有三块只读聚合 + 一块可写 scope：

* ``taskCoverage``：本任务资产按类型统计 total/tested/percent（覆盖度开关关闭时短路）；
* ``taskCoverageGraph``：力导向图节点（资产 + 根域 + 公司）与边，每个节点带 tested/in_scope；
* ``taskScopeList/Add/Delete``：任务级 scope 行（``level`` 的持续来源），支持人工增删。

AIAS 之前只有资产图和全局 scope，没有"按任务切"的覆盖度视图与 scope 持久化。本模块：

* **scope**：per-task JSON 存储（``AIAS_TASK_SCOPE_PATH``，默认 data/task_scope.json），
  ``domain/ip/cidr/url/keyword/icp`` 等 kind，同 kind+value 去重、空值/超长/数量上限拒绝；
* **coverage**：从进程级 ``AssetGraph`` 按 ``asset.task_ids`` 过滤；tested 以
  ``evidence_ids`` / ``matrix_cell_ids`` 为准，按 type 聚合；
* **coverage graph**：资产节点 + 根域/公司节点 + contains/owns 边；``in_scope`` 由 scope
  规则实时推导（空 scope = 全部在范围内，与现有任务语义一致）。
"""
from __future__ import annotations

import ipaddress
import json
import logging
import os
import re
import tempfile
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping
from urllib.parse import urlsplit

from app.runtime.asset_service import get_asset_graph

logger = logging.getLogger(__name__)

ENV_SCOPE_PATH = "AIAS_TASK_SCOPE_PATH"
TASK_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")
SCOPE_KINDS = frozenset({"domain", "ip", "cidr", "url", "keyword", "icp", "wildcard"})
MAX_SCOPE_ROWS = 500
MAX_SCOPE_VALUE = 2048
MAX_SCOPE_REASON = 500


class ScopeError(ValueError):
    code = "SCOPE_INVALID"


class ScopeNotFound(ScopeError):
    code = "SCOPE_NOT_FOUND"


class ScopeLimitError(ScopeError):
    code = "SCOPE_LIMIT"


@dataclass
class ScopeRow:
    id: int
    task_id: str
    kind: str
    value: str
    reason: str = ""
    source: str = "manual"
    created_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any], task_id: str) -> "ScopeRow":
        return cls(
            id=int(raw.get("id") or 0), task_id=str(raw.get("task_id") or task_id),
            kind=str(raw.get("kind") or "domain"), value=str(raw.get("value") or ""),
            reason=str(raw.get("reason") or ""), source=str(raw.get("source") or "manual"),
            created_at=float(raw.get("created_at") or 0.0))


def _check_task_id(task_id: Any) -> str:
    text = str(task_id or "").strip()
    if not TASK_ID_RE.match(text):
        raise ScopeError("invalid task id")
    return text


def normalize_scope_kind(kind: Any) -> str:
    text = str(kind or "").strip().lower()
    if text not in SCOPE_KINDS:
        raise ScopeError(f"kind 必须是 {sorted(SCOPE_KINDS)} 之一")
    return text


def normalize_scope_value(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        raise ScopeError("scope value 不能为空")
    if len(text) > MAX_SCOPE_VALUE:
        raise ScopeError(f"scope value 最多 {MAX_SCOPE_VALUE} 个字符")
    return text


def _atomic_write(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".task_scope.", dir=str(path.parent))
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


class TaskScopeStore:
    """任务 scope 存储（线程安全；JSON 原子持久化）。"""

    def __init__(self, *, path: str | os.PathLike[str] | None = None,
                 clock: Callable[[], float] | None = None) -> None:
        self._clock = clock or time.time
        self._path = Path(path).expanduser() if path else self._default_path()
        self._lock = threading.RLock()
        self._tasks: dict[str, dict[str, Any]] = {}
        self._load()

    @staticmethod
    def _default_path() -> Path:
        override = (os.getenv(ENV_SCOPE_PATH) or "").strip()
        if override:
            return Path(override).expanduser()
        return Path(__file__).resolve().parents[2] / "data" / "task_scope.json"

    def _load(self) -> None:
        if not self._path.exists():
            return
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            logger.warning("task scope store %s unreadable: %s", self._path, exc)
            return
        for task_id, bucket in (raw.get("tasks") or {}).items():
            if not isinstance(bucket, dict):
                continue
            rows = [ScopeRow.from_dict(item, str(task_id))
                    for item in bucket.get("rows") or [] if isinstance(item, dict)]
            self._tasks[str(task_id)] = {
                "next_id": max(int(bucket.get("next_id") or 1),
                               max([r.id for r in rows] or [0]) + 1),
                "rows": rows,
            }

    def _save_locked(self) -> None:
        payload = {
            "version": 1,
            "tasks": {
                task_id: {
                    "next_id": int(bucket["next_id"]),
                    "rows": [row.to_dict() for row in bucket["rows"]],
                }
                for task_id, bucket in self._tasks.items()
            },
        }
        try:
            _atomic_write(self._path, payload)
        except OSError as exc:
            logger.warning("task scope save failed: %s", exc)

    def list_scope(self, task_id: str) -> list[dict[str, Any]]:
        key = _check_task_id(task_id)
        with self._lock:
            rows = list(self._tasks.get(key, {}).get("rows") or [])
        rows.sort(key=lambda row: (row.kind, row.id))
        return [row.to_dict() for row in rows]

    def add_scope(self, task_id: str, kind: str, value: str, reason: str = "",
                  *, source: str = "manual") -> dict[str, Any]:
        key = _check_task_id(task_id)
        clean_kind = normalize_scope_kind(kind)
        clean_value = normalize_scope_value(value)
        clean_reason = str(reason or "")[:MAX_SCOPE_REASON]
        with self._lock:
            bucket = self._tasks.setdefault(key, {"next_id": 1, "rows": []})
            for row in bucket["rows"]:
                if row.kind == clean_kind and row.value.lower() == clean_value.lower():
                    raise ScopeError(f"scope 已存在：{clean_kind}={clean_value}")
            if len(bucket["rows"]) >= MAX_SCOPE_ROWS:
                raise ScopeLimitError(f"task allows at most {MAX_SCOPE_ROWS} scope rows")
            row_id = int(bucket["next_id"])
            bucket["next_id"] = row_id + 1
            row = ScopeRow(id=row_id, task_id=key, kind=clean_kind, value=clean_value,
                           reason=clean_reason, source=str(source or "manual"),
                           created_at=float(self._clock()))
            bucket["rows"].append(row)
            self._save_locked()
            return row.to_dict()

    def delete_scope(self, task_id: str, scope_id: int) -> bool:
        key = _check_task_id(task_id)
        with self._lock:
            bucket = self._tasks.get(key)
            if bucket is None:
                raise ScopeNotFound(f"scope {scope_id} not found")
            before = len(bucket["rows"])
            bucket["rows"] = [row for row in bucket["rows"] if int(row.id) != int(scope_id)]
            if len(bucket["rows"]) == before:
                raise ScopeNotFound(f"scope {scope_id} not found")
            self._save_locked()
            return True

    def clear_task(self, task_id: str) -> int:
        key = _check_task_id(task_id)
        with self._lock:
            bucket = self._tasks.pop(key, None)
            if bucket:
                self._save_locked()
                return len(bucket["rows"])
            return 0


# ---------------------------------------------------------------- coverage / graph
def _task_id_match(asset: Any, task_id: str) -> bool:
    target = str(task_id)
    for item in getattr(asset, "task_ids", None) or []:
        if str(item) == target:
            return True
    return False


def _is_tested(asset: Any) -> bool:
    return bool(getattr(asset, "evidence_ids", None)
                or getattr(asset, "matrix_cell_ids", None)
                or (getattr(asset, "extra", {}) or {}).get("tested"))


def _asset_label(asset: Any) -> str:
    for attr in ("page_title", "url", "domain", "app_name", "service_name", "ip"):
        value = str(getattr(asset, attr, "") or "").strip()
        if value:
            return value
    return f"asset#{getattr(asset, 'id', '')}"


def _bound_asset_ids(task_key: str, binding_store: Any | None = None) -> set[int]:
    """A1-13：读取任务手动资产绑定（overlay）；未配置/不可读时视为空。"""
    try:
        if binding_store is None:
            from app.runtime.task_assets import get_task_asset_store

            binding_store = get_task_asset_store()
        return set(binding_store.list_bindings(task_key))
    except Exception:  # noqa: BLE001 - 绑定是可选增强，坏了不能挡住覆盖度
        return set()


def task_coverage(task_id: str, *, graph: Any | None = None,
                  binding_store: Any | None = None) -> dict[str, Any]:
    """按 task_ids 过滤资产并聚合 total/tested/percent（按 type 分组）。"""
    task_key = _check_task_id(task_id)
    bindings = _bound_asset_ids(task_key, binding_store)
    assets = [a for a in (graph or get_asset_graph()).iter_assets()
              if _task_id_match(a, task_key) or int(getattr(a, "id", 0) or 0) in bindings]
    by_type: dict[str, dict[str, Any]] = {}
    tested_total = 0
    for asset in assets:
        kind = str(getattr(asset, "type", "") or "unknown")
        bucket = by_type.setdefault(kind, {"type": kind, "total": 0, "tested": 0})
        bucket["total"] += 1
        if _is_tested(asset):
            bucket["tested"] += 1
            tested_total += 1
    groups = []
    for kind in sorted(by_type):
        bucket = by_type[kind]
        bucket["percent"] = round(100.0 * bucket["tested"] / bucket["total"], 1) \
            if bucket["total"] else 0.0
        groups.append(bucket)
    total = len(assets)
    return {
        "enabled": True,
        "task_id": task_key,
        "total": total,
        "tested": tested_total,
        "percent": round(100.0 * tested_total / total, 1) if total else 0.0,
        "by_type": groups,
    }


def _host_of(asset: Any) -> str:
    url = str(getattr(asset, "url", "") or "")
    if url:
        try:
            return (urlsplit(url).hostname or "").lower()
        except ValueError:
            pass
    return str(getattr(asset, "domain", "") or "").lower()


def _scope_matches(asset: Any, rows: Iterable[Mapping[str, Any]]) -> bool:
    rows = list(rows)
    if not rows:
        return True  # 空 scope：任务沿用"全部资产在范围内"
    host = _host_of(asset)
    root = str(getattr(asset, "root_domain", "") or "").lower()
    domain = str(getattr(asset, "domain", "") or "").lower()
    ip = str(getattr(asset, "ip", "") or "")
    url = str(getattr(asset, "url", "") or "").lower()
    icp = (str(getattr(asset, "icp", "") or "") + " " +
           str(getattr(asset, "app_icp", "") or "")).lower()
    for row in rows:
        kind = str(row.get("kind") or "").lower()
        value = str(row.get("value") or "").strip().lower()
        if not value:
            continue
        if kind in ("domain", "wildcard"):
            needle = value[2:] if value.startswith("*.") else value.lstrip(".")
            if any(candidate and (candidate == needle or candidate.endswith("." + needle))
                   for candidate in (host, root, domain)):
                return True
        elif kind == "ip":
            if ip and ip.lower() == value:
                return True
        elif kind == "cidr":
            try:
                if ip and ipaddress.ip_address(ip) in ipaddress.ip_network(value, strict=False):
                    return True
            except ValueError:
                continue
        elif kind == "url":
            if url and (url == value or url.startswith(value)):
                return True
        elif kind == "icp":
            if value in icp:
                return True
        elif kind == "keyword":
            if value in " ".join((host, root, domain, url, ip, _asset_label(asset).lower())):
                return True
    return False


def coverage_graph(task_id: str, *, graph: Any | None = None,
                   scope_store: TaskScopeStore | None = None,
                   binding_store: Any | None = None) -> dict[str, Any]:
    task_key = _check_task_id(task_id)
    store = scope_store or get_task_scope_store()
    scope_rows = store.list_scope(task_key)
    bindings = _bound_asset_ids(task_key, binding_store)
    assets = [a for a in (graph or get_asset_graph()).iter_assets()
              if _task_id_match(a, task_key) or int(getattr(a, "id", 0) or 0) in bindings]
    nodes: dict[str, dict[str, Any]] = {}
    edges: list[dict[str, Any]] = []
    edge_keys: set[tuple[str, str, str]] = set()

    def _add_edge(source: str, target: str, rel: str) -> None:
        key = (source, target, rel)
        if key not in edge_keys:
            edge_keys.add(key)
            edges.append({"source": source, "target": target, "rel": rel})

    for asset in assets:
        asset_id = int(getattr(asset, "id", 0) or 0)
        node_id = f"asset:{asset_id}"
        nodes[node_id] = {
            "id": node_id, "kind": "asset", "asset_id": asset_id,
            "asset_type": str(getattr(asset, "type", "") or "unknown"),
            "label": _asset_label(asset), "tested": _is_tested(asset),
            "in_scope": _scope_matches(asset, scope_rows),
            "company_id": getattr(asset, "company_id", None),
        }
        root = str(getattr(asset, "root_domain", "") or "").lower()
        if not root and str(getattr(asset, "type", "")) == "root_domain":
            root = str(getattr(asset, "domain", "") or "").lower()
        if root:
            domain_id = f"domain:{root}"
            nodes.setdefault(domain_id, {
                "id": domain_id, "kind": "root_domain", "label": root,
                "in_scope": _scope_matches(asset, scope_rows),
            })
            if str(getattr(asset, "type", "")) != "root_domain":
                _add_edge(domain_id, node_id, "contains")
        company_id = getattr(asset, "company_id", None)
        if company_id:
            company_node = f"company:{company_id}"
            nodes.setdefault(company_node, {
                "id": company_node, "kind": "company", "company_id": int(company_id),
                "label": f"company#{company_id}", "in_scope": True,
            })
            _add_edge(company_node, node_id, "owns")
    return {
        "task_id": task_key,
        "nodes": list(nodes.values()),
        "edges": edges,
        "scope_applied": bool(scope_rows),
        "total_assets": len(assets),
    }


def list_task_assets(task_id: str, *, graph: Any | None = None,
                     scope_store: TaskScopeStore | None = None) -> dict[str, Any]:
    """A2-04：任务资产绑定视图（复用 coverage_graph 的 asset 节点 + in_scope/tested）。"""
    data = coverage_graph(task_id, graph=graph, scope_store=scope_store)
    assets = [node for node in data["nodes"] if node.get("kind") == "asset"]
    assets.sort(key=lambda node: int(node.get("asset_id") or 0))
    return {"task_id": data["task_id"], "assets": assets, "count": len(assets),
            "scope_applied": bool(data.get("scope_applied"))}


# ---------------------------------------------------------------- 单例
_LOCK = threading.RLock()
_DEFAULT: TaskScopeStore | None = None


def get_task_scope_store() -> TaskScopeStore:
    global _DEFAULT
    with _LOCK:
        if _DEFAULT is None:
            _DEFAULT = TaskScopeStore()
        return _DEFAULT


def set_task_scope_store(store: TaskScopeStore | None) -> TaskScopeStore | None:
    global _DEFAULT
    with _LOCK:
        old = _DEFAULT
        _DEFAULT = store
        return old


def reset_task_scope_store() -> None:
    global _DEFAULT
    with _LOCK:
        _DEFAULT = None


__all__ = [
    "ENV_SCOPE_PATH", "MAX_SCOPE_ROWS", "SCOPE_KINDS", "ScopeError", "ScopeLimitError",
    "ScopeNotFound", "ScopeRow", "TaskScopeStore", "coverage_graph",
    "get_task_scope_store", "list_task_assets", "normalize_scope_kind",
    "reset_task_scope_store", "set_task_scope_store", "task_coverage",
]
