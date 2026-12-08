"""模式 A（宿主机 browser-helper）单元测试：任务绑定 + 刷脸检测。

只加载 helper 模块并调用纯函数，不启动服务器、不需要 playwright
（playwright 在 ``_ensure_browser`` 内惰性导入）。
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

import pytest

HELPER_PATH = Path(__file__).resolve().parents[2] / "tools" / "auth-browser-helper.py"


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
