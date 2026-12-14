"""auth_session 的内部 HTTP 面（B1）：建 / 列 / 取 / 吊销 / 按 label 吊销 / 清理。

**这些端点给谁用**：``app/agent/executor.py`` 的 ``session_create`` /
``session_switch`` 与 ``app/runtime/pivot.py`` 都要"落库/取回登录态"。它们走
``app.auth.session_client``（HTTP 到 backend）；本模块是**同协议的本地实现**，
两者路径形状一致，方便在 backend 不可用或单机部署时切过来：

    POST /api/v1/internal/tasks/{task_id}/sessions                 建/换会话
    GET  /api/v1/internal/tasks/{task_id}/sessions                 元信息列表
    POST /api/v1/internal/tasks/{task_id}/sessions/revoke-by-label 按 label 批量吊销
    GET  /api/v1/internal/tasks/{task_id}/sessions/{session_id}    取会话明文
    POST /api/v1/internal/tasks/{task_id}/sessions/{session_id}/revoke
    POST /api/v1/internal/auth-sessions/purge                      清理过期/吊销

**响应信封与 backend 的 ``Result`` 对齐**：``{"code": 200, "message": "success",
"data": ...}``。理由：executor 已经在读 ``body["data"]``，本地端点换个形状只会
多一套解析分支。错误一律 ``HTTPException(detail={"code", "message"})``：``code``
给程序分支，``message`` 给人看，与 ``app/routers/assets.py`` / ``retest_api.py``
同一写法。

**依赖注入**：``get_service()`` 惰性建（``AIAS_DB_PATH`` 的 sqlite + 环境里的
主密钥），``set_service()`` 换掉实例（测试/灰度），``reset_service()`` 丢弃。
键缺失时**不在导入期炸**，而是在请求里抛 :class:`SessionKeyError` → 503：
导入期炸会让整个 FastAPI 起不来，一个配置问题不该拖垮全部端点。
"""

from __future__ import annotations

import logging
import os
import threading
from typing import Any

from fastapi import APIRouter, Header, HTTPException
from pydantic import AliasChoices, BaseModel, Field

from app import db
from app.auth.sessions import SessionError
from app.auth.session_vault import (
    DEFAULT_GRACE_HOURS,
    AuthSessionVault,
    SessionCipherError,
    SessionConflict,
    SessionInvalid,
    SessionKeyError,
    SessionNotFound,
    SessionUnauthorized,
    SessionVaultError,
)
from app.db.conn import DEFAULT_DB_ENV

__all__ = [
    "PurgeIn",
    "RevokeByLabelIn",
    "SessionCreateIn",
    "get_service",
    "reset_service",
    "router",
    "set_service",
]

router = APIRouter()

logger = logging.getLogger(__name__)

#: 业务异常 → (错误码, HTTP 状态码)。错误码是稳定的程序契约，文案可以改。
_ERROR_MAP: tuple[tuple[type[BaseException], tuple[str, int]], ...] = (
    (SessionNotFound, ("SESSION_NOT_FOUND", 404)),
    (SessionUnauthorized, ("UNAUTHORIZED", 401)),
    (SessionInvalid, ("PARAM_ERROR", 400)),
    (SessionConflict, ("SESSION_CONFLICT", 409)),
    (SessionCipherError, ("SESSION_CIPHER_ERROR", 500)),
    (SessionVaultError, ("SESSION_VAULT_ERROR", 500)),
)

_SERVICE: AuthSessionVault | None = None
_LOCK = threading.RLock()


# --------------------------------------------------------------------- 依赖注入


def _default_service() -> AuthSessionVault:
    """按环境变量建默认保险箱。

    库路径取 ``AIAS_DB_PATH``（``app.db.conn`` 的约定）；没配就是进程内内存库
    ——单测与"先跑起来"的场景够用，生产由 compose 注入真实路径。
    主密钥缺失时这里抛 :class:`SessionKeyError`，请求层回 503。
    """
    conn = db.open_db(os.getenv(DEFAULT_DB_ENV) or None)
    return AuthSessionVault(conn)


def get_service() -> AuthSessionVault:
    """取当前保险箱（惰性建；同一个进程共用一个实例/一条连接）。"""
    global _SERVICE
    with _LOCK:
        if _SERVICE is None:
            _SERVICE = _default_service()
        return _SERVICE


