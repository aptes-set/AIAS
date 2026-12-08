"""P6 OOB HTTP 端点。

两类路径：

1) **公开回调入口** ``/oob/http/{token}``（不走内部 token 鉴权）
   - 鉴权就是 URL 里的 token 本身（不可猜、可过期、可跨任务隔离）；
   - 只返回 ``{"ok": true}``，任何回连内容都只落库、不参与逻辑（正文当数据，不当指令）；
   - token 不存在/过期 → 404，方便"TTL 过期查不到"这种负向验收。

2) **内部查询/分配 API** ``/api/internal/v1/oob/**``（走 X-Internal-Token 中间件）
   - ``POST /tokens``：给任务分配 token + 注入模板；
   - ``GET /callbacks``：按 task_id + token 查回连；token 属于别的任务 → 403；
   - ``GET /health``：服务与 DNS 监听状态。
"""
from __future__ import annotations

import logging
import os
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.oob.store import OobStore, get_store
from app.oob.templates import base_url, domain, public_base_url, templates

logger = logging.getLogger(__name__)

router = APIRouter(tags=["oob"])

MAX_UPLOAD_ACCEPT = 64 * 1024
_STORE_OVERRIDE: OobStore | None = None


def set_router_store(store: OobStore | None) -> None:
    """测试注入。"""
    global _STORE_OVERRIDE
    _STORE_OVERRIDE = store


def _store() -> OobStore:
    return _STORE_OVERRIDE or get_store()


def _base_url() -> str:
    return base_url()


def _public_base_url() -> str:
    return public_base_url()


def _domain() -> str:
    return domain()


# --------------------------------------------------------------------- 公开入口
async def _read_body_limited(request: Request) -> str:
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        if not chunk:
            continue
        chunks.append(chunk)
        total += len(chunk)
        if total >= MAX_UPLOAD_ACCEPT:
            break
    raw = b"".join(chunks)[:MAX_UPLOAD_ACCEPT]
    return raw.decode("utf-8", errors="replace")


async def _handle_callback(request: Request, token: str, rest: str = "") -> Response:
    info = await _store().get_token(token)
    if info is None:
        return JSONResponse({"ok": False, "error": "unknown_or_expired_token"}, status_code=404)
    body = await _read_body_limited(request)
    record = {
        "protocol": "http",
        "method": request.method,
        "path": request.url.path,
        "suffix": rest,
        "query": request.url.query,
        "headers": {k.lower(): v for k, v in request.headers.items()},
        "body": body,
        "source_ip": request.client.host if request.client else "",
    }
    try:
        await _store().add_callback(token, record)
    except Exception:  # noqa: BLE001 记录失败不影响回包（攻击方已回连，不能 500）
        logger.exception("OOB http: record failed token=%s", token)
    return JSONResponse({"ok": True})


_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"]


@router.api_route("/oob/http/{token}", methods=_METHODS)
async def oob_http(request: Request, token: str) -> Response:
    return await _handle_callback(request, token)


@router.api_route("/oob/http/{token}/{rest:path}", methods=_METHODS)
async def oob_http_path(request: Request, token: str, rest: str) -> Response:
    return await _handle_callback(request, token, rest)


# --------------------------------------------------------------------- 内部 API
class TokenCreate(BaseModel):
    task_id: str = Field(..., max_length=64)
    kind: str = Field(default="http", pattern="^(http|dns|both)$")
    ttl: int | None = Field(default=None, ge=30, le=86400)
    note: str = ""


@router.post("/api/internal/v1/oob/tokens")
async def create_token(body: TokenCreate) -> dict[str, Any]:
    record = await _store().create_token(body.task_id, kind=body.kind,
                                         ttl=body.ttl, note=body.note)
    return {
        "ok": True,
        "token": record["token"],
        "task_id": record["task_id"],
        "kind": record["kind"],
        "expires_at": record["expires_at"],
        "ttl": record["ttl"],
        "templates": templates(record["token"]),
    }


@router.get("/api/internal/v1/oob/tokens")
async def list_tokens(task_id: str = Query(..., max_length=64)) -> dict[str, Any]:
    items = await _store().tokens_for_task(task_id)
    return {"ok": True, "task_id": task_id, "tokens": items, "count": len(items)}


@router.get("/api/internal/v1/oob/callbacks")
async def list_callbacks(task_id: str = Query(..., max_length=64),
                         token: str = Query(..., max_length=64),
                         limit: int = Query(default=100, ge=1, le=500)) -> dict[str, Any]:
    info = await _store().get_token(token)
    if info is None:
        raise HTTPException(status_code=404, detail="TOKEN_NOT_FOUND_OR_EXPIRED")
    if str(info.get("task_id") or "") != str(task_id):
        raise HTTPException(status_code=403, detail="CROSS_TASK_FORBIDDEN")
    items = await _store().list_callbacks(token, limit=limit)
    return {
        "ok": True,
        "token": token,
        "task_id": task_id,
        "count": len(items),
        "callbacks": items,
        "templates": templates(token),
    }


@router.get("/api/internal/v1/oob/health")
async def oob_health() -> dict[str, Any]:
    from app.oob.dns_server import _server as dns_state

    store_health = await _store().health()
    return {
        "ok": True,
        "store": store_health,
        "dns_listening": dns_state is not None,
        "base_url": _base_url(),
        "public_url": _public_base_url(),
        "domain": _domain(),
    }
