# P10 归档（2026-12-09）：本文件断言的是已删除的旧栈 app.agents.planning + business.planner。
# 对应能力现由 旧规划器已删；判定器见 app/agent/logic_tools.py；本目录被 tests/conftest.py 的 collect_ignore 排除收集，保留断言原文以备追溯。
"""CP-6 · 6.4 业务规划器 + VerificationOrchestrator 多步闭环。"""
import json

import pytest

from app.agents import planning
from app.agents.business import planner as B

ORDER_SIGNAL = """
POST https://t.example/api/order/create
POST https://t.example/api/order/pay
POST https://t.example/api/order/ship
POST https://t.example/api/order/complete
POST https://t.example/api/order/cancel
POST https://t.example/api/order/refund
"""


def test_family_for_business():
    assert B.family_for("订单状态流转 支付 发货") == "business"
    assert B.family_for("优惠券核销 重复使用") == "business"
    assert B.family_for("multipart upload") is None


def test_analyze_order():
    out = B.analyze(ORDER_SIGNAL, entity="order")
    assert out["entity"] == "order"
    assert "paid" in out["state_space"]["reachable"]
    assert out["state_space"]["illegal_jumps"]
    assert out["tdg"]["topo"]
    assert out["tdg"]["critical_path"]
    assert out["summary"]["total"] >= 3
    assert out["summary"]["executable"] >= 1


def test_plan_business_branches():
    planned = B.plan(ORDER_SIGNAL, entity="order", max_branches=3)
    assert planned["ok"] is True
    assert planned["family"] == "business"
    assert planned["branches"]
    kinds = {b.judge.get("kind") for b in planned["branches"]}
    assert "state_skip" in kinds
    b = next(x for x in planned["branches"] if x.judge.get("kind") == "state_skip")
    assert b.branch_type == "business_logic"
    assert len(b.steps) == 2
    assert b.steps[0]["args"]["url"].endswith("/api/order/create")
    assert "{{s1.json.id}}" in b.steps[1]["args"]["body"]


def test_plan_without_apis():
    planned = B.plan("订单状态流转", entity="order")
    assert planned["ok"] is False
    assert planned["branches"] == []
    assert "API" in planned["reason"]


def test_plan_summary_details():
    planned = B.plan(ORDER_SIGNAL, entity="order", max_branches=2)
    summary = B.plan_summary(planned)
    assert summary["family"] == "business"
    assert summary["count"] == 2
    assert summary["details"]["entity"] == "order"
    assert summary["details"]["state_space"]["illegal_jumps"]
    assert summary["details"]["tdg"]["topo"]


def test_unified_planning_business():
    assert planning.family_for("订单 支付 退款 状态") == "business"
    planned = planning.plan(ORDER_SIGNAL, max_branches=2)
    assert planned["family"] == "business"
    summary = planning.plan_summary(planned)
    assert summary["family"] == "business"


# ---------------- 多步执行闭环 ----------------

class NoLLM:
    async def chat_json(self, *a, **k):
        raise AssertionError("业务类规划不应调用 LLM")


class FakeDag:
    def __init__(self):
        self.patches = []

    async def patch(self, node_id, *, expected_version, **fields):
        self.patches.append(fields)
        return {}


class FakeFinding:
    def __init__(self):
        self.created = []

    async def create(self, payload):
        self.created.append(payload)
        return {"id": "f-biz"}


@pytest.mark.asyncio
async def test_verification_resolves_step_id_and_rejects_skip():
    calls = []

    async def tool(name, args, user_id, task_id):
        calls.append(args)
        if len(calls) == 1:
            return {"status": 200, "body": json.dumps({"id": 42}), "exchange_id": "ex-1"}
        return {"status": 409, "body": "invalid state", "exchange_id": "ex-2"}

    v = __import__("app.agents.verification", fromlist=["VerificationOrchestrator"]).VerificationOrchestrator(
        dag=FakeDag(), finding=FakeFinding(), llm=NoLLM(), execute_tool_fn=tool,
        task_id=1, user_id=1, max_branches=1,
    )
    result = await v.verify({
        "nodeId": "biz-1", "version": 0,
        "content": "POST https://t.example/api/order/create 与 https://t.example/api/order/ship 订单状态流转",
    })
    assert len(calls) == 2
    assert calls[0]["url"].endswith("/api/order/create")
    assert "42" in calls[1]["body"]
    assert "{{" not in calls[1]["body"]
    assert result["verdict"] == "rejected"
