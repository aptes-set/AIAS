"""登录会话隔离（P2-07）。

- ``/challenge`` 下发 ``session_token``，服务端内存存储绑定 ``(adapter_id, task_id)``；
- TTL 默认 600s（``AUTH_SESSION_TTL_SECONDS`` 可调），过期 → 410；
- 其他 ``task_id`` 复用同一 token → 403；
- 会话里**只**保存非密码字段值（email/邀请码等），password 类型字段一律不入存储。

时钟可通过 :func:`set_clock` 注入，便于测试"过期"而不 sleep。
"""
from __future__ import annotations

import os
import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

DEFAULT_TTL_SECONDS = 600  # 10 分钟

_clock: Callable[[], float] = time.time
_LOCK = threading.Lock()


class SessionError(Exception):
    """会话类错误基类：带 HTTP 状态码，router 直接映射。"""

    status_code = 400

    def __init__(self, message: str, *, status_code: int | None = None):
        self.message = message
        if status_code is not None:
            self.status_code = status_code
        super().__init__(message)


class SessionNotFound(SessionError):
    status_code = 404


class SessionMismatch(SessionError):
    """token 与 adapter/task 不匹配（跨任务复用）。"""

    status_code = 403


class SessionExpired(SessionError):
    status_code = 410


class CooldownActive(SessionError):
    """同 token 冷却期内重复发送验证码。"""

    status_code = 429

    def __init__(self, retry_after: int):
        self.retry_after = max(int(retry_after), 1)
        super().__init__(f"发送验证码冷却中，请 {self.retry_after} 秒后重试")


def now() -> float:
    return _clock()


def set_clock(fn: Callable[[], float]) -> None:
    """注入时钟（测试专用）。"""
    global _clock
    _clock = fn


def reset_clock() -> None:
    global _clock
    _clock = time.time


def ttl_seconds() -> int:
    raw = os.getenv("AUTH_SESSION_TTL_SECONDS")
    try:
        value = int(raw) if raw else DEFAULT_TTL_SECONDS
    except ValueError:
        value = DEFAULT_TTL_SECONDS
    return value if value > 0 else DEFAULT_TTL_SECONDS


@dataclass
class Session:
    token: str
    adapter_id: str
    task_id: str
    step: str
    created_at: float
    expires_at: float
    status: str = "waiting_login"
    captcha: dict[str, Any] | None = None
    last_send_at: float | None = None
    values: dict[str, Any] = field(default_factory=dict)

    @property
    def done(self) -> bool:
        return self.status == "auth_completed"

    def public(self) -> dict[str, Any]:
        """可安全外传的会话摘要（无 values，无密码）。"""
        return {
            "session_token": self.token,
            "adapter_id": self.adapter_id,
            "task_id": self.task_id,
            "step": self.step,
            "status": self.status,
            "expires_in": max(int(self.expires_at - now()), 0),
        }


class SessionStore:
    """进程内会话表；单机/单 worker 足够，多 worker 由后端 task 状态兜底。"""

    def __init__(self) -> None:
        self._sessions: dict[str, Session] = {}

    # -- 生命周期 -------------------------------------------------------- #
    def create(self, adapter_id: str, task_id: str, step: str, *, ttl: int | None = None) -> Session:
        token = secrets.token_urlsafe(24)
        created = now()
        session = Session(
            token=token,
            adapter_id=adapter_id,
            task_id=task_id or "",
            step=step,
            created_at=created,
            expires_at=created + (ttl if ttl is not None else ttl_seconds()),
        )
        with _LOCK:
            self._sessions[token] = session
        return session

    def get(self, token: str) -> Session:
        if not token:
            raise SessionMismatch("缺少 session_token")
        with _LOCK:
            session = self._sessions.get(token)
        if session is None:
            raise SessionNotFound("session 不存在或已关闭")
        if now() >= session.expires_at:
            with _LOCK:
                self._sessions.pop(token, None)
            raise SessionExpired("session 已过期，请重新发起 challenge")
        return session

    def require(self, token: str, adapter_id: str, task_id: str) -> Session:
        """取会话并校验归属：跨 task 复用 → 403。"""
        session = self.get(token)
        if session.adapter_id != adapter_id:
            raise SessionMismatch("session 与 adapter 不匹配")
        # task_id 统一按字符串比较；challenge 未带 task_id 时绑定空串
        if (session.task_id or "") != (task_id or ""):
            raise SessionMismatch("session 属于其他任务，禁止跨任务复用")
        return session

    def drop(self, token: str) -> None:
        with _LOCK:
            self._sessions.pop(token, None)

    def clear(self) -> None:
        with _LOCK:
            self._sessions.clear()

    def count(self) -> int:
        with _LOCK:
            return len(self._sessions)

    # -- 状态 ------------------------------------------------------------ #
    def remember_values(self, session: Session, values: dict[str, Any], *, secret_keys: set[str]) -> None:
        """只记忆非密码字段，供下一步/发送验证码复用（password 永不入存储）。"""
        for key, value in values.items():
            if key in secret_keys:
                continue
            if isinstance(value, (str, int, float, bool)) or value is None:
                session.values[key] = value

    def set_step(self, session: Session, step: str, status: str) -> None:
        session.step = step
        session.status = status

    def finish(self, session: Session) -> None:
        session.status = "auth_completed"

    def set_captcha(self, session: Session, captcha: dict[str, Any] | None) -> None:
        session.captcha = captcha

    # -- 验证码冷却 ------------------------------------------------------ #
    def check_cooldown(self, session: Session, cooldown_seconds: int) -> None:
        if cooldown_seconds <= 0 or session.last_send_at is None:
            return
        remaining = cooldown_seconds - (now() - session.last_send_at)
        if remaining > 0:
            raise CooldownActive(int(remaining + 0.999))

    def mark_send(self, session: Session) -> None:
        session.last_send_at = now()


_STORE = SessionStore()


def store() -> SessionStore:
    return _STORE


def reset() -> None:
    """清空会话表并恢复真实时钟（测试夹具用）。"""
    _STORE.clear()
    reset_clock()
