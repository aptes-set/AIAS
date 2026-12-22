"""A1-02 regression suite: manager-level task orchestration + worker/HTTP wiring."""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.runtime import task_orchestrator as to
from app.runtime.task_orchestrator import (
    InvalidQueueMode,
    MemoryTaskStore,
    SQLiteTaskStore,
    TaskFileStageError,
    TaskLifecycleConflict,
    TaskNotFound,
    TaskOrchestrator,
    TaskRecord,
    delete_task_files,
    stage_task_files,
    set_task_orchestrator,
)


def _orch(clock=None, ns=None):
    now = [1000.0]
    ticks = [1]
    return TaskOrchestrator(
        store=MemoryTaskStore(),
        clock=clock or (lambda: now[0]),
        monotonic_ns=ns or (lambda: ticks[0]),
    )


def _view(task_id="t1", state="running", **extra):
    data = {
        "taskId": task_id,
        "target": "https://target.test",
        "mode": "auto",
        "state": state,
        "createdAt": "2026-12-14T10:00:00Z",
        "updatedAt": "2026-12-14T10:01:00Z",
        "timeoutSeconds": 3600,
    }
    data.update(extra)
    return data


# ---------------------------------------------------------------- sync/list/metadata
def test_from_view_sync_preserves_local_control_bits_and_list_order():
    orch = _orch()
    first = orch.sync_view(_view("10", createdAt="2026-12-14T10:00:00Z"))
    second = orch.sync_view(_view("20", createdAt="2026-12-14T11:00:00Z"))
    assert first.task_id == "10" and second.task_id == "20"
    assert orch.active_task().task_id == "10"
    assert [r.task_id for r in orch.list_tasks()] == ["20", "10"]

    orch.apply_pause("20")
    # backend 再次同步不带 paused 字段：本地暂停标志必须保留
    orch.sync_view(_view("20", state="running"))
    assert orch.get("20").paused is True
    assert [r.task_id for r in orch.list_tasks()] == ["20", "10"]

    orch.update_metadata("10", pinned_at=50, name="置顶")
    assert [r.task_id for r in orch.list_tasks()] == ["10", "20"]
    assert orch.resolve_task("active").task_id == "10"
    assert orch.resolve_task("20").task_id == "20"
    assert orch.set_active("20") is True and orch.active_task().task_id == "20"


def test_metadata_and_category_updates_apply_to_all_records():
    orch = _orch()
    for tid in ("1", "2"):
        orch.sync_view(_view(tid))
    orch.set_category("1", "c1", "Web")
    orch.set_category("2", "c1", "Web")
    assert orch.rename_category("c1", "Web 2.0") == 2
    assert {r.category_name for r in orch.list_tasks()} == {"Web 2.0"}
    assert orch.delete_category("c1") == 2
    assert {r.category_id for r in orch.list_tasks()} == {None}


# ---------------------------------------------------------------- admission/queue
def test_apply_admission_cas_and_fifo_preserve_position():
    ns = [100]
    orch = _orch(ns=lambda: ns[0])
    orch.sync_view(_view("1", state="created"))
    rec = orch.apply_admission("1", "created", "planning", True, mode="bootstrap")
    assert rec.queued is True and rec.queue_mode == "bootstrap"
    first_ns = rec.queued_at_ns

    ns[0] = 200
    rec = orch.apply_admission("1", "planning", "running", True, mode="resume",
                               preserve_position=True)
    assert rec.queued_at_ns == first_ns
    assert rec.queue_mode == "bootstrap"  # preserve bootstrap semantics

    ns[0] = 300
    rec = orch.apply_admission("1", "running", "running", False, mode="")
    assert rec.queued is False and rec.queue_mode == "" and rec.queued_at_ns == 0

    with pytest.raises(TaskLifecycleConflict):
        orch.apply_admission("1", "created", "running", False)
    with pytest.raises(InvalidQueueMode):
        orch.apply_admission("1", "running", "running", True, mode="weird")


def test_queue_fifo_order_and_pause_clears_queue_position():
    ns = [100]
    orch = _orch(ns=lambda: ns[0])
    for tid in ("1", "2", "3"):
        orch.sync_view(_view(tid, state="running"))
        orch.enqueue_task(tid, mode="resume")
        ns[0] += 10
    assert [r.task_id for r in orch.queue_order()] == ["1", "2", "3"]

    orch.apply_pause("2")
    paused = orch.get("2")
    assert paused.paused is True and paused.queued is False
    assert paused.queue_mode == "resume"  # resume 时仍知道是回补任务
    assert [r.task_id for r in orch.queue_order()] == ["1", "3"]
    with pytest.raises(TaskLifecycleConflict):
        orch.apply_pause("2")  # 已暂停再暂停不是成功写入
    orch.set_paused("2", False)
    orch.enqueue_task("2", mode="resume")
    assert orch.get("2").queued is True
    assert [r.task_id for r in orch.queue_order()][-1] == "2"  # 重新入队排到队尾


