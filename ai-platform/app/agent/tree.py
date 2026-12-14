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
    # 写 stats 的同一次把聚合块刷出来：状态只在这两处被读（计数/前沿首选），
    # 提示词侧只消费聚合块，谁都不必再逐条筛状态。
    tree["digest"] = aggregate_digest(tree, stats)
    tree["updated_at"] = now()


def summary(tree: dict[str, Any] | None, context: Any = None) -> str:
    """把树渲染成提示词里的「业务模型/假设树」段（S2-04）。

    提示词只吃**聚合 digest** 与**最近意图记忆**，不再逐条读假设的 ``status``。
    已排除方向由 ``context.exhausted_summary`` 与计划行负责，不在这里逐条筛；
    计数/前沿/证据规模来自 ``tree["digest"]``（缺则 ``tree["stats"]`` 现算），
    最近意图走 ``recent_intents`` 的结果聚合词（confirmed/refuted/…/duplicate）。
    两者都缺时退化成一行"无树摘要"。状态字段改名、增删状态都不影响这段提示词。
    """
    node = tree if isinstance(tree, dict) else {}
    target = node.get("target") or {}
    digest = digest_of(node)             # tree["digest"] → tree["stats"] → {}
    intents = intent_memory(context if context is not None else node)  # recent_intents
    lines = [
        f"目标：{target.get('url', '')}",
        f"应用类型：{target.get('app_type', 'unknown')}",
    ]
    if digest:
        lines.append("树摘要：" + " ".join(
            f"{key}={digest.get(key, 0)}" for key in DIGEST_COUNT_KEYS))
        lines.append(f"前沿={digest.get('frontier', 0)}"
                     f" 证据={digest.get('attempts', 0)}"
                     f" 重复={digest.get('duplicates', 0)}")
        top = digest.get("frontier_top1") or {}
        if top.get("id"):
            lines.append(f"当前推进：{top.get('id')} {str(top.get('claim') or '')[:160]}")
        else:
            lines.append("当前没有可推进的前沿：必须提出一个新的、不同攻击面的假设")
    if intents:
        counts = intents.get("counts") or {}
        lines.append(f"最近意图 {intents.get('total', 0)} 次：" + " ".join(
            f"{word}={count}" for word, count in counts.items() if count))
        lines.extend(f"- {item}" for item in intents.get("goals") or [])
    if not digest and not intents:
        lines.append("无树摘要：树与 intent 记忆都还没就绪，先做一次信息收集再提出假设。")
    return "\n".join(lines)


# ------------------------------------------------- S2-04：提示词侧的聚合读口
#
# 提示词不再按假设状态逐条筛选（旧代码对状态字段命名过度耦合：字段一改名，整段
# 提示词就失效）。现在只有一处读状态——``aggregate_digest``（以及它复用的
# ``next_hypothesis``）——产出聚合块；``summary`` 只消费这个块和最近意图记忆。

#: 最近意图的结果词表（固定词表：不随假设状态改名而变化，认不出的结果记 unknown）。
INTENT_RESULT_WORDS: tuple[str, ...] = ("confirmed", "refuted", "exhausted", "unknown")
#: 提示词展示的聚合计数键（顺序即渲染顺序；重复数在渲染处单独取值）。
DIGEST_COUNT_KEYS: tuple[str, ...] = (
    "total", "open", "verifying", "verified", STATUS_EXHAUSTED, "rejected",
    "candidate",
)
#: 最近意图最多消费多少条（再多也只是计数，提示词长度有界）。
INTENT_WINDOW = 8
#: 上游各种写法 → 结果词：排除类写法收敛到 exhausted，重复类写法收敛到同一个重复词。
INTENT_RESULT_ALIASES: dict[str, str] = {
    "confirmed": "confirmed", "verified": "confirmed", "success": "confirmed",
    "refuted": "refuted", "rejected": "refuted", "failed": "refuted",
    "exhausted": "exhausted", "blocked": "exhausted",
    "duplicate": "duplicate", "dup": "duplicate",
}


