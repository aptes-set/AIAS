"""A4-03 regression suite: human-in-loop approval HTTP."""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.intercept.intercept_gate import InterceptGate
from app.kernel.policy import set_intercept_gate
from app.routers import approval_api

BASE = 1000.0


def _gate():
    gate = InterceptGate(task_id="t1", clock=lambda: BASE, timeout_seconds=60)
    out = gate.before_call("http_request",
                           {"method": "DELETE", "url": "http://lab.local/api/users/7"})
    assert out.suspended is True
    return gate, out.request_id


def test_pending_detail_decide_approve_and_modify():
    gate, rid = _gate()
    set_intercept_gate(gate)
    app = FastAPI()
    app.include_router(approval_api.router)
    client = TestClient(app)
    try:
        pending = client.get("/api/v1/approvals", params={"task_id": "t1"})
        assert pending.status_code == 200, pending.text
        rows = pending.json()["requests"]
        assert [row["id"] for row in rows] == [rid]
        assert gate.pending_requests("t1")

        detail = client.get(f"/api/v1/approvals/{rid}")
        assert detail.status_code == 200 and detail.json()["state"] == "pending"
        assert client.get("/api/v1/approvals/missing").status_code == 404

        decided = client.post(f"/api/v1/approvals/{rid}/decide",
                              json={"action": "approve", "actor": "alice",
                                    "reason": "ok"})
        assert decided.status_code == 200, decided.text
        assert decided.json()["request"]["state"] == "approved"
        assert decided.json()["outcome"]["allowed"] is True
        again = client.post(f"/api/v1/approvals/{rid}/decide",
                            json={"action": "reject", "actor": "alice"})
        assert again.status_code == 409
    finally:
        set_intercept_gate(None)


def test_modify_decision_and_timeout_sweep():
    gate, rid = _gate()
    set_intercept_gate(gate)
    app = FastAPI()
    app.include_router(approval_api.router)
    client = TestClient(app)
    try:
        modified = client.post(
            f"/api/v1/approvals/{rid}/decide",
            json={"action": "modify", "actor": "bob",
                  "modified_args": {"method": "GET", "url": "http://lab.local/api/users/7"},
                  "reason": "降级为只读"})
        assert modified.status_code == 200
        assert modified.json()["request"]["state"] == "approved"
        assert modified.json()["outcome"]["args"]["method"] == "GET"

        # 新的挂起请求在时钟推进后 sweep 成拒绝
        gate._clock = lambda: BASE + 120  # noqa: SLF001 - 测试推进注入时钟
        out = gate.before_call("http_request",
                               {"method": "DELETE", "url": "http://lab.local/api/users/8"},
                               now=BASE)
        rid2 = out.request_id
        swept = client.post("/api/v1/approvals/timeout-sweep")
        assert swept.status_code == 200 and swept.json()["count"] >= 1
        assert gate.get(rid2).state == "rejected"
    finally:
        set_intercept_gate(None)
