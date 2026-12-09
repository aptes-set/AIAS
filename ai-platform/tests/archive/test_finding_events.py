# P10 归档（2026-12-09）：本文件断言的是已删除的旧栈 app.agents.event_bus / finding_persister。
# 对应能力现由 事件改由 app/agent/task_registry.py 截断上报，发现落库走 backend；本目录被 tests/conftest.py 的 collect_ignore 排除收集，保留断言原文以备追溯。
"""0.8 Finding 事件发布单测（6 例）"""
from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from app.agents.event_bus import (
    CallbackEventBus,
    EventBus,
    NoOpEventBus,
    RegistryEventBus,
)
from app.agents.finding_persister import FindingPersister


def _envelope(code: int, data: Any = None, msg: str = "success") -> dict:
    return {"code": code, "message": msg, "data": data}


def _persister_with(handler, *, event_bus=None, task_id=42, user_id=1):
    p = FindingPersister(
        task_id=task_id, user_id=user_id,
        backend_url="http://mock", internal_token="t",
        event_bus=event_bus,
    )
    p._client = httpx.AsyncClient(
        base_url="http://mock",
        headers={"X-User-Id": str(user_id), "X-Internal-Token": "t",
                 "Content-Type": "application/json"},
        transport=httpx.MockTransport(handler),
    )
    return p


def _create_ok():
    def handler(request: httpx.Request) -> httpx.Response:
        if "transition" in str(request.url):
            return httpx.Response(200, json=_envelope(200, {
                "id": 1, "status": "confirmed", "vulnType": "ssti",
            }))
        return httpx.Response(200, json=_envelope(200, {
            "id": 1, "taskId": 42, "vulnType": "ssti", "severity": "high",
            "status": "candidate", "fingerprint": "a" * 64,
        }))
    return handler


def _minimal_finding():
    return {
        "vuln_type": "ssti", "severity": "high", "confidence": 0.9,
        "location_url": "http://x", "location_method": "POST",
        "title": "T", "description": "D", "fingerprint": "a" * 64,
    }


@pytest.mark.asyncio
async def test_create_emits_finding_created():
    captured: list[dict] = []
    bus = CallbackEventBus(captured.append)
    p = _persister_with(_create_ok(), event_bus=bus)
    try:
        await p.create(_minimal_finding())
        assert len(captured) == 1
        ev = captured[0]
        assert ev["type"] == "finding_created"
        assert ev["task_id"] == 42
        assert ev["finding"]["id"] == 1
        assert ev["finding"]["vulnType"] == "ssti"
    finally:
        await p._client.aclose()


@pytest.mark.asyncio
async def test_transition_emits_finding_transitioned():
    captured: list[dict] = []
    bus = CallbackEventBus(captured.append)
    p = _persister_with(_create_ok(), event_bus=bus)
    try:
        await p.transition(1, "confirmed", from_status="candidate", verified_by="human")
        assert len(captured) == 1
        ev = captured[0]
        assert ev["type"] == "finding_transitioned"
        assert ev["finding_id"] == 1
        assert ev["to_status"] == "confirmed"
    finally:
        await p._client.aclose()


@pytest.mark.asyncio
async def test_default_noop_bus_does_not_crash():
    p = _persister_with(_create_ok())  # 不传 event_bus
    try:
        r = await p.create(_minimal_finding())
        assert r["id"] == 1
    finally:
        await p._client.aclose()


@pytest.mark.asyncio
async def test_callback_exception_swallowed():
    def bad_cb(ev):
        raise RuntimeError("callback boom")
    p = _persister_with(_create_ok(), event_bus=CallbackEventBus(bad_cb))
    try:
        r = await p.create(_minimal_finding())
        assert r["id"] == 1  # 事件回抛不影响主流程
    finally:
        await p._client.aclose()


class _FakeRegistry:
    def __init__(self):
        self.calls: list[tuple[str, dict]] = []

    def append_event(self, task_id, event):
        self.calls.append((task_id, event))


@pytest.mark.asyncio
async def test_registry_bus_writes_to_registry():
    reg = _FakeRegistry()
    bus = RegistryEventBus(reg, task_id="uuid-abc")
    p = _persister_with(_create_ok(), event_bus=bus)
    try:
        await p.create(_minimal_finding())
        assert len(reg.calls) == 1
        tid, ev = reg.calls[0]
        assert tid == "uuid-abc"
        assert ev["type"] == "finding_created"
    finally:
        await p._client.aclose()


@pytest.mark.asyncio
async def test_event_payload_json_serializable():
    captured: list[dict] = []
    bus = CallbackEventBus(captured.append)
    p = _persister_with(_create_ok(), event_bus=bus)
    try:
        await p.create(_minimal_finding())
        json.dumps(captured[0])  # 不抛即可
    finally:
        await p._client.aclose()