def aggregate_digest(tree: dict[str, Any] | None,
                     stats: dict[str, Any] | None = None) -> dict[str, Any]:
    """把树压成提示词能吃的聚合块：计数 + 前沿 + 证据规模。

    状态只在 ``stats`` 的计数与 ``next_hypothesis`` 的前沿首选中被读到；
    返回值里没有任何逐条假设的列表，所以下游拿不到"按状态筛过的清单"。
    """
    node = tree if isinstance(tree, dict) else {}
    counts = stats if isinstance(stats, dict) and stats else (node.get("stats") or {})
    view: dict[str, Any] = {}
    for key in DIGEST_COUNT_KEYS:
        try:
            view[key] = int(counts.get(key) or 0)
        except (TypeError, ValueError):
            view[key] = 0
    try:
        view["duplicates"] = int(counts.get("duplicates") or 0)
    except (TypeError, ValueError):
        view["duplicates"] = 0
    attempts = [a for a in node.get("attempts") or [] if isinstance(a, dict)]
    view["attempts"] = len(attempts)
    view["unknown_attempts"] = sum(1 for a in attempts if str(a.get("status")) == "unknown")
    view["frontier"] = view["open"] + view["verifying"]
    head = next_hypothesis(node) if node else None
    view["frontier_top1"] = ({
        "id": str(head.get("id") or ""),
        "claim": str(head.get("claim") or ""),
        "dimension": str(head.get("dimension") or ""),
    } if isinstance(head, dict) else {})
    return view


def digest_of(tree: dict[str, Any] | None) -> dict[str, Any]:
    """提示词读的口：``tree["digest"]`` 优先；缺了就用 ``tree["stats"]`` 现算一份。"""
    node = tree if isinstance(tree, dict) else {}
    stored = node.get("digest")
    if isinstance(stored, dict) and stored:
        view = dict(stored)
        try:
            view["frontier"] = int(view.get("frontier") or (
                int(view.get("open") or 0) + int(view.get("verifying") or 0)))
        except (TypeError, ValueError):
            view["frontier"] = 0
        if not isinstance(view.get("frontier_top1"), dict):
            view["frontier_top1"] = {}
        return view
    stats = node.get("stats")
    if isinstance(stats, dict) and stats:
        return aggregate_digest(node, stats)
    return {}


def intent_memory(context: Any = None) -> dict[str, Any]:
    """最近意图的结果聚合：计数（固定四个结果词）+ 最近几条目标文本。

    只读 ``context.recent_intents``（S2-03 的字段语义，缺则看 ``session`` 里的同名
    summary），不 import reasoner 的私有函数；记录可以是 dict 也可以是纯字符串。
    ``context`` 也接受直接带 ``recent_intents`` 的 dict（树自己带着记忆时用）。
    """
    raw: Any = None
    if isinstance(context, dict):
        raw = context.get("recent_intents")
    elif context is not None:
        raw = getattr(context, "recent_intents", None)
    if isinstance(raw, dict):
        raw = [raw]
    if not isinstance(raw, (list, tuple)):
        session = getattr(context, "session", None) if context is not None else None
        raw = session.get("recent_intents") if isinstance(session, dict) else None
    records = list(raw)[-INTENT_WINDOW:] if isinstance(raw, (list, tuple)) else []
    if not records:
        return {}
    counts = {word: 0 for word in INTENT_RESULT_WORDS}
    goals: list[str] = []
    for item in records:
        if isinstance(item, str):
            word, goal = "unknown", item
        elif isinstance(item, dict):
            word = INTENT_RESULT_ALIASES.get(
                str(item.get("result") or item.get("outcome") or "").strip().lower(),
                "unknown")
            goal = str(item.get("goal") or item.get("action") or item.get("claim") or "")
        else:
            continue
        counts[word] = counts.get(word, 0) + 1
        text = goal.strip()[:120]
        if text:
            goals.append(f"{word}: {text}")
    return {"total": len(records), "counts": counts, "goals": goals[-3:]}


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
