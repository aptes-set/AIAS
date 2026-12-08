"""ai-platform 内部鉴权中间件（CP-7 后续加固）。

背景：ai-platform 只应在 sentinel-net 内被 backend / engine 调用，不对外暴露。
但内网不等于可信（被扫页面可发起请求、容器横向），因此提供可开关的内网 token 校验：

- ``AI_REQUIRE_INTERNAL_TOKEN=1`` 时启用；未启用则保持旧行为（便于离线单测）。
- 校验头：``X-Internal-Token``，与 backend/engine 共用 ``INTERNAL_API_TOKEN``。
- 豁免：/health、/metrics、/docs、/openapi.json、/redoc。
- 未配置 token 时 fail-closed（503），配置了但请求头不匹配 → 401。
"""

from __future__ import annotations

import hmac
import os

from fastapi import Request
from fastapi.responses import JSONResponse

EXEMPT_PREFIXES = (
    "/health",
    "/metrics",
    "/docs",
    "/redoc",
    "/openapi.json",
    # P6：OOB 回调入口必须对外可达（目标侧发起，不带我方内部 token）。
    # 鉴权由 URL 里的不可猜 token + TTL 承担，且只落库回连内容、不返回任何数据。
    "/oob",
)


def auth_enabled() -> bool:
    return os.getenv("AI_REQUIRE_INTERNAL_TOKEN", "0") == "1"


def _is_exempt(path: str) -> bool:
    return any(path == p or path.startswith(p + "/") for p in EXEMPT_PREFIXES)


async def internal_token_middleware(request: Request, call_next):
    if not auth_enabled():
        return await call_next(request)
    path = request.url.path
    if _is_exempt(path):
        return await call_next(request)

    expected = os.getenv("INTERNAL_API_TOKEN", "")
    if not expected:
        return JSONResponse(
            {"detail": "INTERNAL_TOKEN_NOT_CONFIGURED"}, status_code=503
        )
    got = request.headers.get("x-internal-token", "")
    if not hmac.compare_digest(got.encode(), expected.encode()):
        return JSONResponse({"detail": "unauthorized"}, status_code=401)
    return await call_next(request)
