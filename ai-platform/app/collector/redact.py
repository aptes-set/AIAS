"""SP-04 证据脱敏。

红线（v1.2 §6.3 / SP-04）：宁可丢信息，不可泄密。所有失败路径一律 fail-closed。
要求：脱敏后的 PoC 仍能被人工重放 —— 靠 ``{{secret:ai_session:<id>:<field>}}`` 占位符，
导出时由后端解密填充，不把明文交给前端。

三条容易写错的规则，这里显式实现：
  1. Cookie / Set-Cookie 保留**名称与属性**，只遮值（否则判读不了会话结构）。
  2. 二进制 body 不做内容级脱敏，直接整体丢弃（正则对二进制不可靠，漏一次就是凭据入库）。
  3. 脱敏必须幂等：重复调用结果不变，占位符不被二次替换。
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any, Mapping
from urllib.parse import parse_qsl, urlencode

MASK = "***"
FAILED_MASK = "***REDACTED-ERROR***"
PLACEHOLDER_PREFIX = "{{secret:"

#: 精确匹配（小写）。这些头无论值长什么样都遮。
EXACT_SECRET_HEADERS = frozenset(
    {
        "cookie",
        "set-cookie",
        "authorization",
        "proxy-authorization",
        "x-api-key",
        "x-auth-token",
        "x-csrf-token",
        "x-xsrf-token",
        "api-key",
    }
)

#: 名称含这些词的头部/字段按敏感处理。故意宽松：误伤可接受（R4），漏检不可接受。
SECRET_KEY_RE = re.compile(
    r"(?i)(token|secret|passwd|password|api[-_]?key|apikey|session|auth|credential|private[-_]?key)"
)

JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")
BEARER_RE = re.compile(r"(?i)\b(Bearer|Basic|Token)\s+([A-Za-z0-9._\-+/=]{6,})")
AWS_KEY_RE = re.compile(r"\bAKIA[0-9A-Z]{16}\b")

#: Set-Cookie 中需要保留的非敏感属性
SET_COOKIE_KEEP = frozenset(
    {"path", "domain", "expires", "max-age", "httponly", "secure", "samesite", "priority", "partitioned"}
)

DEFAULT_MAX_BODY_BYTES = 262_144


@dataclass(slots=True)
class RedactResult:
    body: str | None
    omitted: bool = False       # 二进制/无法解析：未入库
    failed: bool = False        # 脱敏过程异常，已 fail-closed
    truncated: bool = False
    sha256: str = ""            # 原始 body 的摘要，用于去重与完整性校验
    original_length: int = 0

    @property
    def stored(self) -> bool:
        return self.body is not None and not self.omitted


def _mask_cookie_pairs(value: str) -> str:
    """``sid=abc; theme=dark`` -> ``sid=***; theme=***``（保留名字）。"""
    out: list[str] = []
    for part in value.split(";"):
        if "=" not in part:
            continue
        name = part.split("=", 1)[0].strip()
        if name:
            out.append(f"{name}={MASK}")
    return "; ".join(out)


def _mask_set_cookie(value: str) -> str:
    """保留 Path/Domain/HttpOnly 等属性，只遮 name=value。"""
    parts = [p.strip() for p in value.split(";") if p.strip()]
    if not parts:
        return MASK
    kept: list[str] = []
    first = parts[0]
    name = first.split("=", 1)[0].strip() or "cookie"
    kept.append(f"{name}={MASK}")
    for attr in parts[1:]:
        key = attr.split("=", 1)[0].strip().lower()
        if key in SET_COOKIE_KEEP:
            kept.append(attr)
    return "; ".join(kept)


def _is_placeholder(value: str) -> bool:
    return value.startswith(PLACEHOLDER_PREFIX) or value == MASK


def redact_headers(headers: Mapping[str, Any]) -> dict[str, Any]:
    """按 SP-04 规则脱敏请求/响应头。支持值为 list（重复头）。"""
    out: dict[str, Any] = {}
    for name, value in headers.items():
        lname = str(name).lower()
        if isinstance(value, (list, tuple)):
            out[name] = [_redact_header_value(lname, str(v)) for v in value]
        else:
            out[name] = _redact_header_value(lname, str(value))
    return out


def _redact_header_value(lname: str, value: str) -> str:
    if _is_placeholder(value):
        return value
    if lname == "set-cookie":
        return _mask_set_cookie(value)
    if lname == "cookie":
        return _mask_cookie_pairs(value)
    if lname in EXACT_SECRET_HEADERS or SECRET_KEY_RE.search(lname):
        return MASK
    return value


def mask_text(text: str) -> str:
    """在自由文本里替换 JWT / Bearer / AWS key。已遮的值保持不动（幂等）。"""
    if not text:
        return text
    text = JWT_RE.sub(MASK, text)
    text = BEARER_RE.sub(lambda m: f"{m.group(1)} {MASK}", text)
    text = AWS_KEY_RE.sub(MASK, text)
    return text


def mask_json(obj: Any) -> Any:
    """递归按键名遮 secret，同时对字符串值做正则补扫（防止 token 藏在普通字段里）。"""
    if isinstance(obj, Mapping):
        out: dict[Any, Any] = {}
        for k, v in obj.items():
            key = str(k)
            if isinstance(v, (Mapping, list, tuple)):
                out[k] = mask_json(v)
            elif _is_placeholder(str(v)):
                out[k] = v
            elif SECRET_KEY_RE.search(key):
                out[k] = MASK
            else:
                out[k] = mask_text(v) if isinstance(v, str) else v
        return out
    if isinstance(obj, (list, tuple)):
        return [mask_json(v) for v in obj]
    if isinstance(obj, str):
        return mask_text(obj)
    return obj


def _truncate(text: str, max_bytes: int) -> tuple[str, bool]:
    raw = text.encode("utf-8", errors="replace")
    if max_bytes <= 0 or len(raw) <= max_bytes:
        return text, False
    head_len = int(max_bytes * 0.7)
    tail_len = max_bytes - head_len - 32
    head = raw[:head_len].decode("utf-8", errors="ignore")
    tail = raw[-tail_len:].decode("utf-8", errors="ignore") if tail_len > 0 else ""
    return f"{head}\n...[truncated {len(raw) - head_len - tail_len} bytes]...\n{tail}", True


def _content_type(content_type: str | None) -> str:
    return (content_type or "").split(";", 1)[0].strip().lower()


def redact_body(
    body: bytes | str | None,
    content_type: str | None = None,
    *,
    max_bytes: int = DEFAULT_MAX_BODY_BYTES,
) -> RedactResult:
    """按内容类型脱敏 body。无法安全处理的一律 omitted，绝不原样落库。"""
    if body is None:
        return RedactResult(body=None)
    raw = body.encode("utf-8", errors="replace") if isinstance(body, str) else body
    digest = hashlib.sha256(raw).hexdigest()
    length = len(raw)
    if length == 0:
        return RedactResult(body="", sha256=digest, original_length=0)

    ct = _content_type(content_type)
    try:
        if ct.startswith("multipart/form-data"):
            # 拆分 part 的收益低于风险，整体丢弃
            return RedactResult(body=None, omitted=True, sha256=digest, original_length=length)

        text = raw.decode("utf-8")
        truncated = False
        if ct.endswith("json") or "json" in ct:
            parsed = json.loads(text)
            masked = json.dumps(mask_json(parsed), ensure_ascii=False)
        elif "x-www-form-urlencoded" in ct:
            pairs = parse_qsl(text, keep_blank_values=True)
            masked = urlencode(
                [(k, MASK if (not _is_placeholder(v) and SECRET_KEY_RE.search(k)) else mask_text(v))
                 for k, v in pairs],
                safe="*",  # 不把 *** 转义成 %2A%2A%2A，否则幂等性与可读性都坏
            )
        elif ct.startswith("text/") or ct in ("", "application/xml", "text/xml"):
            masked = mask_text(text)
        else:
            # 二进制/未知：不猜，直接丢弃
            return RedactResult(body=None, omitted=True, sha256=digest, original_length=length)

        masked, truncated = _truncate(masked, max_bytes)
        return RedactResult(body=masked, truncated=truncated, sha256=digest, original_length=length)
    except Exception:
        # fail-closed：解析异常时宁可丢 body，也不冒泄露风险
        return RedactResult(body=None, omitted=True, failed=True, sha256=digest, original_length=length)


CURL_HEADER_RE = re.compile(r"(-H\s*(['\"]))([^'\"]*)(\2)")


def redact_curl(curl: str) -> str:
    """脱敏 poc_curl 里的 -H 'Name: value'。保留头名，遮值。"""
    if not curl:
        return curl

    def _sub(m: re.Match[str]) -> str:
        prefix, quote, payload, close = m.group(1), m.group(2), m.group(3), m.group(4)
        if ":" not in payload:
            return m.group(0)
        name, value = payload.split(":", 1)
        masked = _redact_header_value(name.strip().lower(), value.strip())
        return f"{prefix}{name.strip()}: {masked}{close}"

    return CURL_HEADER_RE.sub(_sub, curl)


def redact_exchange(
    *,
    request_headers: Mapping[str, Any],
    request_body: bytes | str | None = None,
    request_content_type: str | None = None,
    response_body: bytes | str | None = None,
    response_content_type: str | None = None,
    max_bytes: int = DEFAULT_MAX_BODY_BYTES,
) -> dict[str, Any]:
    """一次请求/响应的整体脱敏，产出可直接写 http_exchange 的字段。"""
    req = redact_body(request_body, request_content_type, max_bytes=max_bytes)
    resp = redact_body(response_body, response_content_type, max_bytes=max_bytes)
    return {
        "request_headers": redact_headers(request_headers),
        "request_body": req.body,
        "request_body_omitted": req.omitted,
        "request_body_truncated": req.truncated,
        "response_body": resp.body,
        "response_body_omitted": resp.omitted,
        "response_body_truncated": resp.truncated,
        "response_sha256": resp.sha256,
        "redaction_failed": req.failed or resp.failed,
    }
