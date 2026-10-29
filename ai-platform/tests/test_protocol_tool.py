"""CP-3 protocol_probe 工具（ai-platform 侧注册 + 分发）。"""
import pytest

from app.agent import executor
from app.agent.tools import TOOL_NAMES


def test_protocol_probe_registered():
    assert "protocol_probe" in TOOL_NAMES


@pytest.mark.asyncio
async def test_protocol_probe_dispatch(monkeypatch):
    captured = {}

    async def fake_call(path, body, timeout_s):
        captured.update({"path": path, "body": body})
        return {
            "results": [{"protocol": "memcached", "vulnerable": True}],
            "findings": [{"protocol": "memcached", "vulnerable": True}],
            "capability_note": "detect_only",
        }

    monkeypatch.setattr(executor, "_call_engine_tool", fake_call)
    out = await executor._dispatch_protocol_probe(
        {"host": "10.0.0.5", "protocols": ["memcached", "snmp"]}, user_id=1, task_id="1"
    )

    assert captured["path"] == "/internal/tool/probe"
    assert captured["body"]["host"] == "10.0.0.5"
    assert captured["body"]["protocols"] == ["memcached", "snmp"]
    assert out["count"] == 1
    assert out["hypothesis_id"].startswith("proto-")


@pytest.mark.asyncio
async def test_protocol_probe_passes_single_credential(monkeypatch):
    captured = {}

    async def fake_call(path, body, timeout_s):
        captured.update(body)
        return {"results": [], "findings": [], "count": 0}

    monkeypatch.setattr(executor, "_call_engine_tool", fake_call)
    await executor._dispatch_protocol_probe(
        {"host": "10.0.0.5", "protocols": ["winrm"],
         "auth": {"username": "alice", "password": "P@ss", "domain": "D"}},
        user_id=1, task_id="1",
    )
    assert captured["auth"] == {"username": "alice", "password": "P@ss", "domain": "D"}


@pytest.mark.asyncio
async def test_protocol_probe_requires_host():
    out = await executor._dispatch_protocol_probe({}, user_id=1, task_id="1")
    assert out["error"] == "host required"
