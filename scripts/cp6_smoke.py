"""CP-6 离线冒烟：业务模型 / 状态空间 / TDG / 规则倒推 / 判定 / 占位符。

    docker cp scripts/cp6_smoke.py sentinel-ai:/tmp/cp6_smoke.py
    docker exec -e PYTHONPATH=/app -w /app sentinel-ai python /tmp/cp6_smoke.py
"""
from __future__ import annotations

import json
import sys

FAILS: list[str] = []

SIGNAL = """
POST https://t.example/api/order/create
POST https://t.example/api/order/pay
POST https://t.example/api/order/ship
POST https://t.example/api/order/complete
POST https://t.example/api/order/cancel
POST https://t.example/api/order/refund
"""

BALANCE = """
GET https://t.example/api/balance
POST https://t.example/api/withdraw
POST https://t.example/api/deposit
"""


def check(name: str, ok: bool, detail: str = "") -> None:
    print(("[PASS] " if ok else "[FAIL] ") + name + (f"  {detail}" if detail else ""))
    if not ok:
        FAILS.append(name)


def main() -> int:
    from app.agents import planning
    from app.agents.business import judges as J
    from app.agents.business import models as M
    from app.agents.business import planner as P
    from app.agents.business import rules as R
    from app.agents.business import state_space as S
    from app.agents.business import tdg as T
    from app.agents.steps import resolve_string

    targets = M._extract_targets(SIGNAL)[0]

    # 1) 模型与绑定
    model = M.get_model(SIGNAL, entity="order")
    check("model_bind", model.bindings.get("created->paid:pay", "").endswith("/api/order/pay")
          and model.bindings.get("paid->shipped:ship", "").endswith("/api/order/ship"))

    # 2) 状态空间
    check("state_reachable", {"created", "paid", "shipped", "completed"} <= S.reachable(model))
    jumps = S.illegal_jumps(model)
    check("illegal_jumps", any(j["action"] == "ship" and j["from_state"] == "created"
                               for j in jumps), f"jumps={len(jumps)}")
    coverage = S.coverage_plan(model)
    check("coverage_all", coverage["remaining"] == []
          and len(coverage["runs"]) >= 2, f"runs={len(coverage['runs'])}")

    # 3) TDG
    graph = T.build_tdg(model)
    check("tdg_topo", len(graph.topo) == 5 and graph.topo.index("created->paid:pay")
          < graph.topo.index("paid->shipped:ship"))
    check("tdg_critical_path", graph.critical_path == [
        "created->paid:pay", "paid->shipped:ship", "shipped->completed:complete"])

    # 4) 规则倒推
    hs = R.reason(model, targets)
    kinds = {h.kind for h in hs}
    check("rules_kinds", {"state_skip", "duplicate", "amount_tamper"} <= kinds, f"{sorted(kinds)}")
    skip = next(h for h in hs if h.kind == "state_skip")
    check("rules_skip_steps", len(skip.steps) == 2
          and "{{s1.json.id}}" in skip.steps[1]["body"])

    balance_hs = R.reason(M.get_model(BALANCE, entity="balance"),
                          M._extract_targets(BALANCE)[0])
    bh = next(h for h in balance_hs if h.judge.get("kind") == "invariant")
    check("rules_balance_ba", [s["label"] for s in bh.steps] == [
        "biz:balance:before", "biz:balance:withdraw", "biz:balance:after"])

    # 5) 判定
    check("judge_state_skip", J.judge_business(
        "state_skip", [{"status": 200, "body": "ok"}])[0] == "success")
    check("judge_duplicate", J.judge_business(
        "duplicate", [{"status": 200}, {"status": 200, "body": "ok"}])[0] == "success")
    check("judge_invariant", J.judge_business("invariant", [
        {"status": 200, "body": '{"balance": 100}'},
        {"status": 200, "body": "ok"},
        {"status": 200, "body": '{"balance": 200}'},
    ], {"field": "balance"})[0] == "success")
    check("judge_amount", J.judge_business("amount_mismatch", [
        {"status": 200, "body": '{"amount": 100}'},
        {"status": 200, "body": '{"paid": 0.01}'},
    ])[0] == "success")

    # 6) 占位符
    results = [{"status": 200, "body": json.dumps({"id": 42})}]
    check("steps_placeholder", resolve_string("{{s1.json.id}}", results) == "42")

    # 7) 规划
    planned = P.plan(SIGNAL, entity="order", max_branches=3)
    check("planner_plan", planned["ok"] and len(planned["branches"]) == 3
          and planned["branches"][0].steps)
    analysis = P.analyze(SIGNAL, entity="order")
    check("planner_analyze", analysis["summary"]["executable"] >= 3
          and analysis["state_space"]["illegal_jumps"])
    check("planning_family", planning.family_for("订单 支付 退款 状态") == "business")

    return 0 if not FAILS else 1


if __name__ == "__main__":
    sys.exit(main())
