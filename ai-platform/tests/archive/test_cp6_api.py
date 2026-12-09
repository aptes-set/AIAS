"""CP-6 新增 API 路由测试（TestClient，不访问目标）。"""
import pytest

from fastapi.testclient import TestClient

from app.main import app

ORDER_SIGNAL = """
POST https://t.example/api/order/create
POST https://t.example/api/order/pay
POST https://t.example/api/order/ship
POST https://t.example/api/order/complete
POST https://t.example/api/order/cancel
POST https://t.example/api/order/refund
"""


@pytest.fixture
def client():
    return TestClient(app)


def test_business_analyze_endpoint(client):
    r = client.post("/api/v1/agent/users/1/pentest/business/analyze",
                    json={"signal": ORDER_SIGNAL, "entity": "order"})
    body = r.json()
    assert body["code"] == 200
    data = body["data"]
    assert data["entity"] == "order"
    assert data["state_space"]["illegal_jumps"]
    assert data["tdg"]["topo"]
    assert data["summary"]["total"] >= 3


def test_business_plan_endpoint(client):
    r = client.post("/api/v1/agent/users/1/pentest/plan",
                    json={"signal": ORDER_SIGNAL, "family": "business", "maxBranches": 2})
    data = r.json()["data"]
    assert data["family"] == "business"
    assert data["count"] == 2
    assert data["branches"][0]["judge"]["kind"] in (
        "state_skip", "duplicate", "amount_mismatch")
    assert data["branches"][0]["steps"]


def test_business_plan_autodetect(client):
    r = client.post("/api/v1/agent/users/1/pentest/plan",
                    json={"signal": ORDER_SIGNAL, "maxBranches": 1})
    data = r.json()["data"]
    assert data["family"] == "business"


def test_business_plan_no_apis(client):
    r = client.post("/api/v1/agent/users/1/pentest/plan",
                    json={"signal": "订单状态流转", "family": "business"})
    data = r.json()["data"]
    assert data["ok"] is False
    assert data["count"] == 0


def test_business_analyze_custom_model(client):
    model = {
        "entity": "ticket",
        "states": ["open", "closed"],
        "initial": "open",
        "terminal": ["closed"],
        "transitions": [
            {"action": "close", "from": "open", "to": "closed",
             "api": "https://t.example/api/ticket/close", "method": "POST"},
        ],
        "rules": [{"rule_id": "ticket-idempotent", "kind": "idempotency",
                   "description": "重复关闭只生效一次"}],
    }
    r = client.post("/api/v1/agent/users/1/pentest/business/analyze",
                    json={"signal": "POST https://t.example/api/ticket/close", "model": model})
    data = r.json()["data"]
    assert data["entity"] == "ticket"
    assert len(data["tdg"]["nodes"]) == 1
    assert data["tdg"]["nodes"][0]["action"] == "close"
