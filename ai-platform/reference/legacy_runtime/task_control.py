"""A2-02：批量任务控制（ARTEX ``server/task_control.go`` 对照）。

单任务暂停/恢复已经在 A1-02 的控制路由里；这里补 ARTEX 的批量语义：

* **归一化**：trim、校验、按调用方顺序去重；无效 id 保留在结果里（不能静默丢）。
* **上限**：单批最多 ``MAX_BATCH_IDS=100`` 条，超过整体拒绝。
* **共享实现**：单任务与批量走同一套 ``apply_batch_control`` 规则；暂停要求
  "非终态且未暂停"，恢复要求 "非终态且已暂停"，避免重复操作产生假成功。
* **双写同步**：orchestrator 记录（暂停/排队位）与 engine_control 屏障（取消回调）
  必须一起变；任何一步失败都把错误写进该条结果，不抛整体 500。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable, Mapping

from app.runtime.engine_control import get_engine_control
from app.runtime.task_orchestrator import (
    TaskLifecycleConflict,
    TaskNotFound,
    TaskOrchestrator,
    TaskOrchestratorError,
    is_terminal_status,
)

MAX_BATCH_IDS = 100
_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")


@dataclass(frozen=True)
class ParsedTaskID:
    id: str
    valid: bool
    reason: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {"id": self.id, "valid": self.valid,
                **({"reason": self.reason} if self.reason else {})}


class BatchControlError(ValueError):
    """批量请求本身非法（不是单条任务失败）。"""


def normalize_batch_task_ids(raw: Iterable[str]) -> list[ParsedTaskID]:
    """Trim/去重/校验；无效 id 不丢，保持调用方顺序（ARTEX normalizeBatchTaskIDs）。"""
    items = list(raw or [])
    if len(items) > MAX_BATCH_IDS:
        raise BatchControlError(f"single batch allows at most {MAX_BATCH_IDS} ids")
    seen_valid: set[str] = set()
    seen_invalid: set[str] = set()
    out: list[ParsedTaskID] = []
    for value in items:
        text = str(value if value is not None else "").strip()
        if not _ID_PATTERN.match(text):
            if text not in seen_invalid:
                seen_invalid.add(text)
                out.append(ParsedTaskID(id=text, valid=False, reason="invalid task id"))
            continue
        if text in seen_valid:
            continue
        seen_valid.add(text)
        out.append(ParsedTaskID(id=text, valid=True))
    return out


def _apply_one(orchestrator: TaskOrchestrator, task_id: str, action: str,
               engine) -> dict[str, Any]:
    try:
        record = orchestrator.require(task_id)
    except TaskNotFound:
        return {"id": task_id, "ok": False, "error": "task not found"}
    if engine.is_deleting(task_id):
        return {"id": task_id, "ok": False, "error": "任务正在删除，无法控制"}
    if is_terminal_status(record.status):
        return {"id": task_id, "ok": False,
                "error": "终态任务不能执行" + ("暂停" if action == "pause" else "恢复")}
    if action == "pause":
        if record.paused:
            return {"id": task_id, "ok": False, "error": "任务已经暂停"}
        try:
            record = orchestrator.apply_pause(task_id)
        except (TaskLifecycleConflict, TaskOrchestratorError) as exc:
            return {"id": task_id, "ok": False, "error": str(exc)}
        engine.pause(task_id)
        return {"id": task_id, "ok": True, "paused": True,
                "queued": bool(record.queued), "status": record.status}
    if action == "resume":
        if not record.paused:
            return {"id": task_id, "ok": False, "error": "任务未暂停"}
        try:
            record = orchestrator.set_paused(task_id, False)
        except (TaskLifecycleConflict, TaskOrchestratorError) as exc:
            return {"id": task_id, "ok": False, "error": str(exc)}
        if engine.is_deleting(task_id):
            # 删除屏障安装期间恢复不得放行：回滚记录暂停态。
            orchestrator.set_paused(task_id, True)
            return {"id": task_id, "ok": False, "error": "任务正在删除，无法控制"}
        engine.resume(task_id)
        return {"id": task_id, "ok": True, "paused": False,
                "queued": bool(record.queued), "status": record.status}
    raise BatchControlError(f"unsupported batch action {action!r}")


def apply_batch_control(orchestrator: TaskOrchestrator, raw_ids: Iterable[str],
                        action: str, *, engine=None) -> dict[str, Any]:
    """对一批任务执行 pause/resume；单条失败进 results，不中断整批。"""
    if action not in ("pause", "resume"):
        raise BatchControlError(f"unsupported batch action {action!r}")
    parsed = normalize_batch_task_ids(raw_ids)
    control = engine if engine is not None else get_engine_control()
    results: list[dict[str, Any]] = []
    for item in parsed:
        if not item.valid:
            results.append({"id": item.id, "ok": False, "error": item.reason})
            continue
        results.append(_apply_one(orchestrator, item.id, action, control))
    ok_count = sum(1 for row in results if row.get("ok"))
    return {"action": action, "results": results,
            "ok": ok_count, "failed": len(results) - ok_count}


def batch_pause(orchestrator: TaskOrchestrator, raw_ids: Iterable[str], *,
                engine=None) -> dict[str, Any]:
    return apply_batch_control(orchestrator, raw_ids, "pause", engine=engine)


def batch_resume(orchestrator: TaskOrchestrator, raw_ids: Iterable[str], *,
                 engine=None) -> dict[str, Any]:
    return apply_batch_control(orchestrator, raw_ids, "resume", engine=engine)


__all__ = [
    "BatchControlError", "MAX_BATCH_IDS", "ParsedTaskID", "apply_batch_control",
    "batch_pause", "batch_resume", "normalize_batch_task_ids",
]