def set_service(service: AuthSessionVault | None) -> AuthSessionVault:
    """注入保险箱（``None`` = 下次请求按环境变量重建）。"""
    global _SERVICE
    with _LOCK:
        _SERVICE = service if service is not None else _default_service()
        return _SERVICE


def reset_service() -> None:
    """丢弃当前实例（测试夹具用；下个请求重新惰性建）。"""
    global _SERVICE
    with _LOCK:
        _SERVICE = None


def _fail(exc: BaseException) -> HTTPException:
    """业务异常 → ``HTTPException``（``detail`` 带 ``code`` + ``message``）。"""
    if isinstance(exc, SessionKeyError):
        return HTTPException(
            status_code=503,
            detail={
                "code": "SESSION_KEY_MISSING",
                "message": f"会话加密密钥不可用：{exc}",
            },
        )
    for exc_type, (code, status) in _ERROR_MAP:
        if isinstance(exc, exc_type):
            return HTTPException(
                status_code=status,
                detail={"code": code, "message": str(exc)},
            )
    return HTTPException(
        status_code=500,
        detail={"code": "SESSION_VAULT_ERROR", "message": f"{type(exc).__name__}: {exc}"},
    )


def _ok(data: Any) -> dict[str, Any]:
    """backend ``Result`` 同形信封。"""
    return {"code": 200, "message": "success", "data": data}


def _require_user(user_id: int, action: str) -> int:
    """身份由服务端/调用方显式给出；没有就不写不列（fail-closed）。"""
    uid = int(user_id or 0)
    if uid <= 0:
        raise SessionUnauthorized(f"{action}需要可信的 X-User-Id（当前未提供）")
    return uid


# --------------------------------------------------------------------- 请求模型


class SessionCreateIn(BaseModel):
    """``POST .../sessions`` 的入参。

    同时接受 camelCase（executor/backend 线上格式）与 snake_case：
    JSON 里写 ``roleTag`` 或 ``role_tag`` 都行，``ttlSeconds`` 支持
    ``3600`` / ``"6h"`` / ``"7d"``。
    """

    model_config = {"populate_by_name": True}

    label: str = Field("", description="会话标签，同一 task 内唯一（必填）")
    role_tag: str = Field(
        "anonymous", validation_alias=AliasChoices("roleTag", "role_tag"),
        description="角色标签：anonymous/user/admin...（只作标注）",
    )
    cookies: dict[str, Any] = Field(default_factory=dict, description="明文 cookie（只入参，不落库）")
    headers: dict[str, Any] = Field(default_factory=dict, description="明文请求头（只入参，不落库）")
    ttl_seconds: int | str | None = Field(
        None, validation_alias=AliasChoices("ttlSeconds", "ttl_seconds"),
        description="TTL：秒数或 '6h'/'30m'/'7d'；留空取 3600，夹在 [30, 30d]",
    )
    session_id: str = Field(
        "", validation_alias=AliasChoices("sessionId", "session_id"),
        description="业务 sessionId；给了就按 executor 规则派生主键（跨进程可复算）",
    )
    source_evidence_id: str = Field(
        "", validation_alias=AliasChoices("sourceEvidenceId", "source_evidence_id"),
        description="这条登录态来自哪条证据（审计用，可为空）",
    )
    id: str = Field("", description="可选主键（UUID）；不合法/留空则按 (task,sessionId) 派生")


class PurgeIn(BaseModel):
    """``POST /api/v1/internal/auth-sessions/purge`` 的入参。"""

    model_config = {"populate_by_name": True}

    grace_hours: float = Field(
        DEFAULT_GRACE_HOURS, validation_alias=AliasChoices("graceHours", "grace_hours"),
        ge=0, description="宽限期（小时）：过期/吊销早于 now-grace 的行才物理删除",
    )


class RevokeByLabelIn(BaseModel):
    """``POST .../sessions/revoke-by-label`` 的入参（body 或查询串二者其一）。"""

    model_config = {"populate_by_name": True}

    label: str = Field("", description="要吊销的会话标签（必填）")


# --------------------------------------------------------------------- 路由


