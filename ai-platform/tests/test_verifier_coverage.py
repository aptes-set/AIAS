"""W1：结论型工具服务端 EvidenceGroup 生产器 + 翻转目标响应负向对照。

覆盖 authz_compare 的 identities / sessions 两条路径与第二个结论工具 jwt_inspect。
全部走真实 ``invoke_tool`` / 真实验证器 / 真实 EvidenceGroup 校验 / 真实只读
observer；只 mock 外部 HTTP 目标与 backend HTTP 边界。
"""
from __future__ import annotations

import asyncio
import base64
import json

import httpx
import pytest

from services.evidence_schema import EvidenceGroup, evaluate_group

from app.agent import authz_tools
from app.kernel import InvocationContext, invoke_tool
from app.runtime import authz_compare as engine
from app.runtime.verification_gate import verify_finding_claim
from app.runtime.verification_store import VerificationStore

_REAL_ASYNC_CLIENT = httpx.AsyncClient


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _jwt(header: dict, payload: dict, signature: str = "") -> str:
    return ".".join([
        _b64url(json.dumps(header, separators=(",", ":")).encode("utf-8")),
        _b64url(json.dumps(payload, separators=(",", ":")).encode("utf-8")),
        signature,
    ])


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("AIAS_VERIFICATION_DB", str(tmp_path / "verifications.sqlite3"))
    yield


