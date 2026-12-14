"""A2-02 regression suite: batch task control + task LLM failover audit."""
from __future__ import annotations

import importlib

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.runtime.engine_control import EngineControl, set_engine_control
from app.runtime.task_control import (
    BatchControlError,
    MAX_BATCH_IDS,
    apply_batch_control,
    batch_pause,
    batch_resume,
    normalize_batch_task_ids,
)
from app.runtime.task_llm import (
    LLMTransitionAudit,
    NonQuotaFailoverError,
    TaskLLMError,
    advance_task_llm_failover,
    is_quota_exhausted_error,
    is_task_llm_chain_exhausted,
)
from app.runtime.task_orchestrator import (
    MemoryTaskStore,
    TaskOrchestrator,
    set_task_orchestrator,
)


def _view(task_id, state="running", **extra):
    data = {"taskId": task_id, "state": state, "mode": "auto", "createdAt": 1000.0}
    data.update(extra)
    return data


# ---------------------------------------------------------------- normalize
def test_normalize_batch_ids_dedupes_and_keeps_invalid_in_order():
    parsed = normalize_batch_task_ids([" t1 ", "t2", "t1", "bad/id", "", "t2", "bad/id"])
    assert [(p.id, p.valid) for p in parsed] == [
        ("t1", True), ("t2", True), ("bad/id", False), ("", False)]
    assert parsed[2].reason == "invalid task id"


def test_normalize_batch_ids_caps_at_100():
    assert MAX_BATCH_IDS == 100
    ids = [f"t{i}" for i in range(100)]
    assert len(normalize_batch_task_ids(ids)) == 100
    with pytest.raises(BatchControlError):
        normalize_batch_task_ids(ids + ["t100"])


# ---------------------------------------------------------------- batch pause/resume
def _orch(ns=None):
    counter = [1]
    return TaskOrchestrator(
        store=MemoryTaskStore(), clock=lambda: 1000.0,
        monotonic_ns=(lambda: counter[0]) if ns is None else ns)


def test_batch_pause_then_resume_syncs_orchestrator_and_engine():
    orch = _orch()
    for tid in ("t1", "t2", "t3"):
        orch.sync_view(_view(tid))
    engine = EngineControl()

    result = batch_pause(orch, ["t1", "t2", "t1", "bad/id", "missing"], engine=engine)
    assert result["action"] == "pause" and result["ok"] == 2 and result["failed"] == 2
    assert result["results"][0]["ok"] is True
    assert result["results"][2]["id"] == "bad/id"
    assert batch_pause(orch, ["t1"], engine=engine)["results"][0]["error"] == "任务已经暂停"
    assert orch.get("t1").paused and orch.get("t2").paused
    assert engine.is_paused("t1") and engine.is_paused("t2")
    assert orch.get("t3").paused is False

    # 终态任务不能暂停
    orch.set_status("t3", "done")
    result = batch_pause(orch, ["t3"], engine=engine)
    assert result["failed"] == 1 and "终态" in result["results"][0]["error"]

    result = batch_resume(orch, ["t1", "t2", "t3"], engine=engine)
    assert result["ok"] == 2 and result["failed"] == 1
    assert orch.get("t1").paused is False and engine.is_paused("t1") is False
    # 已恢复的任务再次恢复不是假成功
    again = batch_resume(orch, ["t1"], engine=engine)
    assert again["results"][0]["ok"] is False and "未暂停" in again["results"][0]["error"]


def test_batch_control_refuses_deleting_and_unknown_action():
    orch = _orch()
    orch.sync_view(_view("t1"))
    engine = EngineControl()
    engine.begin_delete("t1")
    result = apply_batch_control(orch, ["t1"], "pause", engine=engine)
    assert result["ok"] == 0 and "删除" in result["results"][0]["error"]
    with pytest.raises(BatchControlError):
        apply_batch_control(orch, ["t1"], "explode", engine=engine)


# ---------------------------------------------------------------- quota classification
def test_quota_classifier_is_strict():
    assert is_quota_exhausted_error("insufficient_quota") is True
    assert is_quota_exhausted_error("billing balance exhausted") is True
    assert is_quota_exhausted_error("401 invalid api key") is False
    assert is_quota_exhausted_error("429 rate limit exceeded") is False
    assert is_quota_exhausted_error("503 service unavailable") is False
    assert is_quota_exhausted_error(RuntimeError("connection reset")) is False

    class _WithCode:
        status_code = 402

        def __str__(self):
            return "payment required"

    assert is_quota_exhausted_error(_WithCode()) is True


