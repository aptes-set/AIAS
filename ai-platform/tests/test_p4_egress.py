"""P4-3 出站治理测试：代理白名单 + 内核 EgressPolicy + 审计。"""
from __future__ import annotations

import asyncio
import base64
import json

import pytest

from app.sandbox.egress_proxy import EgressProxy, host_allowed


# --------------------------------------------------------------------------- 白名单匹配


def test_host_allowed_exact_and_suffix():
    allow = ["example.com", ".lab.test", "mirrors.aliyun.com"]
    assert host_allowed("example.com", allow)
    assert host_allowed("api.example.com", allow)
    assert host_allowed("a.lab.test", allow)
    assert host_allowed("lab.test", allow)
    assert host_allowed("mirrors.aliyun.com", allow)
    assert not host_allowed("evil.com", allow)
    assert not host_allowed("", allow)
    # 不能因为字符串包含就放行
    assert not host_allowed("notexample.com", allow)
    assert host_allowed("anything", ["*"])


# --------------------------------------------------------------------------- 代理行为


class _DummyTcpServer:
    """一个回显 TCP 服务，用来验证 CONNECT 隧道真的通。"""

    def __init__(self):
        self.server = None

    async def start(self) -> int:
        async def echo(reader, writer):
            while True:
                data = await reader.read(1024)
                if not data:
                    break
                writer.write(b"ECHO:" + data)
                await writer.drain()
            writer.close()

        self.server = await asyncio.start_server(echo, "127.0.0.1", 0)
        return self.server.sockets[0].getsockname()[1]

    async def stop(self):
        if self.server:
            self.server.close()
            await self.server.wait_closed()


def _proxy_headers(token: str) -> bytes:
    auth = base64.b64encode(f"sx:{token}".encode()).decode()
    return f"Proxy-Authorization: Basic {auth}\r\n".encode()


