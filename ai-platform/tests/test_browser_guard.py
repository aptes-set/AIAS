"""P2：无题解护栏覆盖浏览器通道。"""
from __future__ import annotations

import pytest

import app.collector.browser_engine as browser_engine
from app.agent.executor import _dispatch_browser_capture


class _FakeEngine:
    def __init__(self, result):
        self.result = result

    async def capture(self, **kwargs):
        return self.result


@pytest.mark.asyncio
async def test_browser_safe_result_passes(monkeypatch):
    monkeypatch.setattr(browser_engine, "get_browser_engine",
                        lambda: _FakeEngine({"js": ["console.log(1)"], "har": []}))
    out = await _dispatch_browser_capture({"url": "http://lab.test/"}, 1, "t")
    assert out == {"js": ["console.log(1)"], "har": []}


@pytest.mark.asyncio
async def test_browser_flag_result_is_blocked(monkeypatch):
    monkeypatch.setattr(browser_engine, "get_browser_engine",
                        lambda: _FakeEngine({"js": ["var flag = 'flag{demo}'"]}))
    out = await _dispatch_browser_capture({"url": "http://lab.test/"}, 1, "t")
    assert out.get("error") == "guard_blocked"
    assert out.get("rule") == "R-G3.result_dropped"
