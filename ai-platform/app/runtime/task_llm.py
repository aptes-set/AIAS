"""A2-02：任务级 LLM 故障转移与审计（ARTEX ``task_llm.go`` 对照）。

ARTEX 的 task LLM 链只在一类错误上推进：**明确的额度耗尽**（quota / credits /
billing balance / payment）。普通 429、401、网络错误、5xx 都不换 provider —— 换链
会让一次网络抖动变成整条链被消耗。本模块把这条判定做成严格白名单，并把
"当前 active → 下一个 profile / 链耗尽" 落成可审计的 transition：

    {"mode": "automatic" | "exhausted", "reason": "...",
     "previous": {id,name,provider,model}, "next": {...} | null,
     "chain_exhausted": bool, "changed": bool}

真正的 active 指针写入由 :meth:`TaskOrchestrator.set_active_llm_profile` 完成
（保留 ``llm_profile_ids``，只移动 active，不动链顺序）；profile 视图来自
agent_registry（api_key 已脱敏），因此审计记录可以直接进 HTTP/事件而不会泄密钥。
"""
from __future__ import annotations

import logging
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Mapping

from .task_orchestrator import (
    TaskLifecycleConflict,
    TaskOrchestrator,
    TaskRecord,
)

logger = logging.getLogger(__name__)

#: 只有这些显式额度/计费信号才允许推进链（大小写不敏感）。
QUOTA_MARKERS: tuple[str, ...] = (
    "insufficient_quota", "quota_exceeded", "quota exhausted", "quota exhausted",
    "quota", "credits", "credit balance", "billing", "payment required",
    "balance", "余额不足", "配额", "欠费", "额度耗尽", "配额耗尽",
)


class TaskLLMError(RuntimeError):
    """任务级 LLM 链错误；``chain_exhausted`` 可与普通 provider 错误区分。"""

    def __init__(self, detail: str, *, chain_exhausted: bool = False):
        self.chain_exhausted = bool(chain_exhausted)
        self.detail = str(detail)
        super().__init__(detail)


class NonQuotaFailoverError(TaskLLMError):
    """不是额度耗尽错误：拒绝推进 LLM 链。"""

    def __init__(self, detail: str):
        super().__init__(detail, chain_exhausted=False)


@dataclass
class LLMTransitionAudit:
    task_id: str
    mode: str  # automatic | exhausted
    reason: str
    previous: dict[str, Any] | None = None
    next: dict[str, Any] | None = None
    chain_exhausted: bool = False
    changed: bool = False
    revision: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def is_quota_exhausted_error(error: BaseException | str | None) -> bool:
    """严格判定：显式额度/计费耗尽才 True；普通 429/401/5xx/网络错误 False。"""
    if error is None:
        return False
    if isinstance(error, BaseException):
        status = getattr(error, "status_code", None)
        if status is None:
            response = getattr(error, "response", None)
            status = getattr(response, "status_code", None)
        if status == 402:
            return True
        text = " ".join(str(part) for part in _exception_texts(error))
    else:
        text = str(error)
    low = text.lower()
    return any(marker in low for marker in QUOTA_MARKERS)


def _exception_texts(error: BaseException, seen: set[int] | None = None) -> list[str]:
    seen = seen if seen is not None else set()
    if id(error) in seen:
        return []
    seen.add(id(error))
    out = [str(error)]
    for nxt in (getattr(error, "__cause__", None), getattr(error, "__context__", None)):
        if isinstance(nxt, BaseException):
            out.extend(_exception_texts(nxt, seen))
    return out


def _profile_view(profile_id: int | None,
                  profile_lookup: Callable[[int], Any] | None) -> dict[str, Any] | None:
    if profile_id is None:
        return None
    if profile_lookup is None:
        try:
            from .agent_registry import get_agent_registry

            profile_lookup = get_agent_registry().get_profile
        except Exception:  # noqa: BLE001 - 管理面不可用时审计仍要能记 id
            profile_lookup = None
    if profile_lookup is not None:
        try:
            row = profile_lookup(int(profile_id))
            if isinstance(row, Mapping):
                return {"id": int(profile_id), "name": row.get("name", ""),
                        "provider": row.get("provider", ""), "model": row.get("model", "")}
        except Exception as exc:  # noqa: BLE001
            logger.warning("profile lookup %s failed: %s", profile_id, exc)
    return {"id": int(profile_id), "name": "", "provider": "", "model": ""}


