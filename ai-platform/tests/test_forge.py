"""P4-4 ToolForge 测试：回归门禁、运行时注册、落盘/恢复、审计。"""
from __future__ import annotations

import asyncio
import json

import pytest

from app.agent import tools as tools_mod
from app.forge import toolforge
from app.forge.toolforge import ToolForge


@pytest.fixture
def forge_env(tmp_path, monkeypatch):
    before_all = list(tools_mod.ALL_TOOLS)
    before_names = set(tools_mod.TOOL_NAMES)
    forge = ToolForge(tmp_path / "forge")
    toolforge.set_forge(forge)
    try:
        yield forge
    finally:
        from app.kernel import unregister

        for name in list(forge._tools):
            unregister(name)
        tools_mod.ALL_TOOLS[:] = before_all
        tools_mod.TOOL_NAMES.clear()
        tools_mod.TOOL_NAMES.update(before_names)
        toolforge.set_forge(None)


def _install_fake_sandbox(monkeypatch, *, fail: bool = False):
    import app.sandbox.client as client_mod

    calls: list[dict] = []

    async def fake_execute_code(**kwargs):
        calls.append(kwargs)
        if fail:
            return {"exit_code": 1, "stdout": "", "stderr": "boom"}
        try:
            payload = json.loads(kwargs.get("stdin") or "{}")
            n = int(payload.get("n", 0))
        except (ValueError, TypeError):
            n = 0
        return {"exit_code": 0, "stdout": f"{n * 2}\n", "stderr": ""}

    monkeypatch.setattr(client_mod, "execute_code", fake_execute_code)
    return calls


def _cases():
    return [{"name": "double", "stdin": '{"n": 21}', "expect_stdout_contains": "42"}]


def test_forge_rejects_when_regression_fails(forge_env, monkeypatch, tmp_path):
    from app.kernel import registered_names
    from app.security import audit

    monkeypatch.setenv("AUDIT_LOG_DIR", str(tmp_path / "audit"))
    _install_fake_sandbox(monkeypatch, fail=True)
    result = asyncio.run(forge_env.forge(
        name="forge_fail", description="x", code="print(1)", cases=_cases(),
    ))
    assert result["registered"] is False
    assert result["failed"] == ["double"]
    assert "forge_fail" not in registered_names()
    assert "forge_fail" not in tools_mod.TOOL_NAMES
    events = audit.read_events(event="forge.reject")
    assert events and events[0]["name"] == "forge_fail"


def test_forge_registers_after_regression_passes(forge_env, monkeypatch, tmp_path):
    from app.kernel import get_spec, registered_names
    from app.security import audit

    monkeypatch.setenv("AUDIT_LOG_DIR", str(tmp_path / "audit"))
    calls = _install_fake_sandbox(monkeypatch)
    result = asyncio.run(forge_env.forge(
        name="forge_double", description="double n", code="...", cases=_cases(),
        task_id="t-forge",
    ))
    assert result["registered"] is True
    assert calls and calls[0]["stdin"] == '{"n": 21}'
    assert calls[0]["network"] is False
    assert "forge_double" in registered_names()
    assert get_spec("forge_double") is not None
    assert "forge_double" in tools_mod.TOOL_NAMES
    assert any(t["function"]["name"] == "forge_double" for t in tools_mod.ALL_TOOLS)
    assert audit.read_events(event="forge.register")
    # 注册表落盘
    assert (tmp_path / "forge" / "registry.json").is_file()


def test_forge_name_validation(forge_env, monkeypatch, tmp_path):
    monkeypatch.setenv("AUDIT_LOG_DIR", str(tmp_path / "audit"))
    _install_fake_sandbox(monkeypatch)
    for bad in ("sum", "forge_", "Forge_x", "forge_1abc", "forge_has-dash"):
        result = asyncio.run(forge_env.forge(name=bad, description="", code="x", cases=_cases()))
        assert result["registered"] is False, bad
    # 与内置工具冲突
    dup = asyncio.run(forge_env.forge(name="forge_tool", description="", code="x", cases=_cases()))
    assert dup["registered"] is False
    # 同一进程内重名
    first = asyncio.run(forge_env.forge(name="forge_uniq", description="", code="x", cases=_cases()))
    assert first["registered"] is True
    second = asyncio.run(forge_env.forge(name="forge_uniq", description="", code="x", cases=_cases()))
    assert second["registered"] is False


def test_forged_tool_executes_through_kernel(forge_env, monkeypatch, tmp_path):
    from app.agent.executor import execute_tool
    from app.security import audit

    monkeypatch.setenv("AUDIT_LOG_DIR", str(tmp_path / "audit"))
    calls = _install_fake_sandbox(monkeypatch)
    asyncio.run(forge_env.forge(name="forge_double2", description="d", code="...", cases=_cases()))

    result = asyncio.run(execute_tool("forge_double2", {"n": 21}, user_id=1, task_id="task-9"))
    assert result["stdout"].strip() == "42"
    exec_calls = [c for c in calls if c["task_id"] == "task-9"]
    assert exec_calls and exec_calls[-1]["stdin"] == '{"n": 21}'
    assert audit.read_events(event="forge.execute")


def test_forge_persistence_and_hash_guard(forge_env, monkeypatch, tmp_path):
    monkeypatch.setenv("AUDIT_LOG_DIR", str(tmp_path / "audit"))
    _install_fake_sandbox(monkeypatch)
    asyncio.run(forge_env.forge(name="forge_persist", description="p", code="print(1)",
                                cases=_cases()))
    path = tmp_path / "forge" / "registry.json"

    fresh = ToolForge(tmp_path / "forge")
    loaded = asyncio.run(fresh.load())
    assert loaded["loaded"] == 1
    from app.kernel import get_spec
    assert get_spec("forge_persist") is not None

    # 篡改代码 → 哈希不匹配 → 拒绝加载
    from app.kernel import unregister
    unregister("forge_persist")
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["tools"][0]["code"] = "print('tampered')"
    path.write_text(json.dumps(payload), encoding="utf-8")
    loaded2 = asyncio.run(ToolForge(tmp_path / "forge").load())
    assert loaded2["loaded"] == 0
    assert get_spec("forge_persist") is None


def test_forge_remove_unregisters(forge_env, monkeypatch, tmp_path):
    from app.kernel import registered_names
    from app.security import audit

    monkeypatch.setenv("AUDIT_LOG_DIR", str(tmp_path / "audit"))
    _install_fake_sandbox(monkeypatch)
    asyncio.run(forge_env.forge(name="forge_tmp", description="", code="x", cases=_cases()))
    assert "forge_tmp" in registered_names()
    removed = asyncio.run(forge_env.remove("forge_tmp", reason="test"))
    assert removed["removed"] is True
    assert "forge_tmp" not in registered_names()
    assert "forge_tmp" not in tools_mod.TOOL_NAMES
    assert not any(t["function"]["name"] == "forge_tmp" for t in tools_mod.ALL_TOOLS)
    assert audit.read_events(event="forge.remove")
