"""P1 计划冻结：批准后按 task_id 冻结 plan_hash；改计划必须重新审批。

存储是进程内的（与 TaskRegistry 一致），进程重启后由调用方从审批 payload 恢复；
真正的持久化快照在 `approval_request.payload`（ADR/契约 §2.3）。
"""
from __future__ import annotations

from app.intent.planner import plan_hash


class PlanFrozenError(RuntimeError):
    """同一任务已冻结为不同计划。"""


_frozen: dict[str, str] = {}


def freeze(task_id: str, plan: dict | None) -> str:
    if not task_id:
        raise ValueError("task_id 必填")
    if not isinstance(plan, dict) or not plan:
        raise ValueError("plan 不能为空")
    digest = str(plan.get("plan_hash") or plan_hash(plan))
    current = _frozen.get(task_id)
    if current is not None and current != digest:
        raise PlanFrozenError(f"计划已冻结（{current[:12]}），新计划（{digest[:12]}）必须重新审批")
    _frozen[task_id] = digest
    return digest


def frozen_hash(task_id: str) -> str:
    return _frozen.get(task_id, "")


def is_frozen(task_id: str) -> bool:
    return task_id in _frozen


def clear(task_id: str) -> None:
    _frozen.pop(task_id, None)
