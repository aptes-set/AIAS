"""RequestSpec / ResponseSpec：可编程请求引擎的数据契约。"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Optional, Union


@dataclass
class RequestSpec:
    method: str = "GET"
    url: str = ""
    headers: dict = field(default_factory=dict)
    cookies: dict = field(default_factory=dict)
    body: Optional[Union[str, bytes]] = None
    body_encoding: str = "raw"
    http_version: str = "1.1"
    follow_redirects: bool = True
    timeout: float = 30.0
    proxy: Optional[str] = None
    verify_tls: bool = True
    session_id: Optional[str] = None
    label: Optional[str] = None
    tags: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "RequestSpec":
        allowed = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in (d or {}).items() if k in allowed})


@dataclass
class ResponseSpec:
    exchange_id: Optional[str] = None
    status: Optional[int] = None
    headers: dict = field(default_factory=dict)
    body: Optional[str] = None
    body_preview: Optional[str] = None
    body_hash: Optional[str] = None
    elapsed_ms: Optional[int] = None
    redirect_chain: list = field(default_factory=list)
    tls_info: Optional[dict] = None
    set_cookies: list = field(default_factory=list)  # 原始 Set-Cookie 行（未合并，M3 会话自动登录用）
    error: Optional[str] = None

    def to_dict(self) -> dict:
        return asdict(self)

    @property
    def ok(self) -> bool:
        return self.error is None and self.status is not None
