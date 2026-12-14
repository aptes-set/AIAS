"""B1 公司主体的 HTTP 面 —— 对齐 ARTEX 的 company 端点。

八条路由，全部**真的穿过** :class:`app.company.service.CompanyService`（不是 import
一下给门禁看）：

    GET    /api/v1/companies                     公司列表（含范围 + 资产数）
    POST   /api/v1/companies                     建公司 + 首批范围（原子）
    POST   /api/v1/companies/reattribute         全量重算 scope 来源的归属
    GET    /api/v1/companies/{id}                公司详情（含范围 + 坏数据告警）
    DELETE /api/v1/companies/{id}?delete_assets= 删公司（资产跟删 or 脱钩）
    GET    /api/v1/companies/{id}/scope          只读范围
    POST   /api/v1/companies/{id}/scope          追加范围（重复算 skipped）
    PUT    /api/v1/companies/{id}/scope          替换范围（有非法项整批拒绝）

**依赖注入**照 ``app/routers/assets.py`` / ``archive_api.py`` 的写法：模块级
``get_service()`` 惰性单例（``AIAS_DB_PATH`` 指定库，缺省 ``:memory:``），
``set_service(svc)`` 给测试注入内存库——测试要能连续造十几个互不干扰的库，
所以单例必须可替换，而且替换动作必须显式（``set_service(None)`` 即重置）。

**路由顺序有个坑**：``/api/v1/companies/reattribute`` 必须声明在
``/api/v1/companies/{company_id}`` **之前**。Starlette 按声明顺序匹配，先把
``reattribute`` 抢走，后面那条 ``{company_id}`` 才不会把它当成整型去转换
（否则 ``POST /reattribute`` 会被 422 "value is not a valid integer" 拦掉，
错误信息还指向公司 id，查起来很浪费时间）。

**错误形状**统一成 ``detail={"code": ..., "message": ...}``：程序按 ``code`` 分支，
人看 ``message``。四个码——``company_not_found`` / ``company_name_conflict`` /
``invalid_scope`` / ``invalid_company``——够前端把每种情况翻译成人话。
"""

from __future__ import annotations

import logging
import os
import threading
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.company.models import ScopeInput
from app.company.scope import ScopeError
from app.company.service import CompanyService
from app.company.store import CompanyError, CompanyNameConflict, CompanyNotFound, CompanyStore
from app.db.conn import open_db

router = APIRouter(tags=["Companies"])
logger = logging.getLogger(__name__)

#: 库路径环境变量。与 ``app.db.conn.DEFAULT_DB_ENV`` 同名同义，不 import 常量是为了
#: 让"这个 router 依赖哪几个模块"一眼能数清（router → service/store/db.conn）。
DB_ENV = "AIAS_DB_PATH"

_LOCK = threading.RLock()
_SERVICE: CompanyService | None = None


# --------------------------------------------------------------------- 依赖注入


def _default_service() -> CompanyService:
    """按环境变量建默认服务；缺省 ``:memory:``（进程内存库，重启即空）。

    缺省用内存库而不是落盘：B1 的子块还没接线时，任何一次误挂载都不该在部署目录里
    悄悄造一个空 ``aias.db``——那会让后面真正的库看起来"已经存在且有数据"。
    生产由 compose 注入 ``AIAS_DB_PATH``。
    """
    path = (os.getenv(DB_ENV) or "").strip() or ":memory:"
    return CompanyService(CompanyStore(open_db(path)))


def get_service() -> CompanyService:
    """当前服务（惰性建）。同时作为 FastAPI 依赖使用。"""
    global _SERVICE
    with _LOCK:
        if _SERVICE is None:
            try:
                _SERVICE = _default_service()
            except Exception as exc:  # noqa: BLE001 - 库打不开是依赖不可用，不是 500
                logger.exception("company service unavailable")
                raise HTTPException(
                    status_code=503,
                    detail={"code": "company_unavailable",
                            "message": f"公司服务不可用：{exc}"}) from exc
        return _SERVICE


def set_service(service: CompanyService | None) -> CompanyService | None:
    """注入/重置服务（测试与灰度用；传 ``None`` 等于重置）。"""
    global _SERVICE
    with _LOCK:
        _SERVICE = service
        return _SERVICE


def reset_service() -> None:
    """丢弃当前服务（下一个请求重新惰性建）。"""
    set_service(None)


# --------------------------------------------------------------------- 错误映射


def _http_error(exc: Exception) -> HTTPException:
    """领域异常 → HTTP。顺序重要：子类先判，否则 ``CompanyError`` 会吞掉 404/409。"""
    if isinstance(exc, CompanyNotFound):
        return HTTPException(status_code=404,
                             detail={"code": "company_not_found", "message": str(exc)})
    if isinstance(exc, CompanyNameConflict):
        return HTTPException(status_code=409,
                             detail={"code": "company_name_conflict", "message": str(exc)})
    if isinstance(exc, ScopeError):
        return HTTPException(status_code=400,
                             detail={"code": "invalid_scope", "message": str(exc)})
    if isinstance(exc, CompanyError):
        return HTTPException(status_code=400,
                             detail={"code": "invalid_company", "message": str(exc)})
    return HTTPException(status_code=500,
                         detail={"code": "company_internal", "message": str(exc)})