def advance_task_llm_failover(orchestrator: TaskOrchestrator, task_id: str,
                              failed_profile_id: int, reason: str, *,
                              mode: str = "automatic",
                              profile_lookup: Callable[[int], Any] | None = None
                              ) -> LLMTransitionAudit:
    """额度耗尽后把 active 指针推进到链中的下一个 profile；最后一个失败则链耗尽。

    非额度错误抛 :class:`NonQuotaFailoverError`（绝不换链）；过期失败（不等于当前
    active）返回 ``changed=False``，避免并发失败重复推进。
    """
    if mode not in ("automatic", "exhausted"):
        raise ValueError("mode must be automatic or exhausted")
    if not is_quota_exhausted_error(reason):
        raise NonQuotaFailoverError(f"not a quota error, refusing failover: {reason!r}")

    record: TaskRecord = orchestrator.require(task_id)
    ids = list(record.llm_profile_ids)
    active = record.active_llm_profile_id
    if active is None and record.llm_failover_state == "exhausted":
        return LLMTransitionAudit(
            task_id=task_id, mode="exhausted", reason=str(reason),
            previous=None, next=None, chain_exhausted=True, changed=False,
            revision=record.llm_chain_revision)
    if active is None and record.llm_profile_id is not None:
        active = record.llm_profile_id
    if not ids:
        raise TaskLLMError(f"task {task_id} has no LLM profile chain", chain_exhausted=True)

    if active is None:
        return LLMTransitionAudit(
            task_id=task_id, mode="exhausted", reason=str(reason),
            previous=None, next=None, chain_exhausted=True, changed=False,
            revision=record.llm_chain_revision)
    if int(failed_profile_id) != int(active):
        return LLMTransitionAudit(
            task_id=task_id, mode=mode, reason=str(reason),
            previous=_profile_view(active, profile_lookup),
            next=_profile_view(active, profile_lookup),
            chain_exhausted=False, changed=False,
            revision=record.llm_chain_revision)

    try:
        index = ids.index(int(active))
    except ValueError:
        # active 不在链里：按耗尽处理，避免指针永远卡在无效 id。
        index = len(ids) - 1
    next_id = ids[index + 1] if index + 1 < len(ids) else None
    exhausted = next_id is None
    state = "exhausted" if exhausted else "degraded"
    try:
        updated = orchestrator.set_active_llm_profile(
            task_id, next_id, state=state, reason=str(reason),
            revision=record.llm_chain_revision)
    except (TaskLifecycleConflict, ValueError) as exc:
        raise TaskLLMError(f"cannot advance task LLM chain: {exc}") from exc
    audit = LLMTransitionAudit(
        task_id=task_id, mode="exhausted" if exhausted else mode, reason=str(reason),
        previous=_profile_view(active, profile_lookup),
        next=_profile_view(next_id, profile_lookup),
        chain_exhausted=exhausted, changed=True,
        revision=updated.llm_chain_revision)
    return audit


def validate_task_profile_ids(profile_ids: Any, *, registry: Any | None = None) -> list[int]:
    """VALIDATE ids：正整数、不重复、profile 存在且已设置 API Key（ARTEX validateTaskProfileIDs）。"""
    if profile_ids is None:
        return []
    if not isinstance(profile_ids, (list, tuple)):
        raise TaskLLMError("llm_profile_ids must be a list")
    if registry is None:
        from .agent_registry import get_agent_registry

        registry = get_agent_registry()
    out: list[int] = []
    seen: set[int] = set()
    for raw in profile_ids:
        if isinstance(raw, bool):
            raise TaskLLMError("LLM 配置 id 无效")
        try:
            pid = int(raw)
        except (TypeError, ValueError) as exc:
            raise TaskLLMError("LLM 配置 id 无效") from exc
        if pid <= 0 or pid in seen:
            raise TaskLLMError("LLM 配置 id 无效或重复")
        seen.add(pid)
        profile = registry.get_profile_raw(pid) if hasattr(registry, "get_profile_raw") else None
        if profile is None or not str(getattr(profile, "api_key", "") or "").strip():
            raise TaskLLMError(f"LLM 配置 #{pid} 不存在或未设置 API Key")
        if not str(getattr(profile, "provider", "") or "").strip() or \
                not str(getattr(profile, "model", "") or "").strip():
            raise TaskLLMError(f"LLM 配置 #{pid} 不存在或未设置 API Key")
        out.append(pid)
    return out


def update_task_llm_profiles(orchestrator: TaskOrchestrator, task_id: str,
                             profile_ids: Any,
                             active_profile_id: int | None = None, *,
                             registry: Any | None = None) -> dict[str, Any]:
    """人工更新任务 LLM 链（任意生命周期可改）；active 变化时返回 switch_event 审计。"""
    ids = validate_task_profile_ids(profile_ids, registry=registry)
    if active_profile_id is not None:
        try:
            active = int(active_profile_id)
        except (TypeError, ValueError) as exc:
            raise TaskLLMError("active_llm_profile_id 无效") from exc
        if active not in ids:
            raise TaskLLMError("active_llm_profile_id 必须在该任务的 profile 链中")
    else:
        active = ids[0] if ids else None

    record = orchestrator.require(task_id)
    before_active = record.active_llm_profile_id
    if before_active is None and record.llm_failover_state != "exhausted":
        before_active = record.llm_profile_id
    updated = orchestrator.replace_llm_profiles(
        task_id, ids, active_profile_id=active)
    switch_event = None
    if before_active != updated.active_llm_profile_id:
        switch_event = {
            "kind": "task_llm_switch",
            "task_id": str(task_id),
            "from_profile_id": None if before_active is None else int(before_active),
            "to_profile_id": (None if updated.active_llm_profile_id is None
                              else int(updated.active_llm_profile_id)),
            "actor": "human",
        }
    return {
        "id": str(task_id),
        "llm_profile_ids": list(updated.llm_profile_ids),
        "active_llm_profile_id": updated.active_llm_profile_id,
        "llm_failover_state": updated.llm_failover_state,
        "switch_event": switch_event,
    }


def is_task_llm_chain_exhausted(record: TaskRecord | Mapping[str, Any]) -> bool:
    if isinstance(record, TaskRecord):
        return bool(record.llm_profile_ids) and record.active_llm_profile_id is None
    return bool(record.get("llm_profile_ids") or record.get("llm_profile_ids")) and \
        record.get("active_llm_profile_id") is None


__all__ = [
    "LLMTransitionAudit", "NonQuotaFailoverError", "QUOTA_MARKERS",
    "TaskLLMError", "advance_task_llm_failover", "is_quota_exhausted_error",
    "is_task_llm_chain_exhausted", "update_task_llm_profiles",
    "validate_task_profile_ids",
]
