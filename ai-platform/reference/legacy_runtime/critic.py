"""P4.5 critic（最小版）：只在「准备 confirmed」时审证据。

边界（00-PLAN P4.5）：**审证据，不审决策**。
    · 不选工具、不改路线、不动 DecisionFrame；
    · 证据齐全 → 静默放行（原样返回 decision/args，不写事件）；
    · 证据不齐 → 降级为 candidate + 写 `critic_rejected` 事件，让模型看到理由。

触发面只有两个：
1. 工具调用本身是 `finding_create` / `tree_update`，且目标状态是 confirmed/verified
   （finding_create 不给 status 但带了 evidenceIds 时，dispatch 默认会写成 confirmed —
   这同样是「准备 confirmed」，一并按确认态审）。
2. 模型自述 verified（工具结果带 `verified=True`），此时不允许凭空的 evidence id 升级。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable

CONFIRMING_TOOLS: tuple[str, ...] = ("finding_create", "tree_update")
CONFIRMED_STATUSES: tuple[str, ...] = ("confirmed", "verified")
EVIDENCE_KEYS: tuple[str, ...] = ("evidenceIds", "evidence_ids")
# 降级目标状态：finding_create 有 candidate，tree_update 只接受 open/verifying/exhausted/rejected。
DOWNGRADE_STATUS: dict[str, str] = {
    "finding_create": "candidate",
    "tree_update": "verifying",
}


def _dedupe(values: Iterable[Any]) -> list[str]:
    out: list[str] = []
    for value in values or []:
        text = str(value or "").strip()
        if text and text not in out:
            out.append(text)
    return out


def _mapping(context: Any) -> dict[str, Any]:
    if context is None:
        return {}
    if isinstance(context, dict):
        return context
    dump = getattr(context, "model_dump", None)
    if callable(dump):
        try:
            return dict(dump())
        except Exception:  # pragma: no cover - defensive
            return {}
    return {}


def evidence_index(context: Any = None, extra: Iterable[Any] | None = None) -> set[str]:
    """本次任务「确实存在」的 evidence id 集合。

    来源：上下文里的 evidence 摘要、target_model 的 evidence_ids、树里假设挂的
    evidence_ids，以及调用方显式补充的 id（例如本步刚写入 backend 的那条）。
    """
    known: set[str] = set()
    for item in _dedupe(extra or []):
        known.add(item)

    data = _mapping(context)
    for entry in data.get("evidence_digest") or []:
        if isinstance(entry, dict):
            for key in ("id", "evidence_id"):
                value = str(entry.get(key) or "").strip()
                if value:
                    known.add(value)
    target_model = data.get("target_model") if isinstance(data.get("target_model"), dict) else {}
    for value in target_model.get("evidence_ids") or []:
        text = str(value or "").strip()
        if text:
            known.add(text)
    for key in ("recent_evidence", "evidence"):
        for entry in data.get(key) or []:
            if isinstance(entry, dict):
                value = str(entry.get("id") or entry.get("evidence_id") or "").strip()
                if value:
                    known.add(value)
            else:
                text = str(entry or "").strip()
                if text:
                    known.add(text)
    for entry in data.get("tree", {}).get("hypotheses", []) if isinstance(data.get("tree"), dict) else []:
        if not isinstance(entry, dict):
            continue
        for value in entry.get("evidence_ids") or []:
            text = str(value or "").strip()
            if text:
                known.add(text)
    return known


def _arg_evidence(args: dict[str, Any]) -> list[str]:
    for key in EVIDENCE_KEYS:
        value = args.get(key)
        if isinstance(value, list) and value:
            return _dedupe(value)
    return []


def claimed_status(tool: str, args: dict[str, Any]) -> str:
    """这次调用「打算」写成的状态（空字符串表示根本不涉及确认态）。"""
    status = str(args.get("status") or "").strip().lower()
    if status:
        return status
    if tool == "finding_create" and _arg_evidence(args):
        # dispatch 的默认值：有 evidence 就 confirmed。
        return "confirmed"
    for item in args.get("hypotheses") or []:
        if not isinstance(item, dict):
            continue
        item_status = str(item.get("status") or "").strip().lower()
        if item_status in CONFIRMED_STATUSES:
            return item_status
    return ""


def confirm_evidence_ids(tool: str, args: dict[str, Any]) -> list[str]:
    """这次确认态调用会「引用」的 evidence id。"""
    ids = _arg_evidence(args)
    if tool != "tree_update":
        return ids
    collected = list(ids)
    for item in args.get("hypotheses") or []:
        if not isinstance(item, dict):
            continue
        if str(item.get("status") or "").strip().lower() not in CONFIRMED_STATUSES:
            continue
        collected.extend(item.get("evidence_ids") or item.get("evidenceIds") or [])
    return _dedupe(collected)


@dataclass(frozen=True)
class CriticOutcome:
    """一次审查结果；`allowed=True` 且 `checked=False` 表示静默放行。"""

    tool: str = ""
    claimed: str = ""
    allowed: bool = True
    checked: bool = False
    downgraded: bool = False
    reason: str = ""
    missing: tuple[str, ...] = ()
    evidence_ids: tuple[str, ...] = ()
    args: dict[str, Any] = field(default_factory=dict)

    def event_payload(self) -> dict[str, Any]:
        return {
            "reason": self.reason,
            "missing": list(self.missing),
            "tool": self.tool,
            "claimed_status": self.claimed,
            "downgraded_to": DOWNGRADE_STATUS.get(self.tool, "candidate"),
            "evidence_ids": list(self.evidence_ids),
        }

    def note(self) -> dict[str, Any]:
        """注入下一步 Reasoner 上下文的一句话（让模型看到拒绝理由）。"""
        return {
            "tool": self.tool,
            "claimed_status": self.claimed,
            "reason": self.reason,
            "missing": list(self.missing),
            "downgraded_to": DOWNGRADE_STATUS.get(self.tool, "candidate"),
            "advice": "补上真实 evidence id（本任务已存在的）后再次提交；没有证据就只能按 candidate 记录",
        }


def _downgrade(tool: str, args: dict[str, Any]) -> dict[str, Any]:
    target = DOWNGRADE_STATUS.get(tool, "candidate")
    rewritten = dict(args or {})
    if "status" in rewritten or tool == "finding_create":
        rewritten["status"] = target
    if tool == "tree_update":
        hypotheses = rewritten.get("hypotheses")
        if isinstance(hypotheses, list):
            items: list[Any] = []
            for item in hypotheses:
                if not isinstance(item, dict):
                    items.append(item)
                    continue
                item_status = str(item.get("status") or "").strip().lower()
                if item_status in CONFIRMED_STATUSES:
                    downgraded = dict(item)
                    downgraded["status"] = target
                    items.append(downgraded)
                else:
                    items.append(item)
            rewritten["hypotheses"] = items
    return rewritten


def review(
    tool: str,
    args: dict[str, Any] | None,
    *,
    index: Iterable[Any] | None = None,
) -> CriticOutcome:
    """审一次工具调用的证据；返回可能被降级的 args。"""
    args = dict(args or {})
    if tool not in CONFIRMING_TOOLS:
        return CriticOutcome(tool=tool, args=args)
    status = claimed_status(tool, args)
    if status not in CONFIRMED_STATUSES:
        return CriticOutcome(tool=tool, args=args)

    evidence_ids = confirm_evidence_ids(tool, args)
    known = set(_dedupe(index or []))
    missing: list[str] = []
    if not evidence_ids:
        missing = ["evidence_ids"]
        reason = f"{tool} 准备写 {status}，但没有任何 evidence_ids：已降级为 {DOWNGRADE_STATUS.get(tool)}"
    else:
        missing = [item for item in evidence_ids if item not in known]
        if not missing:
            return CriticOutcome(
                tool=tool, claimed=status, allowed=True, checked=True,
                evidence_ids=tuple(evidence_ids), args=args,
            )
        reason = (
            f"{tool} 准备写 {status}，但 evidence 不在本任务证据里：{', '.join(missing[:5])}；"
            f"已降级为 {DOWNGRADE_STATUS.get(tool)}"
        )

    return CriticOutcome(
        tool=tool,
        claimed=status,
        allowed=False,
        checked=True,
        downgraded=True,
        reason=reason,
        missing=tuple(missing),
        evidence_ids=tuple(evidence_ids),
        args=_downgrade(tool, args),
    )


def review_verified_claim(
    evidence_ids: Iterable[Any] | None,
    *,
    index: Iterable[Any] | None = None,
    tool: str = "",
) -> CriticOutcome:
    """模型/工具自述 verified：只允许引用本任务真实存在的 evidence。"""
    ids = _dedupe(evidence_ids or [])
    known = set(_dedupe(index or []))
    if not ids:
        return CriticOutcome(
            tool=tool, claimed="verified", allowed=False, checked=True, downgraded=True,
            reason="自述 verified 但没有任何 evidence_ids：不升级，按 candidate 处理",
            missing=("evidence_ids",),
        )
    missing = [item for item in ids if item not in known]
    if not missing:
        return CriticOutcome(
            tool=tool, claimed="verified", allowed=True, checked=True,
            evidence_ids=tuple(ids),
        )
    return CriticOutcome(
        tool=tool, claimed="verified", allowed=False, checked=True, downgraded=True,
        reason=f"自述 verified 但 evidence 不在本任务证据里：{', '.join(missing[:5])}；不升级",
        missing=tuple(missing), evidence_ids=tuple(ids),
    )
