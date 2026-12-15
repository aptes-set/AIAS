"""B2-03 regression suite: planner prompt receives task constraints."""
from __future__ import annotations

import inspect

from reference.legacy.planner import planner_constraints_message, run_agent
from app.runtime.runtime_settings import (
    MemorySettingsStore,
    RuntimeSettings,
    set_runtime_settings,
)
from app.runtime.task_constraints import (
    ConstraintStore,
    get_task_constraint_store,
    set_task_constraint_store,
)


def test_planner_constraints_message_uses_planner_switch(tmp_path):
    store = ConstraintStore(path=tmp_path / "constraints.json", clock=lambda: 1000.0)
    store.add_constraint("task-x", "allow", "只测 staging 入口")
    store.add_constraint("task-x", "deny", "不要执行破坏性 payload")
    old_store = set_task_constraint_store(store)
    settings = RuntimeSettings(store=MemorySettingsStore())
    old_settings = set_runtime_settings(settings)
    try:
        assert get_task_constraint_store() is store
        message = planner_constraints_message("task-x")
        assert message and message["role"] == "system"
        assert "只测 staging 入口" in message["content"]
        assert "不要执行破坏性 payload" in message["content"]

        # planner 开关关闭：不注入
        settings.update({"constraints_inject_planner": False})
        assert planner_constraints_message("task-x") is None

        # worker 开关关闭不影响 planner
        settings.update({"constraints_inject_planner": True,
                         "constraints_inject_worker": False})
        assert planner_constraints_message("task-x") is not None

        # 无约束 / 无 task id：不注入
        assert planner_constraints_message("task-empty") is None
        assert planner_constraints_message("", "") is None
        # agent_id 作为 task id 回退
        assert planner_constraints_message("", "task-x") is not None
    finally:
        set_task_constraint_store(old_store)
        set_runtime_settings(old_settings)


def test_run_agent_accepts_task_id_for_planner_constraint_injection():
    params = inspect.signature(run_agent).parameters
    assert "task_id" in params
    assert params["task_id"].default == ""
    assert "render_for_task" in inspect.getsource(planner_constraints_message)
