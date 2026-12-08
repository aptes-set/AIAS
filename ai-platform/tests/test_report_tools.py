"""P5 报告工具测试：``report_finalize`` / ``poc_create``（httpx.MockTransport 打桩 backend）。

断言点：
- 已知 markdown 时不打 backend 读接口，直接 POST 报告；
- 缺 markdown 时先读 tree/attempts/evidence/findings…，再合成九段 markdown 落库；
- 幂等路径：同一任务连续两次 finalize 打到同一路径、payload 等价、返回同一 report_id；
- 取不到的端点（此处 attempts 返回 500）退化成 fetch_errors，不影响出报告；
- backend 业务错误码 / 网络异常都只返回 ``{"error": ...}``，handler 不外抛；
- poc_create payload 字段与契约 §1 列名一致。
"""
from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from app.agent import report_tools

BASE = "http://backend.test"
TASK_ID = "task-1"

TASK_VIEW = {
    "taskId": TASK_ID,
    "target": "http://lab.local:18100",
    "mode": "continuous",
    "state": "stopped",
    "scope": {"hosts": ["lab.local"], "tool_locks": ["http_request"]},
    "authorizationRef": "ENG-2026-001",
}
CONTEXT = {"budget": {"steps": 2000, "tokens": 8000000}, "steps": 7, "seconds": 90,
           "tokens": 5000}
TREE = {
    "target": {"base_url": "http://lab.local:18100"},
    "hypotheses": [{"id": "h-1", "claim": "introspection 开启", "dimension": "business",
                    "status": "verified", "confidence": 0.9, "evidence_ids": ["ev-1"]}],
    "attempts": [{"id": "a-1", "tool": "http_request", "status": "success",
                  "hypothesis_id": "h-1", "created_at": "2026-12-09T03:00:00"}],
    "edges": [{"from": "h-1", "to": "h-1", "type": "pivot", "status": "candidate",
               "confidence": 0.5}],
}
EVIDENCE = [{"id": "ev-1", "type": "http_exchange", "source": "POST /graphql",
             "summary": "introspection 返回 200", "payload": {"status": 200}}]
FINDINGS = [{"id": "f-1", "title": "GraphQL introspection 开放", "severity": "medium",
             "status": "confirmed", "evidence_ids": ["ev-1"], "poc_id": "p-1"}]
POCS = [{"id": "p-1", "finding_id": "f-1", "name": "introspection",
         "request_raw": "POST /graphql HTTP/1.1", "response_raw": "HTTP/1.1 200 OK",
         "reproduce_steps": ["1) 发 introspection"], "expected_result": "返回 types",
         "evidence_ids": ["ev-1"], "confidence": "high", "verified": 1}]


class FakeBackend:
    """记录所有请求，按路径返回契约形状的 ``{code,message,data}``。"""

    def __init__(self, *, attempts_status: int = 200, report_body: dict | None = None,
                 raise_on: str | None = None):
        self.requests: list[httpx.Request] = []
        self.bodies: list[dict] = []
        self.attempts_status = attempts_status
        self.report_body = report_body
        self.raise_on = raise_on

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if self.raise_on and self.raise_on in path:
            raise httpx.ConnectError("boom", request=request)
        if request.method == "POST" and path.endswith("/report") and "/internal/v1/tasks/" in path:
            payload = json.loads(request.content.decode() or "{}")
            self.bodies.append(payload)
            if self.report_body is not None:
                return httpx.Response(200, json=self.report_body)
            return httpx.Response(200, json={"code": 200, "message": "ok",
                                             "data": {"id": "rep-1",
                                                      "kind": payload.get("kind", "final")}})
        if request.method == "POST" and path.endswith("/pocs"):
            self.bodies.append(json.loads(request.content.decode() or "{}"))
            return httpx.Response(200, json={"code": 200, "message": "ok",
                                             "data": {"id": "poc-1", "finding_id": "f-1",
                                                      "confidence": "high"}})
        if path.endswith("/attempts"):
            if self.attempts_status >= 400:
                return httpx.Response(self.attempts_status, text="kaboom")
            return httpx.Response(200, json={"code": 200, "data": []})
        mapping = {
            f"/api/internal/v1/tasks/{TASK_ID}": TASK_VIEW,
            f"/api/internal/v1/tasks/{TASK_ID}/context": CONTEXT,
            f"/api/internal/v1/tasks/{TASK_ID}/tree": TREE,
            f"/api/internal/v1/tasks/{TASK_ID}/evidence": EVIDENCE,
            f"/api/internal/v1/tasks/{TASK_ID}/findings": FINDINGS,
            f"/api/internal/v1/tasks/{TASK_ID}/pocs": POCS,
            f"/api/internal/v1/tasks/{TASK_ID}/claims": [],
            f"/api/internal/v1/tasks/{TASK_ID}/experiments": [],
        }
        if path in mapping:
            return httpx.Response(200, json={"code": 200, "message": "ok", "data": mapping[path]})
        return httpx.Response(404, json={"code": 40400, "message": "not found"})


