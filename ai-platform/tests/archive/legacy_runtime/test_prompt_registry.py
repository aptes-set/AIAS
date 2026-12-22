"""A1-03 regression suite: prompt versions, variables, preview, wrapups + wiring."""
from __future__ import annotations

import asyncio
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.runtime.prompt_registry import (
    PromptNotFound,
    PromptRegistry,
    PromptValidationError,
    PromptVariable,
    PromptVersion,
    set_prompt_registry,
)


BASE = "You are a test agent. Target={{Target}}."
WRAP_DEFAULT = "BUILTIN WRAPUP"
TIMEOUT_DEFAULT = "BUILTIN TIMEOUT WRAPUP"


def _registry(path=None, now=1000.0):
    reg = PromptRegistry(path=path, clock=lambda: now)
    reg.register_agent(
        "tester", BASE,
        variables=(PromptVariable("Target", "target host", "example.test"),),
        wrapup_default=WRAP_DEFAULT, wrapup_max_turns=2,
        task_timeout_wrapup_default=TIMEOUT_DEFAULT, task_timeout_wrapup_max_turns=1,
    )
    return reg


def test_register_is_idempotent_and_versions_start_at_one():
    reg = _registry()
    assert reg.register_agent("tester", BASE, variables=(
        PromptVariable("Target", "target host", "example.test"),)) is False
    assert reg.current_version("tester") == 1
    versions = reg.list_versions("tester")
    assert [v.version for v in versions] == [1]
    assert isinstance(versions[0], PromptVersion)
    assert versions[0].source == "builtin"
    assert reg.current_prompt("tester") == BASE


def test_save_prompt_appends_versions_and_changes_current():
    reg = _registry()
    v2 = reg.save_prompt("tester", "V2 Target={{Target}}", note="first edit", author="alice")
    assert v2 == 2
    v3 = reg.save_prompt("tester", "V3 Target={{.Target}}", note="go style")
    assert v3 == 3
    assert reg.current_prompt("tester") == "V3 Target={{.Target}}"
    assert [v.version for v in reg.list_versions("tester")] == [3, 2, 1]
    assert [v.author for v in reg.list_versions("tester")][:2] == ["ui", "alice"]
    assert reg.render("tester", sample={"Target": "a.test"}) == "V3 Target=a.test"


def test_save_prompt_rejects_unknown_variable_and_bad_syntax():
    """unknown variable / malformed braces must be rejected before storage."""
    reg = _registry()
    with pytest.raises(PromptValidationError):
        reg.save_prompt("tester", "bad {{Missing}}")
    with pytest.raises(PromptValidationError):
        reg.save_prompt("tester", "bad {{Target")
    with pytest.raises(PromptValidationError):
        reg.save_prompt("tester", "   ")
    assert reg.current_version("tester") == 1  # 拒绝不能留下版本
    assert "允许列表" in reg.validate_template("tester", "{{.Nope}}")


def test_reset_prompt_restores_builtin_as_new_version():
    reg = _registry()
    reg.save_prompt("tester", "changed")
    version = reg.reset_prompt("tester")
    assert version == 3
    assert reg.current_prompt("tester") == BASE
    latest = reg.list_versions("tester")[0]
    assert latest.source == "reset" and latest.note == "reset to builtin default"


def test_global_variables_are_authoritative_and_deduplicated():
    reg = PromptRegistry(clock=lambda: 1.0)
    reg.register_agent(
        "dedupe", "hi {{TaskId}} {{Target}}",
        variables=(PromptVariable("TaskId", "shadowed", "bad"),
                   PromptVariable("Target", "target", "t.test")),
    )
    variables = {v.name: v for v in reg.prompt_vars("dedupe")}
    assert variables["TaskId"].source == "runtime"
    assert variables["TaskId"].example != "bad"
    assert variables["Target"].source == "agent"
    assert len([v for v in reg.prompt_vars("dedupe") if v.name == "TaskId"]) == 1


def test_render_and_preview_error_semantics():
    reg = _registry()
    reg.save_prompt("tester", "T={{Target}} N={{Now}} Id={{TaskId}}")
    rendered = reg.render_current("tester", sample={"TaskId": "t-9", "Now": "now"})
    assert "T=example.test" in rendered
    assert "Id=t-9" in rendered
    good = reg.preview("tester", template="X={{Target}}", sample={"Target": "x.test"})
    assert good == {"rendered": "X=x.test", "error": ""}
    bad = reg.preview("tester", template="X={{Unknown}}", sample={})
    assert bad["rendered"] == "" and "Unknown" in bad["error"]
    assert reg.render("tester", template="T={{Target}} N={{Now}} Id={{TaskId}}",
                      sample={"Target": "y", "Now": "now", "TaskId": "t-9"}) == "T=y N=now Id=t-9"


def test_wrapup_and_task_timeout_overrides_are_independent_and_resettable():
    reg = _registry()
    w = reg.get_wrapup("tester")
    assert w["default"] == WRAP_DEFAULT and w["is_override"] is False
    assert w["effective_prompt"] == WRAP_DEFAULT and w["effective_max_turns"] == 2

    w = reg.save_wrapup("tester", "CUSTOM WRAP", max_turns=5)
    assert w["prompt"] == "CUSTOM WRAP" and w["effective_max_turns"] == 5
    assert w["is_override"] is True

    w = reg.save_wrapup("tester", "", max_turns=-3)  # 负数归一为 0 → 回落默认
    assert w["max_turns"] == 0 and w["effective_max_turns"] == 2
    assert w["effective_prompt"] == WRAP_DEFAULT

    w = reg.reset_wrapup("tester")
    assert w["prompt"] == "" and w["effective_prompt"] == WRAP_DEFAULT

    # task-timeout 覆盖不受普通 wrapup 影响
    t = reg.get_task_timeout_wrapup("tester")
    assert t["default"] == TIMEOUT_DEFAULT and t["effective_max_turns"] == 1
    t = reg.save_task_timeout_wrapup("tester", "TIMEOUT CUSTOM", max_turns=3)
    assert t["effective_prompt"] == "TIMEOUT CUSTOM" and t["effective_max_turns"] == 3
    assert reg.get_wrapup("tester")["effective_prompt"] == WRAP_DEFAULT
    t = reg.reset_task_timeout_wrapup("tester")
    assert t["effective_prompt"] == TIMEOUT_DEFAULT and t["effective_max_turns"] == 1


