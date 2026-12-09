"""模式 A（宿主机 browser-helper）单元测试：任务绑定 + 刷脸检测。

只加载 helper 模块并调用纯函数，不启动服务器、不需要 playwright
（playwright 在 ``_ensure_browser`` 内惰性导入）。
"""
from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path
from typing import Any

import pytest


def _resolve_helper_path() -> Path:
    """helper 源码位置：宿主 AIAS/tools/，容器里靠 compose 只读挂载到 /app/tools。

    2026-12-10 审计 NEW-06：原来写死 parents[2]，容器里算出 "/tools/..." → 9 条 ERROR，
    等于这个 helper（唯一单测）从来没在容器里被跑过 —— img-fetch 的 NameError 因此漏网。
    允许用 AUTH_BROWSER_HELPER 显式指定。
    """
    override = os.getenv("AUTH_BROWSER_HELPER")
    if override and Path(override).exists():
        return Path(override)
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "tools" / "auth-browser-helper.py"
        if candidate.exists():
            return candidate
    return Path(__file__).resolve().parents[2] / "tools" / "auth-browser-helper.py"


HELPER_PATH = _resolve_helper_path()


def _load_helper():
    spec = importlib.util.spec_from_file_location("auth_browser_helper", HELPER_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules["auth_browser_helper"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def helper():
    return _load_helper()


class FakePage:
    def __init__(self, text: str = "", url: str = "http://lab.local/login") -> None:
        self._text = text
        self.url = url

    def inner_text(self, _selector: str) -> str:
        return self._text

    def title(self) -> str:
        return "Auth Lab"


class FakeContext:
    def __init__(self) -> None:
        self.closed = False

    def cookies(self) -> list[dict[str, Any]]:
        return []

    def close(self) -> None:
        self.closed = True


def _register(helper, task_id: str, text: str = "") -> tuple[str, dict[str, Any]]:
    session_id = "sid-1"
    context = FakeContext()
    helper._sessions[session_id] = {
        "context": context,
        "page": FakePage(text),
        "url": "http://lab.local/login",
        "task_id": task_id,
    }
    return session_id, context


def test_open_requires_task_id(helper):
    with pytest.raises(helper.HelperError) as excinfo:
        helper._open({"url": "http://lab.local/login"})
    assert excinfo.value.status == 400
    assert "task_id" in str(excinfo.value)


def test_status_requires_task_id(helper):
    with pytest.raises(helper.HelperError) as excinfo:
        helper._status({"session_id": "sid-1"})
    assert excinfo.value.status == 400


def test_status_cross_task_forbidden(helper):
    session_id, _context = _register(helper, "task-A")
    with pytest.raises(helper.HelperError) as excinfo:
        helper._status({"session_id": session_id, "task_id": "task-B"})
    assert excinfo.value.status == 403
    assert "其他任务" in str(excinfo.value)


def test_status_same_task_ok_and_biometric(helper):
    session_id, _context = _register(helper, "task-A", text="请完成刷脸验证后继续")
    payload = helper._status({"session_id": session_id, "task_id": "task-A"})
    assert payload["ok"] is True
    assert payload["task_id"] == "task-A"
    assert payload["biometric_detected"] is True
    assert "刷脸" in payload["biometric_hits"]


def test_status_without_biometric(helper):
    session_id, _context = _register(helper, "task-A", text="请输入密码")
    payload = helper._status({"session_id": session_id, "task_id": "task-A"})
    assert payload["biometric_detected"] is False


def test_close_cross_task_forbidden_and_same_task_ok(helper):
    session_id, context = _register(helper, "task-A")
    with pytest.raises(helper.HelperError) as excinfo:
        helper._close({"session_id": session_id, "task_id": "task-B"})
    assert excinfo.value.status == 403

    result = helper._close({"session_id": session_id, "task_id": "task-A"})
    assert result["ok"] is True
    assert context.closed is True
    assert session_id not in helper._sessions


def test_unknown_session_404(helper):
    with pytest.raises(helper.HelperError) as excinfo:
        helper._status({"session_id": "nope", "task_id": "task-A"})
    assert excinfo.value.status == 404


def test_markers_env_override(helper, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AUTH_HELPER_BIOMETRIC_MARKERS", "刷脸, faceid")
    assert helper.markers() == ["刷脸", "faceid"]
    monkeypatch.delenv("AUTH_HELPER_BIOMETRIC_MARKERS", raising=False)
    assert "活体" in helper.markers()


def test_helper_has_no_extra_dependency(helper):
    """模式 A 只允许 stdlib + playwright。"""
    source = HELPER_PATH.read_text(encoding="utf-8")
    for forbidden in ("import requests", "import httpx", "import selenium", "from bs4"):
        assert forbidden not in source


# ---------------------------------------------------------------------------
# 取验证码图：三个形态里最容易漏的是 img-fetch（远程 <img src="http...">）。
# 2026-12-10 审计 NEW-04：该分支返回值里引用了未定义变量 b64（应为 raw["b64"]），
# 只要站点把验证码当 image/* 直接吐出来就 500；auth-lab 走的是 api-json，掩盖了它。
# ---------------------------------------------------------------------------
PNG_B64 = "iVBORw0KGgoAAAANSUhEUgAAAFAAAAAcCAIAAAB0t+3qAAAAWklEQVR4nO3NMQEAAAgDoC251a3gLzSgXTdJkiRJkiRJkiRJkiRJkiRJkiRJkiRJkiRJkiRJkiRJkiRJkiRJkiRJkiRJkiRJkiRJkiRJkiRJkiRJkiRJkiRJkiRJkiQ9H7Z0AAHkbF9QAAAAAElFTkSuQmCC"


class FakeCaptchaElement:
    """只实现 _grab 用到的两个 evaluate 形态 + 可见性。"""

    def __init__(self, tag: str = "img", src: str = "http://lab.local/captcha.png") -> None:
        self._tag = tag
        self._src = src

    def evaluate(self, script: str):
        if "tagName" in script:
            return self._tag
        return self._src

    def is_visible(self) -> bool:
        return True

    def screenshot(self, **_kwargs) -> bytes:
        return b"\x89PNG\r\n\x1a\n"


class FakeCaptchaPage:
    """img 形态的页面：fetch() 返回 image/png 的 base64。"""

    def __init__(self, ctype: str = "image/png", body_b64: str = PNG_B64,
                 text: str = "") -> None:
        self.url = "http://lab.local/login"
        self._ctype = ctype
        self._body_b64 = body_b64
        self._text = text
        self.fetched_url = ""

    def query_selector(self, _selector: str):
        return FakeCaptchaElement()

    def evaluate(self, script: str, arg=None):
        if "fetch(" in script:
            if arg:
                self.fetched_url = arg
            return {"ctype": self._ctype, "b64": self._body_b64, "text": self._text}
        return ""

    def title(self) -> str:
        return "Auth Lab"


def _register_captcha(helper, page, task_id: str = "task-C") -> str:
    session_id = "sid-cap"
    helper._sessions[session_id] = {
        "context": FakeContext(),
        "page": page,
        "url": page.url,
        "task_id": task_id,
        "captcha_kind": "image",
    }
    return session_id


def test_grab_img_fetch_returns_real_png(helper):
    page = FakeCaptchaPage()
    session_id = _register_captcha(helper, page)
    out = helper._grab({"session_id": session_id, "task_id": "task-C",
                        "selector": "#captcha-img"})
    assert out["ok"] is True, out
    assert out["source"] == "img-fetch"
    assert out["image"].startswith("data:image/png;base64,")
    # bytes 按 base64 长度折算（审计 NEW-04 之前这里引用未定义变量 b64 → NameError）
    assert out["bytes"] == int(len(PNG_B64) * 0.75)
    assert out["sha256"]
    assert page.fetched_url == "http://lab.local/captcha.png"


def test_grab_api_json_form_still_works(helper):
    page = FakeCaptchaPage(ctype="application/json",
                           text='{"captcha_id": "c1", "image": "' + PNG_B64 + '"}')
    session_id = _register_captcha(helper, page)
    out = helper._grab({"session_id": session_id, "task_id": "task-C",
                        "selector": "#captcha-img"})
    assert out["ok"] is True, out
    assert out["source"] == "api-json"
    assert out["image"].startswith("data:image/png;base64,")


def test_grab_json_without_image_is_explicit(helper):
    page = FakeCaptchaPage(ctype="application/json", text='{"error": "expired"}')
    session_id = _register_captcha(helper, page)
    out = helper._grab({"session_id": session_id, "task_id": "task-C",
                        "selector": "#captcha-img"})
    assert out["ok"] is False
    assert out["error"] == "captcha_json_without_image"
    assert "error" in (out.get("keys") or [])
