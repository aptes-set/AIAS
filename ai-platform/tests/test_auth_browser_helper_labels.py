"""2A/T4 单测：画面会话按 label 隔离（context + storage_state 分文件 + 上限 + 删除）。

只加载 helper 模块本身，不启动浏览器：Playwright 用桩模块顶掉，
`_screen_browser` 直接塞一个假浏览器，验证的是**内存与文件层面的隔离逻辑**：

  ① 两个 label 各自一套 context，cookie 互不可见（同站不同账号不能被覆盖）
  ② storage_state 按 label 分文件（内容不同）
  ③ 删除一个 label 只关它自己的 context + 只删它自己的文件
  ④ 会话上限 4，第 5 个拒绝并提示先删哪个
  ⑤ 重复 label 在 create=true 时拒绝（覆盖会让越权判定失真）
"""
from __future__ import annotations

import importlib.util
import sys
import types
from pathlib import Path
from typing import Any

import pytest


def _resolve_helper_path() -> Path:
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "tools" / "auth-browser-helper.py"
        if candidate.exists():
            return candidate
    return Path(__file__).resolve().parents[2] / "tools" / "auth-browser-helper.py"


HELPER_PATH = _resolve_helper_path()


def _load_helper():
    spec = importlib.util.spec_from_file_location("auth_browser_helper_labels", HELPER_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules["auth_browser_helper_labels"] = module
    spec.loader.exec_module(module)
    return module


class FakePage:
    def __init__(self, context: "FakeContext") -> None:
        self.context = context
        self.url = "about:blank"
        self.closed = False

    def goto(self, url: str, **_kwargs) -> None:
        self.url = url
        # 站点在这里"下发"cookie：cookie 名/值都带 label，便于证明两套 context 互不覆盖
        label = url.split("u=")[-1] if "u=" in url else "unknown"
        self.context.cookies_list = [
            {"name": f"session_{label}", "value": f"tok-{label}",
             "domain": "lab.local", "path": "/"},
        ]

    def wait_for_load_state(self, *_args, **_kwargs) -> None:
        return None

    def bring_to_front(self) -> None:
        return None

    def title(self) -> str:
        return f"Auth Lab {self.context.label}"

    def is_closed(self) -> bool:
        return self.closed


class FakeContext:
    def __init__(self, label: str, storage_state: str | None = None) -> None:
        self.label = label
        self.storage_state_path = storage_state
        self.cookies_list: list[dict[str, Any]] = []
        self.closed = False
        self.pages: list[FakePage] = []

    def new_page(self) -> FakePage:
        page = FakePage(self)
        self.pages.append(page)
        return page

    def cookies(self) -> list[dict[str, Any]]:
        return list(self.cookies_list)

    def storage_state(self, path: str | None = None, **_kwargs) -> dict[str, Any]:
        if path:
            self.storage_state_path = path
            Path(path).write_text(
                '{"cookies": [{"name": "session_%s", "value": "tok-%s"}]}'
                % (self.label, self.label), encoding="utf-8")
        return {"path": self.storage_state_path}

    def close(self) -> None:
        self.closed = True


class FakeBrowser:
    def __init__(self) -> None:
        self.contexts: list[FakeContext] = []

    def is_connected(self) -> bool:
        return True

    def new_context(self, **kwargs) -> FakeContext:
        storage = kwargs.get("storage_state")
        label = "restored" if storage else str(len(self.contexts))
        context = FakeContext(label, storage_state=storage)
        self.contexts.append(context)
        return context


@pytest.fixture()
def helper(tmp_path, monkeypatch: pytest.MonkeyPatch):
    # Playwright 用桩模块顶掉：这些测试不碰真浏览器
    stub = types.ModuleType("playwright.sync_api")
    stub.sync_playwright = lambda: (_ for _ in ()).throw(AssertionError("不该启动 playwright"))
    package = types.ModuleType("playwright")
    package.sync_api = stub
    monkeypatch.setitem(sys.modules, "playwright", package)
    monkeypatch.setitem(sys.modules, "playwright.sync_api", stub)

    module = _load_helper()
    module.SCREEN_STATE = str(tmp_path / "aias_screen_state.json")
    module.SCREEN_STATE_DIR = str(tmp_path)
    module.DEFAULT_LABEL = "primary"
    module.MAX_SCREEN_LABELS = 4
    module._screen_contexts.clear()
    module._screen_browser = FakeBrowser()
    return module


def _show(helper, label: str, url: str | None = None, create: bool = False):
    target = url or f"http://lab.local/login?u={label}"
    return helper._show_screen({"label": label, "url": target, "create": create})


def _cookies(helper, label: str) -> dict:
    return helper._screen_cookies({"label": label, "full": True})


def test_label_defaults_to_primary(helper):
    assert helper._normalize_label({}) == "primary"
    assert helper._normalize_label({"label": "Alice"}) == "alice"


def test_label_regex_rejected(helper):
    # 单字符合法（{0,15} 允许）；大小写会先归一化成小写（Alice → alice）
    assert helper._normalize_label({"label": "a"}) == "a"
    assert helper._normalize_label({"label": "Alice"}) == "alice"
    for bad in ("-bad", "bad_under", "x" * 17, "上号", "a b"):
        with pytest.raises(helper.HelperError) as excinfo:
            helper._normalize_label({"label": bad})
        assert excinfo.value.status == 400


def test_two_labels_are_isolated(helper):
    assert _show(helper, "alice")["ok"] is True
    assert _show(helper, "bob")["ok"] is True
    alice = _cookies(helper, "alice")
    bob = _cookies(helper, "bob")
    assert alice["ok"] and bob["ok"]
    assert alice["count"] == 1 and bob["count"] == 1
    assert alice["cookies"][0]["value"] == "tok-alice"
    assert bob["cookies"][0]["value"] == "tok-bob"
    # 关键：两次获取的值不同，且两个 storage_state 文件内容不同
    assert alice["cookies"][0]["value"] != bob["cookies"][0]["value"]
    assert alice["storage_state"] != bob["storage_state"]
    assert alice["label"] == "alice" and bob["label"] == "bob"
    assert Path(alice["storage_state"]).read_text(encoding="utf-8") != \
        Path(bob["storage_state"]).read_text(encoding="utf-8")


def test_cookies_for_unknown_label_are_explicit(helper):
    payload = _cookies(helper, "nobody")
    assert payload["ok"] is False
    assert payload["error"] == "no_screen"
    assert payload["label"] == "nobody"


def test_close_removes_only_that_label(helper):
    _show(helper, "alice")
    _show(helper, "bob")
    alice_state = helper._screen_state_path("alice")
    bob_state = helper._screen_state_path("bob")
    assert Path(alice_state).exists() and Path(bob_state).exists()

    closed = helper._screen_close({"label": "alice"})
    assert closed["ok"] is True
    assert closed["closed"] is True
    assert closed["storage_removed"] is True
    assert not Path(alice_state).exists()
    assert Path(bob_state).exists()
    assert "alice" not in helper._screen_contexts
    assert "bob" in helper._screen_contexts
    # bob 的 cookie 还在
    assert _cookies(helper, "bob")["cookies"][0]["value"] == "tok-bob"


def test_close_unknown_label_404(helper):
    with pytest.raises(helper.HelperError) as excinfo:
        helper._screen_close({"label": "ghost"})
    assert excinfo.value.status == 404


def test_duplicate_label_rejected_when_create(helper):
    _show(helper, "alice")
    with pytest.raises(helper.HelperError) as excinfo:
        _show(helper, "alice", create=True)
    assert excinfo.value.status == 409
    assert "label_exists" in str(excinfo.value)
    # 不 create 时是"复用同一套 context"（重新打开页面，不是新会话）
    again = _show(helper, "alice")
    assert again["ok"] is True
    assert again["session_id"] == "screen-login-alice"


def test_fifth_label_rejected_with_hint(helper):
    for label in ("primary", "alice", "bob", "carol"):
        assert _show(helper, label)["ok"] is True
    with pytest.raises(helper.HelperError) as excinfo:
        _show(helper, "dave")
    assert excinfo.value.status == 409
    assert "too_many_labels" in str(excinfo.value)
    assert "alice" in str(excinfo.value)  # 提示当前有谁，方便先删


def test_restore_context_from_per_label_state(helper, monkeypatch):
    _show(helper, "alice")
    state = helper._screen_state_path("alice")
    # 模拟容器重启：内存清空，只有文件还在
    helper._screen_contexts.clear()
    helper._screen_browser = FakeBrowser()
    payload = _cookies(helper, "alice")
    assert payload["ok"] is True
    assert Path(state).exists()
    assert payload["storage_state"] == state
    assert helper._screen_contexts["alice"].get("restored") is True


def test_legacy_single_state_migrates_to_primary(helper):
    legacy = Path(helper.SCREEN_STATE)
    legacy.write_text('{"cookies": []}', encoding="utf-8")
    helper._migrate_legacy_state()
    assert not legacy.exists()
    assert Path(helper._screen_state_path("primary")).exists()
