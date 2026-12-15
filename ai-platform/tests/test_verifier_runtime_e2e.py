"""W1/M1.2 真实运行时确认路径：工具结果证明 → service 绑定 evidence id →
finding_create 不需要 verify=true/proof_id 自动运行真实 Verifier。

使用真实 ``ReasoningRuntime`` / ``Executor`` / kernel 策略与只读重放；
只替换外部目标 HTTP（MockTransport）、backend HTTP 和 LLM 决策桩。
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.agent import authz_tools  # noqa: E402
from app.runtime.executor import Executor  # noqa: E402
from app.runtime.reasoner import Reasoner  # noqa: E402
from app.runtime.service import ReasoningRuntime  # noqa: E402
from test_wiring_service import FakeClient, FakeLLM, FakeRouter  # noqa: E402

_REAL_ASYNC_CLIENT = httpx.AsyncClient


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("AIAS_VERIFICATION_DB", str(tmp_path / "verifications.sqlite3"))
    yield


def _authz_server() -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.headers.get("Cookie") == "s=alice":
            return httpx.Response(403, json={"error": "forbidden"})
        return httpx.Response(200, json={"user": "bob", "data": "secret-order"})
    return httpx.MockTransport(handler)


def _backend(monkeypatch):
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.read().decode("utf-8") or "{}")
        seen.append({"path": request.url.path, "body": body})
        if request.url.path.endswith("/tree/verification"):
            return httpx.Response(200, json={"code": 200, "data": body.get("record", body)})
        return httpx.Response(200, json={"code": 200, "data": {
            "id": "f-auto-1", "title": body.get("title"), "status": body.get("status"),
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


def test_tool_result_proof_is_bound_to_evidence_and_finding_confirms_automatically(monkeypatch):
    monkeypatch.setattr(authz_tools, "_TRANSPORT", _authz_server())
    seen = _backend(monkeypatch)
    task_id = "task-runtime-auto"
    client = FakeClient(task_id=task_id)
    runtime = ReasoningRuntime(
        reasoner=Reasoner(FakeLLM()),
        router=FakeRouter("authz_compare", "finding_create"),
        executor=Executor(user_id=1),
        client=client,
    )

    first = asyncio.run(runtime.step(
        task_id, tool_name="authz_compare", tool_args={
            "url": "http://target.test/orders/7",
            "headers_a": {"Cookie": "s=alice"},
            "headers_b": {"Cookie": "s=bob"},
            "markers_b": ["bob"],
        }, user_intent="verify object authorization"))
    observation = first["observation"]
    assert observation["ok"] is True
    assert observation["verification"]["proof_id"].startswith("prf_")
    evidence_id = observation["evidence_ids"][0]
    assert evidence_id in client.evidence[0]["id"] or evidence_id == client.evidence[0]["id"]

    # 调用方不再传 verify=true / proof_id / evidence_group；只引用真实 evidence id。
    second = asyncio.run(runtime.step(
        task_id, tool_name="finding_create", tool_args={
            "title": "IDOR on orders/7", "vulnType": "idor", "severity": "high",
            "status": "confirmed", "evidenceIds": [evidence_id],
        }, user_intent="confirm the verified proof"))
    result = second["observation"]
    assert result["ok"] is True
    assert result["data"]["status"] == "confirmed"
    assert result["verification"]["verification_level"] == "independent_verified"
    assert result["verification"]["verdict"] == "confirmed"
    assert result["verification"]["budget_used"] == 2

    finding_posts = [item for item in seen if item["path"].endswith("/tree/finding")]
    verification_posts = [item for item in seen if item["path"].endswith("/tree/verification")]
    assert len(finding_posts) == 1 and len(verification_posts) == 1
    assert finding_posts[0]["body"]["status"] == "confirmed"
    assert finding_posts[0]["body"]["verification_level"] == "independent_verified"
    assert finding_posts[0]["body"]["verification_ref"].startswith("obs_")
    assert verification_posts[0]["body"]["record"]["verdict"] == "confirmed"
    assert verification_posts[0]["body"]["record"]["read_only"] is True
