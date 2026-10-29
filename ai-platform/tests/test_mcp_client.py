"""CP-7.6：MCP 客户端与工具策略单测（假 server，离线）。"""

import json
import os
import sys

import pytest

from app.mcp import McpError, McpTimeout, StdioMcpClient, ToolPolicy

SERVER = os.path.join(os.path.dirname(__file__), "fixtures", "mcp", "fake_server.py")


def _client(**env_extra):
    env = dict(os.environ)
    env.update(env_extra)
    return StdioMcpClient([sys.executable, SERVER], timeout=5.0, env=env)


def test_initialize_returns_server_info():
    with _client() as c:
        info = c.initialize()
    assert info["serverInfo"]["name"] == "fake"


def test_list_tools():
    with _client() as c:
        c.initialize()
        tools = c.list_tools()
    assert {t["name"] for t in tools} == {"echo", "shell_exec"}


def test_call_tool_echo():
    with _client() as c:
        c.initialize()
        result = c.call_tool("echo", {"text": "hi"})
    assert json.loads(result["content"][0]["text"])["text"] == "hi"


def test_call_tool_error_raises():
    with _client() as c:
        c.initialize()
        with pytest.raises(McpError):
            c.call_tool("nope", {})


def test_unknown_method_raises():
    with _client() as c:
        c.initialize()
        with pytest.raises(McpError):
            c.request("resources/list", {})


def test_timeout_when_server_silent():
    with _client(FAKE_MCP_SILENT="1") as c:
        with pytest.raises(McpTimeout):
            c.request("initialize", {}, timeout=0.5)


def test_closed_stdout_raises():
    with _client(FAKE_MCP_EXIT="1") as c:
        with pytest.raises(McpError):
            c.request("initialize", {}, timeout=3)


def test_non_json_noise_ignored():
    with _client(FAKE_MCP_NOISE="1") as c:
        info = c.initialize()
    assert info["serverInfo"]["name"] == "fake"


def test_policy_fail_closed_on_empty_allowlist():
    ok, reason = ToolPolicy().check("echo", {})
    assert not ok and "fail-closed" in reason


def test_policy_allows_listed_tool():
    ok, reason = ToolPolicy(allow={"echo"}).check("echo", {"text": "x"})
    assert ok and reason == "ok"


def test_policy_denies_unlisted_tool():
    ok, reason = ToolPolicy(allow={"echo"}).check("other", {})
    assert not ok and "not allowed" in reason


def test_policy_denies_dangerous_name():
    ok, reason = ToolPolicy(allow={"shell_exec"}).check("shell_exec", {})
    assert not ok and "dangerous" in reason


def test_policy_allow_dangerous_opt_in():
    ok, _ = ToolPolicy(allow={"shell_exec"}, allow_dangerous=True).check("shell_exec", {})
    assert ok


def test_policy_rejects_oversized_args():
    ok, reason = ToolPolicy(allow={"echo"}, max_args_bytes=10).check("echo", {"text": "x" * 100})
    assert not ok and "too large" in reason
