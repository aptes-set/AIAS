"""A1-14 regression suite: residual engine/task orchestration wiring audit."""
from __future__ import annotations

import importlib

from app.runtime.engine_control import (
    EngineControl,
    EngineErrorKind,
    classify_worker_error,
    get_engine_control,
    is_thinking_only_turn,
)
from app.runtime.task_orchestrator import SQLiteTaskStore, TaskOrchestrator

runtime_router = importlib.import_module("app.routers.runtime")


def test_engine_control_and_orchestrator_public_api(tmp_path):
    ctl = EngineControl()
    assert ctl.start("t1") is True and ctl.can_run("t1") is True
    ctl.pause("t1")
    assert ctl.is_paused("t1") is True and ctl.can_run("t1") is False
    assert ctl.resume("t1") is True
    assert get_engine_control() is not None
    assert isinstance(classify_worker_error(RuntimeError("boom")), EngineErrorKind)
    assert is_thinking_only_turn({"content": ""}) in (True, False)

    orch = TaskOrchestrator(store=SQLiteTaskStore(tmp_path / "tasks.db"))
    assert callable(orch.delete_task)
    assert callable(orch.get)
    assert SQLiteTaskStore is not None


def test_control_routes_present():
    paths = {getattr(route, "path", "") for route in runtime_router.router.routes}
    base = "/api/v1/runtime"
    assert base + "/tasks/control" in paths
    assert base + "/tasks/control/{task_id}/pause" in paths
    assert base + "/tasks/control/{task_id}/resume" in paths
    assert base + "/tasks/batch-control/pause" in paths
    assert base + "/tasks/batch-control/resume" in paths