# ---------------------------------------------------------------- failover chain
def _lookup(profile_id):
    return {"1": {"id": 1, "name": "P1", "provider": "openai", "model": "m1"},
            "2": {"id": 2, "name": "P2", "provider": "deepseek", "model": "m2"},
            "3": {"id": 3, "name": "P3", "provider": "qwen", "model": "m3"}}[str(profile_id)]


def _chain_orch():
    orch = _orch()
    orch.sync_view(_view("t1"))
    orch.replace_llm_profiles("t1", [1, 2, 3], active_profile_id=1)
    return orch


def test_failover_advances_automatic_then_exhausts_chain():
    orch = _chain_orch()
    first = advance_task_llm_failover(orch, "t1", 1, "insufficient_quota",
                                      profile_lookup=_lookup)
    assert isinstance(first, LLMTransitionAudit)
    assert first.changed is True and first.mode == "automatic"
    assert first.previous["id"] == 1 and first.next["id"] == 2
    assert first.chain_exhausted is False
    assert orch.get("t1").active_llm_profile_id == 2
    assert orch.get("t1").llm_failover_state == "degraded"
    assert "api_key" not in str(first.to_dict())

    second = advance_task_llm_failover(orch, "t1", 2, "quota exceeded",
                                       profile_lookup=_lookup)
    assert second.changed and second.next["id"] == 3

    final = advance_task_llm_failover(orch, "t1", 3, "credits exhausted",
                                      profile_lookup=_lookup)
    assert final.changed is True and final.mode == "exhausted"
    assert final.chain_exhausted is True and final.next is None
    assert orch.get("t1").active_llm_profile_id is None
    assert is_task_llm_chain_exhausted(orch.get("t1")) is True

    again = advance_task_llm_failover(orch, "t1", 3, "quota exceeded",
                                      profile_lookup=_lookup)
    assert again.changed is False and again.chain_exhausted is True


def test_failover_rejects_non_quota_and_stale_failure():
    orch = _chain_orch()
    with pytest.raises(NonQuotaFailoverError):
        advance_task_llm_failover(orch, "t1", 1, "429 rate limit too many requests")
    assert orch.get("t1").active_llm_profile_id == 1

    stale = advance_task_llm_failover(orch, "t1", 2, "insufficient_quota",
                                      profile_lookup=_lookup)
    assert stale.changed is False and stale.next["id"] == 1
    assert orch.get("t1").active_llm_profile_id == 1

    empty = _orch()
    empty.sync_view(_view("t2"))
    with pytest.raises(TaskLLMError) as exc:
        advance_task_llm_failover(empty, "t2", 1, "insufficient_quota")
    assert exc.value.chain_exhausted is True


# ---------------------------------------------------------------- HTTP
def test_batch_and_failover_http_routes():
    runtime = importlib.import_module("app.routers.runtime")
    orch = _orch()
    for tid in ("t1", "t2"):
        orch.sync_view(_view(tid))
    orch.replace_llm_profiles("t1", [1, 2], active_profile_id=1)
    engine = EngineControl()
    old_o = set_task_orchestrator(orch)
    old_e = set_engine_control(engine)
    app = FastAPI()
    app.include_router(runtime.router)
    client = TestClient(app)
    try:
        res = client.post("/api/v1/runtime/tasks/batch-control/pause",
                          json={"ids": ["t1", "t2"]})
        assert res.status_code == 200, res.text
        assert res.json()["ok"] == 2
        assert engine.is_paused("t1")

        res = client.post("/api/v1/runtime/tasks/batch-control/resume",
                          json={"ids": ["t1", "t2"]})
        assert res.status_code == 200 and res.json()["ok"] == 2

        bad = client.post("/api/v1/runtime/tasks/t1/llm-failover",
                          json={"profile_id": 1, "reason": "rate limit"})
        assert bad.status_code == 400

        ok = client.post("/api/v1/runtime/tasks/t1/llm-failover",
                         json={"profile_id": 1, "reason": "insufficient_quota"})
        assert ok.status_code == 200, ok.text
        assert ok.json()["audit"]["next"]["id"] == 2
        assert orch.get("t1").active_llm_profile_id == 2

        missing = client.post("/api/v1/runtime/tasks/nope/llm-failover",
                              json={"profile_id": 1, "reason": "insufficient_quota"})
        assert missing.status_code == 404
    finally:
        set_task_orchestrator(old_o)
        set_engine_control(old_e)
