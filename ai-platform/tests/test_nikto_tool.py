"""CP-2 1.4 Nikto 集成（ai-platform 侧工具注册 + 分发）。"""
import pytest

from app.agent import executor
from app.agent.tools import TOOL_NAMES


def test_nikto_tool_registered():
    assert "nikto_scan" in TOOL_NAMES


@pytest.mark.asyncio
async def test_nikto_dispatch_returns_hypothesis(monkeypatch):
    captured = {}

    async def fake_call(path, body, timeout_s):
        captured.update({"path": path, "body": body})
        return {"findings": [{"id": "000123", "msg": "missing header"}], "exit_code": 0, "elapsed_ms": 9}

    async def no_lock(resource, wait_s=None):
        return None

    monkeypatch.setattr(executor, "_call_engine_tool", fake_call)
    monkeypatch.setattr(executor, "_acquire_tool_lock_ctx", no_lock)

    out = await executor._dispatch_nikto_scan({"url": "http://t", "timeout": 30}, user_id=1, task_id="1")

    assert captured["path"] == "/internal/tool/nikto"
    assert captured["body"]["timeout"] == 30
    assert out["count"] == 1
    assert out["hypothesis_id"].startswith("nikto-")
    assert out["dimension"] == "nikto"


@pytest.mark.asyncio
async def test_nikto_dispatch_requires_url():
    out = await executor._dispatch_nikto_scan({}, user_id=1, task_id="1")
    assert out["error"] == "url required"
