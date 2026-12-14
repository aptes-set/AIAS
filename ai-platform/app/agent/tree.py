"""LLM-Core 业务模型 / 假设 / 尝试树。

这是控制面状态，不是前端展示模型：
- TargetModel：从目标证据中逐步形成业务模型
- Hypothesis：LLM 的假设及其状态
- Attempt：每次工具调用及结果指纹
"""
from __future__ import annotations

import hashlib
import json
import time
from typing import Any

STATUS_OPEN = "open"
STATUS_VERIFYING = "verifying"
STATUS_VERIFIED = "verified"
STATUS_REJECTED = "rejected"
STATUS_EXHAUSTED = "exhausted"
STATUS_BLOCKED = "blocked"


def now() -> float:
    return time.time()


def fingerprint(tool: str, args: dict[str, Any] | None) -> str:
    canonical = json.dumps(args or {}, ensure_ascii=False, sort_keys=True,
                           default=str, separators=(",", ":"))
    return hashlib.sha256(f"{tool}\n{canonical}".encode("utf-8")).hexdigest()[:32]


def initial_tree(seed_url: str, hint: str = "") -> dict[str, Any]:
    return {
        "version": 1,
        "target": {
            "url": seed_url,
            "hint": hint or "",
            "app_type": "unknown",
            "actors": [],
            "objects": [],
            "workflows": [],
            "trust_boundaries": [],
            "state_machine": "",
            "attack_surface": [],
            "evidence_ids": [],
            "updated_at": now(),
        },
        "hypotheses": [
            {
                "id": "H1",
                "parent_id": "",
                "dimension": "business",
                "claim": "先建立目标业务模型，再针对最可能的业务逻辑假设做验证",
                "status": STATUS_OPEN,
                "confidence": 0.5,
                "evidence_ids": [],
                "attempts": [],
                "failure_count": 0,
                "created_at": now(),
            }
        ],
        "attempts": [],
        "stats": {
            "total": 1,
            "open": 1,
            "verifying": 0,
            "verified": 0,
            "exhausted": 0,
            "duplicates": 0,
        },
        "duplicates": [],
        "updated_at": now(),
    }


def ensure_tree(tree: dict[str, Any] | None, seed_url: str, hint: str = "") -> dict[str, Any]:
    if not isinstance(tree, dict) or not tree.get("target"):
        return initial_tree(seed_url, hint)
    tree.setdefault("hypotheses", [])
    tree.setdefault("attempts", [])
    tree.setdefault("stats", {})
    tree.setdefault("duplicates", [])
    return tree


def find_hypothesis(tree: dict[str, Any], hypothesis_id: str) -> dict[str, Any] | None:
    for item in tree.get("hypotheses") or []:
        if item.get("id") == hypothesis_id:
            return item
    return None


def add_hypothesis(tree: dict[str, Any], claim: str, *, dimension: str = "business",
                   parent_id: str = "", confidence: float = 0.5) -> dict[str, Any]:
    hyps = tree.setdefault("hypotheses", [])
    used = {str(h.get("id") or "") for h in hyps}
    n = 1
    while f"H{n}" in used:
        n += 1
    item = {
        "id": f"H{n}",
        "parent_id": parent_id,
        "dimension": dimension,
        "claim": claim,
        "status": STATUS_OPEN,
        "confidence": confidence,
        "evidence_ids": [],
        "attempts": [],
        "failure_count": 0,
        "created_at": now(),
    }
    hyps.append(item)
    recompute_stats(tree)
    return item


def next_hypothesis(tree: dict[str, Any]) -> dict[str, Any] | None:
    """Pick the next hypothesis the planner is allowed to work on."""
    candidates = [
        h for h in (tree.get("hypotheses") or [])
        if h.get("status") in (STATUS_OPEN, STATUS_VERIFYING)
    ]
    if not candidates:
        return None
    candidates.sort(key=lambda h: (len(h.get("attempts") or []),
                                   h.get("created_at") or 0))
    return candidates[0]


