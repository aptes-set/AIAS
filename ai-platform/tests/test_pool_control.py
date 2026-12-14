"""A1-06 regression suite: LLM pool status/reset + runtime stats."""
from __future__ import annotations

import importlib

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.providers.pool_control import (
    PoolControl,
    PoolControlError,
    pool_status,
    register_pool,
    reset_pool_health,
    set_pool_control,
    unregister_pool,
)
from app.providers.provider_pool import KeyHealth, ProviderPool
from app.runtime.engine_control import EngineControl, set_engine_control
from app.runtime.task_orchestrator import (
    MemoryTaskStore,
    TaskOrchestrator,
    set_task_orchestrator,
)


def _pool():
    now = [1000.0]
    pool = ProviderPool(clock=lambda: now[0])
    pool.register_provider("openai", ["k1", "k2"])
    return pool, now


def _control():
    return PoolControl()


# ---------------------------------------------------------------- registry
def test_register_unregister_owner_lifecycle():
    control = _control()
    pool, _ = _pool()
    assert control.register_pool(pool, "a") == id(pool)
    control.register_pool(pool, "b")
    assert control.pool_status()["summary"]["pools"] == 1
    assert control.unregister_pool(pool, "a") is False
    assert control.pool_status()["pools"][0]["owners"] == ["b"]
    assert control.unregister_pool(pool, "b") is True
    assert control.pool_status()["summary"]["pools"] == 0


def test_pool_status_reports_health_cooldown_quota_and_usage():
    control = _control()
    pool, now = _pool()
    control.register_pool(pool, "test")
    k1, k2 = pool.keys()
    pool.report_failure(k1, 401, "bad key")       # invalid + provider quarantine
    pool.report_success(k2, tokens=42, intent_id="intent-1")

    status = control.pool_status(id(pool))
    snap = status["pools"][0]
    assert snap["pool_id"] == id(pool) and snap["key_count"] == 2
    assert snap["usage_total"] == 42 and snap["key_usage"]
    by_key = {k["key_id"]: k for k in snap["keys"]}
    assert by_key["k1"]["health"] == "invalid"
    assert by_key["k1"]["available"] is False
    assert by_key["k2"]["available"] is True
    assert by_key["k2"]["tokens_used"] == 42
    assert snap["providers"][0]["quarantined"] is True
    assert snap["providers"][0]["quarantine_remaining"] == 900.0
    assert status["summary"]["keys"] == 2
    assert "api_key" not in str(snap).lower()


def test_reset_clears_breaker_but_not_quota():
    control = _control()
    pool, now = _pool()
    control.register_pool(pool, "test")
    k1, k2 = pool.keys()
    pool.report_failure(k1, 429, "cooldown")
    assert k1.health is KeyHealth.COOLING
    result = control.reset_pool_health("openai", pool_id=id(pool))
    assert result["reset_keys"] == 2 and result["reset_providers"] == 0
    assert k1.health is KeyHealth.HEALTHY and k1.cooldown_until == 0
    assert k1.consecutive_failures == 0

    # 配额打穿不是熔断：重置后仍是 EXHAUSTED（等窗口滚动）
    k2.token_quota = 10
    k2.tokens_used = 10
    k2.health = KeyHealth.EXHAUSTED
    result = control.reset_pool_health(k2.label, pool_id=id(pool))
    assert result["reset_keys"] == 1
    assert k2.health is KeyHealth.EXHAUSTED
    assert k2.tokens_used == 10


def test_reset_all_and_unknown_pool():
    control = _control()
    p1, _ = _pool()
    p2, _ = _pool()
    control.register_pool(p1, "a")
    control.register_pool(p2, "b")
    for p in (p1, p2):
        for key in p.keys():
            p.report_failure(key, 401, "bad")
    result = control.reset_pool_health("")
    assert result["reset_keys"] == 4
    assert all(k.health is KeyHealth.HEALTHY for p in (p1, p2) for k in p.keys())
    try:
        control.reset_pool_health("", pool_id=999999)
    except PoolControlError:
        pass
    else:  # pragma: no cover
        raise AssertionError("unknown pool id must be rejected")


# ---------------------------------------------------------------- LLMClient attach
def test_llm_client_attach_pool_registers_and_detaches():
    from app.llm import LLMClient

    control = _control()
    old = set_pool_control(control)
    try:
        pool, _ = _pool()
        client = LLMClient().attach_pool(pool, {"k1": {"api_key": "k", "base_url": "u"}})
        status = pool_status()
        assert status["summary"]["pools"] == 1
        assert status["pools"][0]["owners"] == [f"llm:{id(client)}"]
        replacement, _ = _pool()
        client.attach_pool(replacement)
        status = pool_status()
        assert status["summary"]["pools"] == 1
        assert status["pools"][0]["pool_id"] == id(replacement)
        client.attach_pool(None)
        assert pool_status()["summary"]["pools"] == 0
    finally:
        set_pool_control(old)


# ---------------------------------------------------------------- stats / HTTP
def test_orchestrator_stats_counts_controls_and_exhausted():
    orch = TaskOrchestrator(store=MemoryTaskStore())
    for tid, state in (("t1", "running"), ("t2", "done"), ("t3", "running")):
        orch.sync_view({"taskId": tid, "state": state})
    orch.apply_pause("t3")
    orch.notify_done("t1", 3, "ok")
    stats = orch.stats()
    assert stats["total"] == 3 and stats["by_status"]["running"] == 2
    assert stats["by_status"]["done"] == 1
    assert stats["paused"] == 1 and stats["terminal"] == 1
    assert stats["active"] == "t1" and stats["pending_triggers"] == 1

    orch.replace_llm_profiles("t1", [1, 2])
    orch.set_active_llm_profile("t1", None, state="exhausted", reason="quota")
    assert orch.stats()["llm_chain_exhausted"] == 1


def test_pool_control_http_routes():
    runtime = importlib.import_module("app.routers.runtime")
    control = _control()
    pool, _ = _pool()
    control.register_pool(pool, "http")
    for key in pool.keys():
        pool.report_failure(key, 429, "cool")
    old_c = set_pool_control(control)
    old_o = set_task_orchestrator(TaskOrchestrator(store=MemoryTaskStore()))
    old_e = set_engine_control(EngineControl())
    app = FastAPI()
    app.include_router(runtime.router)
    client = TestClient(app)
    try:
        got = client.get("/api/v1/runtime/llm-pool/status")
        assert got.status_code == 200
        body = got.json()
        assert body["summary"]["pools"] == 1
        assert body["summary"]["cooling"] == 2

        reset = client.post("/api/v1/runtime/llm-pool/reset", json={"target": "openai"})
        assert reset.status_code == 200
        assert reset.json()["reset_keys"] == 2
        assert reset.json()["status"]["summary"]["cooling"] == 0

        missing = client.post("/api/v1/runtime/llm-pool/reset",
                              json={"target": "", "pool_id": 999999})
        assert missing.status_code == 404

        stats = client.get("/api/v1/runtime/stats")
        assert stats.status_code == 200
        assert "tasks" in stats.json() and "pools" in stats.json()
    finally:
        set_pool_control(old_c)
        set_task_orchestrator(old_o)
        set_engine_control(old_e)
