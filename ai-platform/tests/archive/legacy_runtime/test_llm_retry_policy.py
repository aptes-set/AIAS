"""A7-01 regression suite: LLM retry policy, Retry-After, stats and HTTP."""
from __future__ import annotations

import asyncio
import importlib
import time

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.llm import LLMClient
from app.providers.retry_policy import (
    RetryPolicy,
    get_retry_policy,
    record_retry,
    reset_retry_stats,
    retry_after_seconds,
    retry_stats,
)
from app.runtime.runtime_settings import (
    MemorySettingsStore,
    RuntimeSettings,
    set_runtime_settings,
)


def test_policy_delay_status_and_retry_after():
    policy = RetryPolicy({"max_retries": 4, "backoff_base": 2.0,
                          "backoff_cap": 5.0, "retry_statuses": [429, 500]})
    assert policy.max_retries(9) == 4
    assert policy.max_retries_override == 4
    assert policy.is_retryable(429) and policy.is_retryable(500)
    assert not policy.is_retryable(401) and not policy.is_retryable(400)
    assert policy.delay_for(0) == 1.0
    assert policy.delay_for(1) == 2.0
    assert policy.delay_for(2) == 4.0
    assert policy.delay_for(3) == 5.0  # cap
    assert policy.delay_for(0, retry_after=3.0) == 3.0
    assert policy.delay_for(0, retry_after=99.0) == 5.0  # cap applies

    req = httpx.Request("GET", "https://x.test")
    resp = httpx.Response(429, headers={"Retry-After": "7"}, request=req)
    err = httpx.HTTPStatusError("429", request=req, response=resp)
    assert retry_after_seconds(err) == 7.0
    assert retry_after_seconds(RuntimeError("no headers")) is None


def test_stats_aggregate_and_reset():
    reset_retry_stats()
    record_retry(status=429, delay=1.0)
    record_retry(status=500, delay=2.0, retry_after=True)
    record_retry(status=500, exhausted=True)
    stats = retry_stats()
    assert stats["retries"] == 2 and stats["exhausted"] == 1
    assert stats["retry_after_hits"] == 1
    assert stats["by_status"] == {"429": 1, "500": 2}
    assert stats["delay_ms_total"] == 3000.0
    reset_retry_stats()
    assert retry_stats()["retries"] == 0


def test_get_retry_policy_reads_runtime_settings(tmp_path):
    settings = RuntimeSettings(store=MemorySettingsStore())
    settings.update({"llm_retry_policy": {
        "max_retries": 2, "backoff_base": 3.0, "backoff_cap": 10.0,
        "retry_statuses": [429, 503]}})
    old = set_runtime_settings(settings)
    try:
        policy = get_retry_policy()
        assert policy.max_retries(9) == 2
        assert policy.backoff_base == 3.0 and policy.backoff_cap == 10.0
        assert policy.delay_for(2) == 9.0
        assert policy.is_retryable(503) and not policy.is_retryable(500)
    finally:
        set_runtime_settings(old)


class _Resp:
    def __init__(self, status, payload=None, headers=None):
        self.status_code = status
        self._payload = payload or {}
        self.headers = dict(headers or {})

    def raise_for_status(self):
        if self.status_code >= 400:
            req = httpx.Request("POST", "https://llm.test/chat/completions")
            resp = httpx.Response(self.status_code, headers=self.headers, request=req)
            raise httpx.HTTPStatusError(str(self.status_code), request=req, response=resp)

    def json(self):
        return self._payload


class _FakeClient:
    def __init__(self, responses, sleeps):
        self.responses = list(responses)
        self.sleeps = sleeps

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def post(self, url, headers=None, json=None):
        return self.responses.pop(0)


def test_llm_client_uses_policy_delay_and_stats(tmp_path, monkeypatch):
    settings = RuntimeSettings(store=MemorySettingsStore())
    settings.update({"llm_retry_policy": {
        "max_retries": 3, "backoff_base": 2.0, "backoff_cap": 10.0,
        "retry_statuses": [429, 500]}})
    old = set_runtime_settings(settings)
    reset_retry_stats()
    sleeps = []

    async def fake_sleep(delay):
        sleeps.append(float(delay))

    monkeypatch.setattr("app.llm.asyncio.sleep", fake_sleep)
    responses = [
        _Resp(429, headers={"Retry-After": "3"}),
        _Resp(500),
        _Resp(200, {"choices": [{"message": {"content": "ok"}}], "usage": {}}),
    ]
    shared_client = _FakeClient(responses, sleeps)
    monkeypatch.setattr("app.llm.httpx.AsyncClient",
                        lambda *a, **k: shared_client)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test-valid-1234567890")
    monkeypatch.setenv("DEEPSEEK_BASE_URL", "https://llm.test/v1")
    try:
        client = LLMClient()
        client.retry = 3
        client._pool_active = lambda: False  # noqa: SLF001 - 测试绕过池路由
        out = asyncio.run(client.chat("system", "hello"))
        assert out == "ok"
        assert sleeps == [3.0, 2.0]
        stats = retry_stats()
        assert stats["retries"] == 2
        assert stats["retry_after_hits"] == 1
        assert stats["by_status"] == {"429": 1, "500": 1}
    finally:
        set_runtime_settings(old)
        reset_retry_stats()


def test_retry_policy_http_route():
    runtime = importlib.import_module("app.routers.runtime")
    reset_retry_stats()
    record_retry(status=429, delay=1.0)
    app = FastAPI()
    app.include_router(runtime.router)
    client = TestClient(app)
    got = client.get("/api/v1/runtime/llm-retry-policy")
    assert got.status_code == 200, got.text
    body = got.json()
    assert "retry_statuses" in body and body["stats"]["retries"] == 1
    reset = client.post("/api/v1/runtime/llm-retry-policy/reset")
    assert reset.status_code == 200 and reset.json()["stats"]["retries"] == 0
