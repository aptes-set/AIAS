"""P1-2 / P1-3 契约测试：Finding 写 task_finding、tree_update 真落库。

背景（docs/00-DEFECTS.md）：
- 旧实现把 UUID 任务号截断成 int 写旧表 finding（新 UI 读 task_finding → 看不到）；
- tree_update 是 no-op，原样回显 {"ok": True}，模型以为树更新了。

这里用 httpx.MockTransport 模拟 backend，断言：
1) finding_create 打到 /api/internal/v1/tasks/{uuid}/tree/finding，任务号不被截断；
2) confirmed 带 evidence；backend 4xx 时返回 error（不许伪装成功）；
3) tree_update 分别调用 target / hypothesis / hypothesis/{id}，并回读真实树摘要；
4) tree_update 遇到不允许的状态（verified）或 backend 失败时 ok=False 且带 errors。
"""
from __future__ import annotations

import asyncio
import json
import uuid

import httpx
import pytest

from app.agent.executor import _dispatch_finding_create, _dispatch_tree_update


_REAL_ASYNC_CLIENT = httpx.AsyncClient


def _install_mock(monkeypatch, handler):
    """让 executor 内部 new 出来的 httpx.AsyncClient 走 MockTransport。"""

    def factory(*args, **kwargs):
        kwargs.pop("transport", None)
        return _REAL_ASYNC_CLIENT(*args, transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", factory)


def _json_body(request: httpx.Request):
    raw = request.read()
    return json.loads(raw.decode("utf-8")) if raw else {}


# ---------------------------------------------------------------- finding_create


def test_finding_create_posts_to_task_finding_endpoint(monkeypatch):
    task_id = str(uuid.uuid4())
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["path"] = request.url.path
        seen["body"] = _json_body(request)
        seen["token"] = request.headers.get("X-Internal-Token")
        return httpx.Response(200, json={"code": 200, "data": {
            "id": "f-1", "task_id": task_id, "status": "confirmed",
            "evidence_ids": ["ev-1"],
        }})

    _install_mock(monkeypatch, handler)

    result = asyncio.run(_dispatch_finding_create(
        {"title": "IDOR", "vulnType": "idor", "severity": "high",
         "evidenceIds": ["ev-1"]},
        user_id=7, task_id=task_id,
    ))

    assert seen["method"] == "POST"
    assert seen["path"] == f"/api/internal/v1/tasks/{task_id}/tree/finding", seen["path"]
    # W1: high-risk confirmed without a server-registered independent proof must
    # fail closed. This test's verified evidence id alone is now critic_only.
    assert seen["body"]["status"] == "candidate"
    assert seen["body"]["verification_level"] == "critic_only"
    assert seen["body"]["evidence_ids"] == ["ev-1"]
    assert result["ok"] is True and result["finding_id"] == "f-1"


def test_finding_create_without_evidence_is_candidate(monkeypatch):
    task_id = str(uuid.uuid4())
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = _json_body(request)
        return httpx.Response(200, json={"code": 200, "data": {"id": "f-2", "status": "candidate"}})

    _install_mock(monkeypatch, handler)
    result = asyncio.run(_dispatch_finding_create(
        {"title": "info leak", "vulnType": "info", "severity": "low"},
        user_id=7, task_id=task_id,
    ))

    assert seen["body"]["status"] == "candidate"
    assert seen["body"]["evidence_ids"] == []
    assert result["ok"] is True


def test_finding_create_business_error_code_is_surfaced(monkeypatch):
    """backend 用 HTTP 200 + code 40002 表达“无证据不能确认”，执行器不能伪装成功。"""
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"code": 40002, "message": "confirmed finding 必须有 evidence"})

    _install_mock(monkeypatch, handler)
    bad = asyncio.run(_dispatch_finding_create(
        {"title": "x", "vulnType": "x", "severity": "low"}, user_id=7, task_id=str(uuid.uuid4())))
    assert "error" in bad and "40002" in bad["error"]
    assert "ok" not in bad


