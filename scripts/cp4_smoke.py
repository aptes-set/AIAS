"""CP-4 离线冒烟：认证授权验证能力（容器内运行，不访问任何目标）。

    docker cp scripts/cp4_smoke.py sentinel-ai:/tmp/cp4_smoke.py
    docker exec -e PYTHONPATH=/app -w /app sentinel-ai python /tmp/cp4_smoke.py

覆盖面：JWT 弱点/伪造、IDOR 双会话规划、OAuth 分支、GraphQL 探针+枚举、
确定性复盘、DAG 视图组装、以及一次完整 VerificationOrchestrator 闭环（假传输）。
退出码 0 = 全 PASS。
"""
from __future__ import annotations

import asyncio
import json
import sys
import time

FAILS: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(("[PASS] " if ok else "[FAIL] ") + name + (f"  {detail}" if detail else ""))
    if not ok:
        FAILS.append(name)


def make_token() -> str:
    from app.agents.authz import jwt_toolkit as J

    h = {"alg": "HS256", "typ": "JWT"}
    c = {"sub": "1", "role": "user", "exp": int(time.time()) + 3600}
    si = f"{J.b64url_encode(json.dumps(h).encode())}.{J.b64url_encode(json.dumps(c).encode())}"
    return f"{si}.{J.sign_hmac(si, 'secret')}"


def main() -> int:
    from app.agents.authz import jwt_toolkit as J
    from app.agents.authz import planner
    from app.agents.authz.judges import judge_steps
    from app.agents.dag_view import build_graph
    from app.agents.reflection import deterministic_reflection

    tok = make_token()

    # 1) JWT 静态分析
    info = J.analyze(tok)
    check("jwt_weak_key", info.get("weak_key") == "secret")
    check("jwt_alg_none_forged", "alg_none" in (info.get("forged") or {}))
    check("jwt_kid_payloads", len(J.KID_PAYLOADS) >= 5)
    pem = "-----BEGIN PUBLIC KEY-----\nMIIB\n-----END PUBLIC KEY-----"
    rs = J.forge_rs_hs(tok, pem)
    check("jwt_rs_hs_forge", J.parse(rs).alg == "HS256" and rs != tok)

    # 2) 四类规划
    jwt_plan = planner.plan(f"GET https://api.example.com/me Authorization: Bearer {tok}")
    check("plan_jwt", jwt_plan.get("ok") and len(jwt_plan.get("branches") or []) >= 1,
          f"branches={len(jwt_plan.get('branches') or [])}")

    idor_plan = planner.plan("GET http://t/api/orders/1001 越权", family="idor",
                             sessions={"attacker": "s-a", "own": "s-b"},
                             victim_marker="victim")
    idor_branches = idor_plan.get("branches") or []
    check("plan_idor", idor_plan.get("ok") and idor_branches
          and len(getattr(idor_branches[0], "steps", [])) == 2)

    oauth_url = ("https://idp.example.com/oauth/authorize?response_type=code&client_id=a"
                 "&redirect_uri=https%3A%2F%2Fapp%2Fcb&state=s&code_challenge=x")
    oauth_plan = planner.plan(oauth_url, family="oauth",
                              oauth_login={"url": "https://idp.example.com/login",
                                           "fields": {"username": "u", "password": "p"}})
    check("plan_oauth", oauth_plan.get("ok")
          and len(oauth_plan.get("branches") or []) >= 3
          and oauth_plan.get("branches")[0].steps[0]["args"]["label"] == "oauth:login",
          f"branches={len(oauth_plan.get('branches') or [])}")

    gql_plan = planner.plan("POST https://api.example.com/graphql", family="graphql",
                           max_branches=4)
    check("plan_graphql", gql_plan.get("ok") and len(gql_plan.get("branches") or []) == 4)

    # 3) 判定器（用合成响应，确认三态语义）
    v, c, _ = judge_steps({"kind": "idor", "victim_marker": "victim"},
                          [{"status": 200, "body": '{"owner":"victim"}'},
                           {"status": 403, "body": "no"}])
    check("judge_idor_success", v == "success" and c >= 0.9)
    v2, _, _ = judge_steps({"kind": "jwt"}, [{"status": 401, "body": "invalid token"}])
    check("judge_jwt_denied", v2 == "fail")
    v3, _, _ = judge_steps({"kind": "graphql_introspection"},
                           [{"status": 200, "body": '{"data":{"__schema":{"queryType":{"name":"Query"}}}}'}])
    check("judge_graphql_introspection", v3 == "success")

    # 4) 复盘
    refl = deterministic_reflection(
        {"content": "IDOR"}, [{"_status": 403, "notes": "denied"}], verdict="rejected")
    check("reflection_next_actions", bool(refl.get("next_actions")))

    # 5) DAG 视图
    graph = build_graph([
        {"nodeId": "n1", "nodeType": "fact", "parentIds": [], "status": "confirmed",
         "content": "recon"},
        {"nodeId": "n2", "nodeType": "intent", "parentIds": ["n1"], "status": "confirmed",
         "content": "IDOR", "verificationPlan": json.dumps({"branches": [
             {"branch_id": "br-1", "branch_type": "authz", "local_verdict": "success",
              "evidence_ref": "ex-1"}]})},
    ], task_id=1)
    check("dag_view_graph", len(graph["nodes"]) == 2 and graph["edges"] == [{"from": "n1", "to": "n2"}]
          and graph["nodes"][1]["branchSummary"]["success"] == 1)

    # 6) 完整验证闭环（假传输，无网络）
    asyncio.run(_verify_loop(idor_plan))
    return 0 if not FAILS else 1


async def _verify_loop(idor_plan: dict) -> None:
    from app.agents.reflection import ReflectionAgent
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
            return {"id": "smoke-finding"}

    class NoLLM:
        async def chat_json(self, *a, **k):
            raise RuntimeError("smoke: no llm")

    branch = (idor_plan.get("branches") or [None])[0]
    if branch is None:
        check("verify_idor_loop", False, "没有 IDOR 分支")
        return

    async def fake_tool(name, args, user_id, task_id):
        if args.get("label") == "idor:attack":
            return {"status": 200, "body": '{"owner":"victim","order":1002}',
                    "exchange_id": "ex-smoke-attack"}
        return {"status": 200, "body": '{"owner":"attacker","order":1001}',
                "exchange_id": "ex-smoke-control"}

    dag, finding = FakeDag(), FakeFinding()
    verifier = VerificationOrchestrator(
        dag=dag, finding=finding, llm=NoLLM(), execute_tool_fn=fake_tool,
        task_id=1, user_id=1, max_branches=1, enable_reflection=True,
        reflector=ReflectionAgent(enabled=False),
    )
    result = await verifier.verify({
        "nodeId": "intent-smoke", "version": 0,
        "content": "GET http://t/api/orders/1001 越权",
        "sessions": {"attacker": "s-a", "own": "s-b"},
        "victimMarker": "victim",
    })
    check("verify_idor_loop", result.get("verdict") == "confirmed"
          and result.get("finding_id") == "smoke-finding",
          f"verdict={result.get('verdict')} conf={result.get('confidence')}")
    check("verify_records_branch_evidence",
          bool((dag.patches[0].get("verification_plan") or {}).get("branches"))
          if dag.patches else False)


if __name__ == "__main__":
    sys.exit(main())
