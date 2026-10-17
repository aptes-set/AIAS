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
    def __init__(self):
        self._active: dict[str, SessionSpec] = {}
        self._current: Optional[str] = None

    async def create(self, spec: SessionSpec, user_id: int) -> dict:
        if not spec.session_id or not spec.label:
            return {"error": "session_id 和 label 必填"}
        if spec.session_id in self._active:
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

        self._active[spec.session_id] = spec
        self._current = spec.session_id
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

    def get(self, session_id: str) -> Optional[SessionSpec]:
        return self._active.get(session_id)

    def list(self) -> list[dict]:
        return [
            {
                "sessionId": s.session_id,
                "label": s.label,
                "roleTag": s.role_tag,
                "status": s.status,
                "cookiesCount": len(s.cookies),
                "isCurrent": s.session_id == self._current,
            }
            for s in self._active.values()
        ]

    async def switch(self, session_id: str) -> dict:
        if not session_id:
            self._current = None
            return {"current": None, "roleTag": "anonymous"}
        spec = self._active.get(session_id)
        if spec is None:
            return {"error": f"会话不存在: {session_id}"}
        self._current = session_id
        return {"current": session_id, "label": spec.label, "roleTag": spec.role_tag}

    def current(self) -> Optional[SessionSpec]:
        if self._current is None:
            return None
        return self._active.get(self._current)

    async def update_cookies(self, session_id: str, cookies: dict, user_id: int) -> dict:
        spec = self._active.get(session_id)
        if spec is None:
            return {"error": f"会话不存在: {session_id}"}
        spec.cookies.update(cookies or {})
        res = await backend_client.update_session(session_id, spec.to_payload(), user_id=user_id)
        if isinstance(res, dict) and "error" in res:
            logger.warning("后端更新失败（内存已更新）: %s", res.get("error"))
        return {"sessionId": session_id, "cookiesCount": len(spec.cookies)}

    async def delete(self, session_id: str) -> dict:
        if session_id in self._active:
            del self._active[session_id]
        if self._current == session_id:
            self._current = None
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

        new_cookies = _extract_set_cookies(resp.set_cookies)
        spec.cookies.update(new_cookies)
        logger.info("自动登录成功: session=%s status=%s new_cookies=%d total_cookies=%d",
                    spec.session_id, resp.status, len(new_cookies), len(spec.cookies))
        return {
            "status": resp.status,
            "newCookiesCount": len(new_cookies),
            "newCookies": list(new_cookies.keys()),
        }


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
