"""统一脱敏器（P1 C-GOV-10）：日志 / prompt / 事件三处共用同一实现。

只做**确定性模式**匹配，不依赖调用方自觉：
- 敏感键：password/passwd/pwd/token/secret/api_key/authorization/cookie/session/
  private_key/access_key/client_secret/credential；
- JSON `"key":"value"`、`key=value`、`Bearer xxx`、`Cookie: ...`；
- 递归 dict/list 对象脱敏。

不追求"识别所有秘密"（那不可能），目标是防止常见凭据进入日志/prompt/事件。
"""
from __future__ import annotations

import logging
import re
from typing import Any

from app.collector.redact import MASK

_SENSITIVE = (
    r"password|passwd|pwd|token|secret|api[_-]?key|authorization|cookie|session|"
    r"private[_-]?key|access[_-]?key|client[_-]?secret|credential"
)
_JSON_KV = re.compile(
    rf'("(?:{_SENSITIVE})"\s*:\s*")((?:[^"\\]|\\.)*)(")', re.IGNORECASE)
_KEY_VALUE = re.compile(
    rf"\b({_SENSITIVE})\s*=\s*([^\s&;,\"']+)", re.IGNORECASE)
_KEY_QUOTED = re.compile(
    rf'\b({_SENSITIVE})\s*[:=]\s*(["\'])((?:[^"\\]|\\.)*)\2', re.IGNORECASE)
_BEARER = re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]+")
_COOKIE = re.compile(r"(?i)((?:set-)?cookie:\s*).+")
_SENSITIVE_KEY = re.compile(rf"^(?:{_SENSITIVE})$", re.IGNORECASE)


def redact_text(value: str) -> str:
    if not value:
        return value
    out = _JSON_KV.sub(rf"\1{MASK}\3", value)
    out = _KEY_QUOTED.sub(rf"\1=\2{MASK}\2", out)
    out = _KEY_VALUE.sub(rf"\1={MASK}", out)
    out = _BEARER.sub(rf"\1{MASK}", out)
    out = _COOKIE.sub(rf"\1{MASK}", out)
    return out


def redact_obj(value: Any) -> Any:
    """递归脱敏 dict/list；敏感键整值替换，其余字符串做模式脱敏。"""
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if isinstance(key, str) and _SENSITIVE_KEY.match(key):
                out[key] = MASK
            else:
                out[key] = redact_obj(item)
        return out
    if isinstance(value, (list, tuple)):
        return [redact_obj(item) for item in value]
    if isinstance(value, str):
        return redact_text(value)
    return value


class RedactionFilter(logging.Filter):
    """根日志过滤器：把 record 的最终消息脱敏后再输出。"""

    def filter(self, record: logging.LogRecord) -> bool:  # noqa: A003
        try:
            message = record.getMessage()
            redacted = redact_text(message)
            if redacted != message:
                record.msg = redacted
                record.args = ()
        except Exception:  # noqa: BLE001 过滤器绝不能影响日志
            pass
        return True


def install_logging_filter(logger: logging.Logger | None = None) -> None:
    target = logger or logging.getLogger()
    if not any(isinstance(f, RedactionFilter) for f in target.filters):
        target.addFilter(RedactionFilter())
