"""A1-01 regression suite: engine control plane + worker/reasoner wiring."""
from __future__ import annotations

import asyncio
import sqlite3

import httpx
import pytest

from app.runtime.engine_control import (
    EMPTY_TURN_NUDGE,
    EngineControl,
    EngineErrorKind,
    classify_worker_error,
    drop_reason,
    is_fk_violation,
    is_retryable_model_error,
    is_thinking_only_turn,
    set_engine_control,
)


class _PgError(Exception):
    def __init__(self, sqlstate: str):
        super().__init__(f"pg error {sqlstate}")
        self.sqlstate = sqlstate


def _http_error(status: int) -> httpx.HTTPStatusError:
    request = httpx.Request("POST", "https://llm.example/v1/chat")
    response = httpx.Response(status, request=request, json={"error": "nope"})
    return httpx.HTTPStatusError(str(status), request=request, response=response)


# ---------------------------------------------------------------- classification
def test_fk_violation_pg_and_sqlite():
    assert is_fk_violation(_PgError("23503")) is True
    assert is_fk_violation(_PgError("23505")) is False
    try:
        conn = sqlite3.connect(":memory:")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("CREATE TABLE p(id INTEGER PRIMARY KEY)")
        conn.execute("CREATE TABLE c(id INTEGER PRIMARY KEY, pid INTEGER REFERENCES p(id))")
        conn.execute("INSERT INTO c VALUES (1, 999)")
    except sqlite3.IntegrityError as exc:
        assert is_fk_violation(exc) is True
    else:  # pragma: no cover - sqlite must reject the orphan row
        raise AssertionError("sqlite did not raise")


def test_drop_reason_groups_by_cause():
    assert drop_reason(_PgError("23503")) == "fk_violation(23503,父exploration不存在)"
    assert drop_reason(_PgError("23505")) == "unique_violation(23505)"
    assert drop_reason(_PgError("42P01")).startswith("pg_error(42P01")
    assert drop_reason(RuntimeError("boom")) == "write_error"
    assert drop_reason("foreign key constraint failed") == "fk_violation(23503,父exploration不存在)"


def test_retryable_model_error_only_transient_provider_errors():
    assert is_retryable_model_error("model_error") is True
    assert is_retryable_model_error(_http_error(429)) is True
    assert is_retryable_model_error(_http_error(503)) is True
    assert is_retryable_model_error(httpx.ReadTimeout("slow")) is True
    assert is_retryable_model_error(_http_error(401)) is False
    assert is_retryable_model_error(_http_error(400)) is False
    assert is_retryable_model_error(RuntimeError("insufficient_quota")) is False
    assert classify_worker_error(_http_error(503)) is EngineErrorKind.RETRYABLE_MODEL
    assert classify_worker_error(_http_error(401)) is EngineErrorKind.CREDENTIALS
    assert classify_worker_error(_PgError("23503")) is EngineErrorKind.FK_VIOLATION


# ---------------------------------------------------------------- empty turn
@pytest.mark.parametrize("turn", [
    {},
    {"content": "", "tool_calls": []},
    {"role": "assistant", "content": "", "reasoning_content": "thinking..."},
    [{"role": "user", "content": "hi"}, {"role": "assistant", "content": ""}],
])
def test_thinking_only_turn_true(turn):
    assert is_thinking_only_turn(turn) is True


@pytest.mark.parametrize("turn", [
    {"next_action": "GET /api/orders"},
    {"content": "done"},
    {"tool_calls": [{"name": "http_get"}]},
    [{"role": "assistant", "content": "final answer"}],
])
def test_thinking_only_turn_false(turn):
    assert is_thinking_only_turn(turn) is False


def test_observe_empty_turn_limit_and_reset():
    control = EngineControl(empty_turn_nudges=2)
    assert control.observe_empty_turn("t1", {}) is True
    assert control.observe_empty_turn("t1", {}) is True
    assert control.observe_empty_turn("t1", {}) is False
    assert control.empty_turn_stats("t1") == (3, 2)
    assert control.observe_empty_turn("t1", {"next_action": "do it"}) is False
    assert control.empty_turn_stats("t1") == (0, 0)
    assert control.observe_empty_turn("t1", {}) is True


