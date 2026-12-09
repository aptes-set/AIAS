# P10 归档（2026-12-09）：本文件断言的是已删除的旧栈 app.agents.browser_agent。
# 对应能力现由 app/collector/browser_engine.py，覆盖见 tests/test_browser_engine.py；本目录被 tests/conftest.py 的 collect_ignore 排除收集，保留断言原文以备追溯。
"""P4：Browser Agent 解析 browser_capture 结果。"""
from __future__ import annotations

import pytest

from app.agents.browser_agent import BrowserAgent


class _FakeTool:
    def __init__(self, result):
        self.result = result
        self.calls = []

    async def __call__(self, name, args, **kwargs):
        self.calls.append((name, args, kwargs))
        return self.result


@pytest.mark.asyncio
async def test_browser_agent_extracts_endpoints_and_forms():
    tool = _FakeTool({
        "js": ["fetch('/api/users'); axios.post('/api/login', {})"],
        "html": "<form action='/login' method='post'><script src='/app.js'></script>",
        "har": [{"url": "http://lab.test/"}],
    })
    out = await BrowserAgent(tool, emit=lambda *_: None).explore(
        "http://lab.test/", user_id=1, task_id="t")
    assert out["ok"] is True
    assert "/api/users" in out["endpoints"]
    assert "/api/login" in out["endpoints"]
    assert out["forms"][0]["action"] == "/login"
    assert out["forms"][0]["method"] == "post"
    assert out["script_src"] == ["/app.js"]
    assert out["has_spa"] is True
    assert tool.calls[0][0] == "browser_capture"
    assert tool.calls[0][1]["captureScreenshot"] is False


@pytest.mark.asyncio
async def test_browser_agent_propagates_guard_block():
    tool = _FakeTool({"error": "guard_blocked", "rule": "R-G3.result_dropped"})
    out = await BrowserAgent(tool).explore("http://lab.test/")
    assert out["ok"] is False
    assert out["rule"] == "R-G3.result_dropped"
