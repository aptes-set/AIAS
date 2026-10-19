"""M3.9/M3.10/M6.10 测试。"""
from __future__ import annotations

import pytest

from app.collector.session import (
    _extract_csrf_token, _detect_auth_flow_missing, SessionSpec, SessionStore,
)
from app.collector.spec import ResponseSpec
from app.collector.browser_engine import SENTINEL_HOOK_SCRIPT


# ---------- M3.10 CSRF 提取 ----------

def test_csrf_hidden_input():
    html = '<form><input type="hidden" name="csrf_token" value="abc123xyz"></form>'
    r = _extract_csrf_token(html)
    assert r and r["value"] == "abc123xyz" and r["source"] == "form"


def test_csrf_meta_tag():
    html = '<meta name="csrf-token" content="meta-token-456">'
    r = _extract_csrf_token(html)
    assert r and r["value"] == "meta-token-456" and r["source"] == "meta"


def test_csrf_js_var():
    js = 'var csrfToken = "js-token-789";'
    r = _extract_csrf_token("", [js])
    assert r and r["value"] == "js-token-789" and r["source"] == "js"


def test_csrf_none():
    assert _extract_csrf_token("<html>no token</html>") is None
    assert _extract_csrf_token("") is None


def test_csrf_xsrf_variant():
    html = '<input name="XSRF-TOKEN" value="xsrf-abc">'
    r = _extract_csrf_token(html)
    assert r and r["value"] == "xsrf-abc"


# ---------- M3.9 认证流程缺失检测 ----------

def test_auth_missing_no_cookie_no_challenge():
    r = _detect_auth_flow_missing(200, [], {"content-type": "application/json"})
    assert r is not None and r["auth_flow_missing"] is True


def test_auth_ok_with_cookie():
    r = _detect_auth_flow_missing(200, ["sid=abc; Path=/"], {})
    assert r is None


def test_auth_ok_with_www_authenticate():
    r = _detect_auth_flow_missing(401, [], {"WWW-Authenticate": "Bearer"})
    assert r is None  # 401 不检测


def test_auth_skipped_on_4xx():
    assert _detect_auth_flow_missing(403, [], {}) is None
    assert _detect_auth_flow_missing(500, [], {}) is None


# ---------- M6.10 Hook 脚本 ----------

def test_hook_script_contains_all_hooks():
    assert "window.__sentinel_hooks" in SENTINEL_HOOK_SCRIPT
    assert "fetch" in SENTINEL_HOOK_SCRIPT
    assert "XMLHttpRequest" in SENTINEL_HOOK_SCRIPT
    assert "crypto" in SENTINEL_HOOK_SCRIPT
    assert "localStorage" in SENTINEL_HOOK_SCRIPT
    assert "WebSocket" in SENTINEL_HOOK_SCRIPT


def test_hook_script_no_break_original():
    """确保 hook 不覆盖关键 API 时把原函数弄丢（虽然 add_init_script 会 try/catch，但这里静态检查）"""
    assert "__sentinel_hooks" in SENTINEL_HOOK_SCRIPT
    # 不含语法错误（能被 JS 引擎解析）— 这里只能粗检查
    assert SENTINEL_HOOK_SCRIPT.count("(") == SENTINEL_HOOK_SCRIPT.count(")")


# ---------- 集成：_do_login 带 CSRF（mock） ----------

class FakeEngine:
    def __init__(self, get_resp, post_resp):
        self._get = get_resp
        self._post = post_resp
        self.calls = []

    async def execute(self, spec, user_id=0, task_id=""):
        self.calls.append((spec.method, spec.url, spec.body))
        if spec.method == "GET":
            return self._get
        return self._post


@pytest.mark.asyncio
async def test_do_login_with_csrf(monkeypatch):
    import app.collector.session as sm
    from app.collector.spec import RequestSpec

    get_resp = ResponseSpec(status=200, body='<input name="csrf_token" value="tok">')
    post_resp = ResponseSpec(status=200, set_cookies=["sid=abc"], body="ok")
    fake = FakeEngine(get_resp, post_resp)
    monkeypatch.setattr(sm, "get_engine", lambda: fake)

    class FakeBackend:
        async def create_session(self, payload, user_id): return {"ok": True}
        async def update_session(self, sid, payload, user_id): return {"ok": True}
    monkeypatch.setattr(sm, "backend_client", FakeBackend())

    store = SessionStore()
    spec = SessionSpec(
        session_id="s1", label="L", auto_login=True,
        login_url="http://t/login",
        login_payload={"user": "a", "pass": "b"},
    )
    r = await store.create(spec, user_id=1)
    assert r.get("sessionId") == "s1"
    # POST body 应含 csrf_token
    post_call = [c for c in fake.calls if c[0] == "POST"][0]
    assert "csrf_token" in (post_call[2] or "")


def test_hook_script_extended():
    """M6.10 扩展：eval/Function/atob/btoa/getRandomValues/cookie 全覆盖。"""
    assert "window.eval" in SENTINEL_HOOK_SCRIPT
    assert "window.Function" in SENTINEL_HOOK_SCRIPT
    assert "window.atob" in SENTINEL_HOOK_SCRIPT
    assert "window.btoa" in SENTINEL_HOOK_SCRIPT
    assert "getRandomValues" in SENTINEL_HOOK_SCRIPT
    assert "document.cookie" in SENTINEL_HOOK_SCRIPT or "Document.prototype" in SENTINEL_HOOK_SCRIPT
    assert "H.eval" in SENTINEL_HOOK_SCRIPT
    assert "H.codec" in SENTINEL_HOOK_SCRIPT
    assert "H.cookie" in SENTINEL_HOOK_SCRIPT


def test_hook_script_balanced_parens():
    """粗检：括号平衡，避免字符串截断。"""
    assert SENTINEL_HOOK_SCRIPT.count("(") == SENTINEL_HOOK_SCRIPT.count(")")
    assert SENTINEL_HOOK_SCRIPT.count("{") == SENTINEL_HOOK_SCRIPT.count("}")
