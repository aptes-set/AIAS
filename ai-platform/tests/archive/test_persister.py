# P10 归档（2026-12-09）：本文件断言的是已删除的旧栈 app.agents.dag / persister。
# 对应能力现由 DAG 持久化改为 backend 节点存储；本目录被 tests/conftest.py 的 collect_ignore 排除收集，保留断言原文以备追溯。
"""
DagPersister 单测（6.0 阶段 0 · 0.2b）

用 httpx.MockTransport 模拟 backend，不依赖真实容器。
"""
from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from app.agents.dag import Dag, Node
from app.agents.persister import (
    ConflictError,
    DagPersister,
)


def _envelope(code: int, data: Any = None, msg: str = "success") -> dict:
    return {"code": code, "message": msg, "data": data}


def _persister_with(handler, task_id: int = 42, user_id: int = 1) -> DagPersister:
    p = DagPersister(
        task_id=task_id,
        user_id=user_id,
        backend_url="http://mock",
        internal_token="t",
    )
    p._client = httpx.AsyncClient(
        base_url="http://mock",
        headers={
            "X-User-Id": str(user_id),
            "X-Internal-Token": "t",
            "Content-Type": "application/json",
        },
        transport=httpx.MockTransport(handler),
    )
    return p


@pytest.mark.asyncio
async def test_create_node_idempotent():
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(
            200,
            json=_envelope(200, {
                "id": 1, "taskId": 42, "nodeType": "fact", "nodeId": "n1",
                "parentIds": [], "content": "x", "factType": "generic",
                "status": "pending", "attempts": 0, "maxAttempts": 20, "version": 0,
            }),
        )

    p = _persister_with(handler)
    try:
        node = Node(node_id="n1", node_type="fact", content="x")
        r1 = await p.create_node(node)
        r2 = await p.create_node(node)
        assert r1["nodeId"] == "n1"
        assert r2["nodeId"] == "n1"
        assert len(calls) == 2
        body = json.loads(calls[0].content)
        assert body["factType"] == "generic"
    finally:
        await p._client.aclose()


@pytest.mark.asyncio
async def test_claim_success():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/claim"):
            return httpx.Response(200, json=_envelope(200, {
                "claimed": True,
                "state": {"nodeId": "n1", "status": "verifying", "attempts": 1, "version": 1},
                "reason": None,
            }))
        return httpx.Response(404, json=_envelope(404, None, "not found"))

    p = _persister_with(handler)
    try:
        r = await p.claim("n1")
        assert r.claimed is True
        assert r.node is not None
        assert r.node["status"] == "verifying"
        assert r.reason is None
    finally:
        await p._client.aclose()


@pytest.mark.asyncio
async def test_claim_rejected():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_envelope(200, {
            "claimed": False, "state": None, "reason": "STATUS_NOT_PENDING:verifying",
        }))

    p = _persister_with(handler)
    try:
        r = await p.claim("n1")
        assert r.claimed is False
        assert r.reason.startswith("STATUS_NOT_PENDING")
    finally:
        await p._client.aclose()


@pytest.mark.asyncio
async def test_patch_conflict():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(409, json=_envelope(409, None, "版本冲突"))

    p = _persister_with(handler)
    try:
        with pytest.raises(ConflictError):
            await p.patch("n1", expected_version=0, status="confirmed")
    finally:
        await p._client.aclose()


@pytest.mark.asyncio
async def test_patch_field_mapping():
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json=_envelope(200, {
            "nodeId": "n1", "status": "confirmed", "version": 2,
        }))

    p = _persister_with(handler)
    try:
        await p.patch(
            "n1",
            expected_version=1,
            status="confirmed",
            evidence_ids=["e1", "e2"],
            verification_plan={"method": "send"},
            confidence=0.9,
        )
        body = seen[0]
        assert body["expectedVersion"] == 1
        assert body["status"] == "confirmed"
        assert body["evidenceIds"] == ["e1", "e2"]
        assert body["verificationPlan"] == {"method": "send"}
        assert body["confidence"] == 0.9
    finally:
        await p._client.aclose()


@pytest.mark.asyncio
async def test_patch_rejects_unknown_field():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_envelope(200, {}))

    p = _persister_with(handler)
    try:
        with pytest.raises(ValueError, match="不支持字段"):
            await p.patch("n1", expected_version=0, bogus_field="x")
    finally:
        await p._client.aclose()


@pytest.mark.asyncio
async def test_next_claimable_none():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_envelope(200, None))

    p = _persister_with(handler)
    try:
        r = await p.next_claimable()
        assert r is None
    finally:
        await p._client.aclose()


@pytest.mark.asyncio
async def test_sync_dag_idempotent():
    created: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "GET" and path.endswith("/n1"):
            return httpx.Response(200, json=_envelope(200, {"nodeId": "n1", "version": 0}))
        if request.method == "GET" and path.endswith("/n2"):
            return httpx.Response(404, json=_envelope(404, None, "not found"))
        if request.method == "POST":
            body = json.loads(request.content)
            created.append(body["nodeId"])
            return httpx.Response(200, json=_envelope(200, {"nodeId": body["nodeId"]}))
        return httpx.Response(404)

    p = _persister_with(handler)
    try:
        dag = Dag(task_id="42")
        dag.add(Node(node_id="n1", node_type="fact", content="x"))
        dag.add(Node(node_id="n2", node_type="intent", content="y"))
        result = await p.sync_dag(dag)
        assert result == ["n2"]
        assert created == ["n2"]
    finally:
        await p._client.aclose()


@pytest.mark.asyncio
async def test_missing_token_raises(monkeypatch):
    # 清掉环境变量，验证「显式传空 + 环境变量也没有」时才抛错
    monkeypatch.delenv("INTERNAL_API_TOKEN", raising=False)
    with pytest.raises(ValueError, match="INTERNAL_API_TOKEN"):
        DagPersister(task_id=1, user_id=1, backend_url="http://x", internal_token="")