def record_attempt(tree: dict[str, Any], tool: str, args: dict | None,
                   *, hypothesis_id: str = "H1", result: dict | None = None,
                   status: str = "unknown") -> dict[str, Any]:
    fp = fingerprint(tool, args)
    duplicate = any(a.get("fingerprint") == fp for a in tree.get("attempts") or [])
    attempt = {
        "id": f"A{len(tree.get('attempts') or []) + 1}",
        "tool": tool,
        "args": args or {},
        "fingerprint": fp,
        "hypothesis_id": hypothesis_id,
        "status": "duplicate" if duplicate else status,
        "result": {
            "exchange_id": (result or {}).get("exchange_id") if isinstance(result, dict) else None,
            "error": (result or {}).get("error") if isinstance(result, dict) else None,
        },
        "created_at": now(),
    }
    tree.setdefault("attempts", []).append(attempt)
    hyp = find_hypothesis(tree, hypothesis_id)
    if hyp is not None:
        hyp.setdefault("attempts", []).append(attempt["id"])
        if duplicate:
            # A repeat is logged and the walk continues: the hypothesis keeps its
            # status here, nothing is retired, and no caller gets an early exit.
            event = record_repeat(tree, hyp, attempt)
            attempt["repeat_id"] = event["id"]
            attempt["repeat_count"] = int(event.get("occurrences") or 1)
            if attempt["repeat_count"] >= 2 and not is_actionable(hyp):
                revive_hypothesis(tree, hyp["id"], duplicate_id=event["id"],
                                  reason="repeat")
        elif status == "success":
            hyp["failure_count"] = 0
            if hyp.get("status") == STATUS_OPEN:
                hyp["status"] = STATUS_VERIFYING
        else:
            hyp["failure_count"] = int(hyp.get("failure_count") or 0) + 1
            escalate_failures(hyp)
        attempt["failure_count"] = int(hyp.get("failure_count") or 0)
    recompute_stats(tree)
    return attempt



def mark_hypothesis(tree: dict[str, Any], hypothesis_id: str, status: str,
                    evidence_ids: list[str] | None = None) -> None:
    hyp = find_hypothesis(tree, hypothesis_id)
    if not hyp:
        return
    if status in (STATUS_OPEN, STATUS_VERIFYING, STATUS_VERIFIED,
                  STATUS_REJECTED, STATUS_EXHAUSTED, STATUS_BLOCKED):
        hyp["status"] = status
    if evidence_ids:
        hyp.setdefault("evidence_ids", [])
        for eid in evidence_ids:
            if eid not in hyp["evidence_ids"]:
                hyp["evidence_ids"].append(eid)
    recompute_stats(tree)


def recompute_stats(tree: dict[str, Any]) -> None:
    hyps = tree.get("hypotheses") or []
    stats = {
        "total": len(hyps),
        "open": sum(1 for h in hyps if h.get("status") == STATUS_OPEN),
        "verifying": sum(1 for h in hyps if h.get("status") == STATUS_VERIFYING),
        "verified": sum(1 for h in hyps if h.get("status") == STATUS_VERIFIED),
        "exhausted": sum(1 for h in hyps if h.get("status") == STATUS_EXHAUSTED),
        "duplicates": int((tree.get("stats") or {}).get("duplicates", 0)),
    }
    tree["stats"] = stats
    tree["updated_at"] = now()


def summary(tree: dict[str, Any] | None) -> str:
    if not tree:
        return "目标模型尚未建立。"
    target = tree.get("target") or {}
    hyps = tree.get("hypotheses") or []
    active = next_hypothesis(tree)
    lines = [
        f"目标：{target.get('url', '')}",
        f"应用类型：{target.get('app_type', 'unknown')}",
        (f"当前活动假设：{active.get('id')} [{active.get('status')}] "
         f"{active.get('claim', '')[:160]}" if active else
         "当前没有 open 假设：必须提出一个新的、不同攻击面的假设"),
        "已建假设：",
    ]
    for h in hyps[:20]:
        lines.append(
            f"- {h.get('id')} [{h.get('status')}] "
            f"failures={h.get('failure_count', 0)} {h.get('claim', '')[:160]}")
    exhausted = [h for h in hyps if h.get("status") == STATUS_EXHAUSTED]
    if exhausted:
        lines.append("已排除方向（禁止重复）：")
        for h in exhausted[:20]:
            lines.append(f"- {h.get('id')} {h.get('claim', '')[:120]}")
        exhausted_tools = sorted({
            str(a.get("tool")) for h in exhausted for a in (tree.get("attempts") or [])
            if a.get("hypothesis_id") == h.get("id")
        })
        if exhausted_tools:
            lines.append("已排除方向使用过的工具（禁止原样重试）：" + ", ".join(exhausted_tools))
    return "\n".join(lines)


