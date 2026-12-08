"""
M6 BrowserEngine 测试。

策略：
- 大部分用 mock 覆盖逻辑（快）
- 2 个真实 Chromium 端到端（慢，可 -m "not slow" 跳过）
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

import app.collector.browser_engine as be_mod
from app.collector.browser_engine import BrowserEngine, get_browser_engine, _browser_args


# ---------- 配置与参数 ----------

def test_browser_args_has_sandbox_disabled():
    args = _browser_args()
    assert "--no-sandbox" in args
    assert "--disable-dev-shm-usage" in args
    assert "--disable-gpu" in args


def test_engine_singleton():
    e1 = get_browser_engine()
    e2 = get_browser_engine()
    assert e1 is e2


def test_engine_semaphore_respects_config(monkeypatch):
    class FakeSettings:
        browser_max_instances = 1
        browser_timeout_seconds = 60
    monkeypatch.setattr(be_mod, "settings", FakeSettings())
    eng = BrowserEngine()
    assert eng._sem._value == 1


# ---------- 参数校验 ----------

@pytest.mark.asyncio
async def test_capture_empty_url():
    eng = BrowserEngine()
    r = await eng.capture(url="", user_id=1, task_id="1")
    assert "error" in r
    assert "url" in r["error"]


# ---------- 真实端到端（慢） ----------

@pytest.mark.slow
def _playwright_browser_ready() -> bool:
    """只有装了 playwright 浏览器二进制才能跑真实 capture。"""
    try:
        from pathlib import Path

        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            exe = pw.chromium.executable_path
            return bool(exe) and Path(exe).exists()
    except Exception:  # noqa: BLE001  没装浏览器/没装 playwright 都按“不可用”处理
        return False


_PLAYWRIGHT_READY = _playwright_browser_ready()

requires_browser = pytest.mark.skipif(
    not _PLAYWRIGHT_READY, reason="playwright 浏览器未安装（playwright install chromium）"
)


@pytest.mark.asyncio
@requires_browser
async def test_capture_real_backend_health():
    """真实 Chromium 访问 backend actuator health，验证全链路。"""
    eng = BrowserEngine()
    try:
        r = await eng.capture(
            url="http://backend:8080/actuator/health",
            user_id=0,  # 0 = 不写证据，避免污染 DB
            task_id="test-real",
            capture_har=True,
            capture_js=False,
            capture_screenshot=False,
            timeout=30,
        )
        assert r.get("status") == 200
        assert r.get("error") is None
        assert r.get("har") is not None
        assert r["har"]["entryCount"] >= 1
        assert "artifactPath" in r and Path(r["artifactPath"]).exists()
    finally:
        await eng.close()


@pytest.mark.slow
@pytest.mark.asyncio
@requires_browser
async def test_capture_real_with_screenshot():
    """真实 Chromium + 截图落盘。"""
    eng = BrowserEngine()
    try:
        r = await eng.capture(
            url="http://backend:8080/actuator/health",
            user_id=0,
            task_id="test-shot",
            capture_har=False,
            capture_js=False,
            capture_screenshot=True,
            timeout=30,
        )
        assert r.get("status") == 200
        shot = r.get("screenshot")
        assert shot is not None
        assert Path(shot).exists()
        assert Path(shot).stat().st_size > 1000  # 至少 1KB
    finally:
        await eng.close()


# ---------- browser_capture 工具 dispatch（mock） ----------

class FakeBrowserEngine:
    async def capture(self, **kwargs):
        return {
            "status": 200,
            "title": "Fake",
            "xhrCount": 3,
            "jsFileCount": 2,
            "artifactPath": "/tmp/fake",
            "har": {"entryCount": 5},
            "exchangeId": "999",
            "error": None,
        }


@pytest.mark.asyncio
async def test_dispatch_browser_capture(monkeypatch):
    from app.agent.executor import execute_tool
    monkeypatch.setattr(
        "app.collector.browser_engine.get_browser_engine",
        lambda: FakeBrowserEngine(),
        raising=True,
    )
    r = await execute_tool(
        "browser_capture",
        {"url": "http://t.com/", "label": "test"},
        user_id=1, task_id="t1",
    )
    assert r["status"] == 200
    assert r["exchangeId"] == "999"
    assert r["har"]["entryCount"] == 5
