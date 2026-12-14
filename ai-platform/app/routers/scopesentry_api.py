"""ScopeSentry 数据源同步 HTTP 面（A9，对等 ARTEX ``sync_scopesentry.go`` 的路由层）。

    GET  /api/v1/sync/scopesentry/status       数据源状态（api key 只回"配没配"）
    POST /api/v1/sync/scopesentry/datasource   保存 url / api_key 并重新探活
    GET  /api/v1/sync/scopesentry/projects     项目列表（分页 + 搜索）
    GET  /api/v1/sync/scopesentry/tasks        任务列表（分页 + 搜索）
    POST /api/v1/sync/scopesentry/sync         按项目/任务维度分页拉资产并真入库

**依赖注入**照 ``app/routers/asset_intercept_api.py`` / ``company_api.py`` 的写法：
模块级 :func:`get_service` 惰性单例，:func:`set_service` 给测试与灰度注入（传
``None`` = 重置，下次惰性重建）。默认 store 走 ``AIAS_SCOPESENTRY_CONFIG`` 或
``data/scopesentry.json``；配置缺失 / 坏文件都按"没配"处理，不让服务起不来。

**错误形状**统一成 ``detail={"code": ..., "message": ...}``：请求本身不合法或数据源
没配 → 400；对端不可达 / 应答不是协议 / 工具报错 → 502。
"""

from __future__ import annotations

import logging
import threading
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.scopesentry import (
    DEFAULT_ASSET_TYPES,
    DEFAULT_PAGE_SIZE,
    MAX_PAGE_SIZE,
    ScopeSentryConfigError,
    ScopeSentryError,
    ScopeSentryRequestError,
    ScopeSentryService,
    SyncRequest,
    build_default_store,
)

router = APIRouter(tags=["scopesentry"])
logger = logging.getLogger(__name__)

PREFIX = "/api/v1/sync/scopesentry"
STATUS_PATH = "/status"
DATASOURCE_PATH = "/datasource"
PROJECTS_PATH = "/projects"
TASKS_PATH = "/tasks"
SYNC_PATH = "/sync"

_LOCK = threading.RLock()
_SERVICE: ScopeSentryService | None = None


# --------------------------------------------------------------------- 依赖注入


def get_service() -> ScopeSentryService:
    """当前 ScopeSentry 服务（惰性单例；默认 JSON store）。"""
    global _SERVICE
    with _LOCK:
        if _SERVICE is None:
            _SERVICE = ScopeSentryService(store=build_default_store())
        return _SERVICE


def set_service(service: ScopeSentryService | None) -> ScopeSentryService | None:
    """注入/重置服务（测试与灰度用；传 ``None`` 等于重置）。"""
    global _SERVICE
    with _LOCK:
        _SERVICE = service
        return _SERVICE


def reset_service() -> None:
    """丢弃当前服务（下一个请求重新惰性建）。"""
    set_service(None)


# --------------------------------------------------------------------- 错误映射


def _http_error(exc: ScopeSentryError) -> HTTPException:
    status_code = 400 if isinstance(
        exc, (ScopeSentryRequestError, ScopeSentryConfigError)) else 502
    return HTTPException(status_code=status_code,
                         detail={"code": getattr(exc, "code", "scopesentry_error"),
                                 "message": str(exc)})


def _raise(exc: Exception) -> None:
    """把任意异常翻成 HTTP 错误（领域异常按 400/502，其余一律 502）。"""
    if isinstance(exc, HTTPException):
        raise exc
    if isinstance(exc, ScopeSentryError):
        raise _http_error(exc) from exc
    raise HTTPException(status_code=502,
                        detail={"code": "scopesentry_error", "message": str(exc)}) from exc


# --------------------------------------------------------------------- 请求模型


class DatasourceIn(BaseModel):
    """数据源保存。空字段 = 保留旧值（与 ARTEX 的 ``syncSSDatasource`` 一致）。"""

    url: str = Field("", description="ScopeSentry MCP 地址（http transport）")
    api_key: str = Field("", description="X-API-Key 明文；只用于保存，不回显")


class SyncIn(BaseModel):
    """``ssSyncReq``：维度 + 目标 + 资产类型 + 是否建公司 + 页长。"""

    dimension: str = Field("project", description="project | task")
    targets: list[str] = Field(default_factory=list, description="项目 id/名 或 任务名")
    asset_types: list[str] = Field(default_factory=list,
                                   description="subdomain | app | service（默认三种都拉）")
    create_company: bool = Field(False, description="项目维度按 get_project.target 建公司")
    page_size: int = Field(0, description=f"分页页长，默认 {DEFAULT_PAGE_SIZE}，上限 {MAX_PAGE_SIZE}")

    def to_request(self) -> SyncRequest:
        asset_types = tuple(item.strip().lower() for item in self.asset_types
                            if str(item).strip()) or DEFAULT_ASSET_TYPES
        return SyncRequest(
            dimension=(self.dimension or "project").strip().lower(),
            targets=tuple(self.targets or ()),
            asset_types=asset_types,
            create_company=bool(self.create_company),
            page_size=int(self.page_size or 0),
        )


# --------------------------------------------------------------------- 路由


@router.get(PREFIX + STATUS_PATH, summary="ScopeSentry 数据源状态")
async def scopesentry_status() -> dict[str, Any]:
    return await get_service().status()


@router.post(PREFIX + DATASOURCE_PATH, summary="保存 ScopeSentry 数据源并重新探活")
async def scopesentry_datasource(body: DatasourceIn | None = None) -> dict[str, Any]:
    payload = body or DatasourceIn()
    try:
        return await get_service().configure(payload.url, payload.api_key)
    except Exception as exc:  # noqa: BLE001 - 统一翻 HTTP 错误
        _raise(exc)
        raise  # pragma: no cover - _raise 必抛


@router.get(PREFIX + PROJECTS_PATH, summary="ScopeSentry 项目列表")
async def scopesentry_projects(
    page: int = Query(1, ge=1, description="pageIndex，从 1 开始"),
    size: int = Query(50, ge=1, le=MAX_PAGE_SIZE, description="pageSize"),
    search: str = Query("", description="按项目名搜索"),
) -> dict[str, Any]:
    try:
        return await get_service().projects(page=page, size=size, search=search)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
        raise  # pragma: no cover


@router.get(PREFIX + TASKS_PATH, summary="ScopeSentry 任务列表")
async def scopesentry_tasks(
    page: int = Query(1, ge=1, description="pageIndex，从 1 开始"),
    size: int = Query(50, ge=1, le=MAX_PAGE_SIZE, description="pageSize"),
    search: str = Query("", description="按任务名搜索"),
) -> dict[str, Any]:
    try:
        return await get_service().tasks(page=page, size=size, search=search)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
        raise  # pragma: no cover


@router.post(PREFIX + SYNC_PATH, summary="按项目/任务维度同步资产入库")
async def scopesentry_sync(body: SyncIn | None = None) -> dict[str, Any]:
    request = (body or SyncIn()).to_request()
    try:
        return await get_service().sync(request)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
        raise  # pragma: no cover


__all__ = [
    "DATASOURCE_PATH",
    "DatasourceIn",
    "PREFIX",
    "PROJECTS_PATH",
    "STATUS_PATH",
    "SYNC_PATH",
    "SyncIn",
    "TASKS_PATH",
    "get_service",
    "reset_service",
    "router",
    "set_service",
]
