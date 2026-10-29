"""OAuth 2.0 授权流程验证（CP-4 · 4.3）。

覆盖四个最常见的配置缺陷（只做验证请求，不窃取真实 token）：
1. redirect_uri 校验缺失 → 篡改回跳到攻击者域，看是否直接下发 code/token；
2. state 缺失/未校验 → 删除 state 仍发码，构成登录 CSRF；
3. 隐式流降级 → response_type=token 让凭据出现在 URL fragment；
4. PKCE 降级 → 去掉 code_challenge 仍完成授权，说明 PKCE 非强制。

判定全部基于响应状态 + Location 头，机械可复现；不做自动二次兑换（避免真实接管账号）。
"""
from __future__ import annotations

import re
from typing import Any, Optional
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

AUTHORIZE_HINTS = ("response_type=", "client_id=", "redirect_uri=", "/authorize", "/oauth",
                   "/oauth2", "/openid", "scope=")

EVIL_HOST_DEFAULT = "evil.example"

_STATE_KEYS = ("state",)
_PKCE_KEYS = ("code_challenge", "code_challenge_method")


def extract_authorize_url(text: Any) -> Optional[str]:
    """从信号文本里提取最像 authorize 端点的 URL。"""
    if not isinstance(text, str):
        return None
    candidates = re.findall(r"https?://[^\s\"'<>\])]+", text)
    scored: list[tuple[int, str]] = []
    for url in candidates:
        low = url.lower()
        score = sum(1 for h in AUTHORIZE_HINTS if h in low)
        if score:
            scored.append((score, url))
    if not scored:
        return None
    scored.sort(key=lambda x: (-x[0], len(x[1])))
    return scored[0][1]


def query_params(url: str) -> dict[str, str]:
    try:
        return dict(parse_qsl(urlsplit(url).query, keep_blank_values=True))
    except ValueError:
        return {}


def set_query(url: str, **changes: str) -> str:
    parts = urlsplit(url)
    params = dict(parse_qsl(parts.query, keep_blank_values=True))
    params.update({k: v for k, v in changes.items() if v is not None})
    return urlunsplit((parts.scheme, parts.netloc, parts.path,
                       urlencode(params, doseq=True), parts.fragment))


def drop_query(url: str, *keys: str) -> str:
    parts = urlsplit(url)
    params = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
              if k not in keys]
    return urlunsplit((parts.scheme, parts.netloc, parts.path,
                       urlencode(params, doseq=True), parts.fragment))


def _location(resp: Any) -> str:
    if not isinstance(resp, dict):
        return ""
    headers = resp.get("headers") or {}
    if isinstance(headers, dict):
        for k, v in headers.items():
            if str(k).lower() == "location":
                return str(v)
    return ""


def _status(resp: Any) -> int:
    try:
        return int((resp or {}).get("status") or 0)
    except (TypeError, ValueError):
        return 0


def _body(resp: Any) -> str:
    if not isinstance(resp, dict):
        return ""
    return str(resp.get("body") or resp.get("body_preview") or "")


