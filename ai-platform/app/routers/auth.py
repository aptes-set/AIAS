"""通用人工登录 API（P2-07 Adapter 模式）。

对外契约（Axios/前端用 snake_case）：

- ``GET  /api/v1/auth/adapters``        列表（含 steps 摘要）
- ``POST /api/v1/auth/challenge``       下发 session_token + 首步骤字段 + 验证码
- ``POST /api/v1/auth/submit``          提交当前步骤（支持 step 参数）
- ``POST /api/v1/auth/send-code``       手动点击"发送验证码"（冷却 429）
- ``POST /api/v1/auth/captcha/refresh`` 刷新同一 session 的图形验证码

错误：403 跨任务复用 token / 410 session 过期 / 429 冷却中 / 404 未知 adapter 或 session /
502 上游异常。所有错误 detail 均已脱敏，不含密码。
"""
from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import AliasChoices, BaseModel, ConfigDict, Field

from app.auth import sessions
from app.auth.discover import discover
from app.auth.service import (
    AuthUpstreamError,
    adapters,
    challenge,
    refresh_captcha,
    send_code,
    submit,
)

logger = logging.getLogger("app.auth.router")

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


class _Base(BaseModel):
    # 同时接受 task_id / taskId 两种命名（P2-11 契约对齐）
    model_config = ConfigDict(populate_by_name=True)

    adapter_id: str
    task_id: Any = Field(default=None, validation_alias=AliasChoices("task_id", "taskId"))


class ChallengeRequest(_Base):
    pass


class SessionRequest(_Base):
    session_token: str = Field(default="", validation_alias=AliasChoices("session_token", "sessionToken"))


class AuthValuesRequest(SessionRequest):
    values: dict[str, Any] = Field(default_factory=dict)
    step: str | None = None


class RefreshRequest(SessionRequest):
    pass


class DiscoverRequest(BaseModel):
    """未知登录页的字段识别（识别不了 → needs_browser）。"""

    html: str = ""
    page_text: str = ""
    biometric_markers: list[str] | None = None


def _task(value: Any) -> str:
    return "" if value is None else str(value)


def _http_error(exc: Exception) -> HTTPException:
    """把领域异常映射为 HTTP 状态码；消息已脱敏。"""
    if isinstance(exc, sessions.SessionError):
        headers = {"Retry-After": str(exc.retry_after)} if isinstance(exc, sessions.CooldownActive) else None
        return HTTPException(status_code=exc.status_code, detail=exc.message, headers=headers)
    if isinstance(exc, KeyError):
        return HTTPException(status_code=404, detail=str(exc).strip("'\""))
    if isinstance(exc, AuthUpstreamError):
        return HTTPException(status_code=502, detail=f"上游调用失败: {exc}")
    if isinstance(exc, ValueError):
        return HTTPException(status_code=400, detail=str(exc))
    return HTTPException(status_code=500, detail=f"auth 内部错误: {type(exc).__name__}")


@router.get("/adapters")
async def list_adapters() -> dict[str, Any]:
    return {"code": 200, "data": adapters()}


@router.post("/challenge")
async def create_challenge(request: ChallengeRequest) -> dict[str, Any]:
    try:
        data = await challenge(request.adapter_id, _task(request.task_id))
    except Exception as exc:  # noqa: BLE001 统一映射，避免泄漏堆栈
        raise _http_error(exc) from exc
    return {"code": 200, "message": "ok", "data": data}


@router.post("/send-code")
async def send(request: AuthValuesRequest) -> dict[str, Any]:
    try:
        data = await send_code(
            request.adapter_id,
            request.values,
            task_id=_task(request.task_id),
            session_token=request.session_token,
        )
    except Exception as exc:  # noqa: BLE001
        raise _http_error(exc) from exc
    return {"code": 200, "message": "ok", "data": data}


@router.post("/submit")
async def submit_auth(request: AuthValuesRequest) -> dict[str, Any]:
    try:
        data = await submit(
            request.adapter_id,
            request.values,
            task_id=_task(request.task_id),
            session_token=request.session_token,
            step=request.step,
        )
    except Exception as exc:  # noqa: BLE001
        raise _http_error(exc) from exc
    return {"code": 200, "message": "ok", "data": data}


@router.post("/captcha/refresh")
async def refresh(request: RefreshRequest) -> dict[str, Any]:
    try:
        data = await refresh_captcha(
            request.adapter_id,
            task_id=_task(request.task_id),
            session_token=request.session_token,
        )
    except Exception as exc:  # noqa: BLE001
        raise _http_error(exc) from exc
    return {"code": 200, "message": "ok", "data": data}


@router.post("/discover")
async def discover_fields(request: DiscoverRequest) -> dict[str, Any]:
    """贴一段登录页 HTML，返回字段（中文 label）+ 是否必须切浏览器。"""
    data = discover(
        (request.html or "")[:200_000],
        page_text=(request.page_text or "")[:20_000],
        biometric_markers=request.biometric_markers,
    )
    return {"code": 200, "message": "ok", "data": data}