def _backend(monkeypatch):
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.read().decode("utf-8") or "{}")
        seen.append({"path": request.url.path, "body": body})
        if request.url.path.endswith("/tree/verification"):
            return httpx.Response(200, json={"code": 200, "data": body.get("record", body)})
        return httpx.Response(200, json={"code": 200, "data": {
            "id": "f-cover-1", "title": body.get("title"), "status": body.get("status"),
            "verification_level": body.get("verification_level"),
            "verification_verdict": body.get("verification_verdict"),
            "verification_evidence_ref": body.get("verification_ref"),
            "evidence_ids": body.get("evidence_ids", []),
        }})

    def factory(*args, **kwargs):
        transport = kwargs.pop("transport", None)
        if transport is not None:
            return _REAL_ASYNC_CLIENT(*args, transport=transport, **kwargs)
        return _REAL_ASYNC_CLIENT(*args, transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", factory)
    return seen


def _bypass_handler(counter: list[int] | None = None) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if counter is not None:
            counter.append(1)
        if request.headers.get("Cookie") == "s=alice":
            return httpx.Response(403, json={"error": "forbidden"})
        return httpx.Response(200, json={"user": "bob", "data": "secret-order"})
    return httpx.MockTransport(handler)


def _identical_handler(counter: list[int] | None = None) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if counter is not None:
            counter.append(1)
        return httpx.Response(200, json={"user": "nobody", "data": "public"})
    return httpx.MockTransport(handler)


def test_identities_authz_compare_emits_valid_group_and_verifies(monkeypatch):
    monkeypatch.setattr(authz_tools, "_TRANSPORT", _bypass_handler())
    task_id = "task-authz-identities"
    ctx = InvocationContext(user_id=1, task_id=task_id)
    out = asyncio.run(invoke_tool("authz_compare", {
        "url": "http://target.test/orders/7",
        "headers_a": {"Cookie": "s=alice"},
        "headers_b": {"Cookie": "s=bob"},
        "markers_b": ["bob"],
        "verdict": "confirmed",       # caller-supplied fake fields must not matter
        "confidence": 1.0,
    }, ctx))

    assert out["ok"] is True and out["verdict"] == "bypass"
    assert out.get("proof_id", "").startswith("prf_")
    group = EvidenceGroup.model_validate(out["evidence_group"])
    assert group.expected_delta.criteria[0].field == "authz.verdict"
    assert group.identity_pair is not None
    assert len(out["verification_observations"]) == 2
    assert all(item["params"]["proof_id"] == out["proof_id"]
               for item in out["verification_observations"])
    # 公开计划不泄露身份头（重放参数留在服务端证明表）。
    assert "alice" not in json.dumps(out["verification_observations"])
    assert "bob" not in json.dumps(out["verification_observations"])

    outcome = asyncio.run(verify_finding_claim(
        task_id=task_id, title="IDOR", claim="ignored", proof_id=out["proof_id"], user_id=1))
    assert outcome.verdict == "confirmed" and outcome.status == "confirmed"
    assert outcome.verification_level == "independent_verified"
    assert [call["tool"] for call in (outcome.result or {}).get("calls", [])] == [
        "authz_compare", "authz_compare"]
    assert all(call["ok"] for call in (outcome.result or {}).get("calls", []))
    assert outcome.record and outcome.record["read_only"] is True
    assert outcome.record["budget"] == 2 and outcome.record["budget_used"] == 2


def test_sessions_authz_compare_emits_valid_group_and_verifies(monkeypatch):
    task_id = "task-authz-sessions"

    class _Resolver:
        async def cookies_for(self, label: str) -> dict:
            return {label: "1"}

        async def headers_for(self, label: str) -> dict:
            return {"Authorization": f"Bearer {label}"}

    monkeypatch.setattr(authz_tools, "_session_resolver", lambda user_id: _Resolver())

    async def fake_fetch(client, *, role, url, method, cookies=None, headers=None, body=None):
        status = 403 if role == "A" else 200
        text = '{"error":"forbidden"}' if status == 403 else json.dumps(
            {"user": "bob", "data": "secret-order"})
        return engine.Probe(role=role, url=url, status=status,
                            length=len(text.encode("utf-8")),
                            sha256="sha256:" + __import__("hashlib").sha256(
                                text.encode("utf-8")).hexdigest(),
                            body=text)

    monkeypatch.setattr(engine, "_fetch", fake_fetch)
    ctx = InvocationContext(user_id=1, task_id=task_id)
    out = asyncio.run(invoke_tool("authz_compare", {
        "url": "http://target.test/orders/7", "session_a": "alice", "session_b": "bob",
    }, ctx))

    assert out["ok"] is True and out["mode"] == "sessions"
    assert out["verdict"] == "bypass"
    assert out.get("proof_id", "").startswith("prf_")
    EvidenceGroup.model_validate(out["evidence_group"])
    outcome = asyncio.run(verify_finding_claim(
        task_id=task_id, title="IDOR", claim="ignored", proof_id=out["proof_id"], user_id=1))
    assert outcome.verdict == "confirmed"
    assert outcome.verification_level == "independent_verified"
    assert [(call["tool"], call["phase"], call["ok"])
            for call in (outcome.result or {}).get("calls", [])] == [
        ("authz_compare", "baseline", True), ("authz_compare", "payload", True)]


def test_jwt_inspect_is_second_group_producer_and_verifies(monkeypatch):
    token = _jwt({"alg": "none", "typ": "JWT"}, {"sub": "admin", "role": "admin"})
    task_id = "task-jwt-proof"
    ctx = InvocationContext(user_id=1, task_id=task_id)
    out = asyncio.run(invoke_tool("jwt_inspect", {"token": token}, ctx))

    assert out["ok"] is True and out["verdict"] == "critical"
    assert out.get("proof_id", "").startswith("prf_")
    group = EvidenceGroup.model_validate(out["evidence_group"])
    assert group.expected_delta.criteria[0].field == "json.verdict"
    assert out["verification_observations"][1]["tool"] == "jwt_inspect"
    # 公开响应不暴露服务端重放用的基线 token，也不改变原 token 输出。
    assert out["header"]["alg"] == "none"

    outcome = asyncio.run(verify_finding_claim(
        task_id=task_id, title="JWT alg none", claim="ignored",
        proof_id=out["proof_id"], user_id=1))
    assert outcome.verdict == "confirmed"
    assert outcome.verification_level == "independent_verified"
    assert [call["phase"] for call in (outcome.result or {}).get("calls", [])] == [
        "baseline", "payload"]
    assert all(call["ok"] for call in (outcome.result or {}).get("calls", []))


def test_flipping_target_response_records_refutation_but_does_not_downgrade_ai_confirmed(monkeypatch):
    task_id = "task-flip-proof"
    calls: list[int] = []
    monkeypatch.setattr(authz_tools, "_TRANSPORT", _bypass_handler(calls))
    ctx = InvocationContext(user_id=1, task_id=task_id)
    out = asyncio.run(invoke_tool("authz_compare", {
        "url": "http://target.test/orders/7",
        "headers_a": {"Cookie": "s=alice"},
        "headers_b": {"Cookie": "s=bob"},
        "markers_b": ["bob"],
    }, ctx))
    assert out["verdict"] == "bypass" and out.get("proof_id")

    # Target response flips. The optional verifier replay must detect refuted,
    # but under AI-first its opinion is recorded on the side and never changes
    # the AI's explicit confirmed status.
    monkeypatch.setattr(authz_tools, "_TRANSPORT", _identical_handler(calls))
    before = len(calls)
    seen = _backend(monkeypatch)
    result = asyncio.run(invoke_tool("finding_create", {
        "title": "IDOR flip", "vulnType": "idor", "severity": "high",
        "status": "confirmed", "evidenceIds": ["ev-flip-1"],
        "verification_proof_id": out["proof_id"],
        "run_verifier": True,
    }, ctx))

    assert len(calls) > before, "optional verifier replay must run when explicitly asked"
    assert result["ok"] is True
    assert result["status"] == "confirmed"
    assert result["ai_verdict"] == "confirmed"
    assert result["optional_verifier"]["verdict"] == "refuted"
    assert result["optional_verifier"]["negative"]
    assert result["verification_level"] == "ai_confirmed"
    finding_posts = [item for item in seen if item["path"].endswith("/tree/finding")]
    assert finding_posts and finding_posts[-1]["body"]["status"] == "confirmed"
    assert finding_posts[-1]["body"]["verification_level"] == "ai_confirmed"
    record = VerificationStore().list_for_task(task_id)[0]
    assert record["verdict"] == "refuted"
    assert record["status"] == "candidate"
