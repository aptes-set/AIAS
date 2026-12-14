"""A1-04 regression suite: runtime settings + proxy/LLM policy wiring."""
from __future__ import annotations

import importlib

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.runtime.runtime_settings import (
    MemorySettingsStore,
    RuntimeSettings,
    RuntimeSettingsError,
    SQLiteSettingsStore,
    get_runtime_settings,
    redact_secrets,
    set_runtime_settings,
    validate_proxy,
)


def _settings(**initial):
    return RuntimeSettings(store=MemorySettingsStore(), initial=initial)


# ---------------------------------------------------------------- validation
def test_defaults_and_typed_update():
    s = _settings()
    assert s.get_bool("llm_pool_enabled") is True
    assert s.get_bool("llm_record") is True
    assert s.concurrency() == {"enabled": False, "limit": 5, "workers": 3}
    s.update({"workers": 8, "task_concurrency_enabled": True,
              "task_concurrency_limit": 4})
    assert s.concurrency() == {"enabled": True, "limit": 4, "workers": 8}
    with pytest.raises(RuntimeSettingsError):
        s.update({"workers": 0})
    with pytest.raises(RuntimeSettingsError):
        s.update({"workers": 65})
    with pytest.raises(RuntimeSettingsError):
        s.update({"unknown_key": 1})
    with pytest.raises(RuntimeSettingsError):
        s.update({"llm_pool_enabled": "maybe"})


def test_proxy_validation_normalization_and_redaction():
    assert validate_proxy("") == ""
    assert validate_proxy("http://127.0.0.1:8080") == "http://127.0.0.1:8080"
    assert validate_proxy("socks5h://user:pass@proxy.test:1080/") == \
        "socks5h://user:pass@proxy.test:1080"
    for bad in ("ftp://x", "http://", "http://x y:1", "http://x:99999"):
        with pytest.raises(RuntimeSettingsError):
            validate_proxy(bad)

    s = _settings(global_proxy="http://alice:secret@proxy.test:3128",
                  brave_search_api_key="brave-secret-1234")
    snap = s.snapshot(redact=True)
    assert "secret" not in snap["global_proxy"]
    assert "alice" in snap["global_proxy"]
    assert snap["brave_search_api_key"].endswith("***")
    assert "brave-secret" not in str(snap)
    assert s.get_secret("brave_search_api_key") == "brave-secret-1234"
    assert redact_secrets({"x": "unchanged"}) == {"x": "unchanged"}


def test_retry_policy_is_validated_and_can_be_cleared():
    s = _settings()
    assert s.retry_max(4) == 4
    s.update({"llm_retry_policy": {"max_retries": 1, "backoff_base": 1.5,
                                   "backoff_cap": 10, "retry_statuses": [429, 503]}})
    assert s.retry_max(4) == 1
    assert s.retry_policy()["retry_statuses"] == [429, 503]
    s.update({"llm_retry_policy": {"max_retries": None}})
    assert s.retry_max(4) == 4
    with pytest.raises(RuntimeSettingsError):
        s.update({"llm_retry_policy": {"max_retries": 99}})
    with pytest.raises(RuntimeSettingsError):
        s.update({"llm_retry_policy": {"backoff_base": 20, "backoff_cap": 1}})
    with pytest.raises(RuntimeSettingsError):
        s.update({"llm_retry_policy": {"retry_statuses": ["not-a-status"]}})


def test_proxy_env_toggle():
    s = _settings()
    assert s.proxy_env() == {}
    s.update({"global_proxy": "http://127.0.0.1:7890"})
    env = s.proxy_env()
    assert env["HTTPS_PROXY"] == "http://127.0.0.1:7890"
    assert "localhost" in env["NO_PROXY"]
    s.update({"global_proxy": ""})
    assert s.proxy_env() == {}


