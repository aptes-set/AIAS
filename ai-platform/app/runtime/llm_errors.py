"""LLM 凭据类错误的统一识别（DEF-01 的真修点就在这里）。

为什么单独成模块：判定的**产生地**是 reasoner（provider 抛 401/403），**消费地**是 worker
（转 waiting_user + 事件）。两边都要用同一个判据，又不能让 reasoner 依赖 worker（会成环），
所以把判据放在这里，worker 的 `_is_llm_auth_error` 只是转调。
"""
from __future__ import annotations

_CREDENTIAL_NAME_TOKENS = (
    "autherror", "authentication", "unauthorized", "permissiondenied", "invalidapikey",
    "credentialsinvalid", "credentialsinvalid",
)

_CREDENTIAL_TEXT_MARKERS = (
    "invalid api key", "incorrect api key", "invalid_api_key", "api key not valid",
    "api key is invalid", "invalid key", "authentication fails",
    "unauthorized", "authentication failed", "authenticationerror",
    "error code: 401", "error code: 403",
    "401 client error", "403 client error", "permission denied for model",
    "insufficient permissions", "invalid credentials",
)


class LLMCredentialsInvalid(RuntimeError):
    """Provider 明确拒绝凭据（错 key / 无权限）。调用方必须交还用户，不许当瞬时故障重试。"""


def is_credentials_error(exc: BaseException) -> bool:
    """这个异常是不是"凭据问题"（而不是网络抖动/5xx/超时）。

    只认鉴权/授权信号；网络错误、5xx、超时必须继续按瞬时故障重试，否则一次抖动就会把任务停下。
    """
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, LLMCredentialsInvalid):
            return True
        try:
            import httpx

            if isinstance(current, httpx.HTTPStatusError):
                if getattr(current.response, "status_code", 0) in (401, 403):
                    return True
        except Exception:  # noqa: BLE001 httpx 缺失时退化为文本判定
            pass
        name = type(current).__name__.lower()
        if any(token in name for token in _CREDENTIAL_NAME_TOKENS):
            return True
        text = str(current).lower()
        if any(marker in text for marker in _CREDENTIAL_TEXT_MARKERS):
            return True
        current = current.__cause__ or None
    return False