def test_finding_create_http_error_is_surfaced(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="boom")

    _install_mock(monkeypatch, handler)
    bad = asyncio.run(_dispatch_finding_create(
        {"title": "x", "vulnType": "x", "severity": "low"}, user_id=7, task_id=str(uuid.uuid4())))
    assert "error" in bad and "500" in bad["error"]


def test_finding_create_requires_task_context():
    result = asyncio.run(_dispatch_finding_create({"title": "x"}, user_id=1, task_id=""))
    assert "error" in result


# ---------------------------------------------------------------- tree_update


def test_tree_update_persists_target_and_hypotheses(monkeypatch):
    task_id = str(uuid.uuid4())
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = _json_body(request)
        calls.append((request.method, request.url.path, body))
        if request.url.path.endswith("/tree/target"):
            return httpx.Response(200, json={"code": 200, "data": {"target": body}})
        if request.url.path.endswith("/tree/hypothesis"):
            return httpx.Response(200, json={"code": 200, "data": {"id": "h-new"}})
        if "/tree/hypothesis/" in request.url.path:
            return httpx.Response(200, json={"code": 200, "data": {"id": "h-1", "status": body.get("status")}})
        if request.url.path.endswith("/tree"):
            return httpx.Response(200, json={"code": 200, "data": {
                "version": 3,
                "hypotheses": [
                    {"id": "h-1", "status": "exhausted"},
                    {"id": "h-new", "status": "open"},
                ],
            }})
        return httpx.Response(404, json={"code": 40400})

    _install_mock(monkeypatch, handler)

    result = asyncio.run(_dispatch_tree_update({
        "target": {"base_url": "http://lab", "tech": ["vue"]},
        "hypotheses": [
            {"id": "h-1", "status": "exhausted"},
            {"claim": "上传点存在解析绕过", "dimension": "web", "confidence": 0.6},
        ],
        "evidence_ids": ["ev-9"],
    }, user_id=7, task_id=task_id))

    paths = [(c[0], c[1]) for c in calls]
    assert ("POST", f"/api/internal/v1/tasks/{task_id}/tree/target") in paths
    assert ("PATCH", f"/api/internal/v1/tasks/{task_id}/tree/hypothesis/h-1") in paths
    assert ("POST", f"/api/internal/v1/tasks/{task_id}/tree/hypothesis") in paths
    assert ("GET", f"/api/internal/v1/tasks/{task_id}/tree") in paths

    patch_call = next(c for c in calls if c[0] == "PATCH")
    assert patch_call[2]["status"] == "exhausted"
    assert patch_call[2]["evidence_ids"] == ["ev-9"]

    assert result["ok"] is True
    assert result["persisted"] is True
    assert result["applied"]["target"] is True
    assert result["applied"]["updated"] == ["h-1"]
    assert result["applied"]["created"] == ["h-new"]
    assert result["tree"]["version"] == 3
    assert result["tree"]["hypotheses"] == 2


def test_tree_update_rejects_verified_without_gate(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/tree"):
            return httpx.Response(200, json={"code": 200, "data": {"hypotheses": []}})
        return httpx.Response(200, json={"code": 200, "data": {}})

    _install_mock(monkeypatch, handler)
    result = asyncio.run(_dispatch_tree_update({
        "hypotheses": [{"id": "h-1", "status": "verified"}],
    }, user_id=1, task_id=str(uuid.uuid4())))

    assert result["ok"] is False
    assert any("verified" in err for err in result["errors"])


def test_tree_update_surfaces_backend_error(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/tree/target"):
            return httpx.Response(200, json={"code": 40002, "message": "bad target"})
        return httpx.Response(200, json={"code": 200, "data": {"hypotheses": []}})

    _install_mock(monkeypatch, handler)
    result = asyncio.run(_dispatch_tree_update(
        {"target": {"base_url": "http://x"}}, user_id=1, task_id=str(uuid.uuid4())))

    assert result["ok"] is False
    assert result["applied"]["target"] is False
    assert any("40002" in err for err in result["errors"])


def test_tree_update_requires_task_context():
    result = asyncio.run(_dispatch_tree_update({"target": {}}, user_id=1, task_id=""))
    assert "error" in result
