# P10 归档（2026-12-09）：本文件断言的是已删除的旧栈 app.agents.authz.planner / reflection / branches / dag_view。
# 对应能力现由 旧规划器已删；判定器见 app/agent/authz_tools.py；本目录被 tests/conftest.py 的 collect_ignore 排除收集，保留断言原文以备追溯。
"""CP-4 规划器 / 复盘 / DAG 视图单测（离线）。"""
import json

import pytest

from app.agents import dag_view
from app.agents.authz import planner as P
from app.agents.branches import Branch
from app.agents.reflection import ReflectionAgent, deterministic_reflection
from app.agents.authz import jwt_toolkit as J

import time


def make_token():
    h = {"alg": "HS256", "typ": "JWT"}
    c = {"sub": "1", "role": "user", "exp": int(time.time()) + 3600}
    si = f"{J.b64url_encode(json.dumps(h).encode())}.{J.b64url_encode(json.dumps(c).encode())}"
    return f"{si}.{J.sign_hmac(si, 'secret')}"


# ---------------- family 识别 ----------------

def test_family_for():
    tok = make_token()
    assert P.family_for(f"Authorization: Bearer {tok}") == "jwt"
    assert P.family_for("http://t/api/orders/1?id=2 越权") == "idor"
    assert P.family_for("redirect_uri=https://app/cb&client_id=x") == "oauth"
    assert P.family_for("POST https://api/graphql 内省") == "graphql"
    assert P.family_for("普通的 HTTP 200 页面") is None


def test_plan_dispatch_and_summary():
    tok = make_token()
    out = P.plan(f"GET https://api.example.com/me Bearer {tok}")
    assert out["ok"] and out["family"] == "jwt"
    summary = P.plan_summary(out)
    assert summary["count"] >= 1
    assert summary["branches"][0]["judge"]["kind"] == "jwt"

    idor = P.plan("GET http://t/api/orders/1001?x=1", family="idor",
                  sessions={"attacker": "a", "own": "b"}, victim_marker="v")
    assert idor["ok"] and len(idor["branches"]) >= 1
    assert idor["branches"][0].steps


def test_plan_unknown_family():
    out = P.plan("nothing to see")
    assert out["ok"] is False
    assert out["branches"] == []


# ---------------- reflection ----------------

def test_reflection_401_switch_identity():
    r = deterministic_reflection(
        {"content": "IDOR"}, [{"local_verdict": "fail", "_status": 403, "notes": "denied"}],
        verdict="rejected", rationale=["越权请求被拒"],
    )
    assert any(a["type"] == "switch_identity" for a in r["next_actions"])
    assert r["false_positive_risk"] == "medium"


def test_reflection_404_enumerate_object():
    r = deterministic_reflection(
        {"content": "IDOR"}, [{"_status": 404, "notes": "not found"}], verdict="rejected",
    )
    assert any(a["type"] == "enumerate_object" for a in r["next_actions"])


def test_reflection_missing_expect():
    r = deterministic_reflection(
        {"content": "x"}, [{"notes": "分支缺少可判定期望（expect）"}], verdict="needs_human",
    )
    assert any(a["type"] == "relax_expect" for a in r["next_actions"])


def test_reflection_confirmed_is_empty():
    r = deterministic_reflection({}, [], verdict="confirmed")
    assert r["next_actions"] == [] and r["lessons"] == []


@pytest.mark.asyncio
async def test_reflection_agent_disabled_no_llm():
    class BoomLLM:
        async def chat_json(self, *a, **k):
            raise AssertionError("不应调用 LLM")

    agent = ReflectionAgent(BoomLLM(), enabled=False)
    r = await agent.reflect({"content": "x"}, [{"_status": 403}], verdict="rejected")
    assert r["source"] == "deterministic"


