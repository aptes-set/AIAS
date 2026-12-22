"""Rule-based hypothesis generation from the evidence-backed TargetModel.

This is deliberately deterministic in P4: the LLM may enrich hypotheses later,
but an empty tree must still grow from observed actors, surfaces and workflows.

It also owns the AI-side attempt/分支 accounting so the runtime can prove the
P3-05 / P4-05 rules without a live backend:

* ``unknown`` rounds are counted separately and never kill a branch
* three failed attempts, or three success-without-evidence rounds, do kill it
* an exhausted branch is followed by a pivot hypothesis (status ``open``) plus a
  ``pivot`` edge, and the Reasoner never sees an exhausted branch in the frontier
"""
from __future__ import annotations

from typing import Any

NO_EVIDENCE_ROUNDS = 3
FAILURE_ROUNDS = 3
EXHAUSTED_STATUSES = ("exhausted", "rejected")
ACTIVE_STATUSES = ("open", "verifying")

DEFAULT_CONFIDENCE = 0.5


def _text(value: Any, limit: int = 200) -> str:
    return str(value or "")[:limit]


def seed_hypotheses(target: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Derive >=2 distinct-dimension hypotheses from observed target semantics."""
    target = target or {}
    tech = " ".join(str(x).lower() for x in target.get("tech_stack") or [])
    actors = [str(x).lower() for x in target.get("actors") or []]
    workflows = [str(x).lower() for x in target.get("workflows") or []]
    surfaces = [str(x) for x in target.get("attack_surface") or []]
    boundaries = [str(x).lower() for x in target.get("trust_boundaries") or []]
    objects = [str(x) for x in target.get("objects") or []]
    blob = " ".join([tech, *actors, *workflows, *surfaces, *objects, *boundaries]).lower()

    out: list[dict[str, Any]] = []

    if any(k in blob for k in ("login", "signin", "session", "cookie", "oauth", "jwt")):
        out.append({
            "dimension": "auth",
            "claim": "认证/会话边界可能允许绕过或会话固定",
            "impact": 0.9, "cost": 0.25,
            "precondition": "存在登录或会话入口",
            "effect": "获得未授权会话或确认认证边界",
        })
    if any(k in blob for k in ("admin", "manage", "后台", "privilege", "role")):
        out.append({
            "dimension": "authz",
            "claim": "管理入口或角色边界可能存在越权访问",
            "impact": 0.95, "cost": 0.35,
            "precondition": "存在管理面或角色差异",
            "effect": "读取/执行超出当前角色的能力",
        })
    if any(k in blob for k in ("/api/", "graphql", "profile", "user_id", "object")):
        out.append({
            "dimension": "authz",
            "claim": "对象级接口可能缺少资源归属校验（IDOR）",
            "impact": 0.9, "cost": 0.25,
            "precondition": "存在按对象 ID 访问的接口",
            "effect": "访问另一个主体的对象",
        })
    if any(k in blob for k in ("upload", "file", "attachment", "下载")):
        out.append({
            "dimension": "web",
            "claim": "上传/文件处理入口可能存在扩展名或路径校验缺失",
            "impact": 0.85, "cost": 0.35,
            "precondition": "存在上传或文件名参数",
            "effect": "写入非预期文件或读取本地文件",
        })
    if any(k in blob for k in ("checkout", "cart", "order", "coupon", "pay", "支付", "订单")):
        out.append({
            "dimension": "business",
            "claim": "交易/优惠流程可能存在状态机或并发逻辑缺陷",
            "impact": 0.8, "cost": 0.4,
            "precondition": "存在可重复的状态变更",
            "effect": "改变价格、余额或订单状态",
        })
    if any(k in blob for k in ("search", "query", "filter", "sql")):
        out.append({
            "dimension": "injection",
            "claim": "查询参数可能进入未参数化的 SQL/表达式",
            "impact": 0.9, "cost": 0.3,
            "precondition": "存在由用户控制的查询参数",
            "effect": "布尔/时间差异或数据读取",
        })

    # A tree seeded from one observation must still branch: guarantee at least
    # two different dimensions, using the observed surface where possible.
    first_surface = _text(surfaces[0], 120) if surfaces else "/"
    fallbacks: list[dict[str, Any]] = [
        {
            "dimension": "recon",
            "claim": f"攻击面 {first_surface} 的响应与路由存在可验证差异",
            "impact": 0.6, "cost": 0.2,
            "precondition": "目标可达",
            "effect": "获得端点/头/路由证据",
        },
        {
            "dimension": "authz",
            "claim": "对象级接口可能缺少资源归属校验（IDOR）",
            "impact": 0.85, "cost": 0.3,
            "precondition": "存在按对象 ID 访问的接口",
            "effect": "访问另一个主体的对象",
        },
        {
            "dimension": "web",
            "claim": "输入处理路径可能存在未编码/未过滤的反射点",
            "impact": 0.7, "cost": 0.3,
            "precondition": "存在回显用户输入的参数",
            "effect": "可控脚本上下文或明确排除",
        },
        {
            "dimension": "business",
            "claim": "关键流程可能存在状态机顺序或重复提交缺陷",
            "impact": 0.6, "cost": 0.35,
            "precondition": "存在可重复触发的状态变更",
            "effect": "改变业务状态或确认流程约束",
        },
    ]
    for fallback in fallbacks:
        if _distinct_dimensions(out) >= 2:
            break
        if any(_text(item.get("dimension")) == fallback["dimension"] for item in out):
            continue
        out.append(dict(fallback))

    enriched: list[dict[str, Any]] = []
    for item in out:
        candidate = dict(item)
        candidate["status"] = "open"
        candidate["confidence"] = float(candidate.get("confidence") or DEFAULT_CONFIDENCE)
        candidate.setdefault("precondition", "目标可达")
        candidate.setdefault("effect", "确认或排除该假设")
        candidate["claim"] = _text(candidate.get("claim"), 240)
        enriched.append(candidate)
    return enriched[:5]


def _distinct_dimensions(hypotheses: list[dict[str, Any]]) -> int:
    return len({_text(item.get("dimension")) for item in hypotheses if item.get("dimension")})


def is_exhausted(hypothesis: dict[str, Any]) -> bool:
    return _text(hypothesis.get("status")) in EXHAUSTED_STATUSES


def apply_attempt(
    hypothesis: dict[str, Any],
    status: str,
    *,
    has_evidence: bool = False,
    rounds: int = NO_EVIDENCE_ROUNDS,
) -> dict[str, Any]:
    """Mirror the backend attempt counters on one hypothesis (P3-05 / P4-05).

    * ``unknown`` only bumps ``unknown_rounds``: an undecidable result is not a
      failure, so a network timeout can never kill a branch.
    * ``duplicate`` is a no-op: the action never executed.
    * ``failed`` bumps ``failure_count`` (and ``no_evidence_rounds`` when the
      failure carried no evidence).
    * ``success`` without evidence bumps ``no_evidence_rounds``; with evidence
      it resets that counter and moves ``open`` -> ``verifying``.
    * exhausted once failures or no-evidence rounds reach the threshold.
    """
    status = _text(status).lower()
    hypothesis.setdefault("failure_count", 0)
    hypothesis.setdefault("no_evidence_rounds", 0)
    hypothesis.setdefault("unknown_rounds", 0)

    # A repeated (duplicate) action is a pure no-op: no counter moves, no status
    # changes, nothing is written -- the caller gets the very same object back.
    if status == "duplicate":
        return hypothesis

    hypothesis["last_status"] = status
    if status == "unknown":
        hypothesis["unknown_rounds"] = int(hypothesis.get("unknown_rounds") or 0) + 1
        return hypothesis

    if status == "success":
        if has_evidence:
            hypothesis["no_evidence_rounds"] = 0
        else:
            hypothesis["no_evidence_rounds"] = int(hypothesis.get("no_evidence_rounds") or 0) + 1
        if _text(hypothesis.get("status")) == "open":
            hypothesis["status"] = "verifying"
    else:
        hypothesis["failure_count"] = int(hypothesis.get("failure_count") or 0) + 1
        if not has_evidence:
            hypothesis["no_evidence_rounds"] = int(hypothesis.get("no_evidence_rounds") or 0) + 1

    if (
        int(hypothesis.get("failure_count") or 0) >= rounds
        or int(hypothesis.get("no_evidence_rounds") or 0) >= rounds
    ):
        hypothesis["status"] = "exhausted"
    return hypothesis


def pivot_hypothesis(exhausted: dict[str, Any], *, claim: str | None = None) -> dict[str, Any]:
    return {
        "parent_id": _text(exhausted.get("id")),
        "dimension": "pivot",
        "claim": claim or f"Pivot: 换一个攻击面验证 {_text(exhausted.get('claim'), 160)}",
        "status": "open",
        "confidence": 0.45,
        "impact": max(0.4, float(exhausted.get("impact") or 0.4)),
        "cost": 0.25,
        "precondition": "原假设不可验证或已失效",
        "effect": "切换到相邻攻击面",
        "evidence_ids": [],
        "failure_count": 0,
        "no_evidence_rounds": 0,
        "unknown_rounds": 0,
    }


def pivot_edge(exhausted_id: str, pivot_id: str, *, confidence: float = 0.45) -> dict[str, Any]:
    return {
        "from": _text(exhausted_id),
        "to": _text(pivot_id),
        "type": "pivot",
        "status": "candidate",
        "precondition": "原假设不可验证或已失效",
        "effect": "切换到相邻攻击面",
        "evidence_ids": [],
        "confidence": confidence,
    }


def apply_pivot(
    hypotheses: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    exhausted_id: str,
    *,
    claim: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """Append a pivot branch for an exhausted hypothesis (P4-05)."""
    exhausted = next((h for h in hypotheses if _text(h.get("id")) == _text(exhausted_id)), None)
    if exhausted is None:
        return None
    pivot = pivot_hypothesis(exhausted, claim=claim)
    pivot["id"] = f"pivot-{_text(exhausted_id)[:8] or 'x'}"
    hypotheses.append(pivot)
    edge = pivot_edge(pivot["parent_id"], pivot["id"])
    edges.append(edge)
    return pivot, edge


def frontier(hypotheses: list[dict[str, Any]], limit: int = 5) -> list[dict[str, Any]]:
    """Open/verifying only; exhausted branches never reach the Reasoner (P4-05)."""
    candidates = [h for h in hypotheses if _text(h.get("status")) in ACTIVE_STATUSES]
    candidates.sort(
        key=lambda h: (-float(h.get("confidence") or 0), int(h.get("failure_count") or 0))
    )
    return candidates[:limit]


def degrade_without_evidence(
    hypotheses: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    hypothesis_id: str,
    *,
    rounds: int = NO_EVIDENCE_ROUNDS,
) -> dict[str, Any]:
    """Three no-evidence rounds mark a branch exhausted and open a pivot (P4-05)."""
    target = next((h for h in hypotheses if _text(h.get("id")) == _text(hypothesis_id)), None)
    if target is None:
        return {"status": "missing", "pivot": None}
    apply_attempt(target, "success", has_evidence=False, rounds=rounds)
    result: dict[str, Any] = {"status": target.get("status"), "pivot": None}
    if is_exhausted(target):
        pivot = apply_pivot(hypotheses, edges, hypothesis_id)
        result["pivot"] = pivot[0] if pivot else None
    return result