def test_dequeue_clear_mode_semantics():
    orch = _orch()
    orch.sync_view(_view("1"))
    orch.enqueue_task("1", "bootstrap")
    rec = orch.dequeue_task("1", clear_mode=False)
    assert rec.queued is False and rec.queue_mode == "bootstrap"
    rec = orch.dequeue_task("1", clear_mode=True)
    assert rec.queue_mode == ""


# ---------------------------------------------------------------- first run / terminal
def test_first_run_stamp_and_guarded_terminal_first_writer_wins():
    now = [500.0]
    orch = _orch(clock=lambda: now[0])
    orch.sync_view(_view("1", state="running", timeoutSeconds=60))
    deadline = orch.stamp_first_run("1")
    assert deadline == 560.0
    assert orch.get("1").first_run_at == 500.0
    now[0] = 510.0
    assert orch.stamp_first_run("1") == 560.0  # idempotent

    assert orch.set_status_guarded("1", "done") is True
    now[0] = 520.0
    assert orch.set_status_guarded("1", "failed") is False  # first terminal wins
    assert orch.get("1").status == "done"
    assert orch.get("1").completed_at == 510.0

    orch.sync_view(_view("2", state="running", timeoutSeconds=0))
    assert orch.stamp_first_run("2") == 0.0
    with pytest.raises(ValueError):
        orch.set_status_guarded("2", "running")


def test_llm_chain_revision_and_failover_state():
    orch = _orch()
    orch.sync_view(_view("1"))
    rec = orch.replace_llm_profiles("1", [7, 9], active_profile_id=9)
    assert rec.llm_profile_ids == [7, 9]
    assert rec.llm_profile_id == 7 and rec.active_llm_profile_id == 9
    assert rec.llm_chain_revision == 1

    rec = orch.note_llm_failover("1", "degraded", "provider 429", revision=1)
    assert rec.llm_failover_state == "degraded" and rec.llm_failover_reason == "provider 429"

    with pytest.raises(TaskLifecycleConflict):
        orch.replace_llm_profiles("1", [1], revision=0)
    with pytest.raises(TaskLifecycleConflict):
        orch.note_llm_failover("1", "degraded", revision=0)
    with pytest.raises(ValueError):
        orch.replace_llm_profiles("1", [7, 9], active_profile_id=123)

    rec = orch.replace_llm_profiles("1", [], active_profile_id=None)
    assert rec.llm_profile_ids == [] and rec.llm_profile_id is None
    assert rec.llm_chain_revision == 2


# ---------------------------------------------------------------- triggers
def test_trigger_events_debounce_drain_and_terminal_cleanup():
    orch = _orch()
    orch.sync_view(_view("1"))
    orch.notify_done("1", 42, "ok")
    orch.notify_finding("1", 42, "sqli")
    orch.notify_goal("1", ["a", "b"])
    orch.notify_hint("1", ["hint"])
    orch.notify_goal_edited("1", "old", "new")
    orch.notify_goal_deleted("1", "gone")
    orch.notify_cancelled("1", 42, "summary", "reason")
    assert orch.pending_triggers("1") == 7
    events = orch.drain_triggers("1")
    assert [e["kind"] for e in events] == [
        "done", "finding", "goal", "hint", "goal_edited", "goal_deleted", "cancelled"]
    assert events[2]["goals"] == ["a", "b"]
    assert orch.pending_triggers("1") == 0

    orch.notify_done("1", None)  # 无 intent id 不产生垃圾事件
    orch.notify_goal("1", ["", "  "])
    assert orch.pending_triggers("1") == 0

    orch.notify_done("1", 1)
    assert orch.delete_task("1") is True
    assert orch.get("1") is None


# ---------------------------------------------------------------- file deletion
def _seed_task_files(tmp_path: Path):
    task_dir = tmp_path / "tasks" / "42"
    task_dir.mkdir(parents=True)
    (task_dir / "notes.txt").write_text("keep", encoding="utf-8")
    tdir = tmp_path / "transcripts"
    tdir.mkdir()
    (tdir / "exp7-run.jsonl").write_text("{}\n", encoding="utf-8")
    (tdir / "exp70-other.jsonl").write_text("{}\n", encoding="utf-8")
    return task_dir, tdir


def test_stage_task_files_commit_removes_only_owned_transcripts(tmp_path):
    task_dir, tdir = _seed_task_files(tmp_path)
    stage = stage_task_files(tmp_path, "42", exploration_id=7)
    assert stage.deleted is True
    assert stage.stage_dir is not None and stage.stage_dir.exists()
    assert not task_dir.exists()
    assert not (tdir / "exp7-run.jsonl").exists()
    assert (tdir / "exp70-other.jsonl").exists()  # 前缀 exp7- 不得误伤 exp70-
    assert stage.commit() is True
    assert not stage.stage_dir.exists()


def test_stage_task_files_rollback_restores_everything(tmp_path):
    task_dir, tdir = _seed_task_files(tmp_path)
    stage = stage_task_files(tmp_path, "42", exploration_id=7)
    assert not task_dir.exists()
    stage.rollback()
    assert (task_dir / "notes.txt").read_text(encoding="utf-8") == "keep"
    assert (tdir / "exp7-run.jsonl").exists()
    assert (tdir / "exp70-other.jsonl").exists()
    assert stage.done is True


