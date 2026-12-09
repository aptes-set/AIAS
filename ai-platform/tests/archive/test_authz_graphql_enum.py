# P10 归档（2026-12-09）：本文件断言的是已删除的旧栈 app.agents.authz.graphql_enum / planner。
# 对应能力现由 app/agent/authz_tools.py（graphql_schema_dump / judge_dangerous_fields），覆盖见 tests/test_authz_tools.py；本目录被 tests/conftest.py 的 collect_ignore 排除收集，保留断言原文以备追溯。
"""CP-4 补强：GraphQL 内省驱动字段枚举。"""
import json

import pytest

from app.agents.authz import graphql_enum as GE
from app.agents.authz import planner


def _schema_body():
    return json.dumps({"data": {"__schema": {
        "queryType": {"name": "Query"},
        "mutationType": {"name": "Mutation"},
        "types": [
            {"name": "Query", "kind": "OBJECT", "fields": [
                {"name": "me", "args": []},
                {"name": "products", "args": []},
                {"name": "login", "args": [{"name": "password"}]},
                {"name": "search", "args": [{"name": "q"}]},
            ]},
            {"name": "User", "kind": "OBJECT", "fields": [{"name": "id", "args": []}]},
        ],
    }}})


def test_parse_and_enumeration_fields():
    resp = {"status": 200, "body": _schema_body()}
    schema = GE.parse_introspection(resp)
    assert schema["query_type"] == "Query"
    assert schema["type_count"] == 2
    fields = GE.enumeration_fields(schema)
    assert fields == ["me", "products"]  # login/search 需要参数，跳过
    assert GE.enumeration_query(fields) == "{f0:me f1:products}"


def test_judge_enum_states():
    schema = GE.parse_introspection({"status": 200, "body": _schema_body()})
    data = {"status": 200, "body": json.dumps({"data": {"f0": {"id": 1}, "f1": []}})}
    verdict, conf, _ = GE.judge_enum([{"status": 200, "body": _schema_body()}, data], schema)
    assert verdict == "success" and conf >= 0.7

    disabled = {"status": 200, "body": "Introspection is disabled"}
    assert GE.judge_enum([disabled], None)[0] == "fail"
    assert GE.judge_enum([{"status": 200, "body": "{}"}], None)[0] == "uncertain"
    err = {"status": 200, "body": json.dumps({"errors": [{"message": "no"}]})}
    assert GE.judge_enum([{"status": 200, "body": _schema_body()}, err], schema)[0] == "fail"


@pytest.mark.asyncio
async def test_run_enum_executes_introspection_then_fields():
    calls = []

    async def fake(name, args, user_id, task_id):
        calls.append(args["label"])
        if args["label"] == "graphql:introspection":
            return {"status": 200, "body": _schema_body(), "exchange_id": "e1"}
        return {"status": 200, "body": json.dumps({"data": {"f0": {"id": 1}}}),
                "exchange_id": "e2"}

    results, schema = await GE.run_enum(fake, {"url": "https://api/graphql",
                                               "sessionId": "s"})
    assert calls == ["graphql:introspection", "graphql:enum"]
    assert schema["enum_fields"] == ["me", "products"]
    assert len(results) == 2
    assert GE.judge_enum(results, schema)[0] == "success"


def test_planner_includes_enum_branch():
    out = planner.plan_graphql("POST https://api.example.com/graphql", max_branches=4)
    kinds = [b.judge.get("kind") for b in out["branches"]]
    assert "graphql_enum" in kinds
    assert len(out["branches"]) == 4


@pytest.mark.asyncio
async def test_verification_runs_enum_branch():
    from app.agents.branches import new_branch
    from app.agents.verification import VerificationOrchestrator

    class FakeDag:
        async def patch(self, *a, **k):
            return {}

    class FakeFinding:
        async def create(self, payload):
            return {"id": "f"}

    calls = []

    async def fake(name, args, user_id, task_id):
        calls.append(args["label"])
        if args["label"] == "graphql:introspection":
            return {"status": 200, "body": _schema_body(), "exchange_id": "e1"}
        return {"status": 200, "body": json.dumps({"data": {"f0": {"id": 1}}}),
                "exchange_id": "e2"}

    branch = new_branch(
        "authz", "GraphQL 字段枚举", tool="http_request",
        args={"url": "https://api/graphql", "sessionId": "s"},
        judge={"kind": "graphql_enum"},
    )
    v = VerificationOrchestrator(
        dag=FakeDag(), finding=FakeFinding(), llm=None,
        execute_tool_fn=fake, task_id=1, user_id=1,
    )
    await v.run_branch(branch)
    assert branch.local_verdict == "success"
    assert branch.evidence_ref == "e1"
    assert calls == ["graphql:introspection", "graphql:enum"]
