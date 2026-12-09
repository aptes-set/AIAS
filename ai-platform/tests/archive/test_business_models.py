# P10 归档（2026-12-09）：本文件断言的是已删除的旧栈 app.agents.business.models（业务状态机模型库）。
# 对应能力现由 **能力缺口**：模型库/规则库未迁，现行只有 logic_tools 的探测与判定函数；本目录被 tests/conftest.py 的 collect_ignore 排除收集，保留断言原文以备追溯。
"""CP-6 · 6.1 业务模型与 API 绑定。"""
from app.agents.business import models as M

ORDER_SIGNAL = """
POST https://t.example/api/order/create
POST https://t.example/api/order/pay
POST https://t.example/api/order/ship
POST https://t.example/api/order/complete
POST https://t.example/api/order/cancel
POST https://t.example/api/order/refund
"""


def test_default_models_present():
    for entity in ("order", "payment", "refund", "balance", "coupon", "cart", "inventory", "user"):
        assert entity in M.DEFAULT_MODELS
    order = M.DEFAULT_MODELS["order"]
    assert order.initial == "created"
    assert "paid" in order.states
    assert order.transition("paid->shipped:ship") is not None


def test_detect_entity():
    assert M.detect_entity("POST /api/order/pay") == "order"
    assert M.detect_entity("优惠券 核销") == "coupon"
    assert M.detect_entity("余额 提现") == "balance"
    assert M.detect_entity("something", explicit="payment") == "payment"


def test_bind_apis_by_keywords():
    model = M.get_model(ORDER_SIGNAL, entity="order")
    assert model.bindings.get("created->paid:pay", "").endswith("/api/order/pay")
    assert model.bindings.get("paid->shipped:ship", "").endswith("/api/order/ship")
    assert model.bindings.get("shipped->completed:complete", "").endswith("/api/order/complete")
    assert model.bindings.get("created->cancelled:cancel", "").endswith("/api/order/cancel")
    # 未出现的 create 不是状态转移，不应出现在 bindings
    assert all("create" not in api for api in model.bindings.values())


def test_bind_apis_reports_unbound():
    model = M.get_model("POST https://t.example/api/order/pay", entity="order")
    assert model.bindings
    assert "paid->shipped:ship" in model.unbound
    assert model.transition("paid->shipped:ship").api == ""


def test_model_from_dict_and_override():
    custom = {
        "entity": "ticket",
        "states": ["open", "closed"],
        "initial": "open",
        "terminal": ["closed"],
        "transitions": [
            {"action": "close", "from": "open", "to": "closed",
             "api": "https://t.example/api/ticket/close", "method": "POST"},
        ],
        "rules": [{"rule_id": "ticket-idempotent", "kind": "idempotency",
                   "description": "重复关闭只生效一次"}],
    }
    model = M.get_model("https://t.example/api/ticket/close", model=custom)
    assert model.entity == "ticket"
    assert model.initial == "open"
    assert model.transitions[0].api.endswith("/close")
    assert model.rules[0].rule_id == "ticket-idempotent"


def test_get_model_joins_relative_paths():
    signal = "见 /api/order/pay 与 /api/order/ship（基地址 https://t.example）"
    model = M.get_model(signal, entity="order")
    assert model.bindings.get("created->paid:pay") == "https://t.example/api/order/pay"
    assert model.bindings.get("paid->shipped:ship") == "https://t.example/api/order/ship"