# --------------------------------------------------------------------- 请求模型


class ScopeInputIn(BaseModel):
    """一条范围输入。``kind`` 留空即自动判定（域名/IP/CIDR/ICP/关键词）。"""

    kind: str = Field("", description="domain/ip/cidr/icp/keyword；留空自动判定")
    value: str = Field("", description="域名 / IP / CIDR / 备案号 / 关键词")
    reason: str = Field("", description="这条规则的来源说明（可选）")

    def to_input(self) -> ScopeInput:
        return ScopeInput(kind=self.kind, value=self.value, reason=self.reason)


class CompanyCreateIn(BaseModel):
    """建公司入参。``scope`` 与 ``inputs`` 等价，两个都给就按顺序拼起来。"""

    name: str = Field(..., description="公司名（归一化后唯一：小写 + 折叠空白）")
    logo: str = Field("", description="logo URL 或 data URI，可为空")
    scope: list[ScopeInputIn] = Field(default_factory=list,
                                      description="首批范围规则（单次最多 200 条）")
    inputs: list[ScopeInputIn] = Field(default_factory=list,
                                       description="``scope`` 的别名（兼容两种老调用）")
    reason: str = Field("", description="整批范围的来源说明")

    def merged_inputs(self) -> list[ScopeInput]:
        return [item.to_input() for item in [*self.scope, *self.inputs]]


class ScopeWriteIn(BaseModel):
    """POST（追加）/ PUT（替换）范围规则的入参。"""

    inputs: list[ScopeInputIn] = Field(default_factory=list,
                                       description="范围规则（单次最多 200 条）")
    reason: str = Field("", description="整批范围的来源说明")

    def to_inputs(self) -> list[ScopeInput]:
        return [item.to_input() for item in self.inputs]


# --------------------------------------------------------------------- 路由


@router.get("/api/v1/companies", summary="公司列表（含范围与资产数）")
def list_companies(service: CompanyService = Depends(get_service)) -> dict[str, Any]:
    try:
        items = service.list()
    except Exception as exc:  # noqa: BLE001
        raise _http_error(exc) from exc
    return {"companies": items, "count": len(items)}


@router.post("/api/v1/companies", status_code=201, summary="建公司 + 首批范围（原子）")
def create_company(body: CompanyCreateIn,
                   service: CompanyService = Depends(get_service)) -> dict[str, Any]:
    try:
        return service.create(body.name, logo=body.logo,
                              inputs=body.merged_inputs(), reason=body.reason)
    except (CompanyError, ScopeError) as exc:
        raise _http_error(exc) from exc


@router.post("/api/v1/companies/reattribute", summary="全量重算 scope 来源的归属")
def reattribute(service: CompanyService = Depends(get_service)) -> dict[str, Any]:
    try:
        return service.reattribute()
    except (CompanyError, ScopeError) as exc:
        raise _http_error(exc) from exc


@router.get("/api/v1/companies/{company_id}", summary="公司详情（含范围）")
def get_company(company_id: int,
                service: CompanyService = Depends(get_service)) -> dict[str, Any]:
    try:
        return service.get(company_id)
    except (CompanyError, ScopeError) as exc:
        raise _http_error(exc) from exc


@router.delete("/api/v1/companies/{company_id}", summary="删公司（资产跟删或脱钩）")
def delete_company(
    company_id: int,
    delete_assets: bool = Query(False, description="true = 连名下资产一起删；"
                                                  "false = 资产保留、company_id 置空"),
    service: CompanyService = Depends(get_service),
) -> dict[str, Any]:
    try:
        return service.delete(company_id, delete_assets=delete_assets)
    except (CompanyError, ScopeError) as exc:
        raise _http_error(exc) from exc


@router.get("/api/v1/companies/{company_id}/scope", summary="读公司范围规则")
def get_scope(company_id: int,
              service: CompanyService = Depends(get_service)) -> dict[str, Any]:
    try:
        detail = service.get(company_id)
    except (CompanyError, ScopeError) as exc:
        raise _http_error(exc) from exc
    return {
        "company_id": int(company_id),
        "scope": detail["scope"],
        "count": len(detail["scope"]),
        "warning": detail.get("warning"),
    }


@router.post("/api/v1/companies/{company_id}/scope", summary="追加范围规则")
def add_scope(company_id: int, body: ScopeWriteIn,
              service: CompanyService = Depends(get_service)) -> dict[str, Any]:
    try:
        return service.add_scope(company_id, body.to_inputs(), body.reason)
    except (CompanyError, ScopeError) as exc:
        raise _http_error(exc) from exc


@router.put("/api/v1/companies/{company_id}/scope", summary="替换全部范围规则")
def update_scope(company_id: int, body: ScopeWriteIn,
                 service: CompanyService = Depends(get_service)) -> dict[str, Any]:
    try:
        return service.update_scope(company_id, body.to_inputs(), body.reason)
    except (CompanyError, ScopeError) as exc:
        raise _http_error(exc) from exc


__all__ = [
    "DB_ENV",
    "CompanyCreateIn",
    "ScopeInputIn",
    "ScopeWriteIn",
    "get_service",
    "reset_service",
    "router",
    "set_service",
]
