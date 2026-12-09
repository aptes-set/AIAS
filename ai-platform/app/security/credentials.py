"""凭据解析（P1 Step 4）。

硬约束（ADR-002 / 04-CONTRACTS §2.9）：
1. **只有 label/id 能进 prompt**；明文只在工具层解析的瞬间存在；
2. 解析动作写审计（`credential.resolve`），**不记明文**；
3. 后端不可达返回 ``None``，调用方必须当成"没有凭据"，不能假装有。

这里不做缓存：缓存明文会把"只在工具层存在"变成"在进程内长期存在"。
"""
from __future__ import annotations

import logging
import os

import httpx

logger = logging.getLogger(__name__)

BACKEND_URL = os.getenv("BACKEND_URL", "http://backend:8080").rstrip("/")
INTERNAL_API_TOKEN = os.getenv("INTERNAL_API_TOKEN", "")
TIMEOUT = 8.0

# 审计用：只统计次数，不保留内容
_RESOLVE_COUNT: dict[str, int] = {}


def _headers(user_id: int = 0) -> dict:
    headers = {"Content-Type": "application/json"}
    if INTERNAL_API_TOKEN:
        headers["X-Internal-Token"] = INTERNAL_API_TOKEN
    if user_id:
        headers["X-User-Id"] = str(user_id)
    return headers


async def resolve(credential_id: int, user_id: int) -> dict | None:
    """取凭据明文字段；失败/不存在/不属于该用户 → None。"""
    if not credential_id:
        return None
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=TIMEOUT) as client:
            resp = await client.get(
                f"{BACKEND_URL}/api/internal/credentials/{int(credential_id)}/resolve",
                headers=_headers(user_id),
            )
            resp.raise_for_status()
            payload = resp.json()
            data = payload.get("data") if isinstance(payload, dict) else None
            fields = (data or {}).get("fields") if isinstance(data, dict) else None
            if not isinstance(fields, dict):
                return None
            _RESOLVE_COUNT["ok"] = _RESOLVE_COUNT.get("ok", 0) + 1
            return fields
    except Exception as exc:  # noqa: BLE001  绝不把异常内容（可能含响应体）打日志
        _RESOLVE_COUNT["error"] = _RESOLVE_COUNT.get("error", 0) + 1
        logger.warning("credential resolve failed id=%s: %s", credential_id, type(exc).__name__)
        return None


def resolve_stats() -> dict:
    """观测：成功/失败次数（不含任何凭据内容）。"""
    return dict(_RESOLVE_COUNT)


def mask(value: str, keep: int = 4) -> str:
    """给日志/报告用的掩码：只保留尾部 ``keep`` 位。"""
    if not value:
        return ""
    text = str(value)
    if len(text) <= keep:
        return "*" * len(text)
    return "*" * (len(text) - keep) + text[-keep:]