def _host_of(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""


def _carries_credential(location: str) -> bool:
    return any(k in location for k in ("code=", "access_token=", "token=", "id_token="))


def judge_redirect_uri(resp: Any, *, evil_host: str = EVIL_HOST_DEFAULT) -> tuple[str, float, str]:
    st, loc, body = _status(resp), _location(resp), _body(resp)
    if isinstance(resp, dict) and resp.get("error"):
        return "uncertain", 0.2, f"请求失败: {str(resp.get('error'))[:120]}"

    if st in (301, 302, 303, 307, 308):
        if _host_of(loc) == evil_host.lower() or _host_of(loc).endswith("." + evil_host.lower()):
            if _carries_credential(loc):
                return "success", 0.9, f"篡改 redirect_uri 后被回跳到攻击者域且携带凭据: {loc[:160]}"
            return "uncertain", 0.6, f"回跳到攻击者域但未携带凭据: {loc[:160]}"
        if any(k in loc.lower() for k in ("error=", "invalid_request", "invalid_redirect")):
            return "fail", 0.8, "服务端拒绝非法 redirect_uri（error 回跳）"
        return "fail", 0.6, f"未回跳到攻击者域（Location={loc[:120]}）"

    if st == 400:
        low = body.lower()
        if any(k in low for k in ("invalid_request", "redirect_uri", "invalid redirect")):
            return "fail", 0.8, "服务端 400 明确拒绝 redirect_uri"
        return "fail", 0.55, "服务端 400，回调参数被校验"
    if st in (401, 403):
        return "fail", 0.7, f"服务端拒绝（{st}）"
    if st == 200:
        return "uncertain", 0.35, "返回登录/授权页（200），未直接下发凭据"
    return "uncertain", 0.3, f"状态 {st} 无法判定"


def judge_state(resp: Any, *, state_was_present: bool = True) -> tuple[str, float, str]:
    st, loc = _status(resp), _location(resp)
    if isinstance(resp, dict) and resp.get("error"):
        return "uncertain", 0.2, f"请求失败: {str(resp.get('error'))[:120]}"
    if not state_was_present:
        return "uncertain", 0.3, "原始请求不含 state，无法验证 CSRF 防护"
    low = loc.lower()
    if st in (301, 302, 303, 307, 308) and any(
        k in low for k in ("error=", "invalid_request", "invalid_state", "csrf")
    ):
        return "fail", 0.8, f"服务端拒绝缺失/非法 state: {loc[:160]}"
    if st in (301, 302, 303, 307, 308) and _carries_credential(loc):
        return "success", 0.8, f"删除 state 后仍直接下发凭据: {loc[:160]}"
    if st == 400 or any(k in _body(resp).lower() for k in ("state", "csrf", "invalid_request")):
        return "fail", 0.75, "服务端以 state 缺失/非法为由拒绝"
    return "uncertain", 0.4, f"状态 {st}，未观察到明确的 state 校验行为"


def judge_implicit(resp: Any) -> tuple[str, float, str]:
    st, loc = _status(resp), _location(resp)
    if isinstance(resp, dict) and resp.get("error"):
        return "uncertain", 0.2, f"请求失败: {str(resp.get('error'))[:120]}"
    if st in (301, 302, 303, 307, 308):
        if "access_token=" in loc or "token=" in loc:
            return "success", 0.85, f"response_type=token 被接受，凭据出现在 URL: {loc[:160]}"
        if "error=unsupported_response_type" in loc:
            return "fail", 0.8, "服务端拒绝隐式流（unsupported_response_type）"
        return "fail", 0.55, f"未走隐式流（Location={loc[:120]}）"
    return "uncertain", 0.35, f"状态 {st} 无法判定隐式流"


def judge_pkce(resp: Any, *, challenge_was_present: bool = True) -> tuple[str, float, str]:
    st, loc = _status(resp), _location(resp)
    if isinstance(resp, dict) and resp.get("error"):
        return "uncertain", 0.2, f"请求失败: {str(resp.get('error'))[:120]}"
    if not challenge_was_present:
        return "uncertain", 0.3, "原始请求不含 code_challenge，无法验证 PKCE 是否强制"
    low = loc.lower()
    if st in (301, 302, 303, 307, 308) and any(
        k in low for k in ("error=", "invalid_request", "code_challenge", "pkce")
    ):
        return "fail", 0.8, f"服务端拒绝缺失 PKCE: {loc[:160]}"
    if st in (301, 302, 303, 307, 308) and _carries_credential(loc):
        return "success", 0.75, "去掉 code_challenge 后仍下发授权码（PKCE 未强制）"
    if st == 400 or "code_challenge" in _body(resp).lower() or "pkce" in _body(resp).lower():
        return "fail", 0.75, "服务端要求 PKCE（400/invalid_request）"
    return "uncertain", 0.4, f"状态 {st}，未观察到明确 PKCE 强制行为"


def _setup_steps(login: Optional[dict[str, Any]], consent: Optional[dict[str, Any]],
                 session: str) -> list[dict[str, Any]]:
    """构造登录/同意前置步骤（表单 POST，携带同一 session 的 cookie）。"""
    steps: list[dict[str, Any]] = []
    if login and login.get("url"):
        steps.append({
            "tool": "http_request",
            "args": {
                "method": str(login.get("method") or "POST").upper(),
                "url": login["url"],
                "headers": {"Content-Type": "application/x-www-form-urlencoded"},
                "body": urlencode(login.get("fields") or {}, doseq=True),
                "bodyEncoding": "raw",
                "sessionId": session,
                "label": "oauth:login",
            },
        })
    if consent and consent.get("url"):
        steps.append({
            "tool": "http_request",
            "args": {
                "method": str(consent.get("method") or "POST").upper(),
                "url": consent["url"],
                "headers": {"Content-Type": "application/x-www-form-urlencoded"},
                "body": urlencode(consent.get("fields") or {}, doseq=True),
                "bodyEncoding": "raw",
                "sessionId": session,
                "label": "oauth:consent",
            },
        })
    return steps


def plan(signal: str, *, authorize_url: Optional[str] = None,
         evil_host: str = EVIL_HOST_DEFAULT, attacker_session: str = "attacker",
         login: Optional[dict[str, Any]] = None,
         consent: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """给出四条 OAuth 验证分支骨架（按原始 URL 是否存在对应参数裁剪）。"""
    url = authorize_url or extract_authorize_url(signal)
    if not url:
        return {"ok": False, "reason": "信号中未找到 authorize 端点 URL（含 client_id/redirect_uri）"}

    params = query_params(url)
    has_state = any(k in params for k in _STATE_KEYS)
    has_pkce = any(k in params for k in _PKCE_KEYS)
    has_redirect = "redirect_uri" in params
    response_type = (params.get("response_type") or "").lower()
    evil_cb = f"https://{evil_host}/oauth/callback"

    branches: list[dict[str, Any]] = []
    if has_redirect:
        branches.append({
            "id": "oauth-redirect-uri",
            "hypothesis": "authorize 端点未严格校验 redirect_uri，可回跳到外部域并携带授权码",
            "args": {
                "method": "GET",
                "url": set_query(url, redirect_uri=evil_cb),
                "sessionId": attacker_session,
                "followRedirects": False,
                "label": "oauth:redirect_uri",
            },
            "judge": {"kind": "oauth_redirect", "evil_host": evil_host},
        })
    if has_state:
        branches.append({
            "id": "oauth-state",
            "hypothesis": "删除 state 后仍直接下发授权码（缺少 CSRF 防护）",
            "args": {
                "method": "GET",
                "url": drop_query(url, "state"),
                "sessionId": attacker_session,
                "followRedirects": False,
                "label": "oauth:state",
            },
            "judge": {"kind": "oauth_state", "state_was_present": True},
        })
    if response_type in ("code", "none") or not response_type:
        branches.append({
            "id": "oauth-implicit",
            "hypothesis": "支持隐式流 response_type=token，凭据暴露在 URL 中",
            "args": {
                "method": "GET",
                "url": set_query(url, response_type="token"),
                "sessionId": attacker_session,
                "followRedirects": False,
                "label": "oauth:implicit",
            },
            "judge": {"kind": "oauth_implicit"},
        })
    if has_pkce:
        branches.append({
            "id": "oauth-pkce",
            "hypothesis": "PKCE 未强制，去掉 code_challenge 仍可完成授权",
            "args": {
                "method": "GET",
                "url": drop_query(url, *_PKCE_KEYS),
                "sessionId": attacker_session,
                "followRedirects": False,
                "label": "oauth:pkce",
            },
            "judge": {"kind": "oauth_pkce", "challenge_was_present": True},
        })

    return {"ok": True, "authorize_url": url, "evil_host": evil_host,
            "has_state": has_state, "has_pkce": has_pkce,
            "login": bool(login and login.get("url")),
            "consent": bool(consent and consent.get("url")),
            "setup_steps": _setup_steps(login, consent, attacker_session),
            "branches": branches}