def test_stage_task_files_no_targets_and_bad_id(tmp_path):
    stage = stage_task_files(tmp_path, "missing")
    assert stage.deleted is False and stage.commit() is True
    with pytest.raises(ValueError):
        stage_task_files(tmp_path, "../escape")
    with pytest.raises(ValueError):
        stage_task_files(tmp_path, "a/b")


def test_delete_task_with_stage_files_restores_on_missing_record(tmp_path):
    task_dir, _ = _seed_task_files(tmp_path)
    orch = _orch()
    assert orch.delete_task("42", data_dir=tmp_path, exploration_id=7, stage_files=True) is False
    assert task_dir.exists()  # 任务句柄不存在 → staged 文件必须恢复


def test_delete_task_files_one_shot(tmp_path):
    task_dir, _ = _seed_task_files(tmp_path)
    assert delete_task_files(tmp_path, "42", exploration_id=7) is True
    assert not task_dir.exists()


# ---------------------------------------------------------------- filter / persistence
def test_filter_runnable_syncs_and_skips_paused_queued_terminal():
    orch = _orch()
    views = [_view("1"), _view("2"), _view("3", state="done"), {"bad": "view"}]
    orch.sync_view(_view("2"))
    orch.apply_pause("2")
    orch.sync_view(_view("3", state="done"))
    kept = orch.filter_runnable(views)
    assert [v["taskId"] for v in kept] == ["1"]
    assert orch.get("3").paused is False
    assert orch.is_runnable("1") is True and orch.is_runnable("2") is False
    assert orch.is_runnable("unknown") is True


def test_sqlite_store_roundtrip_keeps_paused_and_queue_state(tmp_path):
    db = tmp_path / "ctrl.db"
    first = TaskOrchestrator(store=SQLiteTaskStore(db))
    first.sync_view(_view("1"))
    first.enqueue_task("1", "bootstrap")
    first.apply_pause("1")
    first.set_paused("1", True)
    first.close = lambda: None  # noqa: SLF001 - 显式生命周期由 store 管理
    first._store.close()  # noqa: SLF001

    second = TaskOrchestrator(store=SQLiteTaskStore(db))
    rec = second.get("1")
    assert rec is not None
    assert rec.paused is True and rec.queue_mode == "bootstrap"
    second._store.close()  # noqa: SLF001


# ---------------------------------------------------------------- worker / HTTP wiring
def test_worker_skips_orchestrator_paused_task_before_claim():
    from app.runtime.engine_control import EngineControl
    from app.runtime.worker import RuntimeWorker

    class _Runtime:
        called = False

        async def step(self, *_args, **_kwargs):  # pragma: no cover - must not run
            self.called = True
            raise AssertionError("orchestrator-paused task reached runtime.step")

    orch = _orch()
    orch.sync_view(_view("t-paused"))
    orch.apply_pause("t-paused")
    runtime = _Runtime()
    worker = RuntimeWorker(runtime=runtime, client=object(),
                           engine_control=EngineControl(), task_orchestrator=orch)
    asyncio.run(worker._process_task({"taskId": "t-paused", "mode": "auto"}))
    assert runtime.called is False


def test_control_routes_pause_resume_list_and_errors(monkeypatch):
    import importlib

    runtime = importlib.import_module("app.routers.runtime")

    class _OfflineClient:
        async def get_task(self, task_id):
            raise RuntimeError("backend offline in test")

    monkeypatch.setattr(runtime, "TaskRuntimeClient", _OfflineClient)
    orch = _orch()
    orch.sync_view(_view("t1"))
    old = set_task_orchestrator(orch)
    app = FastAPI()
    app.include_router(runtime.router)
    client = TestClient(app)
    try:
        listed = client.get("/api/v1/runtime/tasks/control")
        assert listed.status_code == 200
        assert listed.json()["tasks"][0]["task_id"] == "t1"

        paused = client.post("/api/v1/runtime/tasks/control/t1/pause")
        assert paused.status_code == 200
        assert paused.json()["task"]["paused"] is True

        enqueued = client.post("/api/v1/runtime/tasks/control/t1/enqueue?mode=bootstrap")
        assert enqueued.status_code == 200
        assert enqueued.json()["task"]["queued"] is True

        bad = client.post("/api/v1/runtime/tasks/control/t1/enqueue?mode=bad")
        assert bad.status_code == 400

        resumed = client.post("/api/v1/runtime/tasks/control/t1/resume")
        assert resumed.status_code == 200
        assert resumed.json()["task"]["paused"] is False

        # 终态任务不允许恢复
        orch.set_status("t1", "done")
        terminal = client.post("/api/v1/runtime/tasks/control/t1/resume")
        assert terminal.status_code == 409

        missing = client.get("/api/v1/runtime/tasks/control/no-such-task")
        assert missing.status_code == 404
    finally:
        set_task_orchestrator(old)
