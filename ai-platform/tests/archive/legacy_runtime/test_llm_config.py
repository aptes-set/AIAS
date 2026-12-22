"""A1-10 regression suite: runtime LLM config + models + client/worker overlay."""
from __future__ import annotations

import asyncio
import importlib

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.runtime.llm_config import (
    LLMConfigError,
    LLMConfigManager,
    fetch_models,
    set_llm_config_manager,
)


def _manager(tmp_path):
    return LLMConfigManager(path=tmp_path / "llm_config.json", clock=lambda: 1000.0)


# ---------------------------------------------------------------- config manager
def test_set_view_blank_key_keeps_old_and_redacts(tmp_path):
    manager = _manager(tmp_path)
    assert manager.view()["configured"] is False
    view = manager.set_config(
        provider="openai", model="gpt-x", base_url="https://api.example/v1/",
        api_key="sk-secret-123", proxy="http://u:p@proxy.test:8080",
        rate_per_second=2.5, rate_per_minute=60, context_window_k=5000,
        thinking_type="enabled", reasoning_effort="high")
    assert view["configured"] is True and view["provider"] == "openai"
    assert view["base_url"] == "https://api.example/v1"  # 去尾斜杠
    assert view["key_set"] is True and "sk-secret-123" not in str(view)
    assert "p@" not in view["proxy"] and "***" in view["proxy"]
    assert view["context_window_k"] == 1000  # 超过 1000 截断
    assert manager.raw()["api_key"] == "sk-secret-123"
    assert manager.raw()["proxy"] == "http://u:p@proxy.test:8080"  # 内部保留真实代理

    # 空 api_key 保留旧 key
    updated = manager.set_config(provider="openai", model="gpt-y", base_url="https://api.example/v1")
    assert updated["model"] == "gpt-y" and updated["key_set"] is True
    assert manager.raw()["api_key"] == "sk-secret-123"

    reopened = LLMConfigManager(path=manager._path)  # noqa: SLF001
    assert reopened.raw()["model"] == "gpt-y" and reopened.raw()["api_key"] == "sk-secret-123"


def test_validation_errors_leave_state_unchanged(tmp_path):
    manager = _manager(tmp_path)
    with pytest.raises(LLMConfigError):
        manager.set_config(provider="", model="m", api_key="k")
    with pytest.raises(LLMConfigError):
        manager.set_config(provider="openai", model="m", api_key="")
    manager.set_config(provider="openai", model="m", base_url="https://api.example/v1",
                       api_key="k")
    before = manager.view()
    with pytest.raises(LLMConfigError):
        manager.set_config(provider="openai", model="m2", base_url="https://api.example/v1",
                           api_key="", proxy="ftp://bad")
    with pytest.raises(LLMConfigError):
        manager.set_config(provider="openai", model="m2", base_url="https://api.example/v1",
                           api_key="", rate_per_second=-1)
    with pytest.raises(LLMConfigError):
        manager.set_config(provider="openai", model="m2", base_url="https://api.example/v1",
                           api_key="", context_window_k=-5)
    assert manager.view() == before


def test_default_base_url_and_custom_provider_requires_base(tmp_path):
    manager = _manager(tmp_path)
    view = manager.set_config(provider="deepseek", model="deepseek-chat", api_key="sk-ds")
    assert view["base_url"] == "https://api.deepseek.com/v1"
    with pytest.raises(LLMConfigError):
        manager.set_config(provider="custom-provider", model="m", api_key="k")


# ---------------------------------------------------------------- models
class _Resp:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


class _FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    async def get(self, url, headers=None):
        self.calls.append((url, dict(headers or {})))
        return self.responses.pop(0)


def test_fetch_models_openai_and_errors():
    client = _FakeClient([_Resp(200, {"data": [{"id": "m1"}, {"id": "m2", "name": "M2"}]})])
    res = asyncio.run(fetch_models({
        "provider": "openai", "base_url": "https://api.example/v1",
        "api_key": "sk-test"}, client=client))
    assert res["ok"] is True and [m["id"] for m in res["models"]] == ["m1", "m2"]
    assert client.calls[0][0] == "https://api.example/v1/models"
    assert client.calls[0][1]["Authorization"] == "Bearer sk-test"

    no_key = asyncio.run(fetch_models({"provider": "openai", "api_key": ""}))
    assert no_key["ok"] is False and "API Key" in no_key["error"]
    failed = _FakeClient([_Resp(401, {})])
    out = asyncio.run(fetch_models({"provider": "openai", "base_url": "https://x/v1",
                                    "api_key": "sk"}, client=failed))
    assert out["ok"] is False and "HTTP 401" in out["error"] and out["models"] == []


def test_fetch_models_anthropic_uses_api_key_header():
    client = _FakeClient([_Resp(200, {"models": [{"id": "claude-x", "name": "Claude X"}]})])
    res = asyncio.run(fetch_models({
        "provider": "anthropic", "base_url": "https://api.anthropic.com",
        "api_key": "sk-ant"}, client=client))
    assert res["ok"] is True and res["models"][0]["id"] == "claude-x"
    url, headers = client.calls[0]
    assert url == "https://api.anthropic.com/v1/models"
    assert headers["x-api-key"] == "sk-ant" and "anthropic-version" in headers


# ---------------------------------------------------------------- client / HTTP
def test_llm_client_applies_runtime_config(tmp_path, monkeypatch):
    from app.llm import LLMClient

    manager = _manager(tmp_path)
    manager.set_config(provider="openai", model="runtime-model",
                       base_url="https://runtime.example/v1", api_key="sk-runtime")
    old = set_llm_config_manager(manager)
    try:
        client = LLMClient()
        assert client.apply_runtime_llm_config() is True
        assert client.base_url == "https://runtime.example/v1"
        assert client.model == "runtime-model" and client.api_key == "sk-runtime"
        assert client.available is True
    finally:
        set_llm_config_manager(old)


def test_runtime_llm_http_get_put_and_models(tmp_path, monkeypatch):
    runtime = importlib.import_module("app.routers.runtime")
    manager = _manager(tmp_path)
    old = set_llm_config_manager(manager)
    app = FastAPI()
    app.include_router(runtime.router)
    client = TestClient(app)
    try:
        assert client.get("/api/v1/runtime/llm").json()["configured"] is False
        saved = client.put("/api/v1/runtime/llm", json={
            "provider": "openai", "model": "m1", "base_url": "https://api.example/v1",
            "api_key": "sk-http-secret", "proxy": "http://u:p@proxy.test:8080"})
        assert saved.status_code == 200, saved.text
        body = saved.json()
        assert body["configured"] is True and body["key_set"] is True
        assert "sk-http-secret" not in saved.text
        assert client.get("/api/v1/runtime/llm").json()["model"] == "m1"

        blank = client.put("/api/v1/runtime/llm", json={
            "provider": "openai", "model": "m2", "base_url": "https://api.example/v1"})
        assert blank.status_code == 200 and manager.raw()["api_key"] == "sk-http-secret"

        bad = client.put("/api/v1/runtime/llm", json={
            "provider": "openai", "model": "m3", "api_key": "",
            "proxy": "ftp://bad"})
        assert bad.status_code == 400

        async def _fake_fetch_models():
            return {"ok": True, "models": [{"id": "m1"}], "error": ""}

        monkeypatch.setattr(runtime, "fetch_models", _fake_fetch_models)
        listed = client.get("/api/v1/runtime/models")
        assert listed.status_code == 200 and listed.json()["models"][0]["id"] == "m1"
    finally:
        set_llm_config_manager(old)