@pytest.fixture()
def backend(monkeypatch):
    fake = FakeBackend()

    def _install(**kwargs) -> FakeBackend:
        instance = FakeBackend(**kwargs) if kwargs else fake
        monkeypatch.setenv("BACKEND_URL", BASE)
        monkeypatch.setenv("INTERNAL_API_TOKEN", "test-token")
        monkeypatch.setattr(report_tools, "TRANSPORT", httpx.MockTransport(instance.handler))
        return instance

    fake.install = _install  # type: ignore[attr-defined]
    return fake


def _run(coro):
    return asyncio.run(coro)


def test_schemas_and_handlers_are_exported():
    names = {schema["function"]["name"] for schema in report_tools.REPORT_TOOL_SCHEMAS}
    assert names == {"report_finalize", "poc_create"}
    assert set(report_tools.REPORT_HANDLERS) == names
    assert report_tools.REPORT_TOOL_EXTRA == ("user_id", "task_id")
    for schema in report_tools.REPORT_TOOL_SCHEMAS:
        assert schema["type"] == "function"
        assert schema["function"]["parameters"]["type"] == "object"


def test_report_finalize_posts_given_markdown_without_fetching(backend):
    fake = backend.install()
    result = _run(report_tools.report_finalize(
        {"markdown": "# 已知报告", "five_lens": {"dataflow": {"verdict": "ok"}},
         "reason": "手写出报告", "kind": "final"},
        user_id=7, task_id=TASK_ID))

    assert result["ok"] is True
    assert result["report_id"] == "rep-1"
    assert result["kind"] == "final"
    assert result["sections"] == []
    assert [request.method for request in fake.requests] == ["POST"]
    assert fake.requests[0].url.path == f"/api/internal/v1/tasks/{TASK_ID}/report"
    assert fake.requests[0].headers["x-internal-token"] == "test-token"
    assert fake.bodies[0] == {
        "kind": "final",
        "markdown": "# 已知报告",
        "five_lens": {"dataflow": {"verdict": "ok"}},
        "reason": "手写出报告",
    }


def test_report_finalize_composes_from_task_data(backend):
    fake = backend.install()
    result = _run(report_tools.report_finalize(
        {"reason": "预算耗尽", "kind": "incomplete"}, user_id=1, task_id=TASK_ID))

    assert result["ok"] is True
    assert result["report_id"] == "rep-1"
    assert result["kind"] == "incomplete"
    assert len(result["sections"]) == 9
    assert result["sections"][0] == {"key": "executive_summary", "title": "一、执行摘要",
                                     "order": 1}

    fetched = {request.url.path for request in fake.requests if request.method == "GET"}
    assert f"/api/internal/v1/tasks/{TASK_ID}/tree" in fetched
    assert f"/api/internal/v1/tasks/{TASK_ID}/evidence" in fetched

    body = fake.bodies[0]
    assert body["kind"] == "incomplete"
    assert body["reason"] == "预算耗尽"
    assert "## 一、执行摘要" in body["markdown"]
    assert "## 九、结论与后续动作" in body["markdown"]
    assert "http://lab.local:18100" in body["markdown"]  # TaskView.target 已映射成 target_url
    assert "GraphQL introspection 开放" in body["markdown"]
    assert set(body["five_lens"]) == {"attack_surface", "dataflow", "code_audit",
                                      "business", "evidence_chain"}


