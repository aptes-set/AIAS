"""A2-03 regression suite: LLMClient task-chain resolution + quota failover."""
from __future__ import annotations

import asyncio

import httpx
import pytest

from app.llm import LLMClient
from app.runtime.agent_registry import AgentRegistry, set_agent_registry
from app.runtime.task_llm import TaskLLMError, advance_task_llm_failover
from app.runtime.task_orchestrator import (
    MemoryTaskStore,
    TaskOrchestrator,
    set_task_orchestrator,
)


def _setup_task(tmp_path, chain=2):
    reg = AgentRegistry(path=tmp_path / "agents.json")
    p1 = reg.create_profile("P1", "openai", "m1",
                            base_url="https://p1.example/v1", api_key="sk-p1")
    p2 = reg.create_profile("P2", "openai", "m2",
                            base_url="https://p2.example/v1", api_key="sk-p2")
    orch = TaskOrchestrator(store=MemoryTaskStore())
    orch.sync_view({"taskId": "t1", "state": "running"})
    ids = [p1["id"], p2["id"]]
    orch.replace_llm_profiles("t1", ids[:chain], active_profile_id=ids[0])
    return reg, orch, p1["id"], p2["id"]


class _FakeAsyncClient:
    def __init__(self, responses, calls):
        self.responses = list(responses)
        self.calls = calls

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def post(self, url, headers=None, json=None):
        self.calls.append((url, dict(headers or {}), dict(json or {}).get("model")))
        kind = self.responses[min(len(self.calls) - 1, len(self.responses) - 1)]
        request = httpx.Request("POST", url)
        if kind == "quota":
            return httpx.Response(
                402, text='{"error": "insufficient_quota"}', request=request)
        if kind == "rate":
            return httpx.Response(429, text='{"error": "rate_limit"}', request=request)
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "ok"}}], "usage": {},
                  "model": dict(json or {}).get("model")},
            request=request)


@pytest.fixture
def patched_sleep(monkeypatch):
    async def _noop(_seconds):
        return None

    monkeypatch.setattr("app.llm.asyncio.sleep", _noop)


def _install(tmp_path, monkeypatch, responses, retry=2):
    reg, orch, pid1, pid2 = _setup_task(tmp_path)
    old_r = set_agent_registry(reg)
    old_o = set_task_orchestrator(orch)
    calls = []
    monkeypatch.setattr(
        "app.llm.httpx.AsyncClient",
        lambda *args, **kwargs: _FakeAsyncClient(responses, calls))
    client = LLMClient()
    client.retry = retry
    client.set_task_context_provider(lambda: "t1")
    return client, orch, calls, pid1, pid2, old_r, old_o


def test_quota_error_advances_task_chain_to_next_profile_and_retries(tmp_path, monkeypatch, patched_sleep):
    client, orch, calls, pid1, pid2, old_r, old_o = _install(
        tmp_path, monkeypatch, ["quota", "ok"])
    try:
        out = asyncio.run(client.chat("system", "hello"))
        assert out == "ok"
        assert len(calls) == 2
        assert calls[0][1]["Authorization"] == "Bearer sk-p1"
        assert calls[1][1]["Authorization"] == "Bearer sk-p2"
        assert calls[1][2] == "m2"
        record = orch.get("t1")
        assert record.active_llm_profile_id == pid2
        assert record.llm_failover_state == "degraded"
    finally:
        set_agent_registry(old_r)
        set_task_orchestrator(old_o)


def test_non_quota_rate_limit_keeps_same_profile(tmp_path, monkeypatch, patched_sleep):
    client, orch, calls, pid1, pid2, old_r, old_o = _install(
        tmp_path, monkeypatch, ["rate", "ok"])
    try:
        assert asyncio.run(client.chat("system", "hello")) == "ok"
        assert len(calls) == 2
        assert calls[0][1]["Authorization"] == "Bearer sk-p1"
        assert calls[1][1]["Authorization"] == "Bearer sk-p1"
        record = orch.get("t1")
        assert record.active_llm_profile_id == pid1
        assert record.llm_failover_state != "exhausted"
    finally:
        set_agent_registry(old_r)
        set_task_orchestrator(old_o)


def test_chain_exhausted_raises_and_marks_exhausted(tmp_path, monkeypatch, patched_sleep):
    reg, orch, pid1, pid2 = _setup_task(tmp_path, chain=1)
    old_r = set_agent_registry(reg)
    old_o = set_task_orchestrator(orch)
    calls = []
    monkeypatch.setattr(
        "app.llm.httpx.AsyncClient",
        lambda *args, **kwargs: _FakeAsyncClient(["quota"], calls))
    try:
        client = LLMClient()
        client.retry = 2
        client.set_task_context_provider(lambda: "t1")
        with pytest.raises(TaskLLMError) as caught:
            asyncio.run(client.chat("system", "hello"))
        assert caught.value.chain_exhausted is True
        assert len(calls) == 1
        record = orch.get("t1")
        assert record.llm_failover_state == "exhausted"
        assert record.active_llm_profile_id is None
    finally:
        set_agent_registry(old_r)
        set_task_orchestrator(old_o)


def test_worker_handoff_and_advance_symbols_exist():
    from app.runtime.worker import RuntimeWorker

    assert callable(advance_task_llm_failover)
    assert hasattr(RuntimeWorker, "_handoff_llm_exhausted")
    assert callable(RuntimeWorker._handoff_llm_exhausted)