def test_sqlite_store_persists_and_bad_values_fall_back(tmp_path):
    path = tmp_path / "settings.db"
    first = RuntimeSettings(store=SQLiteSettingsStore(path))
    first.update({"workers": 7})
    first.update({"global_proxy": "socks5://p.test:1080"})
    second = RuntimeSettings(store=SQLiteSettingsStore(path))
    assert second.get_int("workers") == 7
    assert second.get("global_proxy") == "socks5://p.test:1080"

    # 手写坏值：加载时跳过，保留默认，不阻止服务启动
    store = SQLiteSettingsStore(path)
    store.save({"workers": 999})
    third = RuntimeSettings(store=SQLiteSettingsStore(path))
    assert third.get_int("workers") == 3


def test_settings_singleton_can_be_replaced():
    old = set_runtime_settings(_settings(workers=9))
    try:
        assert get_runtime_settings().get_int("workers") == 9
    finally:
        set_runtime_settings(old)


# ---------------------------------------------------------------- runtime wiring
def test_worker_concurrency_reads_manager_setting(monkeypatch):
    from app.runtime.worker import RuntimeWorker

    s = _settings(task_concurrency_enabled=True, task_concurrency_limit=2)
    old = set_runtime_settings(s)
    try:
        monkeypatch.delenv("AIAS_RUNTIME_MAX_CONCURRENT_TASKS", raising=False)
        worker = RuntimeWorker(runtime=object(), client=object())
        assert worker._task_concurrency() == 2  # noqa: SLF001
        s.update({"task_concurrency_limit": 64})
        assert worker._task_concurrency() == 16  # clamp 到 MAX_CONCURRENT_TASKS
    finally:
        set_runtime_settings(old)


def test_llm_pool_and_record_switches(monkeypatch):
    from app.llm import LLMClient

    class _Pool:
        def __len__(self):
            return 1

    s = _settings(llm_pool_enabled=False, llm_record=False)
    old = set_runtime_settings(s)
    try:
        client = LLMClient()
        client.pool = _Pool()
        assert client._pool_active() is False
        sentinel = object()
        client.recorder = sentinel
        client.replay_enabled = False
        assert client._active_recorder() is None

        s.update({"llm_pool_enabled": True, "llm_record": True})
        assert client._pool_active() is True
        assert client._active_recorder() is sentinel
    finally:
        set_runtime_settings(old)


# ---------------------------------------------------------------- HTTP
def test_settings_http_crud_and_redaction():
    runtime = importlib.import_module("app.routers.runtime")
    old = set_runtime_settings(_settings())
    app = FastAPI()
    app.include_router(runtime.router)
    client = TestClient(app)
    try:
        got = client.get("/api/v1/runtime/settings")
        assert got.status_code == 200
        assert got.json()["settings"]["workers"] == 3

        updated = client.put("/api/v1/runtime/settings", json={"patch": {
            "workers": 6, "brave_search_api_key": "secret-abcdef",
            "global_proxy": "http://u:p@proxy.test:8080"}})
        assert updated.status_code == 200
        payload = updated.json()
        assert payload["settings"]["workers"] == 6
        assert "secret-abcdef" not in str(payload)
        assert "***" in payload["settings"]["global_proxy"]

        bad = client.put("/api/v1/runtime/settings", json={"patch": {"workers": 0}})
        assert bad.status_code == 400

        retry = client.put("/api/v1/runtime/settings/llm-retry-policy",
                           json={"max_retries": 2, "retry_statuses": [429]})
        assert retry.status_code == 200
        assert retry.json()["retry_policy"]["max_retries"] == 2

        pool = client.put("/api/v1/runtime/settings/llm-pool",
                          json={"llm_pool_enabled": False})
        assert pool.status_code == 200
        assert pool.json()["enabled"] is False

        reset = client.post("/api/v1/runtime/settings/reset")
        assert reset.status_code == 200
        assert reset.json()["settings"]["workers"] == 3
    finally:
        set_runtime_settings(old)
