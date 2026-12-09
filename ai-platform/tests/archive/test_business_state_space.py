# P10 归档（2026-12-09）：本文件断言的是已删除的旧栈 app.agents.business.state_space。
# 对应能力现由 app/agent/logic_tools.py 的 judge_state_space / state_space_probe，覆盖见 tests/test_logic_tools.py；本目录被 tests/conftest.py 的 collect_ignore 排除收集，保留断言原文以备追溯。
"""CP-6 · 6.2 状态空间：可达性 / 路径 / 环 / 覆盖 / 非法跳跃。"""
from app.agents.business import models as M
from app.agents.business import state_space as S

ORDER_SIGNAL = """
POST https://t.example/api/order/create
POST https://t.example/api/order/pay
POST https://t.example/api/order/ship
POST https://t.example/api/order/complete
POST https://t.example/api/order/cancel
POST https://t.example/api/order/refund
"""


def _order():
    return M.get_model(ORDER_SIGNAL, entity="order")


def test_reachable_and_unreachable():
    model = _order()
    reach = S.reachable(model)
    assert {"created", "paid", "shipped", "completed", "cancelled", "refunded"} <= reach
    assert S.unreachable(model) == []


def test_path_between():
    model = _order()
    path = S.path_between(model, "created", "completed")
    assert [t.action for t in path] == ["pay", "ship", "complete"]
    assert S.path_between(model, "created", "created") == []
    assert S.path_between(model, "completed", "created") is None


def test_cycles_none_for_linear_model():
    assert S.cycles(_order()) == []


def test_cycles_detected_for_cyclic_model():
    model = M.get_model("https://t/api/x", model={
        "entity": "loop",
        "states": ["a", "b"],
        "initial": "a",
        "transitions": [
            {"action": "go", "from": "a", "to": "b", "api": "https://t/api/x/go"},
            {"action": "back", "from": "b", "to": "a", "api": "https://t/api/x/back"},
        ],
    })
    cyc = S.cycles(model)
    assert cyc and set(cyc[0]) == {"a", "b"}


def test_coverage_plan_covers_all_order_transitions():
    model = _order()
    plan = S.coverage_plan(model)
    assert plan["remaining"] == []
    keys = plan["order"]
    assert keys.index("created->paid:pay") < keys.index("paid->shipped:ship")


def test_illegal_jumps_include_ship_from_created():
    model = _order()
    jumps = S.illegal_jumps(model)
    ship = next(j for j in jumps if j["action"] == "ship")
    assert ship["from_state"] == "created"
    assert ship["required_state"] == "paid"
    assert ship["skip_steps"] == ["pay"]
    assert ship["api"].endswith("/api/order/ship")
    # 未绑定 API 的转移不产生跳跃
    assert all(j["api"] for j in jumps)


def test_illegal_jumps_ignore_unbound_model():
    model = M.get_model("https://t.example/api/order/pay", entity="order")
    jumps = S.illegal_jumps(model)
    assert all(j["action"] == "pay" for j in jumps) is False or jumps == []


def test_to_dict_shape():
    data = S.to_dict(_order())
    assert data["entity"] == "order"
    assert data["initial"] == "created"
    assert data["cycles"] == []
    assert data["illegal_jumps"]
    assert data["coverage"]["remaining"] == []
