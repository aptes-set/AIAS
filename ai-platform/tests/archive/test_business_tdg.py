# P10 归档（2026-12-09）：本文件断言的是已删除的旧栈 app.agents.business.tdg（业务事务依赖图）。
# 对应能力现由 **能力缺口**：TDG 未迁；本目录被 tests/conftest.py 的 collect_ignore 排除收集，保留断言原文以备追溯。
"""CP-6 · 6.2 TDG：依赖 / 拓扑 / 环 / 关键路径 / 调度计划。"""
from app.agents.business import models as M
from app.agents.business import tdg as T

SIGNAL = """
POST https://t.example/api/order/create
POST https://t.example/api/order/pay
POST https://t.example/api/order/ship
POST https://t.example/api/order/complete
POST https://t.example/api/order/cancel
POST https://t.example/api/order/refund
"""


def _order():
    return M.get_model(SIGNAL, entity="order")


def test_tdg_nodes_and_deps():
    model = _order()
    graph = T.build_tdg(model)
    ship = graph.node("paid->shipped:ship")
    complete = graph.node("shipped->completed:complete")
    refund = graph.node("paid->refunded:refund")
    pay = graph.node("created->paid:pay")
    assert ship.deps == ["created->paid:pay"]
    assert complete.deps == ["paid->shipped:ship"]
    assert refund.deps == ["created->paid:pay"]
    assert pay.deps == []


def test_topo_order_respects_dependencies():
    graph = T.build_tdg(_order())
    assert len(graph.topo) == 5
    assert graph.topo.index("created->paid:pay") < graph.topo.index("paid->shipped:ship")
    assert graph.topo.index("paid->shipped:ship") < graph.topo.index(
        "shipped->completed:complete")
    assert graph.cycles == []


def test_critical_path():
    graph = T.build_tdg(_order())
    assert graph.critical_path == [
        "created->paid:pay", "paid->shipped:ship", "shipped->completed:complete",
    ]


def test_plan_to_target():
    model = _order()
    graph = T.build_tdg(model)
    plan = graph.plan_to("shipped->completed:complete", model)
    assert plan[-1] == "shipped->completed:complete"
    assert [k.split(":")[0] for k in plan] == [
        "created->paid", "paid->shipped", "shipped->completed",
    ]
    assert graph.plan_to("missing:key", model) == []


def test_dead_ends_and_unsatisfiable():
    graph = T.build_tdg(_order())
    assert set(graph.dead_ends) == {"completed", "cancelled", "refunded"}
    assert graph.unsatisfiable == []


def test_cyclic_model_reports_cycle():
    model = M.get_model("https://t/api/x", model={
        "entity": "loop",
        "states": ["a", "b"],
        "initial": "a",
        "transitions": [
            {"action": "go", "from": "a", "to": "b", "api": "https://t/api/x/go"},
            {"action": "back", "from": "b", "to": "a", "api": "https://t/api/x/back"},
        ],
    })
    graph = T.build_tdg(model)
    assert graph.cycles
    assert len(graph.topo) < 2


def test_unsatisfiable_transition():
    model = M.get_model("https://t/api/x", model={
        "entity": "bad",
        "states": ["a", "b", "c"],
        "initial": "a",
        "transitions": [
            {"action": "go", "from": "a", "to": "b", "api": "https://t/api/x/go"},
            {"action": "ghost", "from": "c", "to": "a", "api": "https://t/api/x/ghost"},
        ],
    })
    graph = T.build_tdg(model)
    assert "c->a:ghost" in graph.unsatisfiable


def test_dependencies_closure():
    graph = T.build_tdg(_order())
    deps = graph.dependencies("shipped->completed:complete")
    assert "created->paid:pay" in deps
    assert "paid->shipped:ship" in deps