@router.post("/api/v1/internal/tasks/{task_id}/sessions", tags=["auth-session"])
def create_session(
    task_id: str,
    payload: SessionCreateIn,
    user_id: int = Header(0, alias="X-User-Id"),
) -> dict[str, Any]:
    """建/换会话：明文只在这里进内存，库里只写 ``*_enc``。

    同一 ``(task_id, label)`` 已存在时**覆盖**（``replaced=True``），主键不变。
    返回体是元信息视图，**不回显 cookies/headers**。
    """
    try:
        uid = _require_user(user_id, "写入会话")
        body: dict[str, Any] = {
            "label": payload.label,
            "roleTag": payload.role_tag,
            "cookies": payload.cookies,
            "headers": payload.headers,
            "sourceEvidenceId": payload.source_evidence_id,
        }
        if payload.ttl_seconds is not None:
            body["ttlSeconds"] = payload.ttl_seconds
        if payload.id:
            body["id"] = payload.id
        if payload.session_id:
            body["sessionId"] = payload.session_id
        service = get_service()
        return _ok(service.create(task_id, uid, body))
    except (SessionKeyError, SessionError) as exc:
        raise _fail(exc) from exc


@router.get("/api/v1/internal/tasks/{task_id}/sessions", tags=["auth-session"])
def list_sessions(
    task_id: str,
    user_id: int = Header(0, alias="X-User-Id"),
) -> dict[str, Any]:
    """列本任务本用户的会话元信息（只有计数/名字，没有值）。"""
    try:
        uid = _require_user(user_id, "列出会话")
        service = get_service()
        rows = service.list(task_id, uid)
        return _ok({"sessions": rows, "count": len(rows)})
    except (SessionKeyError, SessionError) as exc:
        raise _fail(exc) from exc


@router.post("/api/v1/internal/tasks/{task_id}/sessions/revoke-by-label", tags=["auth-session"])
def revoke_sessions_by_label(
    task_id: str,
    payload: RevokeByLabelIn | None = None,
    label: str = "",
    user_id: int = Header(0, alias="X-User-Id"),
) -> dict[str, Any]:
    """按 label 批量吊销（``login-handoff close?revoke=true`` 用）。

    label 既可从 body（``{"label": "alice"}``）也可从查询串给：body 优先，
    因为调用方多是"POST 一个对象"；查询串留给 ``curl -X POST`` 图省事的场景。
    """
    try:
        uid = _require_user(user_id, "吊销会话")
        target = (payload.label if payload is not None else "") or label
        service = get_service()
        rows = service.revoke_by_label(task_id, uid, target)
        return _ok({"sessions": rows, "count": len(rows), "revoked": True})
    except (SessionKeyError, SessionError) as exc:
        raise _fail(exc) from exc


@router.get("/api/v1/internal/tasks/{task_id}/sessions/{session_id}", tags=["auth-session"])
def get_session(
    task_id: str,
    session_id: str,
    user_id: int = Header(0, alias="X-User-Id"),
) -> dict[str, Any]:
    """取会话明文（cookies/headers）。不存在/跨 task/吊销/过期 → 404。"""
    try:
        service = get_service()
        return _ok(service.get_decrypted(task_id, session_id))
    except (SessionKeyError, SessionError) as exc:
        raise _fail(exc) from exc


@router.post(
    "/api/v1/internal/tasks/{task_id}/sessions/{session_id}/revoke",
    tags=["auth-session"],
)
def revoke_session(
    task_id: str,
    session_id: str,
    user_id: int = Header(0, alias="X-User-Id"),
) -> dict[str, Any]:
    """吊销一条会话（幂等）。归属不符 → 404（不泄漏"存在但不属于你"）。"""
    try:
        uid = _require_user(user_id, "吊销会话")
        service = get_service()
        return _ok(service.revoke(task_id, uid, session_id))
    except (SessionKeyError, SessionError) as exc:
        raise _fail(exc) from exc


@router.post("/api/v1/internal/auth-sessions/purge", tags=["auth-session"])
def purge_sessions(payload: PurgeIn | None = None) -> dict[str, Any]:
    """清理过期/已吊销且超过宽限期的行，返回删除行数。

    不要求 ``X-User-Id``：这是全表维护动作（与 backend ``purgeExpired`` 同义），
    鉴权由 ``app/internal_auth.py`` 的内部 token 中间件承担。
    """
    body = payload or PurgeIn()
    try:
        service = get_service()
        removed = service.purge_expired(body.grace_hours)
        return _ok({"removed": removed, "grace_hours": body.grace_hours})
    except (SessionKeyError, SessionError) as exc:
        raise _fail(exc) from exc