@pytest.mark.asyncio
async def test_reflection_agent_llm_merge():
    class FakeLLM:
        async def chat_json(self, *a, **k):
            return {
                "false_positive_risk": "high",
                "lessons": ["先登录再测"],
                "next_actions": [{"type": "retry", "reason": "换个参数", "branch_type": "authz",
                                  "args_patch": {"id": 2}}],
            }

    agent = ReflectionAgent(FakeLLM(), enabled=True)
    r = await agent.reflect({"content": "x"}, [{"_status": 401}], verdict="rejected")
    assert r["source"] == "llm+deterministic"
    assert r["false_positive_risk"] == "high"
    assert "先登录再测" in r["lessons"]
    assert any(a["type"] == "retry" for a in r["next_actions"])


@pytest.mark.asyncio
async def test_reflection_agent_bad_json_keeps_deterministic():
    class BadLLM:
        async def chat_json(self, *a, **k):
            return "not json at all"

    agent = ReflectionAgent(BadLLM(), enabled=True)
    r = await agent.reflect({"content": "x"}, [{"_status": 404}], verdict="rejected")
    assert r["source"] == "deterministic"


# ---------------- DAG view ----------------

def _rows():
    plan = {"branches": [
        {"branch_id": "br-1", "branch_type": "authz", "local_verdict": "success",
         "evidence_ref": "ex-1"},
        {"branch_id": "br-2", "branch_type": "authz", "local_verdict": "uncertain"},
    ]}
    return [
        {"nodeId": "n1", "nodeType": "fact", "parentIds": [], "status": "confirmed",
         "content": json.dumps({"attack_tree": {"root": "x"}})},
        {"nodeId": "n2", "nodeType": "intent", "parentIds": ["n1"], "status": "confirmed",
         "verificationPlan": json.dumps(plan), "content": "IDOR 验证", "confidence": 0.9,
         "findingIds": "[7]"},
        {"nodeId": "n3", "nodeType": "intent", "parentIds": ["n1", "n2"],
         "status": "needs_human", "content": "JWT 验证"},
    ]


def test_build_graph_nodes_edges_depth():
    g = dag_view.build_graph(_rows(), task_id=9)
    assert g["task_id"] == 9
    assert {n["nodeId"] for n in g["nodes"]} == {"n1", "n2", "n3"}
    assert {"from": "n1", "to": "n2"} in g["edges"]
    assert {"from": "n2", "to": "n3"} in g["edges"]
    depths = {n["nodeId"]: n["depth"] for n in g["nodes"]}
    assert depths["n1"] == 0 and depths["n2"] == 1 and depths["n3"] == 2
    assert g["stats"]["total"] == 3
    assert g["stats"]["confirmed"] == 2
    assert g["stats"]["needs_human"] == 1


def test_build_graph_branches_and_attack_tree():
    g = dag_view.build_graph(_rows(), task_id=9)
    n2 = next(n for n in g["nodes"] if n["nodeId"] == "n2")
    assert n2["branchSummary"]["total"] == 2
    assert n2["branchSummary"]["success"] == 1
    assert n2["findingIds"] == [7]
    assert g["attack_tree"] == {"root": "x"}
    assert g["branch_stats"]["total"] == 2


def test_build_graph_ignores_unknown_parents_and_cycles():
    rows = [
        {"nodeId": "a", "nodeType": "intent", "parentIds": ["ghost"], "status": "pending"},
        {"nodeId": "b", "nodeType": "intent", "parentIds": ["a"], "status": "pending"},
        {"nodeId": "c", "nodeType": "intent", "parentIds": ["c"], "status": "pending"},
    ]
    g = dag_view.build_graph(rows)
    assert len(g["nodes"]) == 3
    assert g["edges"] == [{"from": "a", "to": "b"}]


def test_empty_graph():
    g = dag_view.empty_graph(task_id=1, source="unavailable", reason="backend down")
    assert g["nodes"] == [] and g["source"] == "unavailable"
    assert g["stats"]["total"] == 0