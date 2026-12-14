"""A1-08：意图重跑 / 资产关联反查（ARTEX ``rerunIntent`` / ``taskAssetRefs`` 对照）。

依赖 A1-08 的 :mod:`app.runtime.graph_registry`：``ReasoningRuntime._graph_for`` 建好
探索图后登记进程级 registry，本模块拿同一张图做两件事：

* **rerun_intent**：只允许 ``reopen_intent`` 的状态（blocked/abandoned/cancelled 等，
  由 ExplorationGraph 的合法迁移表决定）；成功后把暂停/排队/终态任务复活（解除暂停、
  出队、终态置回 running），对应 ARTEX 的 admitTask。失败时尝试把意图状态恢复原值。
* **rerun_blocked**：批量重开本任务所有 blocked 意图；n>0 才复活任务，返回重开条数。
* **asset_refs**：沿探索图的 ``ASSET`` 边找 all refs，按 NodeKind 分到
  intents / facts / findings（含 id/state/summary/origin/时间）。

图不存在时抛 :class:`RerunNotFound`（HTTP 404），绝不新建第二张空图制造假成功。
"""
from __future__ import annotations

from typing import Any

from app.runtime.exploration import EdgeKind, IntentNotFound, IllegalIntentTransition, NodeKind
from app.runtime.graph_registry import get_graph
from app.runtime.task_orchestrator import (
    TaskNotFound,
    TaskOrchestrator,
    is_terminal_status,
)


class RerunError(RuntimeError):
    code = "RERUN_ERROR"


class RerunNotFound(RerunError, LookupError):
    code = "RERUN_NOT_FOUND"


class RerunConflict(RerunError):
    code = "RERUN_CONFLICT"


def _require_graph(task_id: str) -> Any:
    graph = get_graph(str(task_id))
    if graph is None:
        raise RerunNotFound(f"exploration graph for task {task_id} is not registered")
    return graph


def _revive_task(orchestrator: TaskOrchestrator, task_id: str) -> bool:
    """把暂停/排队/终态任务重新放开；返回是否真的改过状态。"""
    record = orchestrator.require(task_id)
    changed = False
    if record.paused:
        orchestrator.set_paused(task_id, False)
        changed = True
    if record.queued:
        orchestrator.dequeue_task(task_id, clear_mode=False)
        changed = True
    if is_terminal_status(record.status):
        orchestrator.set_status(task_id, "running")
        changed = True
    return changed


def rerun_intent(orchestrator: TaskOrchestrator, task_id: str, intent_id: int,
                 reason: str = "manual_rerun") -> dict[str, Any]:
    """重开单个意图并复活任务；返回 ``{id,reopened,queued,revived}``。"""
    try:
        orchestrator.require(task_id)
    except TaskNotFound as exc:
        raise RerunNotFound(f"task {task_id} not found") from exc
    graph = _require_graph(task_id)
    try:
        before = graph.get_intent(intent_id)
    except IntentNotFound as exc:
        raise RerunNotFound(f"intent {intent_id} not found in task {task_id}") from exc
    before_state = before.state.value
    try:
        reopened = graph.reopen_intent(intent_id, reason or "manual_rerun")
    except IllegalIntentTransition as exc:
        raise RerunConflict(f"意图 {intent_id} 当前状态 {before_state} 不可重跑") from exc
    except IntentNotFound as exc:
        raise RerunNotFound(f"intent {intent_id} not found in task {task_id}") from exc
    if not reopened:
        raise RerunConflict(f"意图 {intent_id} 重开失败")
    try:
        revived = _revive_task(orchestrator, task_id)
    except Exception as exc:  # noqa: BLE001 - 回滚意图后抛冲突
        try:
            graph.compare_and_set_intent_state(
                intent_id, "queued", before_state, reason="rollback after revive failure")
        except Exception:  # noqa: BLE001
            pass
        raise RerunConflict(f"任务 {task_id} 复活失败，意图已尝试回滚：{exc}") from exc
    return {"id": str(task_id), "reopened": int(intent_id), "queued": False,
            "revived": bool(revived)}


def rerun_blocked(orchestrator: TaskOrchestrator, task_id: str,
                  reason: str = "manual_rerun_blocked") -> dict[str, Any]:
    """批量重开本任务所有 blocked 意图；返回 ``{id,reopened,queued}``。"""
    try:
        orchestrator.require(task_id)
    except TaskNotFound as exc:
        raise RerunNotFound(f"task {task_id} not found") from exc
    graph = _require_graph(task_id)
    count = graph.reopen_blocked_intents(reason=reason or "manual_rerun_blocked")
    revived = _revive_task(orchestrator, task_id) if count > 0 else False
    return {"id": str(task_id), "reopened": int(count), "queued": False,
            "revived": bool(revived)}


def _ref(node: Any) -> dict[str, Any]:
    return {
        "id": int(node.id),
        "kind": str(getattr(node.kind, "value", node.kind)),
        "state": str(getattr(node.state, "value", node.state)),
        "summary": node.summary() if hasattr(node, "summary") else "",
        "origin": str(getattr(node, "origin", "") or ""),
        "created_at": float(getattr(node, "created_at", 0.0) or 0.0),
        "updated_at": float(getattr(node, "updated_at", 0.0) or 0.0),
    }


def asset_refs(task_id: str, asset_id: int) -> dict[str, Any]:
    """沿探索图 ASSET 边反查资产关联的 intents / facts / findings。"""
    graph = _require_graph(task_id)
    try:
        wanted = int(asset_id)
    except (TypeError, ValueError) as exc:
        raise RerunError(f"bad asset_id: {asset_id!r}") from exc
    if wanted <= 0:
        raise RerunError("asset_id must be positive")
    buckets: dict[str, list[dict[str, Any]]] = {
        "intents": [], "facts": [], "findings": []}
    seen: set[int] = set()
    for edge in graph.edges(EdgeKind.ASSET):
        if int(edge.dst) != wanted:
            continue
        if int(edge.src) in seen:
            continue
        try:
            node = graph.get_node(edge.src)
        except Exception:  # noqa: BLE001 - 悬挂边跳过
            continue
        kind = node.kind
        if kind is NodeKind.INTENT:
            key = "intents"
        elif kind is NodeKind.FACT:
            key = "facts"
        elif kind is NodeKind.FINDING:
            key = "findings"
        else:
            continue
        seen.add(int(edge.src))
        buckets[key].append(_ref(node))
    return buckets


__all__ = [
    "RerunConflict", "RerunError", "RerunNotFound", "asset_refs", "rerun_blocked",
    "rerun_intent",
]
