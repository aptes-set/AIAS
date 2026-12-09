"""登录墙检测（纯函数）：从一次工具执行的 observation 里判断"是不是被登录挡住了"。

为什么单独一个模块：
  · 它是纯函数，可离线单测，不联网、不碰浏览器；
  · worker 只在**检测命中**时才去调 login_handoff，扫描主链路行为不变；
  · 判定依据是可复核的（状态码 + 是否出现密码输入框），不是"模型觉得"。

判定规则（命中任一）：
  1) HTTP 状态 401/403，且响应体里有登录表单特征
  2) 响应体里出现 <input type=password>（服务端渲染的登录页）
  3) 响应体含 login/signin 表单 + 密码框关键词（同上，兜底）

排除：
  · 工具本身就是 login_handoff / session_create（避免递归）
  · 已经在 waiting 的状态不由这里判断（worker 只处理 running）
"""
from __future__ import annotations

import json
from typing import Any

WALL_STATUS = {401, 403}
PASSWORD_MARKERS = (
    'type="password"', "type='password'", 'name="password"', "name='password'",
    'id="password"', 'autocomplete="current-password"',
)
LOGIN_MARKERS = ("login", "signin", "sign-in", "登录", "登 录", "账号密码")
SKIP_TOOLS = {"login_handoff", "session_create", "session_switch", "credential_use"}

_STATUS_KEYS = ("status", "status_code", "http_status", "upstream_status", "code")
_URL_KEYS = ("url", "final_url", "target", "request_url")


def _walk(node: Any, depth: int = 0):
    """递归遍历 dict/list，产出 (key, value) 与标量。"""
    if depth > 6:
        return
    if isinstance(node, dict):
        for key, value in node.items():
            yield str(key).lower(), value
            yield from _walk(value, depth + 1)
    elif isinstance(node, list):
        for item in node[:20]:
            yield from _walk(item, depth + 1)


def _extract(observation: dict[str, Any]) -> tuple[int | None, str, str]:
    """返回 (状态码, 响应文本, url)。状态码取第一个像样的整数值。"""
    status: int | None = None
    url = ""
    chunks: list[str] = []
    for key, value in _walk(observation):
        if status is None and key in _STATUS_KEYS and isinstance(value, (int, float)):
            candidate = int(value)
            if 100 <= candidate <= 599:
                status = candidate
        if not url and key in _URL_KEYS and isinstance(value, str) and value.startswith("http"):
            url = value
        if isinstance(value, str) and 20 <= len(value) <= 200_000:
            if key in ("body", "text", "html", "content", "summary", "preview", "response"):
                chunks.append(value)
    if not chunks:
        try:
            chunks.append(json.dumps(observation, ensure_ascii=False))
        except (TypeError, ValueError):
            pass
    return status, "\n".join(chunks)[:60_000], url


_LOGIN_URL_HINTS = ("/login", "/signin", "/sign-in", "/sso", "/cas", "/auth/login",
                     "/authserver", "/idp", "/oauth2/authorize", "?service=")
_LOGIN_TITLE_HINTS = ("登录", "登 录", "认证", "sign in", "signin", "log in", "login")
_SPA_MARKERS = ("sso_redirect", "统一身份认证", "sso", "cas", "oauth", "login-form",
'id="login', 'name="username"', 'name="password"')


def _is_spa_login_page(url: str, text: str, observation: dict[str, Any]) -> bool:
    """判断"这是登录页"而不依赖密码框是否存在。

    命中条件（都要满足，避免把所有带"登录"字样的页面都判成登录墙）：
      1) URL 带登录类路径（/login、/sso、/cas、/authserver…）
      2) 页面标题或正文是认证语义（登录/认证/sign in…）
      3) 正文有 SPA 认证骨架标记（sso_redirect / 统一身份认证 / oauth…）或存在表单
    """
    low_url = str(url or "").lower()
    if not any(hint in low_url for hint in _LOGIN_URL_HINTS):
        return False
    low_text = str(text or "").lower()
    if not any(hint in low_text[:5000] for hint in _LOGIN_TITLE_HINTS):
        return False
    # 已经登录的页面通常有"退出/个人中心"，直接排除
    if any(hint in low_text for hint in ("退出登录", "logout", "个人中心", "dashboard")):
        return False
    if any(marker in low_text for marker in _SPA_MARKERS):
        return True
    return "<form" in low_text


def detect_login_wall(observation: dict[str, Any], target: str = "") -> dict[str, Any] | None:
    """命中返回 {reason, status, url, has_password_field, sample}；否则 None。"""
    if not isinstance(observation, dict):
        return None
    tool = str(observation.get("tool") or "").lower()
    if tool in SKIP_TOOLS:
        return None
    if observation.get("ok") is False and not observation.get("data"):
        # 纯网络错误（连不上/超时）不是登录墙
        return None

    status, text, url = _extract(observation)
    low = text.lower()
    has_password = any(marker in low for marker in PASSWORD_MARKERS)
    has_login_word = any(marker in low for marker in LOGIN_MARKERS)

    reason = ""
    if status in WALL_STATUS and (has_password or has_login_word):
        reason = f"HTTP {status} 且响应含登录表单特征"
    elif has_password:
        reason = "响应里出现密码输入框（服务端渲染的登录页）"
    elif _is_spa_login_page(url or target, text, observation):
        # url 常常是 None（http_request 的 data.url 就是 null），
        # 必须回落到调用方给的 target，否则 SPA 判定永远拿不到路径
        # SPA 登录页：HTML 里没有 password input，密码框是前端 JS 渲染的。
        # 实测 dlmu：/login 返回 200 + 统一身份认证骨架，旧判定完全命中不了。
        reason = "SPA 登录页（HTML 无密码框，由前端渲染）"
    if not reason:
        return None

    sample = text[:300].replace("\n", " ")
    return {
        "reason": reason,
        "status": status,
        "url": url or target,
        "has_password_field": has_password,
        "tool": tool,
        "sample": sample,
    }
