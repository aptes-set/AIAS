# P10 归档（2026-12-09）：本文件断言的是已删除的旧栈 app.agents.finding_persister。
# 对应能力现由 发现落库改由 backend findings API；本目录被 tests/conftest.py 的 collect_ignore 排除收集，保留断言原文以备追溯。
"""
FindingPersister 单测（6.0 阶段 0 · 0.3）

用 httpx.MockTransport 模拟 backend，不依赖容器。
"""
from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from app.agents.finding_persister import FindingPersister


def _envelope(code: int, data: Any = None, msg: str = "success") -> dict:
    return {"code": code, "message": msg, "data": data}


def _persister_with(handler, task_id: int = 42, user_id: int = 1) -> FindingPersister:
    p = FindingPersister(
        task_id=task_id, user_id=user_id,
        backend_url="http://mock", internal_token="t",
    )
    p._client = httpx.AsyncClient(
        base_url="http://mock",
        headers={"X-User-Id": str(user_id), "X-Internal-Token": "t",
                 "Content-Type": "application/json"},
        transport=httpx.MockTransport(handler),
    )
    return p


@pytest.mark.asyncio
async def test_create_payload_mapping():
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json=_envelope(200, {
            "id": 1, "taskId": 42, "vulnType": "ssti", "severity": "high",
            "status": "candidate", "fingerprint": "a"*64,
        }))

    p = _persister_with(handler)
    try:
        finding = {
            "vuln_type": "ssti", "severity": "high", "confidence": 0.85,
            "location_url": "http://x", "location_method": "POST",
            "location_param": "name", "title": "SSTI", "description": "d",
            "evidence_ids": [1, 2], "attack_chain": [{"step": 1}],
            "reference_urls": ["https://cve"], "fingerprint": "a"*64,
        }
        r = await p.create(finding)
        assert r["id"] == 1
        body = seen[0]
        assert body["vulnType"] == "ssti"
        assert body["locationUrl"] == "http://x"
        assert body["evidenceIds"] == [1, 2]
        assert body["attackChain"] == [{"step": 1}]
    finally:
        await p._client.aclose()


@pytest.mark.asyncio
async def test_patch_field_mapping():
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json=_envelope(200, {"id": 1, "severity": "critical"}))

    p = _persister_with(handler)
    try:
        await p.patch(1, severity="critical", attack_chain=[{"x": 1}], poc_curl="curl x")
        body = seen[0]
        assert body["severity"] == "critical"
        assert body["attackChain"] == [{"x": 1}]
        assert body["pocCurl"] == "curl x"
    finally:
        await p._client.aclose()


@pytest.mark.asyncio
async def test_patch_rejects_unknown():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_envelope(200, {}))
    p = _persister_with(handler)
    try:
        with pytest.raises(ValueError, match="不支持字段"):
            await p.patch(1, bogus="x")
    finally:
        await p._client.aclose()


@pytest.mark.asyncio
async def test_transition_body():
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json=_envelope(200, {"id": 1, "status": "confirmed"}))

    p = _persister_with(handler)
    try:
        await p.transition(1, "confirmed", from_status="candidate", verified_by="human")
        body = seen[0]
        assert body["toStatus"] == "confirmed"
        assert body["fromStatus"] == "candidate"
        assert body["verifiedBy"] == "human"
    finally:
        await p._client.aclose()


@pytest.mark.asyncio
async def test_list_with_filters():
    seen_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        return httpx.Response(200, json=_envelope(200, [{"id": 1}, {"id": 2}]))

    p = _persister_with(handler)
    try:
        r = await p.list(severity="critical", status="confirmed", vuln_type="ssti")
        assert len(r) == 2
        url = seen_urls[0]
        assert "severity=critical" in url
        assert "status=confirmed" in url
        assert "vulnType=ssti" in url
    finally:
        await p._client.aclose()


@pytest.mark.asyncio
async def test_dataclass_serialization():
    """models.Finding 是 dataclass + Enum 字段，要正确转 json"""
    from dataclasses import dataclass
    from enum import Enum

    class Sev(str, Enum):
        HIGH = "high"

    @dataclass
    class FakeFinding:
        vuln_type: str = "ssti"
        severity: Sev = Sev.HIGH
        confidence: float = 0.9
        location_url: str = "http://x"
        location_method: str = "GET"
        title: str = "T"
        description: str = "D"
        evidence_ids: list = None
        fingerprint: str = "b"*64

        def __post_init__(self):
            if self.evidence_ids is None:
                self.evidence_ids = []

    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json=_envelope(200, {"id": 1}))

    p = _persister_with(handler)
    try:
        await p.create(FakeFinding())
        body = seen[0]
        assert body["severity"] == "high"  # Enum 转值
        assert body["vulnType"] == "ssti"
        assert body["evidenceIds"] == []
    finally:
        await p._client.aclose()