def escalate_failures(hyp: dict[str, Any], limit: int = 3) -> None:
    """Retire a direction on repeated real failures only; a repeat never counts."""
    if int(hyp.get("failure_count") or 0) >= limit:
        hyp["status"] = STATUS_EXHAUSTED


def is_actionable(hyp: dict[str, Any] | None) -> bool:
    """True while the planner is still allowed to work on this hypothesis."""
    return bool(hyp) and hyp.get("status") in (STATUS_OPEN, STATUS_VERIFYING)


def duplicates_of(tree: dict[str, Any] | None,
                  hypothesis_id: str = "") -> list[dict[str, Any]]:
    """Repeat events recorded on the tree, optionally narrowed to one hypothesis."""
    events = list((tree or {}).get("duplicates") or [])
    if not hypothesis_id:
        return events
    return [e for e in events if e.get("hypothesis_id") == hypothesis_id]


def record_repeat(tree: dict[str, Any], hyp: dict[str, Any],
                  attempt: dict[str, Any]) -> dict[str, Any]:
    """Log one repeat of an already-tried action; the branch keeps running."""
    fp = str(attempt.get("fingerprint") or "")
    hid = str((hyp or {}).get("id") or "")
    aid = str(attempt.get("id") or "")
    if not fp or not hid or not aid:
        raise ValueError("repeat event needs fingerprint, hypothesis id and attempt id")
    events = tree.setdefault("duplicates", [])
    stats = tree.setdefault("stats", {})
    stats["duplicates"] = int(stats.get("duplicates", 0)) + 1
    for event in events:
        if event.get("fingerprint") == fp and event.get("hypothesis_id") == hid:
            event["occurrences"] = int(event.get("occurrences") or 1) + 1
            event.setdefault("attempt_ids", []).append(aid)
            event["state"] = "repeated"
            event["updated_at"] = now()
            return event
    event = {
        "id": f"D{len(events) + 1}",
        "hypothesis_id": hid,
        "tool": attempt.get("tool"),
        "fingerprint": fp,
        "attempt_ids": [aid],
        "occurrences": 1,
        "state": "recorded",
        "revived": False,
        "created_at": now(),
        "updated_at": now(),
    }
    events.append(event)
    return event


def revive_hypothesis(tree: dict[str, Any], hypothesis_id: str, *,
                      duplicate_id: str = "",
                      reason: str = "repeat") -> dict[str, Any]:
    """Lift a repeated hypothesis back into the workable frontier as an open branch."""
    hid = str(hypothesis_id or "")
    if not hid:
        raise ValueError("revive needs a hypothesis id")
    hyp = find_hypothesis(tree, hid)
    if hyp is None:
        raise KeyError(f"unknown hypothesis: {hid}")
    hyp["status"] = STATUS_OPEN
    hyp["reopened"] = True
    hyp["reopen_count"] = int(hyp.get("reopen_count") or 0) + 1
    hyp["reopen_reason"] = str(reason)
    hyp["reopened_at"] = now()
    hyp["failure_count"] = 0
    for event in tree.get("duplicates") or []:
        if event.get("hypothesis_id") != hid:
            continue
        if duplicate_id and event.get("id") != duplicate_id:
            continue
        event["state"] = "revived"
        event["revived"] = True
        event["revived_at"] = now()
        event["revived_hypothesis_id"] = hid
    recompute_stats(tree)
    return hyp
