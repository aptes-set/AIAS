"""CP-4/CP-9 新增 API 路由测试（TestClient，不依赖真实 LLM/backend）。"""
import importlib
import json
import time

import pytest
from fastapi.testclient import TestClient

# 注意：app.routers.__init__ 用 `from .agent import router as agent` 覆盖了包属性，
# `import app.routers.agent as x` 拿到的是 APIRouter 而不是模块，必须走 import_module。
agent_router = importlib.import_module("app.routers.agent")
from app.agents import runner
from app.agents.authz import jwt_toolkit as J
from app.agents.runner import PentestRun
from app.main import app


@pytest.fixture
def client():
    return TestClient(app)


def make_token():
    h = {"alg": "HS256", "typ": "JWT"}
    c = {"sub": "1", "role": "user", "exp": int(time.time()) + 3600}
    si = f"{J.b64url_encode(json.dumps(h).encode())}.{J.b64url_encode(json.dumps(c).encode())}"
    return f"{si}.{J.sign_hmac(si, 'secret')}"


# ---------------- plan ----------------

def test_plan_jwt_endpoint(client):
    tok = make_token()
    r = client.post(
        "/api/v1/agent/users/1/pentest/plan",
        json={"signal": f"GET https://api.example.com/me Authorization: Bearer {tok}"},
    )
    body = r.json()
    assert body["code"] == 200
    assert body["data"]["family"] == "jwt"
    assert body["data"]["count"] >= 1
    assert body["data"]["branches"][0]["judge"]["kind"] == "jwt"


def test_plan_idor_endpoint(client):
    r = client.post(
        "/api/v1/agent/users/1/pentest/plan",
        json={
            "signal": "GET http://t/api/orders/1001?x=1",
            "family": "idor",
            "sessions": {"attacker": "s-a", "own": "s-b"},
            "victimMarker": "victim",
        },
    )
    body = r.json()
    assert body["code"] == 200
    assert body["data"]["family"] == "idor"
    assert body["data"]["branches"][0]["steps"]


def test_plan_oauth_and_graphql_endpoints(client):
    oauth_url = ("https://idp.example.com/oauth/authorize?response_type=code&client_id=a"
                 "&redirect_uri=https%3A%2F%2Fapp%2Fcb&state=s")
    r = client.post("/api/v1/agent/users/1/pentest/plan",
                    json={"signal": oauth_url, "family": "oauth"})
    assert r.json()["data"]["family"] == "oauth"
    assert r.json()["data"]["count"] >= 2

    r2 = client.post("/api/v1/agent/users/1/pentest/plan",
                     json={"signal": "POST https://api.example.com/graphql",
                           "family": "graphql", "maxBranches": 4})
    assert r2.json()["data"]["family"] == "graphql"
    assert r2.json()["data"]["count"] == 4


def test_plan_unknown_signal(client):
    r = client.post("/api/v1/agent/users/1/pentest/plan",
                    json={"signal": "a normal page"})
    body = r.json()
    assert body["code"] == 200
    assert body["data"]["ok"] is False
    assert body["data"]["count"] == 0


# ---------------- jwt analyze ----------------

def test_jwt_analyze_endpoint(client):
    tok = make_token()
    r = client.post("/api/v1/agent/users/1/pentest/jwt/analyze",
                    json={"token": tok})
    body = r.json()
    assert body["code"] == 200
    assert body["data"]["alg"] == "HS256"
    assert body["data"]["weak_key"] == "secret"
    assert any(i["id"] == "weak-hmac-key" for i in body["data"]["issues"])


def test_jwt_analyze_bad_token(client):
    r = client.post("/api/v1/agent/users/1/pentest/jwt/analyze",
                    json={"token": "not.a.jwt"})
    assert r.json()["code"] == 400


# ---------------- reflection ----------------

def test_reflection_endpoint(client):
    r = client.post(
        "/api/v1/agent/users/1/pentest/reflection",
        json={
            "verdict": "rejected",
            "intent": "IDOR on /api/orders/1001",
            "rationale": ["越权请求被拒"],
            "branches": [{"_status": 403, "notes": "denied"}],
        },
    )
    body = r.json()
    assert body["code"] == 200
    assert body["data"]["next_actions"]
    assert any(a["type"] == "switch_identity" for a in body["data"]["next_actions"])


# ---------------- dag ----------------

ROWS = [
    {"nodeId": "n1", "nodeType": "fact", "parentIds": [], "status": "confirmed",
     "content": "recon"},
    {"nodeId": "n2", "nodeType": "intent", "parentIds": ["n1"], "status": "confirmed",
     "content": "IDOR 验证", "findingIds": "[5]",
     "verificationPlan": json.dumps({"branches": [
         {"branch_id": "br-1", "branch_type": "authz", "local_verdict": "success",
          "evidence_ref": "ex-1"}]})},
]


class FakePersister:
    rows = ROWS
    fail = False

    def __init__(self, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def list(self):
        if FakePersister.fail:
            raise RuntimeError("backend down")
        return FakePersister.rows


def test_dag_endpoint(client, monkeypatch):
    monkeypatch.setattr(agent_router, "DagPersister", FakePersister)
    run = PentestRun(task_id=4321, user_id=1, url="http://t")
    run.state = "completed"
    runner._runs[run.task_id] = run
    try:
        r = client.get("/api/v1/agent/users/1/pentest/4321/dag")
        body = r.json()
        assert body["code"] == 200
        data = body["data"]
        assert data["source"] == "persisted"
        assert len(data["nodes"]) == 2
        assert data["edges"] == [{"from": "n1", "to": "n2"}]
        assert data["nodes"][1]["branchSummary"]["success"] == 1
    finally:
        runner._runs.pop(4321, None)


def test_dag_endpoint_fallback_when_backend_down(client, monkeypatch):
    monkeypatch.setattr(agent_router, "DagPersister", FakePersister)
    FakePersister.fail = True
    run = PentestRun(task_id=4322, user_id=1, url="http://t")
    runner._runs[run.task_id] = run
    try:
        r = client.get("/api/v1/agent/users/1/pentest/4322/dag")
        data = r.json()["data"]
        assert data["source"] == "unavailable"
        assert data["nodes"] == []
        assert "backend down" in data["reason"]
    finally:
        FakePersister.fail = False
        runner._runs.pop(4322, None)


def test_dag_endpoint_user_isolation(client):
    run = PentestRun(task_id=4323, user_id=1, url="http://t")
    runner._runs[run.task_id] = run
    try:
        r = client.get("/api/v1/agent/users/2/pentest/4323/dag")
        assert r.json()["code"] == 404
    finally:
        runner._runs.pop(4323, None)