def test_report_finalize_is_idempotent_on_repeat(backend):
    fake = backend.install()
    first = _run(report_tools.report_finalize({}, task_id=TASK_ID))
    second = _run(report_tools.report_finalize({}, task_id=TASK_ID))

    assert first["report_id"] == second["report_id"] == "rep-1"
    posts = [request for request in fake.requests
             if request.method == "POST" and request.url.path.endswith("/report")]
    assert len(posts) == 2
    assert {request.url.path for request in posts} == {
        f"/api/internal/v1/tasks/{TASK_ID}/report"}
    assert fake.bodies[0] == fake.bodies[1], "幂等路径：重复 finalize 的 payload 必须一致"


def test_report_finalize_degrades_when_optional_endpoint_fails(backend):
    fake = backend.install(attempts_status=500)
    result = _run(report_tools.report_finalize({}, task_id=TASK_ID))

    assert result["ok"] is True
    assert "attempts" in result["fetch_errors"]
    markdown = fake.bodies[0]["markdown"]
    # attempts 端点挂了，但 tree 里还有 attempts，报告仍要给证据链（或明确 insufficient_data）
    assert "## 七、证据链附录" in markdown


def test_report_finalize_returns_error_on_business_code(backend):
    fake = backend.install(report_body={"code": 40002, "message": "POC_REQUIRED"})
    result = _run(report_tools.report_finalize(
        {"markdown": "# x", "five_lens": {}, "kind": "final"}, task_id=TASK_ID))
    assert "error" in result
    assert "40002" in result["error"]
    assert len(fake.bodies) == 1


def test_report_finalize_requires_task_id(backend):
    fake = backend.install()
    result = _run(report_tools.report_finalize({"markdown": "# x"}))
    assert "error" in result
    assert fake.requests == []


def test_report_finalize_never_raises_on_network_error(backend):
    backend.install(raise_on="/api/internal/v1/tasks/")
    result = _run(report_tools.report_finalize({}, task_id=TASK_ID))
    assert "error" in result


def test_poc_create_payload_matches_contract_columns(backend):
    fake = backend.install()
    result = _run(report_tools.poc_create({
        "finding_id": "f-1",
        "name": "graphql introspection",
        "request": "POST /graphql HTTP/1.1\nHost: lab.local",
        "response": "HTTP/1.1 200 OK",
        "reproduce_steps": ["1) 取 token", "2) 发 introspection 查询"],
        "expected": "返回 __schema.types 非空",
        "evidence_ids": ["ev-1", "ev-2"],
        "confidence": "high",
    }, user_id=3, task_id=TASK_ID))

    assert result["ok"] is True
    assert result["poc_id"] == "poc-1"
    assert result["finding_id"] == "f-1"
    assert result["confidence"] == "high"
    assert result["evidence_ids"] == ["ev-1", "ev-2"]

    assert fake.requests[0].url.path == f"/api/internal/v1/tasks/{TASK_ID}/pocs"
    body = fake.bodies[0]
    assert set(body) == {"task_id", "finding_id", "name", "request_raw", "response_raw",
                         "reproduce_steps", "expected_result", "evidence_ids", "confidence"}
    assert body["request_raw"].startswith("POST /graphql")
    assert body["reproduce_steps"] == "取 token\n发 introspection 查询"
    assert body["expected_result"] == "返回 __schema.types 非空"
    assert body["confidence"] == "high"
    assert body["task_id"] == TASK_ID


def test_poc_create_passes_verified_only_when_explicitly_given(backend):
    fake = backend.install()
    _run(report_tools.poc_create({"name": "n", "request": "GET /"}, task_id=TASK_ID))
    assert "verified" not in fake.bodies[0], "不得默认冒充已验证"

    _run(report_tools.poc_create({"name": "n", "request": "GET /", "verified": True},
                                 task_id=TASK_ID))
    assert fake.bodies[1]["verified"] is True


def test_poc_create_requires_request_field(backend):
    fake = backend.install()
    result = _run(report_tools.poc_create({"name": "空 PoC"}, task_id=TASK_ID))
    assert "error" in result
    assert "request" in result["error"]
    assert fake.requests == []


def test_poc_create_requires_task_id(backend):
    fake = backend.install()
    result = _run(report_tools.poc_create({"name": "x", "request": "GET /"}))
    assert "error" in result
    assert fake.requests == []
