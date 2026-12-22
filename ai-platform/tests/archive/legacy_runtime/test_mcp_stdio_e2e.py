"""W3：真实本地 Python MCP stdio 服务端到端（不替换 StdioMcpClient）。

覆盖 catalog → state 启用 → discover → 持久缓存 → McpToolSource manifest →
ToolRouter → kernel invoke_tool → 结果/审计；另测 deny、未启用隐藏、缓存刷新、
read-only 策略、超时错误与可执行文件 preflight。
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest

from app.agent.manifest import manifest_for
from app.kernel import InvocationContext, invoke_tool
from app.mcp import audit, catalog, enable as enable_cli, state
from app.mcp.client import McpError, StdioMcpClient
from app.mcp.discover import (
    discover_server_tools, get_tool_cache, reset_tool_cache,
)
from app.mcp.preflight import preflight_entry
from app.runtime.executor import Executor
from app.runtime.models import DecisionFrame, RoutedTool, TaskContext
from app.runtime.tool_router import ToolRouter
from app.runtime.tool_sources import McpToolSource, mcp_public_name, run_mcp_tool

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "mcp" / "stdio_fixture_server.py"


@pytest.fixture()
def mcp_env(tmp_path, monkeypatch):
    catalog_file = tmp_path / "mcp_builtin.json"
    state_file = tmp_path / "mcp_state.json"
    cache_file = tmp_path / "mcp_tools_cache.json"
    payload = {
        "version": 1, "transport": "stdio",
        "servers": [
            {
                "name": "fixture",
                "command": [sys.executable, str(FIXTURE)],
                "read_only": True,
                "read_only_tools": ["echo"],
                "allow": ["echo", "add", "shell_exec"],
                "deny": ["shell_exec"],
                "env": {"AIAS_MCP_SERVER": "fixture"},
                "timeout": 5,
            },
            {
                "name": "slow",
                "command": [sys.executable, str(FIXTURE)],
                "read_only": True,
                "read_only_tools": ["echo"],
                "allow": ["echo"],
                "deny": [],
                "env": {"AIAS_MCP_SERVER": "slow", "FIXTURE_SILENT": "1"},
                "timeout": 0.5,
            },
            {
                "name": "missing",
                "command": ["aias-command-that-does-not-exist-xyz"],
                "read_only": True,
                "read_only_tools": [],
                "allow": [],
                "deny": [],
                "timeout": 1,
            },
        ],
    }
    catalog_file.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setenv(catalog.ENV_CATALOG, str(catalog_file))
    monkeypatch.setenv(state.ENV_STATE, str(state_file))
    monkeypatch.setenv("AIAS_MCP_TOOLS_CACHE", str(cache_file))
    monkeypatch.setenv("MCP_AUDIT_DISABLED", "1")
    reset_tool_cache()
    audit.clear()
    yield {"catalog": catalog_file, "state": state_file, "cache": cache_file, "payload": payload}
    reset_tool_cache()
    audit.clear()


def test_full_chain_uses_real_stdio_process_router_kernel_and_audit(mcp_env):
    source = McpToolSource()
    # 未启用时即使已有缓存也不暴露任何 MCP 工具。
    assert source.manifests() == []
    state.enable("fixture")

    discovered = discover_server_tools("fixture", force=True)
    assert discovered["ok"] is True and discovered["cached"] is False
    assert {tool["name"] for tool in discovered["tools"]} == {
        "echo", "add", "shell_exec", "slow"}
    cache = get_tool_cache()
    assert cache.get("fixture")["count"] == 4
    cached = discover_server_tools("fixture")
    assert cached["ok"] is True and cached["cached"] is True
    refreshed = discover_server_tools("fixture", force=True)
    assert refreshed["ok"] is True and refreshed["cached"] is False, "force=True 必须真正重跑 stdio"

    echo_name = mcp_public_name("fixture", "echo")
    add_name = mcp_public_name("fixture", "add")
    denied_name = mcp_public_name("fixture", "shell_exec")
    names = {item["name"] for item in source.manifests()}
    assert names == {echo_name, add_name}, "allow 且非 deny 的工具才进入 manifest"
    assert denied_name not in names
    assert manifest_for(echo_name)["mcp_server"] == "fixture"
    assert manifest_for(echo_name)["side_effects"] == "read"
    assert manifest_for(add_name)["side_effects"] == "exec"
    assert manifest_for(add_name)["requires_approval"] is True

    frame = DecisionFrame(
        task_id="task-mcp-e2e", current_hypothesis="h1", claim="call allowed MCP echo",
        required_capability="recon.http", next_action="invoke fixture echo",
    )
    context = TaskContext(task_id="task-mcp-e2e", target="http://target.test", read_only=True)
    outcome = ToolRouter(manifests=source.manifests(), top_k=5).route_detailed(frame, context)
    routed_names = [item.name for item in outcome.tools]
    assert echo_name in routed_names
    assert add_name not in routed_names, "read_only 路由必须过滤 side_effects=exec 的 add"

    ctx = InvocationContext(user_id=1, task_id="task-mcp-e2e")
    result = asyncio.run(invoke_tool(echo_name, {"text": "hello-real-stdio"}, ctx))
    assert result["ok"] is True, result
    assert "hello-real-stdio" in (result.get("summary") or result.get("body_preview") or "")
    assert result["kind"] == "mcp"

    events = audit.recent(20, event_type="mcp_call")
    assert events, "真实 StdioMcpClient 调用必须写 mcp_call 审计"
    assert events[-1]["payload"]["server"] == "fixture"
    assert events[-1]["payload"]["tool"] == "echo"
    assert events[-1]["payload"]["ok"] is True
    assert events[-1]["payload"]["args_hash"]


def test_deny_list_and_real_client_denial_are_audited(mcp_env):
    state.enable("fixture")
    discover_server_tools("fixture", force=True)
    client = StdioMcpClient(
        [sys.executable, str(FIXTURE)],
        env={"AIAS_MCP_SERVER": "fixture"}, timeout=5.0, server="fixture")
    with client as session:
        session.initialize()
        with pytest.raises(McpError) as exc:
            session.call_tool("shell_exec", {"cmd": "whoami"})
    assert "denied" in str(exc.value).lower()
    denied = audit.recent(20, event_type="mcp_denied")
    assert denied and denied[-1]["payload"]["server"] == "fixture"
    assert denied[-1]["payload"]["tool"] == "shell_exec"
    assert denied[-1]["payload"]["code"] == "tool_denied"


def test_disabled_server_manifest_disappears_and_cache_refresh_visible(mcp_env, monkeypatch):
    state.enable("fixture")
    discover_server_tools("fixture", force=True)
    source = McpToolSource()
    echo_name = mcp_public_name("fixture", "echo")
    add_name = mcp_public_name("fixture", "add")
    assert {item["name"] for item in source.manifests()} == {echo_name, add_name}

    # 修改 catalog 的 fixture env，重新 discover；同进程 ToolRouter/manifest 立刻看到新工具。
    data = json.loads(mcp_env["catalog"].read_text(encoding="utf-8"))
    for row in data["servers"]:
        if row["name"] == "fixture":
            row.setdefault("env", {})["FIXTURE_TOOLS_ONLY"] = "echo"
    mcp_env["catalog"].write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    discover_server_tools("fixture", force=True)
    names = {item["name"] for item in source.manifests()}
    assert names == {echo_name}, "discover 刷新后移除的工具必须从 manifest 消失"

    # 继续保留缓存，但停用 server：manifest/路由立刻隐藏。
    state.disable("fixture")
    assert source.manifests() == []
    assert not manifest_for(echo_name)
    assert not manifest_for(add_name)


def test_kernel_read_only_policy_blocks_non_read_mcp_before_process(mcp_env):
    state.enable("fixture")
    discover_server_tools("fixture", force=True)
    add_name = mcp_public_name("fixture", "add")
    frame = DecisionFrame(
        task_id="task-mcp-ro", current_hypothesis="h1", claim="write side effect",
        required_capability="recon.http", next_action="call add",
    )
    routed = [RoutedTool(name=add_name, score=1.0, side_effects="exec")]
    result = asyncio.run(Executor(user_id=1).execute(
        frame, routed, add_name, {"a": 1, "b": 2}, read_only=True))
    assert result["ok"] is False
    assert result["blocked"] is True
    assert "read_only" in str(result.get("error") or "") or "read_only" in str(
        result.get("reason") or "")
    assert not [event for event in audit.recent(50, event_type="mcp_call")
                if event["payload"].get("tool") == "add"], "被内核只读策略拦下的调用不得 spawn 进程"


def test_slow_server_timeout_is_structured_error(mcp_env):
    state.enable("slow")
    result = run_mcp_tool("slow", "echo", {"text": "never"})
    assert result["ok"] is False
    assert result["error"] == "mcp_error"
    assert "timeout" in result["reason"].lower() or "timed out" in result["reason"].lower()


def test_missing_executable_preflight_is_diagnostic_and_cli_does_not_enable(mcp_env, capsys):
    state.enable("missing")
    result = discover_server_tools("missing", force=True)
    assert result["ok"] is False
    assert result["error_code"] == "mcp_command_not_found"
    assert "aias-command-that-does-not-exist-xyz" in result["error"]
    # 直接 preflight 也返回同一种结构化诊断。
    entry = catalog.entry("missing")
    checked = preflight_entry(entry)
    assert checked["ok"] is False and checked["error"] == "mcp_command_not_found"

    state.disable("missing")
    rc = enable_cli.main(["missing"])
    assert rc == 1
    assert "preflight" in capsys.readouterr().err
    assert state.is_enabled("missing") is False