# ---------------------------------------------------------------- barriers and heartbeats
def test_pause_resume_delete_barrier_and_cancel():
    now = [100.0]
    cancelled: list[str] = []
    control = EngineControl(clock=lambda: now[0], heartbeat_sec=10)
    control.register_exec("t1", cancelled.append)
    control.touch("t1")
    assert control.last_activity("t1") == 100.0
    assert control.can_run("t1") is True

    assert control.pause("t1") is True
    assert control.is_paused("t1") is True
    assert control.can_run("t1") is False
    assert cancelled == ["paused"]

    assert control.resume("t1") is True
    assert control.can_run("t1") is True
    assert control.begin_delete("t1") is True
    assert control.is_deleting("t1") is True
    assert control.resume("t1") is False
    assert control.can_run("t1") is False
    assert cancelled[-1] == "deleted"
    assert control.abort_delete("t1") is True
    assert control.can_run("t1") is True

    now[0] = 130.0
    assert control.idle_seconds("t1") == 30.0
    assert control.heartbeat_stale("t1") is True


def test_llm_call_tracking_and_rounds_and_drops():
    now = [1.0]
    control = EngineControl(clock=lambda: now[0], heartbeat_sec=5)
    assert control.begin_llm_call("t1") == 1
    assert control.begin_llm_call("t1") == 2
    assert control.active_llm_calls("t1") == 2
    assert control.end_llm_call("t1") == 1
    assert control.end_llm_call("t1") == 0
    assert control.end_llm_call("t1") == 0
    assert control.next_planner_round("t1") == 1
    assert control.next_planner_round("t1") == 2
    assert control.bump_drop("t1", _PgError("23503")) == 1
    assert control.bump_drop("t1", RuntimeError("boom")) == 2
    assert control.drop_counts("t1") == {
        "fk_violation(23503,父exploration不存在)": 1, "write_error": 1}
    now[0] = 9.0
    assert control.heartbeat_stale("t1") is True


def test_cancel_generation_prevents_stale_clear():
    calls: list[str] = []
    control = EngineControl()
    old = control.register_exec("t1", calls.append)
    new = control.register_exec("t1", lambda why: calls.append("new:" + why))
    assert new > old
    assert control.clear_exec("t1", old) is False
    assert control.cancel_exec("t1", "kill") is True
    assert calls == ["new:kill"]
    assert control.clear_exec("t1", new) is True


# ---------------------------------------------------------------- worker wiring
def test_worker_skips_paused_task_before_claim():
    from app.runtime.worker import RuntimeWorker

    class _Runtime:
        called = False

        async def step(self, *_args, **_kwargs):  # pragma: no cover - must not run
            self.called = True
            raise AssertionError("paused task reached runtime.step")

    runtime = _Runtime()
    control = EngineControl()
    control.pause("t-paused")
    worker = RuntimeWorker(runtime=runtime, client=object(), engine_control=control)
    asyncio.run(worker._process_task({"taskId": "t-paused", "mode": "auto"}))
    assert runtime.called is False


def test_reasoner_retries_thinking_only_turn_with_nudge(monkeypatch):
    from app.runtime.reasoner import Reasoner

    calls: list[str] = []

    class _Llm:
        available = True

        async def chat_json(self, system_prompt, _payload):
            calls.append(system_prompt)
            if len(calls) == 1:
                return {}
            return {
                "task_id": "t-empty",
                "current_hypothesis": "H1",
                "claim": "endpoint exists",
                "required_capability": "recon.http",
                "next_action": "GET /api/orders",
            }

        last_usage = {}

    class _Ctx:
        task_id = "t-empty"
        previous_next_action = None

    monkeypatch.setattr("app.runtime.reasoner.build_prompt_payload", lambda _ctx: {})
    monkeypatch.setattr("app.runtime.reasoner.guard_note", lambda _ctx: "")
    old = set_engine_control(EngineControl(empty_turn_nudges=1))
    try:
        frame = asyncio.run(Reasoner(_Llm())._from_provider(_Ctx()))  # noqa: SLF001
        assert frame is not None
        assert len(calls) == 2
        assert EMPTY_TURN_NUDGE in calls[1]
    finally:
        set_engine_control(old)
