"""S5-02 运行时接线：任务级攻击矩阵账本（``TaskMatrixRuntime``）。

把 ``attack_matrix`` 的账本真正放进 AI 运行时循环：

* **资产驱动**：cell 只从任务统一资产视图长出来
  （``asset_service.get_task_asset_view(task_id)["assets"]``，安全 dict 形态，
  不改资产图里的 int ``task_ids``）；同一资产同一测试族按
  ``(asset_ref, test_kind)`` 去重。
* **持久化**：本地 SQLite（``ai-platform/data/matrix_runtime.sqlite3``，
  可用 ``AIAS_MATRIX_RUNTIME_DB`` 覆盖）。每次读-改-写都在
  ``BEGIN IMMEDIATE`` 事务里完成，另有进程内 ``RLock``；因此跨线程/跨进程
  抢同一 cell 只有一次成功，重启不会重置 cell 状态、attempts 与预算。
  ``evidence_refs`` 保存 backend evidence id（字符串）与账本里的 int 占位 id
  的映射，供审计回读。
* **预算口径统一为“步等价”（step_equivalent）**：账本的 1.0 成本 = 1 个
  ``KIND_COSTS`` 权重步（注入/认证/基础设施 1.0，带外 1.5，授权/状态 2.0）。
  默认预算 = 任务 **step** 预算的 20%（``matrix_budget(steps_limit)``，
  ``MATRIX_BUDGET_FRACTION`` 天花板）；拿不到合法 step 预算时用
  ``fallback_budget()`` = 12.0。**绝不把 token 数当预算单位**。
  预算持久化在账本里，重启沿用旧值（不因 task budget 变动重置）。
* **只有运行时改状态**：``claim_next``（``ledger.next_cell``）出队并记账；
  ``record_outcome`` 是唯一落结论入口：
    - 有 backend evidence id 且步骤成功 → ``done``；
    - 无证据 / 失败 / 超时 → ``blocked``（可 ``requeue_blocked`` 重试）；
    - 明确阴性结论（explicit_negative）→ ``abandoned``（reason 必填）；
    - 没有证据绝不 ``done``。
* **不额外打网络**：持久化走本地 SQLite，不占用 task_context，也不需要
  service/worker 每步多一次 HTTP。

环境变量：
    AIAS_MATRIX_RUNTIME=0/1      总开关（默认 1）
    AIAS_MATRIX_RUNTIME_DB=path  SQLite 路径
    AIAS_MATRIX_CLAIM_TTL=秒      inflight 认领租约，超时由 housekeeping 记 blocked（默认 300）
    AIAS_MATRIX_MAX_ATTEMPTS=n   blocked 自动/显式 requeue 的最大尝试数（默认 3）
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from app.runtime.attack_matrix import (
    KIND_COSTS,
    KIND_LABELS,
    KIND_PAYLOAD_REF,
    CellState,
    MatrixCell,
    MatrixError,
    MatrixLedger,
    fallback_budget,
    generate_cells,
    matrix_budget,
)

logger = logging.getLogger(__name__)

ENV_ENABLED = "AIAS_MATRIX_RUNTIME"
ENV_DB_PATH = "AIAS_MATRIX_RUNTIME_DB"
ENV_CLAIM_TTL = "AIAS_MATRIX_CLAIM_TTL"
ENV_MAX_ATTEMPTS = "AIAS_MATRIX_MAX_ATTEMPTS"

BUDGET_UNIT = "step_equivalent"
DEFAULT_CLAIM_TTL = 300.0
DEFAULT_MAX_ATTEMPTS = 3

_TASK_KEY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")

__all__ = [
    "BUDGET_UNIT", "DEFAULT_CLAIM_TTL", "DEFAULT_MAX_ATTEMPTS", "ENV_CLAIM_TTL",
    "ENV_DB_PATH", "ENV_ENABLED", "ENV_MAX_ATTEMPTS", "MatrixLedgerStore",
    "TaskMatrixRuntime", "get_matrix_runtime", "matrix_runtime_enabled",
    "reset_matrix_runtime", "resolve_budget", "set_matrix_runtime",
]


def _env_enabled() -> bool:
    raw = os.getenv(ENV_ENABLED)
    if raw is None or not str(raw).strip():
        return True
    return str(raw).strip().lower() not in ("0", "false", "off", "no", "disable", "disabled")


def _env_float(name: str, default: float, *, minimum: float = 0.0) -> float:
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


def _env_int(name: str, default: int, *, minimum: int = 1) -> int:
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


def task_key(task_id: Any) -> str:
    """任务键：合法 id 原样用；其余做稳定哈希（避免任意字符串进 SQL 键/日志）。"""
    text = str(task_id if task_id is not None else "").strip()
    if not text:
        raise ValueError("task_id is required for the matrix ledger")
    if _TASK_KEY_RE.match(text):
        return text
    return "h:" + hashlib.sha256(text.encode("utf-8")).hexdigest()[:40]


# --------------------------------------------------------------------------- 存储
class MatrixLedgerStore:
    """SQLite 账本存储：``ledger`` JSON + 运行时元数据（证据映射/认领时间）。

    线程安全（实例内 RLock）+ 进程安全（``BEGIN IMMEDIATE``）。每次操作独立
    连接，事务提交后才对其他进程可见；写失败回滚，不会半写。
    """

    def __init__(self, *, path: str | os.PathLike[str] | None = None,
                 clock: Callable[[], float] | None = None) -> None:
        self._path = Path(path).expanduser() if path else self._default_path()
        self._clock = clock or time.time
        self._lock = threading.RLock()

    @staticmethod
    def _default_path() -> Path:
        override = (os.getenv(ENV_DB_PATH) or "").strip()
        if override:
            return Path(override).expanduser()
        return Path(__file__).resolve().parents[2] / "data" / "matrix_runtime.sqlite3"

    @property
    def path(self) -> Path:
        return self._path

    def _connect(self) -> sqlite3.Connection:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self._path), timeout=30.0, isolation_level=None)
        conn.execute("PRAGMA busy_timeout=30000")
        try:
            conn.execute("PRAGMA journal_mode=WAL")
        except sqlite3.Error:  # 某些文件系统不支持 WAL；退化仍由事务保证
            pass
        conn.execute(
            "CREATE TABLE IF NOT EXISTS matrix_ledgers ("
            "task_id TEXT PRIMARY KEY, ledger TEXT NOT NULL, "
            "meta TEXT NOT NULL DEFAULT '{}', updated_at REAL NOT NULL)"
        )
        return conn

    @staticmethod
    def _decode(row: Any) -> tuple[MatrixLedger | None, dict[str, Any]]:
        if row is None:
            return None, {}
        try:
            ledger = MatrixLedger.from_json(str(row[0]))
        except (ValueError, TypeError, MatrixError, KeyError) as exc:
            logger.warning("matrix ledger row unreadable, ignoring: %s", exc)
            ledger = None
        try:
            meta = json.loads(str(row[1] or "{}"))
            if not isinstance(meta, dict):
                meta = {}
        except (TypeError, ValueError):
            meta = {}
        return ledger, meta

    def read(self, key: str) -> tuple[MatrixLedger | None, dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT ledger, meta FROM matrix_ledgers WHERE task_id=?", (str(key),)
                ).fetchone()
            finally:
                conn.close()
            return self._decode(row)

    def mutate(self, key: str, fn: Callable[[MatrixLedger | None, dict[str, Any]],
                                            tuple[bool, Any]]) -> Any:
        """事务内读 → ``fn(ledger, meta) -> (changed, result)`` → 写回。

        ``fn`` 抛异常 / 写库失败都会回滚；没变化（changed=False）不写库。
        """
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute(
                    "SELECT ledger, meta FROM matrix_ledgers WHERE task_id=?", (str(key),)
                ).fetchone()
                ledger, meta = self._decode(row)
                outcome = fn(ledger, meta)
                if len(outcome) == 3:
                    changed, result, created = outcome
                else:
                    changed, result = outcome
                    created = None
                final_ledger = created if created is not None else ledger
                if changed and final_ledger is not None:
                    now = float(self._clock())
                    conn.execute(
                        "INSERT INTO matrix_ledgers(task_id, ledger, meta, updated_at) "
                        "VALUES(?,?,?,?) ON CONFLICT(task_id) DO UPDATE SET "
                        "ledger=excluded.ledger, meta=excluded.meta, updated_at=excluded.updated_at",
                        (str(key), final_ledger.to_json(),
                         json.dumps(meta, ensure_ascii=False, sort_keys=True), now),
                    )
                conn.execute("COMMIT")
                return result
            except BaseException:
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise
            finally:
                conn.close()


# --------------------------------------------------------------------------- 预算
def resolve_budget(task_budget: Mapping[str, Any] | None = None) -> tuple[float, str]:
    """任务预算 → (矩阵预算, 来源)。单位统一为 step_equivalent。

    只认真实 step 预算（``steps_limit`` / ``max_steps`` / ``steps``）；token /
    seconds 不参与换算（不做“token 数 × 20%”这种口径混用）。无合法 step
    预算 → ``fallback_budget()``（12.0）。
    """
    steps: int | None = None
    if isinstance(task_budget, Mapping):
        for name in ("steps_limit", "max_steps", "steps"):
            raw = task_budget.get(name)
            if raw in (None, ""):
                continue
            try:
                value = int(raw)
            except (TypeError, ValueError):
                continue
            if value > 0:
                steps = value
                break
    if steps is not None:
        return float(matrix_budget(steps)), f"task_steps_20pct:{steps}"
    return float(fallback_budget()), "fallback"


# --------------------------------------------------------------------------- 运行时
class TaskMatrixRuntime:
    """任务级矩阵运行时：资产视图 → 账本 → 认领 → 证据落结论，全程可重启。"""

    def __init__(self, *, store: MatrixLedgerStore | None = None,
                 enabled: bool | None = None,
                 clock: Callable[[], float] | None = None) -> None:
        self.store = store or MatrixLedgerStore(clock=clock)
        self._enabled = enabled
        self._clock = clock or time.time

    # ------------------------------------------------------------- 基本属性
    @property
    def enabled(self) -> bool:
        return self._enabled if self._enabled is not None else _env_enabled()

    def _task_budget(self, task_budget: Mapping[str, Any] | None) -> tuple[float, str]:
        return resolve_budget(task_budget)

    @staticmethod
    def task_assets(task_id: Any) -> list[dict[str, Any]]:
        """任务资产视图里的安全 dict 资产（不触碰资产图实例/任务 int id）。"""
        try:
            from app.runtime.asset_service import get_task_asset_view

            view = get_task_asset_view(str(task_id))
            assets = view.get("assets") if isinstance(view, Mapping) else None
            return [dict(item) for item in (assets or []) if isinstance(item, Mapping)]
        except Exception as exc:  # noqa: BLE001 - 资产读失败=没有新 cell，不拖垮主循环
            logger.warning("matrix asset view %s unavailable: %s", task_id, exc)
            return []

    # ------------------------------------------------------------- 内部工具
    @staticmethod
    def _claims(meta: dict[str, Any]) -> dict[str, float]:
        raw = meta.get("claims")
        if not isinstance(raw, dict):
            raw = {}
            meta["claims"] = raw
        return raw

    def _housekeeping(self, ledger: MatrixLedger, meta: dict[str, Any], now: float) -> bool:
        """超时未落结论的 inflight 认领 → blocked（可 requeue），清时间戳。"""
        claims = self._claims(meta)
        ttl = _env_float(ENV_CLAIM_TTL, DEFAULT_CLAIM_TTL, minimum=0.0)
        changed = False
        inflight = list((ledger.to_dict().get("inflight") or []))
        for raw_id in inflight:
            try:
                cell_id = int(raw_id)
            except (TypeError, ValueError):
                continue
            cell = ledger.get(cell_id)
            if cell is None or cell.state is not CellState.QUEUED:
                if claims.pop(str(cell_id), None) is not None:
                    changed = True
                continue
            try:
                claimed_at = float(claims.get(str(cell_id)) or 0.0)
            except (TypeError, ValueError):
                claimed_at = 0.0
            if claimed_at <= 0.0:
                ledger.mark_blocked(cell_id, "stale inflight claim without timestamp")
                claims.pop(str(cell_id), None)
                changed = True
            elif now - claimed_at >= ttl:
                ledger.mark_blocked(cell_id, "claim timed out without an outcome; requeue to retry")
                claims.pop(str(cell_id), None)
                changed = True
        return changed

    def _requeue_blocked_locked(self, ledger: MatrixLedger, meta: dict[str, Any],
                                *, cell_id: int | None, max_attempts: int) -> int:
        claims = self._claims(meta)
        requeued = 0
        for cell in ledger.cells():
            if cell.state is not CellState.BLOCKED:
                continue
            if cell_id is not None and cell.cell_id != int(cell_id):
                continue
            if cell.attempts >= int(max_attempts):
                continue
            ledger.requeue(cell.cell_id, "retry after blocked")
            claims.pop(str(cell.cell_id), None)
            requeued += 1
        return requeued

    def _summary(self, task_id: Any, key: str, ledger: MatrixLedger | None,
                 meta: Mapping[str, Any]) -> dict[str, Any]:
        if ledger is None:
            return {
                "task_id": str(task_id), "task_key": key, "enabled": self.enabled,
                "budget_unit": BUDGET_UNIT, "budget_total": 0.0, "spent": 0.0,
                "remaining": 0.0, "counts": {state.value: 0 for state in CellState},
                "stop_reason": "frontier_empty", "frontier_empty": True,
                "cells": [], "exists": False,
                "budget_source": str(meta.get("budget_source") or ""),
            }
        refs = meta.get("evidence_refs") if isinstance(meta.get("evidence_refs"), dict) else {}
        cells: list[dict[str, Any]] = []
        for cell in ledger.cells():
            item = cell.as_dict()
            item["evidence_refs"] = [
                str(refs.get(str(int(value)), "")) for value in cell.evidence_ids
            ]
            cells.append(item)
        counts = ledger.counts()
        return {
            "task_id": str(task_id), "task_key": key, "enabled": self.enabled,
            "budget_unit": BUDGET_UNIT,
            "budget_total": round(float(ledger.budget_total), 6),
            "spent": round(float(ledger.spent), 6),
            "remaining": round(float(ledger.remaining), 6),
            "counts": counts, "stop_reason": ledger.stop_reason,
            "frontier_empty": bool(ledger.frontier_empty),
            "cells": cells, "exists": True,
            "budget_source": str(meta.get("budget_source") or ""),
        }

    @staticmethod
    def intent_payload(task_id: Any, cell: MatrixCell) -> dict[str, Any]:
        """cell → LLM 可见的指派 payload（有界；只引用 payload_index，不内联弹药）。"""
        kind = str(cell.test_kind)
        label = KIND_LABELS.get(kind, kind)
        payload_ref = str(cell.payload_ref or KIND_PAYLOAD_REF.get(kind, ""))
        summary = (f"攻击矩阵 cell#{int(cell.cell_id)} [{kind}/{label}] "
                   f"资产 {cell.asset_ref}；payload_ref={payload_ref}")[:240]
        return {
            "task_id": str(task_id),
            "cell_id": int(cell.cell_id),
            "asset_key": str(cell.asset_ref),
            "asset_ref": str(cell.asset_ref),
            "test_kind": kind,
            "kind_label": label,
            "payload_ref": payload_ref,
            "summary": summary,
            "budget_cost": round(float(cell.budget_cost), 6),
        }

    def _intern_evidence(self, meta: dict[str, Any], refs: Iterable[str]) -> list[int]:
        mapping = meta.get("evidence_refs")
        if not isinstance(mapping, dict):
            mapping = {}
            meta["evidence_refs"] = mapping
        reverse = {str(v): int(k) for k, v in mapping.items() if str(k).isdigit()}
        next_id = max((int(k) for k in mapping if str(k).isdigit()), default=0) + 1
        out: list[int] = []
        for ref in refs:
            existing = reverse.get(ref)
            if existing is not None:
                out.append(existing)
                continue
            mapping[str(next_id)] = ref
            reverse[ref] = next_id
            out.append(next_id)
            next_id += 1
        return out

    # ------------------------------------------------------------- 读状态
    def status(self, task_id: Any) -> dict[str, Any]:
        try:
            key = task_key(task_id)
        except ValueError:
            return self._summary(task_id, "", None, {})
        ledger, meta = self.store.read(key)
        return self._summary(task_id, key, ledger, meta)

    def ledger(self, task_id: Any) -> MatrixLedger | None:
        """只读取账本对象（测试/审计用；修改请走运行时方法）。"""
        try:
            key = task_key(task_id)
        except ValueError:
            return None
        ledger, _meta = self.store.read(key)
        return ledger

    # ------------------------------------------------------------- 同步/认领
    def sync_task(self, task_id: Any, *, assets: Iterable[Any] | None = None,
                  task_budget: Mapping[str, Any] | None = None,
                  requeue_blocked: bool = False) -> dict[str, Any]:
        """用资产视图补全新 cell（幂等）；可选把可重试的 blocked 放回前沿。"""
        if not self.enabled:
            return {"task_id": str(task_id), "enabled": False, "budget_unit": BUDGET_UNIT,
                    "budget_total": 0.0, "spent": 0.0, "remaining": 0.0,
                    "counts": {state.value: 0 for state in CellState},
                    "stop_reason": "frontier_empty", "frontier_empty": True,
                    "cells": [], "exists": False}
        key = task_key(task_id)
        pool = list(assets) if assets is not None else self.task_assets(task_id)
        budget, source = self._task_budget(task_budget)
        now = float(self._clock())
        max_attempts = _env_int(ENV_MAX_ATTEMPTS, DEFAULT_MAX_ATTEMPTS, minimum=1)

        def _apply(ledger: MatrixLedger | None, meta: dict[str, Any]):
            changed = False
            created: MatrixLedger | None = None
            if ledger is None:
                if not pool:
                    return False, self._summary(task_id, key, None, meta)
                ledger = MatrixLedger(budget=budget)
                created = ledger
                meta["budget_source"] = source
                changed = True
            if self._housekeeping(ledger, meta, now):
                changed = True
            if requeue_blocked and self._requeue_blocked_locked(
                    ledger, meta, cell_id=None, max_attempts=max_attempts):
                changed = True
            fresh = ledger.add_cells(generate_cells(pool))
            if fresh:
                changed = True
            return changed, self._summary(task_id, key, ledger, meta), created

        return self.store.mutate(key, _apply)

    def resize_budget(self, task_id: Any, *, task_budget: Mapping[str, Any] | None = None,
                      new_total: float | None = None,
                      reason: str = "task budget changed") -> dict[str, Any]:
        """显式把已有矩阵账本 resize 到新任务预算（或显式数值）并持久化。

        只调整预算，不重新生成 cell、不丢 attempts/inflight。返回值是该 task 的
        最新 summary；账本不存在时返回 same exists=false（不凭空创建）。
        """
        if not self.enabled:
            return {"task_id": str(task_id), "enabled": False, "budget_unit": BUDGET_UNIT,
                    "budget_total": 0.0, "spent": 0.0, "remaining": 0.0,
                    "counts": {state.value: 0 for state in CellState},
                    "stop_reason": "frontier_empty", "frontier_empty": True,
                    "cells": [], "exists": False}
        key = task_key(task_id)
        if new_total is None:
            if task_budget is None:
                raise ValueError("resize_budget requires task_budget or new_total")
            target, source = self._task_budget(task_budget)
        else:
            target, source = float(new_total), "explicit"

        def _apply(ledger: MatrixLedger | None, meta: dict[str, Any]):
            if ledger is None:
                return False, self._summary(task_id, key, None, meta)
            previous = float(ledger.budget_total)
            ledger.resize(target, reason=reason)
            meta["budget_source"] = f"resized:{source}"
            meta["budget_resize"] = {
                "from": round(previous, 6), "to": round(float(target), 6),
                "reason": str(reason or "")[:200],
            }
            return abs(previous - target) > 1e-9, self._summary(
                task_id, key, ledger, meta)

        return self.store.mutate(key, _apply)

    def claim_next(self, task_id: Any, *, assets: Iterable[Any] | None = None,
                   task_budget: Mapping[str, Any] | None = None,
                   requeue_blocked: bool = False) -> dict[str, Any] | None:
        """同步新资产 → ``ledger.next_cell()`` → 持久化 → 返回 LLM 可见指派。

        返回 None 表示当前没有可认领 cell（预算耗尽 / 前沿空 / 总开关关闭）。
        返回的 cell 已在账本里 inflight（attempts+1、预算已扣），重启不会重复
        认领同一格；结论只能由 ``record_outcome`` 落。
        """
        if not self.enabled:
            return None
        key = task_key(task_id)
        pool = list(assets) if assets is not None else self.task_assets(task_id)
        budget, source = self._task_budget(task_budget)
        now = float(self._clock())
        max_attempts = _env_int(ENV_MAX_ATTEMPTS, DEFAULT_MAX_ATTEMPTS, minimum=1)

        def _apply(ledger: MatrixLedger | None, meta: dict[str, Any]):
            changed = False
            created: MatrixLedger | None = None
            if ledger is None:
                if not pool:
                    return False, None
                ledger = MatrixLedger(budget=budget)
                created = ledger
                meta["budget_source"] = source
                changed = True
            if self._housekeeping(ledger, meta, now):
                changed = True
            if requeue_blocked and self._requeue_blocked_locked(
                    ledger, meta, cell_id=None, max_attempts=max_attempts):
                changed = True
            fresh = ledger.add_cells(generate_cells(pool))
            if fresh:
                changed = True
            cell = ledger.next_cell()
            if cell is None:
                return changed, None, created
            self._claims(meta)[str(cell.cell_id)] = now
            return True, self.intent_payload(task_id, cell), created

        return self.store.mutate(key, _apply)

    #: 账本语义名别名（``MatrixLedger.next_cell``）；与 ``claim_next`` 等价。
    next_cell = claim_next

    # ------------------------------------------------------------- 落结论
    def record_outcome(self, task_id: Any, cell_id: Any, *,
                       evidence_ids: Iterable[Any] = (), ok: bool = True,
                       explicit_negative: bool = False, timeout: bool = False,
                       reason: str = "") -> dict[str, Any]:
        """落一次尝试的结论（只有本方法会推进 cell 状态）。

        证据 id 是 backend evidence id（字符串，如 UUID / EV-1），内部映射成
        账本要求的 int 并保存在 meta.evidence_refs。无证据/失败/超时 → blocked；
        明确阴性 → abandoned（reason 必填）；成功且有证据 → done。
        """
        if not self.enabled:
            return {"recorded": False, "enabled": False, "reason": "matrix_disabled"}
        key = task_key(task_id)
        try:
            cid = int(cell_id)
        except (TypeError, ValueError):
            return {"recorded": False, "reason": "invalid_cell_id", "cell_id": cell_id}
        refs = [str(value).strip() for value in (evidence_ids or ())
                if value not in (None, "") and str(value).strip()
                and str(value).strip().lower() not in ("none", "null")]
        text = str(reason or "").strip()

        def _apply(ledger: MatrixLedger | None, meta: dict[str, Any]):
            if ledger is None:
                return False, {"recorded": False, "reason": "no_ledger", "cell_id": cid}
            cell = ledger.get(cid)
            if cell is None:
                return False, {"recorded": False, "reason": "unknown_cell", "cell_id": cid}
            base = {"cell_id": cid, "state": cell.state.value}
            if cell.state is CellState.DONE:
                return False, {**base, "recorded": False, "reason": "already_done"}
            if cell.state is CellState.ABANDONED:
                return False, {**base, "recorded": False, "reason": "already_abandoned"}
            if cell.state is CellState.BLOCKED:
                return False, {**base, "recorded": False,
                               "reason": "cell_blocked; requeue before retry"}
            # queued
            if cell.attempts < 1:
                return False, {**base, "recorded": False, "reason": "not_claimed"}
            claims = self._claims(meta)
            if timeout and not refs:
                ledger.mark_blocked(cid, (text or "step timed out")[:300])
                claims.pop(str(cid), None)
                return True, {"cell_id": cid, "recorded": True, "state": "blocked",
                              "reason": (text or "step timed out")[:300]}
            if explicit_negative:
                negative_reason = text or "explicit negative result"
                ledger.mark_abandoned(cid, negative_reason[:400])
                claims.pop(str(cid), None)
                return True, {"cell_id": cid, "recorded": True, "state": "abandoned",
                              "reason": negative_reason[:400]}
            if ok and refs:
                int_ids = self._intern_evidence(meta, refs)
                ledger.mark_done(cid, evidence_ids=int_ids)
                claims.pop(str(cid), None)
                return True, {"cell_id": cid, "recorded": True, "state": "done",
                              "evidence_ids": list(ledger.get(cid).evidence_ids),
                              "evidence_refs": refs}
            blocked_reason = text or ("no backend evidence id for this step" if ok
                                      else "step failed without evidence")
            ledger.mark_blocked(cid, blocked_reason[:300])
            claims.pop(str(cid), None)
            return True, {"cell_id": cid, "recorded": True, "state": "blocked",
                          "reason": blocked_reason[:300],
                          **({"evidence_refs": refs} if refs else {})}

        return self.store.mutate(key, _apply)

    def requeue_blocked(self, task_id: Any, *, cell_id: Any = None,
                        max_attempts: int | None = None, reason: str = "retry after blocked"
                        ) -> int:
        """把 blocked cell 放回前沿（默认限制最大尝试次数，预算照旧按次扣）。"""
        if not self.enabled:
            return 0
        key = task_key(task_id)
        limit = (_env_int(ENV_MAX_ATTEMPTS, DEFAULT_MAX_ATTEMPTS, minimum=1)
                 if max_attempts is None else max(1, int(max_attempts)))
        target: int | None
        try:
            target = None if cell_id is None else int(cell_id)
        except (TypeError, ValueError):
            return 0

        def _apply(ledger: MatrixLedger | None, meta: dict[str, Any]):
            if ledger is None:
                return False, 0
            requeued = self._requeue_blocked_locked(
                ledger, meta, cell_id=target, max_attempts=limit)
            return requeued > 0, requeued

        return int(self.store.mutate(key, _apply))

    def release_pending(self, task_id: Any, cell_ids: Iterable[Any], *,
                        reason: str = "claimed cell settled without an outcome") -> int:
        """worker 兜底：本轮认领但未执行的 cell（仍 inflight/queued）→ blocked。"""
        if not self.enabled:
            return 0
        key = task_key(task_id)
        wanted = set()
        for raw in cell_ids or ():
            try:
                wanted.add(int(raw))
            except (TypeError, ValueError):
                continue
        if not wanted:
            return 0
        text = str(reason or "claimed cell settled without an outcome")[:300]

        def _apply(ledger: MatrixLedger | None, meta: dict[str, Any]):
            if ledger is None:
                return False, 0
            inflight = {int(v) for v in (ledger.to_dict().get("inflight") or [])}
            claims = self._claims(meta)
            released = 0
            for cid in sorted(wanted & inflight):
                cell = ledger.get(cid)
                if cell is None or cell.state is not CellState.QUEUED:
                    claims.pop(str(cid), None)
                    continue
                ledger.mark_blocked(cid, text)
                claims.pop(str(cid), None)
                released += 1
            return released > 0, released

        return int(self.store.mutate(key, _apply))


# --------------------------------------------------------------------------- 单例
_LOCK = threading.RLock()
_RUNTIME: TaskMatrixRuntime | None = None


def matrix_runtime_enabled() -> bool:
    return _env_enabled()


def get_matrix_runtime() -> TaskMatrixRuntime:
    global _RUNTIME
    with _LOCK:
        if _RUNTIME is None:
            _RUNTIME = TaskMatrixRuntime()
        return _RUNTIME


def set_matrix_runtime(runtime: TaskMatrixRuntime | None) -> TaskMatrixRuntime | None:
    global _RUNTIME
    with _LOCK:
        previous = _RUNTIME
        _RUNTIME = runtime
        return previous


def reset_matrix_runtime() -> None:
    global _RUNTIME
    with _LOCK:
        _RUNTIME = None
