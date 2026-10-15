"""请求级用户凭据上下文（BYOK）。

用 contextvars 保存「本次请求用户自己的 API Key / Base URL / Model」，
provider 的 chat()/embedding() 会优先用它，没有才回落到 env 全局凭据。
FastAPI 的每个请求独立上下文，不会串。
"""
from __future__ import annotations

import contextvars
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Optional


@dataclass
class UserCredentials:
    """用户 BYOK 凭据（来自 X-User-* 请求头）。"""
    provider: Optional[str] = None
    api_key: Optional[str] = None
    base_url: Optional[str] = None
    model: Optional[str] = None

    def is_empty(self) -> bool:
        return not (self.provider or self.api_key or self.base_url or self.model)


# 当前请求的凭据（默认 None = 走全局 env）
_current: contextvars.ContextVar[Optional[UserCredentials]] = contextvars.ContextVar(
    "user_credentials", default=None
)


def get_current() -> Optional[UserCredentials]:
    return _current.get()


@contextmanager
def use(creds: Optional[UserCredentials]):
    """with use(creds): ... 块内 get_current() 返回 creds"""
    token = _current.set(creds)
    try:
        yield
    finally:
        _current.reset(token)
