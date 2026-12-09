# P10 归档（2026-12-09）：本文件断言的是已删除的旧栈 app.agents.business.judges + verification。
# 对应能力现由 app/agent/logic_tools.py（judge_race / judge_idempotency），覆盖见 tests/test_logic_tools.py；本目录被 tests/conftest.py 的 collect_ignore 排除收集，保留断言原文以备追溯。
"""CP-6 补强：真并发（竞态）+ 并发判定。"""
import asyncio

import pytest

from app.agents.business import judges as J
from app.agents.business import models as M
from app.agents.business import rules as R
from app.agents.branches import new_branch
from app.agents.verification import VerificationOrchestrator

ORDER_SIGNAL = """
POST https://t.example/api/order/create
POST https://t.example/api/order/pay
POST https://t.example/api/order/ship
"""


def test_judge_concurrent_states():
    ok = [{"status": 200, "body": "ok"} for _ in range(5)]
    assert J.judge_concurrent(ok, {"attempts": 5})[0] == "success"
    mixed = [{"status": 200}, {"status": 409, "body": "already"}, {"status": 409}]
    assert J.judge_concurrent(mixed, {"attempts": 3})[0] == "fail"
    assert J.judge_concurrent([{"error": "x"}, {"error": "y"}])[0] == "uncertain"
    assert J.judge_concurrent([{"status": 403}], {"attempts": 1})[0] == "fail"


def test_rules_add_race_hypothesis_with_group():
    targets = M._extract_targets(ORDER_SIGNAL)[0]
    hs = R.reason(M.get_model(ORDER_SIGNAL, entity="order"), targets)
    race = next(h for h in hs if h.kind == "race")
    assert len(race.steps) == 5
    assert all(s.get("group") == "race" for s in race.steps)
    assert race.judge["kind"] == "concurrent"


class FakeDag:
    async def patch(self, *a, **k):
        return {}


class FakeFinding:
    async def create(self, payload):
        return {"id": "f"}


@pytest.mark.asyncio
async def test_verification_executes_group_concurrently():
    active = 0
    max_active = 0

    async def tool(name, args, user_id, task_id):
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        try:
            await asyncio.sleep(0.05)
            return {"status": 200, "body": "ok", "exchange_id": "e"}
        finally:
            active -= 1

    steps = []
    for i in range(4):
        steps.append({
            "tool": "http_request",
            "group": "race",
            "args": {"method": "POST", "url": "http://t/pay", "label": f"race:{i}"},
        })
    branch = new_branch(
        "business_logic", "并发支付", tool="http_request",
        args=steps[0]["args"], steps=steps,
        judge={"kind": "concurrent", "attempts": 4},
    )
    v = VerificationOrchestrator(
        dag=FakeDag(), finding=FakeFinding(), llm=None,
        execute_tool_fn=tool, task_id=1, user_id=1,
    )
    await v.run_branch(branch)
    assert max_active >= 2, "同组步骤应并发执行"
    assert branch.local_verdict == "success"
    assert branch.evidence_ref == "e"
