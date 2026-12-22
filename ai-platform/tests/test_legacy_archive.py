"""W5：退役模块已物理归档，生产 app/ 不再 import，CORE_TOOL_NAMES 由 runtime 自持。"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

from app.runtime.core_tools import CORE_TOOL_NAMES
from reference.legacy_runtime.executor import core_tool_names
from reference.legacy import intent_rollup, intent_session, scheduler, tree_feedback
from reference.legacy.planner import planner_constraints_message, run_agent

APP = Path(__file__).resolve().parents[1] / "app"
RETIRED_MODULES = (
    "app.runtime.scheduler",
    "app.runtime.intent_session",
    "app.runtime.intent_rollup",
    "app.runtime.tree_feedback",
    "app.agent.planner",
)


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8-sig", errors="replace"))
    out: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            out.add(node.module)
            out.update(f"{node.module}.{alias.name}" for alias in node.names)
    return out


def test_retired_modules_absent_from_app_and_core_tools_runtime_owned():
    for relative in (
        "runtime/scheduler.py", "runtime/intent_session.py", "runtime/intent_rollup.py",
        "runtime/tree_feedback.py", "agent/planner.py",
    ):
        assert not (APP / relative).exists(), f"retired module still in app/: {relative}"
    for name in RETIRED_MODULES:
        assert name not in sys.modules, f"production import resurrected retired module: {name}"
    assert core_tool_names() is CORE_TOOL_NAMES
    assert "jwt_inspect" in CORE_TOOL_NAMES and "oob_probe" in CORE_TOOL_NAMES


def test_app_source_has_no_imports_of_retired_or_reference_modules():
    forbidden = tuple(RETIRED_MODULES) + ("reference.legacy",)
    bad: list[str] = []
    for path in APP.rglob("*.py"):
        for module in _imports(path):
            if module.startswith(forbidden) or any(
                    module.endswith(suffix) for suffix in (
                        "runtime.scheduler", "runtime.intent_session",
                        "runtime.intent_rollup", "runtime.tree_feedback",
                        "agent.planner")):
                bad.append(f"{path.relative_to(APP)} -> {module}")
    assert bad == [], f"production app imports retired modules: {bad}"


def test_reference_archive_keeps_original_behaviour_symbols():
    assert callable(planner_constraints_message)
    assert callable(run_agent)
    assert hasattr(intent_session, "IntentSessionRegistry")
    assert hasattr(intent_rollup, "IntentRollup")
    assert hasattr(scheduler, "ParallelScheduler")
    assert callable(tree_feedback.apply_verdict)
    assert callable(tree_feedback.summarize)
