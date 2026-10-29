"""CP-6 业务分支规划：信号 → 业务模型 → 状态空间/TDG/规则假设 → 验证分支。

只做"计划"，不执行；执行仍走 VerificationOrchestrator 的多步分支 + judge。
"""
from __future__ import annotations

import re
from typing import Any, Optional

from app.agents.branches import Branch, new_branch
from app.agents.business import rules as rules_mod
from app.agents.business import state_space, tdg
from app.agents.business.models import (
    DEFAULT_MODELS,
    BusinessModel,
    detect_entity,
    get_model,
    _extract_targets,
)
from app.agents.mechanism_library import rule_context_for

FAMILY = "business"
FAMILY_BY_PATTERN = {
    "business-logic": "business",
    "race-condition": "business",
}

BUSINESS_KEYWORDS = (
    "order", "checkout", "payment", "pay", "refund", "coupon", "cart", "inventory",
    "balance", "wallet", "withdraw", "deposit", "订单", "支付", "付款", "退款",
    "优惠券", "购物车", "库存", "余额", "提现", "充值", "状态流转", "业务规则",
)


def family_for(signal: str) -> Optional[str]:
    if not isinstance(signal, str) or not signal.strip():
        return None
    ctx = rule_context_for(signal)
    if ctx.get("matched") and FAMILY_BY_PATTERN.get(str(ctx.get("pattern_id"))):
        return FAMILY
    low = signal.lower()
    if any(k in low for k in BUSINESS_KEYWORDS):
        return FAMILY
    if sum(1 for k in BUSINESS_KEYWORDS if k in low) >= 2:
        return FAMILY
    return None


def analyze(signal: str, *, entity: Optional[str] = None,
            model: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    m = get_model(signal, entity=entity, model=model)
    targets, base = _extract_targets(signal or "")
    hypotheses = rules_mod.reason(m, targets)
    return {
        "entity": m.entity,
        "detected": detect_entity(signal, entity),
        "base_url": base,
        "model": m.to_dict(),
        "state_space": state_space.to_dict(m),
        "tdg": tdg.build_tdg(m).to_dict(),
        "hypotheses": [h.to_dict() for h in hypotheses],
        "summary": rules_mod.summary(hypotheses),
    }


def _to_branch(h: rules_mod.Hypothesis) -> Branch:
    steps = [{"tool": "http_request", "args": dict(step)} for step in h.steps]
    first_args = dict(steps[0]["args"]) if steps else {}
    return new_branch(
        "business_logic",
        h.description,
        tool="http_request",
        args=first_args,
        steps=steps,
        judge=h.judge,
        mechanism_pattern_id=("race-condition" if h.kind in ("duplicate", "race")
                              else "business-logic"),
        notes=h.notes or h.rule_id,
    )


def plan(signal: str, *, entity: Optional[str] = None,
         model: Optional[dict[str, Any]] = None, max_branches: int = 3,
         max_steps: int = 4) -> dict[str, Any]:
    analysis = analyze(signal, entity=entity, model=model)
    hypotheses = [h for h in rules_mod.reason(
        get_model(signal, entity=entity, model=model),
        _extract_targets(signal or "")[0],
    ) if h.steps]
    branches = [_to_branch(h) for h in hypotheses[: max(1, max_branches)]]
    for b in branches:
        b.steps = b.steps[: max_steps]
    return {
        "ok": bool(branches),
        "family": FAMILY,
        "entity": analysis["entity"],
        "reason": None if branches else "信号中没有可绑定的业务 API，无法生成验证动作",
        "branches": branches,
        "analysis": analysis,
    }


def plan_summary(planned: dict[str, Any]) -> dict[str, Any]:
    branches = planned.get("branches") or []
    analysis = planned.get("analysis") or {}
    return {
        "ok": bool(planned.get("ok")),
        "family": planned.get("family"),
        "reason": planned.get("reason"),
        "branches": [b.to_dict() if isinstance(b, Branch) else dict(b) for b in branches],
        "count": len(branches),
        "details": {
            "entity": planned.get("entity"),
            "summary": analysis.get("summary"),
            "state_space": {
                "reachable": analysis.get("state_space", {}).get("reachable"),
                "unreachable": analysis.get("state_space", {}).get("unreachable"),
                "illegal_jumps": analysis.get("state_space", {}).get("illegal_jumps", [])[:5],
            },
            "tdg": {
                "topo": analysis.get("tdg", {}).get("topo"),
                "cycles": analysis.get("tdg", {}).get("cycles"),
                "critical_path": analysis.get("tdg", {}).get("critical_path"),
                "unsatisfiable": analysis.get("tdg", {}).get("unsatisfiable"),
            },
        },
    }


def all_entities() -> list[str]:
    return sorted(DEFAULT_MODELS.keys())
