"""
会话管理：多身份并行 + 自动登录 + 后端加密持久化。

设计：
- SessionSpec：内存中的会话数据结构（含 cookies/headers/账号/登录配置）
- SessionStore：内存缓存为主，后端只做 create/update 持久化（M1 已给 /api/internal/ai-session）
- 自动登录：用 HttpEngine 发登录请求，从 Set-Cookie 提取 cookies 写入 spec
- 加密由后端 ApiKeyEncryptor 完成，AI 侧不接触密文

限制（M3 先接受，M5 再补）：
- 服务重启后内存缓存丢失，需重新 create 会话
- list 只返回内存中的会话
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Optional
from urllib.parse import urlencode

from app.clients import backend as backend_client
from app.collector.http_engine import get_engine
from app.collector.spec import RequestSpec

logger = logging.getLogger(__name__)


@dataclass
class SessionSpec:
    session_id: str
    label: str
    role_tag: str = "anonymous"  # anonymous | user | admin | custom
    cookies: dict = field(default_factory=dict)
    headers: dict = field(default_factory=dict)
    username: Optional[str] = None
    password: Optional[str] = None
    login_url: Optional[str] = None
    login_payload: Optional[dict] = None
    auto_login: bool = False
    status: str = "active"

    def to_payload(self) -> dict:
        return {
            "sessionId": self.session_id,
            "label": self.label,
            "roleTag": self.role_tag,
            "username": self.username,
            "password": self.password,
            "loginUrl": self.login_url,
            "loginPayload": self.login_payload,
            "cookies": self.cookies,
            "headers": self.headers,
            "autoLogin": self.auto_login,
        }

    @classmethod
    def from_payload(cls, d: dict) -> "SessionSpec":
        return cls(
            session_id=d.get("sessionId") or "",
            label=d.get("label") or "",
            role_tag=d.get("roleTag") or "anonymous",
            cookies=d.get("cookies") or {},
            headers=d.get("headers") or {},
            username=d.get("username"),
            password=d.get("password"),
            login_url=d.get("loginUrl"),
            login_payload=d.get("loginPayload"),
            auto_login=bool(d.get("autoLogin")),
            status=d.get("status") or "active",
        )


class SessionStore:
    """Per-user session partition.

    The store used to be a process-global singleton with a single ``_current``.
    Under concurrent tasks that let user A's requests inherit user B's cookies
    (including an admin session).  Sessions and the active pointer are now keyed
    by ``user_id``; every accessor is scoped.
    """

    def __init__(self):
        self._active: dict[int, dict[str, SessionSpec]] = {}
        self._current: dict[int, Optional[str]] = {}

    @staticmethod
    def _uid(user_id: int | None) -> int:
        try:
            return int(user_id or 0)
        except (TypeError, ValueError):
            return 0

    def _bucket(self, user_id: int | None) -> dict[str, SessionSpec]:
        return self._active.setdefault(self._uid(user_id), {})

    async def create(self, spec: SessionSpec, user_id: int) -> dict:
        if not spec.session_id or not spec.label:
            return {"error": "session_id 和 label 必填"}
        bucket = self._bucket(user_id)
        if spec.session_id in bucket:
            return {"error": f"会话已存在: {spec.session_id}"}

        # 自动登录：先登录拿 cookies，再持久化
        if spec.auto_login and spec.login_url and spec.login_payload:
            login_res = await self._do_login(spec, user_id)
            if "error" in login_res:
                return login_res

        # 写后端（加密持久化）
        res = await backend_client.create_session(spec.to_payload(), user_id=user_id)
        if isinstance(res, dict) and "error" in res:
            logger.warning("后端持久化失败（内存仍可用）: %s", res.get("error"))

        bucket[spec.session_id] = spec
        self._current[self._uid(user_id)] = spec.session_id
        logger.info("会话创建: session_id=%s label=%s role=%s cookies=%d",
                    spec.session_id, spec.label, spec.role_tag, len(spec.cookies))
        return {
            "sessionId": spec.session_id,
            "label": spec.label,
            "roleTag": spec.role_tag,
            "cookiesCount": len(spec.cookies),
            "cookies": list(spec.cookies.keys()),
            "isCurrent": True,
        }

    def adopt(self, spec: SessionSpec, user_id: int) -> None:
        """把持久化层（auth_session）里的会话装回内存。

        用途（实测踩到）：内存会话是**进程内**的，worker 重启或多进程时 switch 会报
        "会话不存在"，即使 auth_session 表里明明有密文。这里只装内存，不重复写后端。
        """
        bucket = self._bucket(user_id)
        bucket[spec.session_id] = spec
        if spec.session_id not in self._bucket(user_id):
            bucket[spec.session_id] = spec

    def get(self, session_id: str, user_id: int = 0) -> Optional[SessionSpec]:
        return self._bucket(user_id).get(session_id)

    def list(self, user_id: int = 0) -> list[dict]:
        current = self._current.get(self._uid(user_id))
        return [
            {
                "sessionId": s.session_id,
                "label": s.label,
                "roleTag": s.role_tag,
                "status": s.status,
                "cookiesCount": len(s.cookies),
                "isCurrent": s.session_id == current,
            }
            for s in self._bucket(user_id).values()
        ]

    async def switch(self, session_id: str, user_id: int = 0) -> dict:
        uid = self._uid(user_id)
        if not session_id:
            self._current[uid] = None
            return {"current": None, "roleTag": "anonymous"}
        spec = self._bucket(user_id).get(session_id)
        if spec is None:
            return {"error": f"会话不存在: {session_id}"}
        self._current[uid] = session_id
        return {"current": session_id, "label": spec.label, "roleTag": spec.role_tag}

    def current(self, user_id: int = 0) -> Optional[SessionSpec]:
        sid = self._current.get(self._uid(user_id))
        if sid is None:
            return None
        return self._bucket(user_id).get(sid)

    async def update_cookies(self, session_id: str, cookies: dict, user_id: int) -> dict:
        spec = self._bucket(user_id).get(session_id)
        if spec is None:
            return {"error": f"会话不存在: {session_id}"}
        spec.cookies.update(cookies or {})
        res = await backend_client.update_session(session_id, spec.to_payload(), user_id=user_id)
        if isinstance(res, dict) and "error" in res:
            logger.warning("后端更新失败（内存已更新）: %s", res.get("error"))
        return {"sessionId": session_id, "cookiesCount": len(spec.cookies)}

    async def delete(self, session_id: str, user_id: int = 0) -> dict:
        bucket = self._bucket(user_id)
        if session_id in bucket:
            del bucket[session_id]
        uid = self._uid(user_id)
        if self._current.get(uid) == session_id:
            self._current[uid] = None
        return {"deleted": session_id}

    # ---------- 自动登录 ----------

    async def _do_login(self, spec: SessionSpec, user_id: int) -> dict:
        if not spec.login_url:
            return {"error": "login_url 为空"}
        if not spec.login_payload:
            return {"error": "login_payload 为空"}

        headers = dict(spec.headers or {})
        ct = headers.get("Content-Type", "").lower()
        if "x-www-form-urlencoded" in ct:
            body_encoding = "form"
            body = urlencode(spec.login_payload)
        else:
            body_encoding = "json"
            body = json.dumps(spec.login_payload, ensure_ascii=False)
            if "Content-Type" not in headers:
                headers["Content-Type"] = "application/json"

        # M3.10: 登录前先 GET 登录页，提取 CSRF token
        csrf = None
        try:
            pre = RequestSpec(
                method="GET", url=spec.login_url,
                headers=headers, cookies=spec.cookies,
                label=f"login-pre:{spec.session_id}",
                tags=["login", "pre"],
            )
            pre_resp = await get_engine().execute(pre, user_id=user_id, task_id="")
            if pre_resp.ok and pre_resp.body:
                csrf = _extract_csrf_token(pre_resp.body)
                if csrf and isinstance(spec.login_payload, dict):
                    if csrf["source"] == "form":
                        spec.login_payload = {**spec.login_payload, csrf["name"]: csrf["value"]}
                        logger.info("CSRF token 已注入登录 payload: name=%s source=form", csrf["name"])
                    else:
                        headers = {**headers, "X-CSRF-Token": csrf["value"]}
                        logger.info("CSRF token 已注入请求头: name=%s source=%s", csrf["name"], csrf["source"])
        except Exception:
            logger.debug("CSRF 预取失败（不影响登录）", exc_info=True)

        # 重新构造 body（CSRF 可能已注入 payload）
        if body_encoding == "form":
            body = urlencode(spec.login_payload)
        else:
            body = json.dumps(spec.login_payload, ensure_ascii=False)

        req = RequestSpec(
            method="POST",
            url=spec.login_url,
            headers=headers,
            cookies=spec.cookies,
            body=body,
            body_encoding=body_encoding,
            label=f"login:{spec.session_id}",
            tags=["login", spec.role_tag],
        )
        engine = get_engine()
        resp = await engine.execute(req, user_id=user_id, task_id="")

        if resp.error:
            return {"error": f"登录请求失败: {resp.error}"}
        if resp.status and resp.status >= 400:
            return {
                "error": f"登录失败: HTTP {resp.status}",
                "status": resp.status,
                "body_preview": resp.body_preview,
            }

        # 很多站点登录失败仍返回 HTTP 200 + {"code":403/405}；不能当成功
        try:
            payload = json.loads(resp.body or "")
            code = payload.get("code") if isinstance(payload, dict) else None
            if code is not None and int(code) not in (200, 201, 204):
                return {
                    "error": f"登录失败: code={code}",
                    "status": resp.status,
                    "body_preview": resp.body_preview,
                }
        except (ValueError, TypeError):
            pass

        new_cookies = _extract_set_cookies(resp.set_cookies)
        spec.cookies.update(new_cookies)
        logger.info("自动登录成功: session=%s status=%s new_cookies=%d total_cookies=%d",
                    spec.session_id, resp.status, len(new_cookies), len(spec.cookies))
        result = {
            "status": resp.status,
            "newCookiesCount": len(new_cookies),
            "newCookies": list(new_cookies.keys()),
        }
        # M3.9: 认证流程缺失检测
        missing = _detect_auth_flow_missing(resp.status, resp.set_cookies, resp.headers)
        if missing:
            result["auth_flow_missing"] = missing
            logger.warning("认证流程可能缺失: session=%s status=%s", spec.session_id, resp.status)
        if csrf:
            result["csrfDetected"] = csrf
        return result




# ---------- M3.9 + M3.10 ----------

import re as _re

_CSRF_PATTERNS = [
    _re.compile(r'<input[^>]+name=["\']([^"\']*(?:csrf|xsrf|authenticity|token)[^"\']*)["\'][^>]*value=["\']([^"\']+)["\']', _re.I),
    _re.compile(r'<input[^>]+value=["\']([^"\']+)["\'][^>]*name=["\']([^"\']*(?:csrf|xsrf|authenticity|token)[^"\']*)["\']', _re.I),
    _re.compile(r'<meta[^>]+name=["\']csrf-token["\'][^>]+content=["\']([^"\']+)["\']', _re.I),
    _re.compile(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+name=["\']csrf-token["\']', _re.I),
]

_CSRF_JS_PATTERNS = [
    _re.compile(r'(?:csrfToken|csrf_token|_token|XSRF-TOKEN)\s*[:=]\s*["\']([^"\']{8,})["\']', _re.I),
    _re.compile(r'window\.(?:csrfToken|_csrf)\s*=\s*["\']([^"\']{8,})["\']', _re.I),
]


def _extract_csrf_token(html: str, js_snippets: list | None = None) -> dict | None:
    """从 HTML/JS 提取 CSRF token。返回 {name, value, source} 或 None。"""
    if not html and not js_snippets:
        return None
    html = html or ""
    for pat in _CSRF_PATTERNS[:2]:
        m = pat.search(html)
        if m:
            name, value = (m.group(1), m.group(2)) if "name" in pat.pattern else (m.group(2), m.group(1))
            return {"name": name, "value": value, "source": "form"}
    for pat in _CSRF_PATTERNS[2:]:
        m = pat.search(html)
        if m:
            return {"name": "csrf-token", "value": m.group(1), "source": "meta"}
    for js in (js_snippets or []):
        for pat in _CSRF_JS_PATTERNS:
            m = pat.search(js)
            if m:
                return {"name": "csrfToken", "value": m.group(1), "source": "js"}
    return None


def _detect_auth_flow_missing(status: int | None, set_cookies: list, resp_headers: dict) -> dict | None:
    """M3.9：登录成功但无 Set-Cookie 且无 WWW-Authenticate，标记认证流程缺失。"""
    if status is None or status >= 400:
        return None
    has_cookie = bool(set_cookies)
    hdrs_lower = {str(k).lower(): v for k, v in (resp_headers or {}).items()}
    has_auth_challenge = "www-authenticate" in hdrs_lower
    has_authorization = "authorization" in hdrs_lower
    has_token_in_body = False
    if not has_cookie and not has_auth_challenge:
        return {
            "auth_flow_missing": True,
            "reason": "登录响应无 Set-Cookie、无 WWW-Authenticate、无 Authorization 头",
            "status": status,
            "suggestion": "该目标可能为无状态认证（JWT in body）或认证未生效，需人工确认 token 位置",
        }
    return None


def _extract_set_cookies(set_cookie_lines: list) -> dict:
    """从原始 Set-Cookie 行解析 name=value，忽略属性（Path/Expires/HttpOnly 等）。"""
    out = {}
    for line in (set_cookie_lines or []):
        if not line:
            continue
        first = str(line).split(";")[0].strip()
        if "=" in first:
            k, _, v = first.partition("=")
            if k.strip():
                out[k.strip()] = v.strip()
    return out


_store: Optional[SessionStore] = None


def get_store() -> SessionStore:
    global _store
    if _store is None:
        _store = SessionStore()
    return _store


def reset_store() -> None:
    global _store
    _store = None
