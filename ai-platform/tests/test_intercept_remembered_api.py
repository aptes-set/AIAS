"""B5-02 regression suite: remember/forget patterns HTTP."""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.intercept.intercept_gate import InterceptGate
from app.kernel.policy import set_intercept_gate
from app.routers import intercept_gate_api


def _gate_with_approved():
    gate = InterceptGate(task_id="t1", clock=lambda: 1000.0)
    out = gate.before_call("http_request",
                           {"method": "DELETE", "url": "http://lab.local/api/users/7"})
    assert out.suspended is True
    gate.decide(out.request_id, "approve", "alice", reason="ok")
    return gate, out.request_id


def test_remember_list_forget_http():
    gate, rid = _gate_with_approved()
    set_intercept_gate(gate)
    app = FastAPI()
    app.include_router(intercept_gate_api.router)
    client = TestClient(app)
    try:
        empty = client.get("/api/v1/intercept/remembered", params={"task_id": "t1"})
        assert empty.status_code == 200 and empty.json()["count"] == 0
        remembered = client.post("/api/v1/intercept/remembered",
                                 json={"request_id": rid, "actor": "alice",
                                       "reason": "同类 URL 不再问"})
        assert remembered.status_code == 200, remembered.text
        pattern = remembered.json()["pattern"]
        assert pattern and remembered.json()["remembered"] is True
        listed = client.get("/api/v1/intercept/remembered", params={"task_id": "t1"})
        assert pattern in listed.json()["patterns"]
        assert gate.remembered_patterns("t1") == [pattern]

        # 记忆生效：同 pattern 的下一请求不再挂起
        out2 = gate.before_call("http_request",
                                {"method": "DELETE", "url": "http://lab.local/api/users/8"})
        assert out2.allowed is True
        assert gate.is_remembered("http_request",
                                  {"method": "DELETE", "url": "http://lab.local/api/users/9"})

        forgot = client.post("/api/v1/intercept/remembered/forget",
                             json={"pattern": pattern, "actor": "alice", "reason": "撤销"})
        assert forgot.status_code == 200 and forgot.json()["forgotten"] is True
        again = client.post("/api/v1/intercept/remembered/forget",
                            json={"pattern": pattern, "actor": "alice"})
        assert again.status_code == 200 and again.json()["forgotten"] is False
    finally:
        set_intercept_gate(None)


def test_remember_errors():
    gate = InterceptGate(task_id="t1", clock=lambda: 1000.0)
    out = gate.before_call("http_request",
                           {"method": "DELETE", "url": "http://lab.local/x"})
    set_intercept_gate(gate)
    app = FastAPI()
    app.include_router(intercept_gate_api.router)
    client = TestClient(app)
    try:
        # 未批准的请求不能 remember（400）
        bad = client.post("/api/v1/intercept/remembered",
                          json={"request_id": out.request_id, "actor": "alice"})
        assert bad.status_code == 400
        missing = client.post("/api/v1/intercept/remembered",
                              json={"request_id": "missing", "actor": "alice"})
        assert missing.status_code == 404
    finally:
        set_intercept_gate(None)
