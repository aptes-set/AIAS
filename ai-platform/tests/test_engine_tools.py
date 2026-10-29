"""CP-2 1.2/1.3：Nuclei / sqlmap 工具链路测试（归一化 + 假说 + 连续验证标记）。"""
import pytest

from app.agent import executor


async def _no_lock(resource, wait_s=None):
    return None


@pytest.mark.asyncio
async def test_nuclei_dispatch_normalizes(monkeypatch):
    captured = {}

    async def fake_call(path, body, timeout_s, **kwargs):
        captured.update({"path": path, "body": body})
        return {
            "count": 1,
            "findings": [{
                "template-id": "CVE-2024-0001",
                "matched-at": "http://t/api?id=1",
                "info": {"name": "RCE", "severity": "critical"},
            }],
            "exit_code": 0,
            "elapsed_ms": 42,
        }

    monkeypatch.setattr(executor, "_call_engine_tool", fake_call)
    monkeypatch.setattr(executor, "_acquire_tool_lock_ctx", _no_lock)

    out = await executor._dispatch_nuclei_scan({"url": "http://t", "timeout": 30}, 1, "1")

    assert captured["path"] == "/internal/tool/nuclei"
    assert out["count"] == 1
    assert out["high_or_critical"] == 1
    assert out["next_action"] == "verify_with_branches"
    assert out["findings_normalized"][0]["severity"] == "critical"
    assert out["hypothesis_id"].startswith("nuclei-")


@pytest.mark.asyncio
async def test_sqlmap_dispatch_marks_injectable(monkeypatch):
    captured = {}

    async def fake_call(path, body, timeout_s, **kwargs):
        captured.update({"path": path, "body": body})
        return {
            "count": 1,
            "findings": [{"source": "log", "injectable": True, "excerpt": "Parameter: id is vulnerable"}],
            "exit_code": 0,
        }

    monkeypatch.setattr(executor, "_call_engine_tool", fake_call)
    monkeypatch.setattr(executor, "_acquire_tool_lock_ctx", _no_lock)

    out = await executor._dispatch_sqlmap_scan(
        {"url": "http://t?id=1&Submit=Submit", "params": ["id"], "timeout": 30}, 1, "1"
    )

    assert captured["body"]["params"] == ["id"]
    assert out["injectable"] is True
    assert out["next_action"] == "verify_with_branches"
    assert out["findings_normalized"][0]["source"] == "sqlmap"


@pytest.mark.asyncio
async def test_engine_tool_error_passthrough(monkeypatch):
    async def fake_call(path, body, timeout_s, **kwargs):
        return {"error": "engine-tools 500: boom"}

    monkeypatch.setattr(executor, "_call_engine_tool", fake_call)
    out = await executor._dispatch_nuclei_scan({"url": "http://t"}, 1, "1")
    assert out["error"].startswith("engine-tools 500")


@pytest.mark.asyncio
async def test_nuclei_requires_url():
    out = await executor._dispatch_nuclei_scan({}, 1, "1")
    assert out["error"] == "url required"
