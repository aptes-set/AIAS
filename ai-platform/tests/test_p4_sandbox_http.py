"""P4-6 测试：实现器 HTTP 在任务沙箱里执行（sandbox_http）。"""
from __future__ import annotations

import asyncio
import json
import subprocess
import sys

from app.sandbox.client import RunnerClient
from app.sandbox.manager import TaskSandboxManager


def test_manager_http_parses_script_output(tmp_path, monkeypatch):
    mgr = TaskSandboxManager(root=tmp_path, bwrap="/bin/true")
    seen: dict = {}

    async def fake_exec(**kwargs):
        seen.update(kwargs)
        return {
            "stdout": json.dumps({
                "status": 200, "headers": {"Content-Type": "text/plain"},
                "body": "hello", "body_len": 5, "set_cookies": ["sid=1"],
            }),
            "egress": {"proxy_port": 8900, "allow": ["sx-lab-web"]},
            "duration_s": 0.2,
        }

    monkeypatch.setattr(mgr, "exec", fake_exec)
    result = asyncio.run(mgr.http_request(
        task_id="t-6", method="GET", url="http://sx-lab-web:8080/a", timeout=5,
        allow_hosts=["other.example"],
    ))
    assert result["status"] == 200
    assert result["body"] == "hello"
    assert result["set_cookies"] == ["sid=1"]
    assert result["sandbox_http"] is True
    assert result["egress"]["proxy_port"] == 8900
    # 目标主机必须自动进 allowlist（否则代理会拒绝）
    assert seen["allow_hosts"] is None
    assert seen["network"] is True


def test_manager_http_rejects_non_http_url(tmp_path):
    mgr = TaskSandboxManager(root=tmp_path, bwrap="/bin/true")
    result = asyncio.run(mgr.http_request(task_id="t", url="file:///etc/passwd"))
    assert "error" in result


def test_manager_http_propagates_sandbox_error(tmp_path, monkeypatch):
    mgr = TaskSandboxManager(root=tmp_path, bwrap="/bin/true")

    async def fake_exec(**kwargs):
        return {"error": "egress blocked", "sandbox": "bwrap"}

    monkeypatch.setattr(mgr, "exec", fake_exec)
    result = asyncio.run(mgr.http_request(task_id="t", url="http://x.example/"))
    assert result["error"] == "egress blocked"
    assert result["sandbox_http"] is True


def test_runner_client_http_payload():
    seen: dict = {}

    class _Stub(RunnerClient):
        async def _request(self, method, path, payload=None, timeout=None):
            seen.update({"method": method, "path": path, "payload": payload})
            return {"status": 200}

    client = _Stub(base_url="http://stub", token="x")
    asyncio.run(client.http_request(task_id="t1", method="post", url="http://a.example/x",
                                    headers={"X-A": "1"}, body="data", allow_hosts=["a.example"]))
    assert seen["path"] == "/v1/http"
    assert seen["payload"]["method"] == "POST"
    assert seen["payload"]["headers"] == {"X-A": "1"}
    assert "allow_hosts" not in seen["payload"]


def test_sandbox_http_tool_passes_task_id(monkeypatch):
    import app.sandbox.client as client_mod
    from app.agent.executor import execute_tool

    seen: dict = {}

    async def fake_http(**kwargs):
        seen.update(kwargs)
        return {"status": 200, "body": "ok", "sandbox_http": True}

    monkeypatch.setattr(client_mod, "http_in_sandbox", fake_http)
    result = asyncio.run(execute_tool(
        "sandbox_http", {"method": "GET", "url": "http://sx-lab-web:8080/x"},
        user_id=1, task_id="smoke-autoplan",
    ))
    assert result["status"] == 200
    assert seen["task_id"] == "smoke-autoplan"
    assert seen["url"].endswith("/x")


def test_sandbox_http_script_returns_json_for_connection_error():
    from app.sandbox.manager import HTTP_IN_SANDBOX_SCRIPT

    proc = subprocess.run(
        [sys.executable, "-c", HTTP_IN_SANDBOX_SCRIPT],
        input=json.dumps({"url": "http://127.0.0.1:1/", "timeout": 1}),
        capture_output=True, text=True, timeout=10,
    )
    assert proc.returncode == 0, proc.stderr
    data = json.loads((proc.stdout or "").strip().splitlines()[-1])
    assert data["status"] == 0
    assert "error" in data and data["error"]


def test_manager_propagates_structured_sandbox_http_error(tmp_path, monkeypatch):
    mgr = TaskSandboxManager(root=tmp_path, bwrap="/bin/true")

    async def fake_exec(**kwargs):
        return {"exit_code": 0, "stdout": json.dumps({"status": 0, "error": "URLError: timed out"}),
                "stderr": ""}

    monkeypatch.setattr(mgr, "exec", fake_exec)
    result = asyncio.run(mgr.http_request(task_id="t-err", url="http://unreachable.invalid/", timeout=1))
    assert result["ok"] is False
    assert result["sandbox_http"] is True
    assert "URLError" in result["error"]