def test_unknown_agent_raises_not_found():
    reg = _registry()
    with pytest.raises(PromptNotFound):
        reg.current_prompt("nope")
    with pytest.raises(PromptNotFound):
        reg.save_prompt("nope", "x")


def test_json_persistence_roundtrip(tmp_path):
    path = tmp_path / "prompts.json"
    first = _registry(path, now=100.0)
    first.save_prompt("tester", "V2 {{Target}}", note="persisted", author="alice")
    first.save_wrapup("tester", "WRAP 2", max_turns=4)
    first.save_task_timeout_wrapup("tester", "TIMEOUT 2", max_turns=6)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["agents"]["tester"]["versions"][-1]["template"] == "V2 {{Target}}"

    second = PromptRegistry(path=path, clock=lambda: 200.0)
    # 载入后 register_agent 只补内置默认/变量表，不覆盖磁盘版本和收尾词
    second.register_agent(
        "tester", BASE,
        variables=(PromptVariable("Target", "target host", "example.test"),),
        wrapup_default=WRAP_DEFAULT, wrapup_max_turns=2,
        task_timeout_wrapup_default=TIMEOUT_DEFAULT, task_timeout_wrapup_max_turns=1,
    )
    assert second.current_version("tester") == 2
    assert second.current_prompt("tester") == "V2 {{Target}}"
    assert second.get_wrapup("tester")["prompt"] == "WRAP 2"
    assert second.get_wrapup("tester")["effective_max_turns"] == 4
    assert second.get_task_timeout_wrapup("tester")["prompt"] == "TIMEOUT 2"
    assert second.list_versions("tester")[0].author == "alice"


def test_http_prompt_routes_crud_preview_and_wrapups():
    import importlib

    runtime = importlib.import_module("app.routers.runtime")
    reg = _registry()
    old = set_prompt_registry(reg)
    app = FastAPI()
    app.include_router(runtime.router)
    client = TestClient(app)
    try:
        listed = client.get("/api/v1/runtime/prompts")
        assert listed.status_code == 200
        assert any(a["agent_key"] == "tester" for a in listed.json()["agents"])

        saved = client.put("/api/v1/runtime/prompts/tester",
                           json={"template": "HTTP {{Target}}", "note": "via api"})
        assert saved.status_code == 200
        assert saved.json()["version"] == 2
        assert saved.json()["prompt"] == "HTTP {{Target}}"

        previewed = client.post("/api/v1/runtime/prompts/tester/preview",
                                json={"template": "P={{Target}}", "sample": {"Target": "z"}})
        assert previewed.status_code == 200
        assert previewed.json()["rendered"] == "P=z"

        rejected = client.put("/api/v1/runtime/prompts/tester",
                              json={"template": "bad {{Nope}}"})
        assert rejected.status_code == 400

        wrap = client.put("/api/v1/runtime/prompts/tester/wrapup",
                          json={"prompt": "W", "max_turns": 3})
        assert wrap.status_code == 200
        assert wrap.json()["wrapup"]["effective_prompt"] == "W"

        timeout = client.put("/api/v1/runtime/prompts/tester/task-timeout-wrapup",
                             json={"prompt": "TW", "max_turns": 4})
        assert timeout.status_code == 200
        assert timeout.json()["task_timeout_wrapup"]["effective_prompt"] == "TW"

        reset = client.post("/api/v1/runtime/prompts/tester/reset")
        assert reset.status_code == 200 and reset.json()["prompt"] == BASE
        assert client.get("/api/v1/runtime/prompts/nope").status_code == 404
    finally:
        set_prompt_registry(old)


def test_reasoner_uses_current_registry_prompt(monkeypatch):
    from app.runtime import reasoner as reasoner_mod
    from app.runtime.reasoner import Reasoner

    captured: list[str] = []

    class _Llm:
        available = True
        last_usage = {}

        async def chat_json(self, system_prompt, _payload):
            captured.append(system_prompt)
            return {
                "task_id": "t-prompt",
                "current_hypothesis": "H1",
                "claim": "endpoint exists",
                "required_capability": "recon.http",
                "next_action": "GET /api/orders",
            }

    class _Ctx:
        task_id = "t-prompt"
        previous_next_action = None

    reg = PromptRegistry()
    reg.register_agent("reasoner", reasoner_mod.SYSTEM_PROMPT,
                       wrapup_max_turns=2, task_timeout_wrapup_max_turns=1)
    reg.save_prompt("reasoner", "CUSTOM {{TaskId}} @ {{Now}} {{DataDir}}\n")
    old = set_prompt_registry(reg)
    monkeypatch.setattr(reasoner_mod, "build_prompt_payload", lambda _ctx: {})
    monkeypatch.setattr(reasoner_mod, "guard_note", lambda _ctx: "")
    try:
        frame = asyncio.run(Reasoner(_Llm())._from_provider(_Ctx()))  # noqa: SLF001
        assert frame is not None
        assert len(captured) == 1
        assert captured[0].startswith("CUSTOM t-prompt @ ")
        assert "{{TaskId}}" not in captured[0]
    finally:
        set_prompt_registry(old)
