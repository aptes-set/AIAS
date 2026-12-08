"""密码红线（P2-07）：password 字段的值只允许存在于请求内存中。

所有"出口"统一走本模块：

- 日志（service 里每次记 request/response 都先过 :func:`redact_for_log`）；
- 返回值 ``body``（:func:`redact_body`）；
- 异常信息（:func:`redact_error`）；
- 事件 payload（:func:`redact_event`）。

三层防护：
1. 键名命中 password/passwd/pwd/密码 → 整值替换为 ``***``；
2. 已知明文（password 字段的实际值）在任意字符串里出现 → 替换为 ``***``；
3. 日志额外套用 ``app.security.redact`` 的通用脱敏（token/cookie/secret）。
"""
from __future__ import annotations

import re
from typing import Any, Iterable

from app.security.redact import redact_obj as _generic_redact_obj

from .schema import field_types

MASK = "***"

# 键名级判定：password / passwd / pwd / passcode / 密码 / 口令
SECRET_KEY_RE = re.compile(r"(?i)(password|passwd|pwd|passcode|pass_?word|密码|口令)")

SECRET_TYPES = frozenset({"password"})


def password_keys(adapter: dict[str, Any]) -> set[str]:
    """adapter 中 type=password 的字段 key 集合。"""
    types = field_types(adapter)
    return {key for key, ftype in types.items() if ftype in SECRET_TYPES}


def secret_values(values: dict[str, Any], keys: Iterable[str]) -> list[str]:
    """取出密码字段的实际明文，用于后续字符串擦除（长值优先，避免部分覆盖）。"""
    secrets = [
        str(values[key])
        for key in keys
        if key in values and values[key] not in (None, "")
    ]
    return sorted(set(secrets), key=len, reverse=True)


def redact_values(values: dict[str, Any], keys: Iterable[str]) -> dict[str, Any]:
    """按 password 字段 key 脱敏（其余字段原样保留，前端仍能回填）。"""
    key_set = set(keys)
    return {
        key: (MASK if key in key_set else value)
        for key, value in (values or {}).items()
    }


def redact_text(text: str, secrets: Iterable[str] = ()) -> str:
    """擦除字符串里出现的已知明文密码。"""
    if not text:
        return text
    out = str(text)
    for secret in secrets:
        if secret and secret in out:
            out = out.replace(secret, MASK)
    return out


def redact_body(obj: Any, secrets: Iterable[str] = (), *, mask_keys: bool = True) -> Any:
    """递归脱敏响应体/事件 payload：键名命中密码模式，或含已知明文。"""
    secret_list = [s for s in secrets if s]

    def walk(value: Any) -> Any:
        if isinstance(value, dict):
            out: dict[str, Any] = {}
            for key, item in value.items():
                if mask_keys and isinstance(key, str) and SECRET_KEY_RE.search(key):
                    out[key] = MASK
                else:
                    out[key] = walk(item)
            return out
        if isinstance(value, (list, tuple)):
            return [walk(item) for item in value]
        if isinstance(value, str):
            return redact_text(value, secret_list)
        return value

    return walk(obj)


def redact_for_log(obj: Any, secrets: Iterable[str] = ()) -> Any:
    """日志出口：密码脱敏 + 通用凭据脱敏（token/cookie/secret）。"""
    return _generic_redact_obj(redact_body(obj, secrets))


def redact_error(exc: BaseException, secrets: Iterable[str] = ()) -> str:
    """异常出口：只保留类型 + 已脱敏的消息。"""
    return f"{type(exc).__name__}: {redact_text(str(exc), secrets)}"


def redact_event(payload: dict[str, Any], secrets: Iterable[str] = ()) -> dict[str, Any]:
    """事件 payload 出口（local_login / auth_completed 等）。"""
    return redact_body(payload, secrets)  # type: ignore[return-value]