async def _with_proxy(allow: list[str], token: str, fn):
    proxy = EgressProxy(0, token, allow, "t-egress")
    server = await asyncio.start_server(proxy.handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        return await fn(port)
    finally:
        server.close()
        await server.wait_closed()


async def _request(port: int, raw: bytes) -> bytes:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(raw)
    await writer.drain()
    data = b""
    try:
        while True:
            chunk = await asyncio.wait_for(reader.read(4096), timeout=5)
            if not chunk:
                break
            data += chunk
    except asyncio.TimeoutError:
        pass
    writer.close()
    return data


def test_proxy_requires_auth():
    async def run(port):
        return await _request(port, b"CONNECT example.com:443 HTTP/1.1\r\nHost: example.com\r\n\r\n")

    data = asyncio.run(_with_proxy(["example.com"], "tok", run))
    assert b"407" in data


def test_proxy_denies_host_outside_allowlist():
    async def run(port):
        return await _request(
            port,
            b"CONNECT evil.com:443 HTTP/1.1\r\nHost: evil.com\r\n" + _proxy_headers("tok") + b"\r\n",
        )

    data = asyncio.run(_with_proxy(["example.com"], "tok", run))
    assert b"403" in data
    assert b"egress blocked" in data


def test_proxy_tunnel_works_for_allowed_host():
    async def scenario():
        dummy = _DummyTcpServer()
        dummy_port = await dummy.start()

        async def run(port):
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            request = (
                f"CONNECT 127.0.0.1:{dummy_port} HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{dummy_port}\r\n"
            ).encode() + _proxy_headers("tok") + b"\r\n"
            writer.write(request)
            await writer.drain()
            head = await asyncio.wait_for(reader.read(1024), timeout=5)
            assert b"200 Connection Established" in head
            writer.write(b"ping")
            await writer.drain()
            echoed = await asyncio.wait_for(reader.read(1024), timeout=5)
            writer.close()
            return echoed

        try:
            return await _with_proxy(["127.0.0.1"], "tok", run)
        finally:
            await dummy.stop()

    assert asyncio.run(scenario()) == b"ECHO:ping"


def test_proxy_forwards_http_absolute_uri():
    async def scenario():
        dummy = _DummyTcpServer()
        dummy_port = await dummy.start()

        async def run(port):
            return await _request(
                port,
                f"GET http://127.0.0.1:{dummy_port}/x HTTP/1.1\r\nHost: 127.0.0.1\r\n".encode()
                + _proxy_headers("tok") + b"\r\n",
            )

        try:
            return await _with_proxy(["127.0.0.1"], "tok", run)
        finally:
            await dummy.stop()

    data = asyncio.run(scenario())
    # 回显服务会把我们转发过去的请求行反射回来
    assert b"GET /x HTTP/1.1" in data


# --------------------------------------------------------------------------- 内核 EgressPolicy


def _invocation(url: str | None = None, host: str | None = None, port: int | None = None):
    from app.kernel.types import Invocation, InvocationContext, ToolSpec

    args = {}
    if url is not None:
        args["url"] = url
    if host is not None:
        args["host"] = host
    if port is not None:
        args["port"] = port
    spec = ToolSpec(name="http_request", handler=lambda *a, **k: None)
    return Invocation(spec=spec, args=args, ctx=InvocationContext(task_id="t-egress", user_id=7))


def test_egress_policy_denies_metadata_and_audits(tmp_path, monkeypatch):
    from app.kernel.policy import EgressPolicy
    from app.security import audit

    monkeypatch.setenv("KERNEL_EGRESS_ENABLED", "1")
    monkeypatch.setenv("AUDIT_LOG_DIR", str(tmp_path))
    decision = asyncio.run(EgressPolicy().check(_invocation(url="http://169.254.169.254/latest/meta-data")))
    assert decision.denied
    assert decision.rule == "egress.blocked"
    events = audit.read_events(event="egress.deny")
    assert events and events[0]["host"] == "169.254.169.254"
    assert events[0]["task_id"] == "t-egress"


def test_egress_policy_allows_public_ip_and_audits(tmp_path, monkeypatch):
    from app.kernel.policy import EgressPolicy
    from app.security import audit

    monkeypatch.setenv("KERNEL_EGRESS_ENABLED", "1")
    monkeypatch.setenv("AUDIT_LOG_DIR", str(tmp_path))
    decision = asyncio.run(EgressPolicy().check(_invocation(url="http://93.184.216.34/")))
    assert decision.allowed
    events = audit.read_events(event="egress.allow")
    assert events and events[0]["host"] == "93.184.216.34"


def test_egress_policy_allows_registered_task_target(tmp_path, monkeypatch):
    from app.kernel.policy import EgressPolicy
    from app.security.egress import reset_task_targets, set_task_targets

    monkeypatch.setenv("KERNEL_EGRESS_ENABLED", "1")
    monkeypatch.setenv("AUDIT_LOG_DIR", str(tmp_path))
    token = set_task_targets(["http://sx-lab-web:8080"])
    try:
        decision = asyncio.run(EgressPolicy().check(_invocation(url="http://sx-lab-web:8080/login")))
        assert decision.allowed
    finally:
        reset_task_targets(token)


def test_egress_policy_denies_private_host(tmp_path, monkeypatch):
    from app.kernel.policy import EgressPolicy

    monkeypatch.setenv("KERNEL_EGRESS_ENABLED", "1")
    monkeypatch.setenv("ALLOW_INTERNAL_TARGETS", "0")
    monkeypatch.setenv("AUDIT_LOG_DIR", str(tmp_path))
    decision = asyncio.run(EgressPolicy().check(_invocation(host="172.19.0.11", port=80)))
    assert decision.denied
    assert "private" in decision.reason or "blocked" in decision.reason


def test_egress_policy_disabled_allows_everything(monkeypatch):
    from app.kernel.policy import EgressPolicy

    monkeypatch.setenv("KERNEL_EGRESS_ENABLED", "0")
    decision = asyncio.run(EgressPolicy().check(_invocation(url="http://169.254.169.254/x")))
    assert decision.allowed


def test_egress_policy_no_target_allows():
    from app.kernel.policy import EgressPolicy

    decision = asyncio.run(EgressPolicy().check(_invocation()))
    assert decision.allowed


# --------------------------------------------------------------------------- client 传递


def test_runner_client_passes_allow_hosts():
    from app.sandbox.client import RunnerClient

    seen: dict = {}

    class _Stub(RunnerClient):
        async def _request(self, method, path, payload=None, timeout=None):
            seen.update({"method": method, "path": path, "payload": payload})
            return {"exit_code": 0}

    client = _Stub(base_url="http://stub", token="x")
    asyncio.run(client.exec(task_id="t1", code="print(1)", network=True,
                            allow_hosts=["sx-lab-web", "mirrors.aliyun.com"]))
    assert seen["payload"]["allow_hosts"] == ["sx-lab-web", "mirrors.aliyun.com"]
    assert seen["payload"]["network"] is True


def test_kernel_blocks_tool_invocation_at_choke_point(tmp_path, monkeypatch):
    """ADR-004 的唯一咽喉：工具带目标 URL 时，egress 策略在**执行之前**拦下。"""
    from app.agent.executor import execute_tool

    monkeypatch.setenv("KERNEL_EGRESS_ENABLED", "1")
    monkeypatch.setenv("ALLOW_INTERNAL_TARGETS", "0")
    monkeypatch.setenv("AUDIT_LOG_DIR", str(tmp_path))
    result = asyncio.run(execute_tool(
        "http_request", {"url": "http://169.254.169.254/latest/meta-data"},
        user_id=1, task_id="t-blocked",
    ))
    assert result.get("blocked") is True
    assert result.get("rule") == "egress.blocked"


def test_read_events_limit(tmp_path, monkeypatch):
    from app.security import audit

    monkeypatch.setenv("AUDIT_LOG_DIR", str(tmp_path))
    for i in range(5):
        audit.record("egress.deny", task_id=f"t{i}", host="x")
    assert len(audit.read_events(limit=2)) == 2
    assert json.dumps(audit.read_events(limit=2)[0])  # JSON 可序列化
