# P10 归档（2026-12-09）：本文件断言的是已删除的旧栈 app.agents.business.rules（假设推理）。
# 对应能力现由 **能力缺口**：规则推理未迁，现行只有 logic_tools 的探测函数；本目录被 tests/conftest.py 的 collect_ignore 排除收集，保留断言原文以备追溯。
"""CP-6 · 6.3 规则违反倒推。"""
from app.agents.business import models as M
from app.agents.business import rules as R

ORDER_SIGNAL = """
POST https://t.example/api/order/create
POST https://t.example/api/order/pay
POST https://t.example/api/order/ship
POST https://t.example/api/order/complete
POST https://t.example/api/order/cancel
POST https://t.example/api/order/refund
"""

BALANCE_SIGNAL = """
GET https://t.example/api/balance
POST https://t.example/api/withdraw
POST https://t.example/api/deposit
"""

COUPON_SIGNAL = "POST https://t.example/api/coupon/redeem"


def _targets(signal: str) -> list[str]:
    return M._extract_targets(signal)[0]


def test_order_hypotheses_cover_skip_duplicate_amount():
    model = M.get_model(ORDER_SIGNAL, entity="order")
    hs = R.reason(model, _targets(ORDER_SIGNAL))
    kinds = {h.kind for h in hs}
    assert {"state_skip", "duplicate", "amount_tamper"} <= kinds
    assert all(h.steps for h in hs)
    skip = next(h for h in hs if h.kind == "state_skip")
    assert skip.steps[0]["url"].endswith("/api/order/create")
    assert "{{s1.json.id}}" in skip.steps[1]["body"]
    assert skip.judge["kind"] == "state_skip"


def test_order_amount_tamper_uses_create_and_pay():
    hs = R.reason(M.get_model(ORDER_SIGNAL, entity="order"), _targets(ORDER_SIGNAL))
    h = next(x for x in hs if x.kind == "amount_tamper")
    urls = [s["url"] for s in h.steps]
    assert urls[0].endswith("/api/order/create")
    assert urls[-1].endswith("/api/order/pay")
    assert "0.01" in h.steps[-1]["body"]


def test_balance_invariant_has_before_after():
    model = M.get_model(BALANCE_SIGNAL, entity="balance")
    hs = R.reason(model, _targets(BALANCE_SIGNAL))
    h = next(x for x in hs if x.judge.get("kind") == "invariant")
    labels = [s["label"] for s in h.steps]
    assert labels[0] == "biz:balance:before"
    assert labels[-1] == "biz:balance:after"
    assert "amount\": -100" in h.steps[1]["body"]


def test_coupon_missing_pay_api_is_marked():
    model = M.get_model(COUPON_SIGNAL, entity="coupon")
    hs = R.reason(model)
    assert any(h.missing for h in hs)
    summary = R.summary(hs)
    assert summary["total"] == len(hs)
    assert summary["executable"] >= 1
    assert summary["missing"] >= 1


def test_no_apis_all_missing():
    model = M.get_model("", entity="order")
    hs = R.reason(model)
    assert all(not h.steps for h in hs)
    assert R.summary(hs)["executable"] == 0


def test_severity_ranking():
    model = M.get_model("POST https://t.example/api/payment/confirm", entity="payment")
    hs = R.reason(model)
    severities = [h.severity for h in hs]
    order = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    assert severities == sorted(severities, key=lambda s: order.get(s, 9))


def test_rule_payload_serializable():
    hs = R.reason(M.get_model(ORDER_SIGNAL, entity="order"))
    data = hs[0].to_dict()
    assert data["rule_id"] and data["kind"]
    assert isinstance(data["steps"], list)
