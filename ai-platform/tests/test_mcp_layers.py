"""N-21：MCP 三层（内置清单 / 授权绑定 / 沙箱审计）的离线单测。

覆盖五条验收：默认未启用 + 启用提示、启用后只读可用写类被拒、无 engagement 拒
非只读 server、每次调用写 mcp_call（含 args_hash）、清单外 server fail-closed。
全部用既有的 ``scripts/e2e/mcp_fixture_server.py`` 当 server，不另造夹具。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import pathlib
import sys

import pytest

from app.mcp import audit, catalog, enable as enable_cli, gate, state
from app.mcp.client import McpError, StdioMcpClient

ROOT = pathlib.Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "scripts" / "e2e" / "mcp_fixture_server.py"
REPO_CATALOG = pathlib.Path(__file__).resolve().parents[1] / "config" / "mcp_builtin.json"


# ---------------------------------------------------------------- fixtures


@pytest.fixture()
def env(tmp_path, monkeypatch):
    """隔离用户级 state + 一份清单副本（绝不改仓库文件）+ 关掉审计外发。

    副本里把 fixture server 的工具名（echo/add）挂到 filesystem 的只读集上：
    验收时节点的 command 会换成 ``mcp_fixture_server.py``，工具名自然也要映射 ——
    这正是 scripts/e2e/verify_mcp.py 做的事。
    """
    state_file = tmp_path / "mcp_state.json"
    catalog_file = tmp_path / "mcp_builtin.json"
    data = json.loads(REPO_CATALOG.read_text(encoding="utf-8"))
    for row in data.get("servers") or []:
        if row.get("name") == "filesystem":
            row["allow"] = list(row["allow"]) + ["echo", "add"]
            row["read_only_tools"] = list(row["read_only_tools"]) + ["echo", "add"]
    catalog_file.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    monkeypatch.setenv(state.ENV_STATE, str(state_file))
    monkeypatch.setenv(catalog.ENV_CATALOG, str(catalog_file))
    monkeypatch.setenv("MCP_AUDIT_DISABLED", "1")
    audit.clear()
    yield {"state": state_file, "catalog": catalog_file}
    audit.clear()


def _fixture_command() -> list[str]:
    return [sys.executable, str(FIXTURE)]


# ---------------------------------------------------------------- 清单


def test_catalog_lists_the_three_canonical_servers(env):
    names = catalog.names()
    assert names == ["filesystem", "git", "postgres"]
    for name in names:
        row = catalog.entry(name)
        assert row["command"], name
        assert row["env"]["AIAS_MCP_SERVER"] == name
        # 仓库清单默认全部 enabled=false（带清单 != 开能力）
        assert row["enabled"] is False


def test_catalog_fail_closed_when_file_missing(env, monkeypatch, tmp_path):
    monkeypatch.setenv(catalog.ENV_CATALOG, str(tmp_path / "nope.json"))
    data = catalog.load_catalog()
    assert data["servers"] == {}
    assert "catalog missing" in data["error"]


def test_read_only_split_for_filesystem_and_postgres(env):
    fs = catalog.entry("filesystem")
    assert catalog.is_read_only(fs, "read_file") is True
    assert catalog.is_read_only(fs, "write_file") is False
    assert fs["read_only"] is True
    pg = catalog.entry("postgres")
    assert pg["read_only"] is False
    assert catalog.is_read_only(pg, "query") is False


def test_catalog_file_is_not_modified_by_enable(env):
    before = hashlib.sha256(REPO_CATALOG.read_bytes()).hexdigest()
    state.enable("filesystem")
    after = hashlib.sha256(REPO_CATALOG.read_bytes()).hexdigest()
    assert before == after


# ---------------------------------------------------------------- 启用位 / CLI


def test_enable_writes_user_state_not_repo(env):
    assert state.enabled_names() == []
    state.enable("filesystem")
    assert state.enabled_names() == ["filesystem"]
    assert state.is_enabled("filesystem") is True
    payload = json.loads(env["state"].read_text(encoding="utf-8"))
    assert payload["servers"]["filesystem"]["enabled"] is True


def test_disable_round_trip(env):
    state.enable("git")
    assert state.is_enabled("git")
    state.disable("git")
    assert state.is_enabled("git") is False


def test_cli_enable_and_list(env, capsys):
    assert enable_cli.main(["filesystem"]) == 0
    out = capsys.readouterr().out
    assert "已启用 filesystem" in out
    assert state.is_enabled("filesystem")
    assert enable_cli.main(["--list"]) == 0
    listing = capsys.readouterr().out
    assert "[ON ] filesystem" in listing
    assert "[off] postgres" in listing


def test_cli_refuses_unknown_server(env, capsys):
    assert enable_cli.main(["kubernetes"]) == 1
    assert "不在内置清单" in capsys.readouterr().err
    assert not state.is_enabled("kubernetes")


def test_enable_hint_carries_the_command(env):
    hint = catalog.enable_hint("filesystem")
    assert "python -m app.mcp.enable filesystem" in hint
    assert "docker exec -w /app -e PYTHONPATH=/app aias-ai" in hint


# ---------------------------------------------------------------- 闸门（纯函数）


def test_decide_start_denies_disabled_with_hint(env):
    decision = gate.decide_start("filesystem")
    assert decision.allow is False
    assert decision.code == "mcp_disabled"
    assert "python -m app.mcp.enable filesystem" in decision.hint


def test_decide_start_denies_unknown_server(env):
    decision = gate.decide_start("kubernetes")
    assert decision.allow is False
    assert decision.code == "not_in_catalog"


def test_decide_start_allows_enabled_read_only_server(env):
    state.enable("filesystem")
    decision = gate.decide_start("filesystem")
    assert decision.allow is True
    assert decision.read_only is True


def test_decide_start_requires_engagement_for_write_server(env, monkeypatch):
    state.enable("postgres")
    monkeypatch.setattr(gate, "current_engagement", lambda: None)
    decision = gate.decide_start("postgres")
    assert decision.allow is False
    assert decision.code == "engagement_required"
    monkeypatch.setattr(gate, "current_engagement", lambda: 42)
    assert gate.decide_start("postgres").allow is True


def test_decide_call_read_only_needs_no_engagement(env, monkeypatch):
    state.enable("filesystem")
    monkeypatch.setattr(gate, "current_engagement", lambda: None)
    decision = gate.decide_call("filesystem", "read_file")
    assert decision.allow is True
    assert decision.read_only is True


def test_decide_call_write_needs_engagement(env, monkeypatch):
    state.enable("filesystem")
    monkeypatch.setattr(gate, "current_engagement", lambda: None)
    decision = gate.decide_call("filesystem", "write_file")
    assert decision.allow is False
    assert decision.code == "engagement_required"
    # 有 engagement + 目标在 scope 内 → 写类工具才放行（"允许全部"）
    monkeypatch.setattr(gate, "current_engagement", lambda: 11)
    allowed = gate.decide_call("filesystem", "write_file", engagement_id=11, user_id=1,
                               scope_checker=lambda target, tid: True)
    assert allowed.allow is True


def test_decide_call_deny_list_wins(env, monkeypatch):
    """清单条目的 deny 是"永不放开"：即使有 engagement 也拒。"""
    state.enable("filesystem")
    monkeypatch.setattr(gate, "current_engagement", lambda: 7)
    synthetic = {"path": "inline",
                 "servers": {"filesystem": {**catalog.entry("filesystem"),
                                            "deny": ["write_file"]}}}
    decision = gate.decide_call("filesystem", "write_file", engagement_id=7,
                                catalog=synthetic,
                                scope_checker=lambda target, tid: True)
    assert decision.allow is False
    assert decision.code == "tool_denied"


def test_decide_call_scope_allow_and_deny(env, monkeypatch):
    state.enable("postgres")
    monkeypatch.setattr(gate, "current_engagement", lambda: 7)
    ok = gate.decide_call("postgres", "query", engagement_id=7, user_id=1,
                          scope_checker=lambda target, tid: True)
    assert ok.allow is True
    assert ok.engagement_id == 7
    denied = gate.decide_call("postgres", "query", engagement_id=7, user_id=1,
                              scope_checker=lambda target, tid: False)
    assert denied.allow is False
    assert denied.code == "out_of_scope"
    unknown = gate.decide_call("postgres", "query", engagement_id=7, user_id=1,
                               scope_checker=lambda target, tid: None)
    assert unknown.allow is False
    assert unknown.code == "out_of_scope"
    assert "fail-closed" in unknown.reason


def test_resolve_server_uses_env_label_then_command(env):
    assert gate.resolve_server("", env={"AIAS_MCP_SERVER": "git"}) == "git"
    matched = gate.resolve_server("", command=["npx", "-y",
                                               "@modelcontextprotocol/server-postgres"])
    assert matched == "postgres"
    assert gate.resolve_server("") == ""


def test_governed_gate_reports_denial_as_tool_error(env):
    decision = gate.decide_call("postgres", "query")
    payload = gate.decision_error(decision)
    assert payload["ok"] is False
    assert payload["error"] in ("mcp_disabled", "engagement_required")


# ---------------------------------------------------------------- 真进程（fixture server）


def test_client_start_denied_when_disabled(env):
    client = StdioMcpClient(_fixture_command(), env={"AIAS_MCP_SERVER": "filesystem"},
                            timeout=5)
    with pytest.raises(McpError) as exc:
        client.start()
    message = str(exc.value)
    assert "mcp_disabled" in message
    assert "python -m app.mcp.enable filesystem" in message
    client.close()


def test_client_allows_read_tool_and_denies_write(env):
    state.enable("filesystem")
    client = StdioMcpClient(_fixture_command(), env={"AIAS_MCP_SERVER": "filesystem"},
                            timeout=5)
    try:
        client.start()
        init = client.initialize()
        assert init.get("serverInfo", {}).get("name")
        tools = [item["name"] for item in client.list_tools()]
        assert "echo" in tools
        # 只读 server 上，"不在只读集"的工具 = 写类 → 无 engagement 必拒
        with pytest.raises(McpError) as exc:
            client.call_tool("shell_exec", {"cmd": "id"})
        assert "engagement_required" in str(exc.value)
    finally:
        client.close()


def test_client_writes_mcp_call_audit(env):
    state.enable("filesystem")
    client = StdioMcpClient(_fixture_command(), env={"AIAS_MCP_SERVER": "filesystem"},
                            timeout=5)
    try:
        client.start()
        client.initialize()
        result = client.call_tool("echo", {"text": "hi"})
        assert result["content"][0]["text"] == "hi"
    finally:
        client.close()
        audit.drain(timeout=2)
    records = audit.recent(event_type="mcp_call")
    assert records, "每次 MCP 调用都必须有 mcp_call 审计"
    payload = records[-1]["payload"]
    assert payload["server"] == "filesystem"
    assert payload["tool"] == "echo"
    assert payload["ok"] is True
    assert isinstance(payload["latency_ms"], int)
    assert len(payload["args_hash"]) == 16


def test_client_denial_is_audited_as_mcp_denied(env):
    client = StdioMcpClient(_fixture_command(), env={"AIAS_MCP_SERVER": "kubernetes"},
                            timeout=5)
    with pytest.raises(McpError):
        client.start()
    audit.drain(timeout=2)
    denied = audit.recent(event_type="mcp_denied")
    assert denied, "清单外 server 的拒绝必须留 mcp_denied"
    assert denied[-1]["payload"]["code"] == "not_in_catalog"


def test_unlabeled_client_is_ungoverned(env):
    """既有 MCP_CONFIG 白名单语义不变：不带清单标签的进程由上层白名单负责。"""
    client = StdioMcpClient(_fixture_command(), timeout=5)
    try:
        assert client.authorize().code == "ungoverned"
        client.start()
        client.initialize()
        assert client.list_tools()
    finally:
        client.close()


# ---------------------------------------------------------------- 审计 & 白名单不变


def test_args_hash_is_stable_and_hashes_arguments():
    assert audit.args_hash("echo", {"a": 1}) == audit.args_hash("echo", {"a": 1})
    assert audit.args_hash("echo", {"a": 1}) != audit.args_hash("echo", {"a": 2})
    assert len(audit.args_hash("echo", {"a": 1})) == 16


def test_audit_without_task_context_records_why_it_was_not_written():
    audit.clear()
    record = audit.mcp_call("filesystem", "echo", {"text": "x"}, ok=True, latency_ms=3,
                            wait=True)
    assert record["payload"]["server"] == "filesystem"
    assert record["written"] is False
    assert "no task context" in record["write_error"]


def test_platform_mcp_whitelist_still_fails_closed():
    """负向不变式：MCP_CONFIG 里没有的 server 一律拒绝（原有行为，不放宽）。"""
    from app.agent.platform_tools import select_mcp_call

    conf, reason = select_mcp_call({}, "filesystem", "read_file")
    assert conf is None
    assert "fail-closed" in reason
    conf, reason = select_mcp_call({"git": {"name": "git", "command": ["x"],
                                            "allow": ["git_log"]}},
                                   "filesystem", "read_file")
    assert conf is None
    assert "不在白名单" in reason


def test_async_decide_call_wrapper(env, monkeypatch):
    state.enable("git")
    monkeypatch.setattr(gate, "current_engagement", lambda: 3)
    decision = asyncio.run(gate.async_decide_call("git", "git_log"))
    assert decision.allow is True
