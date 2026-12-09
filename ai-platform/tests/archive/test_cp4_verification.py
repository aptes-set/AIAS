# P10 归档（2026-12-09）：本文件断言的是已删除的旧栈 app.agents.verification / reflection / authz.judges / jwt_toolkit。
# 对应能力现由 判定器见 app/agent/authz_tools.py + app/agent/construct_tools.py；本目录被 tests/conftest.py 的 collect_ignore 排除收集，保留断言原文以备追溯。
"""CP-4 验证器集成：确定性认证规划 + 多步分支 + 复盘挂载。"""
import json
import time

import pytest

from app.agents.authz import jwt_toolkit as J
from app.agents.authz.judges import judge_steps
from app.agents.reflection import ReflectionAgent
from app.agents.verification import VerificationOrchestrator


class FakeDag:
    def __init__(self):
        self.patches = []

    async def patch(self, node_id, *, expected_version, **fields):
        self.patches.append({"node_id": node_id, "expected_version": expected_version, **fields})
        return {"ok": True}


class FakeFinding:
    def __init__(self):
        self.created = []

    async def create(self, payload):
        self.created.append(payload)
        return {"id": "f-cp4"}


class NoLLM:
    async def chat_json(self, system, user):
        raise AssertionError("认证类规划不应调用 LLM")


def make_token():
    h = {"alg": "HS256", "typ": "JWT"}
    c = {"sub": "1", "role": "user", "exp": int(time.time()) + 3600}
    si = f"{J.b64url_encode(json.dumps(h).encode())}.{J.b64url_encode(json.dumps(c).encode())}"
    return f"{si}.{J.sign_hmac(si, 'secret')}"


# ---------------- judge_steps ----------------

def test_judge_steps_idor_requires_two():
    verdict, conf, note = judge_steps({"kind": "idor"}, [{"status": 200}])
    assert verdict == "uncertain" and "双会话" in note


def test_judge_steps_unknown_kind():
    assert judge_steps({"kind": "nope"}, [{"status": 200}])[0] == "uncertain"
    assert judge_steps({}, [{"status": 200}])[0] == "uncertain"


# ---------------- IDOR end to end (fake transport) ----------------

@pytest.mark.asyncio
async def test_idor_multi_step_confirmed():
    dag, finding = FakeDag(), FakeFinding()
    calls = []

    async def tool(name, args, user_id, task_id):
        calls.append(args)
        if args["label"] == "idor:attack":
            return {"status": 200, "body": '{"owner":"victim","balance":100}',
                    "exchange_id": "ex-attack"}
        return {"status": 200, "body": '{"owner":"attacker","balance":5}',
                "exchange_id": "ex-control"}

    v = VerificationOrchestrator(
        dag=dag, finding=finding, llm=NoLLM(), execute_tool_fn=tool,
        task_id=7, user_id=1,
    )
    r = await v.verify({
        "nodeId": "intent-idor", "version": 0,
        "content": "GET http://t/api/orders/1001 越权访问订单",
        "sessions": {"attacker": "s-a", "own": "s-b"},
        "victimMarker": "victim",
    })

    assert len(calls) == 2
    assert {c["label"] for c in calls} == {"idor:attack", "idor:control"}
    assert calls[0]["sessionId"] == "s-a"
    assert r["verdict"] == "confirmed"
    assert r["finding_id"] == "f-cp4"
    assert r["vuln_type"] == "idor"
    assert r["branches"][0]["judge"]["kind"] == "idor"
    assert r["branches"][0]["evidence_ref"] == "ex-attack"
    assert r["branch_summary"]["success"] == 1


@pytest.mark.asyncio
async def test_idor_denied_is_rejected():
    dag, finding = FakeDag(), FakeFinding()

    async def tool(name, args, user_id, task_id):
        return {"status": 403, "body": "forbidden", "exchange_id": "ex-1"}

    v = VerificationOrchestrator(
        dag=dag, finding=finding, llm=NoLLM(), execute_tool_fn=tool,
        task_id=7, user_id=1,
    )
    r = await v.verify({
        "nodeId": "intent-idor2", "version": 0,
        "content": "GET http://t/api/orders/1001 越权",
        "sessions": {"attacker": "a", "own": "b"},
    })
    assert r["verdict"] == "rejected"
    assert finding.created == []


# ---------------- JWT end to end ----------------

@pytest.mark.asyncio
async def test_jwt_forgery_accepted_confirmed():
    dag, finding = FakeDag(), FakeFinding()
    tok = make_token()
    seen_tokens = []

    async def tool(name, args, user_id, task_id):
        seen_tokens.append(args["headers"]["Authorization"])
        return {"status": 200, "body": '{"user":"admin"}', "exchange_id": "ex-jwt"}

    v = VerificationOrchestrator(
        dag=dag, finding=finding, llm=NoLLM(), execute_tool_fn=tool,
        task_id=8, user_id=1,
    )
    r = await v.verify({
        "nodeId": "intent-jwt", "version": 0,
        "content": f"GET http://t/api/me Authorization: Bearer {tok} 测试 JWT 伪造",
    })
    assert r["verdict"] == "confirmed"
    assert r["vuln_type"] == "jwt"
    assert seen_tokens and seen_tokens[0].startswith("Bearer ")
    # alg=none 分支：签名为空
    assert seen_tokens[0].endswith(".")


@pytest.mark.asyncio
async def test_jwt_rejected():
    dag, finding = FakeDag(), FakeFinding()
    tok = make_token()

    async def tool(name, args, user_id, task_id):
        return {"status": 401, "body": "invalid token", "exchange_id": "ex-2"}

    v = VerificationOrchestrator(
        dag=dag, finding=finding, llm=NoLLM(), execute_tool_fn=tool,
        task_id=8, user_id=1,
    )
    r = await v.verify({
        "nodeId": "intent-jwt2", "version": 0,
        "content": f"GET http://t/api/me Authorization: Bearer {tok} 测试 JWT",
    })
    assert r["verdict"] == "rejected"


# ---------------- 复盘挂载 ----------------

@pytest.mark.asyncio
async def test_verify_attaches_reflection_when_enabled():
    dag, finding = FakeDag(), FakeFinding()
    tok = make_token()

    async def tool(name, args, user_id, task_id):
        return {"status": 401, "body": "unauthorized", "exchange_id": "ex-3"}

    v = VerificationOrchestrator(
        dag=dag, finding=finding, llm=NoLLM(), execute_tool_fn=tool,
        task_id=9, user_id=1,
        reflector=ReflectionAgent(enabled=False),
        enable_reflection=True,
    )
    r = await v.verify({
        "nodeId": "intent-reflect", "version": 0,
        "content": f"GET http://t/api/me Bearer {tok}",
    })
    assert r["verdict"] == "rejected"
    assert r["reflection"] is not None
    assert r["reflection"]["next_actions"]
    assert dag.patches[0]["verification_plan"]["reflection"]["verdict"] == "rejected"


@pytest.mark.asyncio
async def test_verify_reflection_disabled_returns_none():
    dag, finding = FakeDag(), FakeFinding()

    async def tool(name, args, user_id, task_id):
        return {"status": 401, "body": "x", "exchange_id": "e"}

    v = VerificationOrchestrator(
        dag=dag, finding=finding, llm=NoLLM(), execute_tool_fn=tool,
        task_id=10, user_id=1,
    )
    r = await v.verify({"nodeId": "i", "version": 0, "content": "GET http://t/api/me 越权"})
    assert r["reflection"] is None
    assert "reflection" not in dag.patches[0]["verification_plan"]
