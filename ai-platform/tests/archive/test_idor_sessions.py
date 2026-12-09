# P10 归档（2026-12-09）：本文件断言的是已删除的旧栈 app.agents.verification（IDOR 会话对照）。
# 对应能力现由 **能力缺口**：同 test_authz_idor.py，会话越权比对未迁入 authz_tools；本目录被 tests/conftest.py 的 collect_ignore 排除收集，保留断言原文以备追溯。
"""CP-4 补强：IDOR 双会话自动创建。"""
import pytest

from app.agents.verification import VerificationOrchestrator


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
        return {"id": "f-idor"}


class NoLLM:
    async def chat_json(self, *a, **k):
        raise AssertionError("确定性规划不应调用 LLM")


@pytest.mark.asyncio
async def test_accounts_auto_create_sessions_and_confirm_idor():
    created = []
    calls = []

    async def tool(name, args, user_id, task_id):
        calls.append((name, args))
        if name == "session_create":
            created.append(args["roleTag"])
            return {"sessionId": f"sid-{args['roleTag']}"}
        if args.get("label") == "idor:attack":
            return {"status": 200, "body": '{"owner":"victim1"}', "exchange_id": "ex-a"}
        return {"status": 200, "body": '{"owner":"attacker"}', "exchange_id": "ex-b"}

    dag, finding = FakeDag(), FakeFinding()
    v = VerificationOrchestrator(
        dag=dag, finding=finding, llm=NoLLM(), execute_tool_fn=tool,
        task_id=1, user_id=1, max_branches=1,
    )
    result = await v.verify({
        "nodeId": "i1", "version": 0,
        "content": "GET http://t/api/orders/1001 越权",
        "accounts": [
            {"role": "attacker", "username": "a", "password": "p"},
            {"role": "victim", "username": "v", "password": "p",
             "victimMarker": "victim1"},
        ],
    })
    assert created == ["attacker", "victim"]
    assert result["verdict"] == "confirmed"
    idor_calls = [a for n, a in calls if n == "http_request"]
    assert [c["sessionId"] for c in idor_calls] == ["sid-attacker", "sid-attacker"]
    assert dag.patches[0]["verification_plan"]["branches"][0]["local_verdict"] == "success"


@pytest.mark.asyncio
async def test_session_create_failure_does_not_block_verification():
    async def tool(name, args, user_id, task_id):
        if name == "session_create":
            return {"error": "backend down"}
        if args.get("label") == "idor:attack":
            return {"status": 403, "body": "forbidden", "exchange_id": "ex-1"}
        return {"status": 200, "body": "{}", "exchange_id": "ex-2"}

    v = VerificationOrchestrator(
        dag=FakeDag(), finding=FakeFinding(), llm=NoLLM(), execute_tool_fn=tool,
        task_id=1, user_id=1, max_branches=1,
    )
    result = await v.verify({
        "nodeId": "i2", "version": 0,
        "content": "GET http://t/api/orders/1001 越权",
        "accounts": [{"role": "attacker", "username": "a", "password": "p"}],
    })
    assert result["verdict"] in ("rejected", "needs_human")
