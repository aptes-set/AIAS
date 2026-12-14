"""S5.5-02 · 资产查询与补全 API —— ``asset_dsl`` / ``enrich`` 的 HTTP 面。

三条端点就是三处**真调用点**（不是 import 一下给门禁看）：

* ``GET /assets?q=<DSL>`` —— DSL 文本交给 :func:`app.runtime.asset_service.query_assets`，
  内部走 ``asset_dsl.parse`` → ``to_where`` → 在 ``AssetGraph`` 上逐叶子求值 → 分页。
  非法 DSL（语法错 / 未知字段 / 危险输入 / scope 非法）返回 **400 且带原因**
  （``detail`` 里有 ``code`` / ``message`` / ``pos`` / ``field``），合法查询的
  ``where`` / ``params`` 原样回给调用方，SQL 与参数都可审计。
* ``POST /assets`` —— ``upsert_and_enrich``：先真 upsert（写图），再真 ``enrich_asset``
  （DNS + HTTP 探测 + favicon + 技术栈回写）。
* ``POST /assets/{asset_id}/enrich`` —— 对已有资产再观测一遍并按 id 补全。

路由同时挂 ``/assets`` 与 ``/api/v1/assets`` 两套前缀：前者是面板/脚本的短路径，
后者与 ``app/routers`` 里其余平台的 ``/api/v1`` 约定一致。``app/main.py`` 只负责
``include_router(assets.router)``，注册细节不问本文件以外的地方。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.runtime import asset_dsl, asset_service
from app.runtime.asset_graph import AssetGraphError, AssetValidationError

__all__ = ["router", "core", "AssetUpsertRequest", "EnrichRequest"]

#: 查询/补全两条链路共用的核心路由（下面被两个前缀分别挂一次）。
core = APIRouter(tags=["Assets"])


# --------------------------------------------------------------------- 请求模型
class AssetUpsertRequest(BaseModel):
    """``POST /assets`` 的入参：一条观测，写图后立刻补全。"""

    type: str = Field(default="http_service", description="root_domain/ip/subdomain/app/"
                                                          "http_service/other_service/endpoint")
    url: str = ""
    method: str = ""
    domain: str = ""
    ip: str = ""
    app_name: str = ""
    bundle_id: str = ""
    port: int | None = None
    service_name: str = ""
    record_type: str = ""
    record_value: list[str] = Field(default_factory=list)
    technologies: list[str] = Field(default_factory=list)
    page_title: str = ""
    status_code: int | None = None
    params: list[dict[str, Any]] = Field(default_factory=list)
    bound_domains: list[str] = Field(default_factory=list)
    task_id: int | None = None
    enrich: bool = True
    enable_c_segment: bool = False


class EnrichRequest(BaseModel):
    """``POST /assets/{asset_id}/enrich`` 的可选入参（默认全走服务层注入的默认值）。"""

    enable_c_segment: bool = False
    task_id: int | None = None


# --------------------------------------------------------------------- 错误映射
def _bad_dsl(exc: asset_dsl.DslError) -> HTTPException:
    """DSL 错误 → 400，``detail`` 保留 ``as_dict()`` 的结构化原因。"""
    detail = {"error": "invalid_dsl"}
    detail.update(exc.as_dict())
    return HTTPException(status_code=400, detail=detail)


# --------------------------------------------------------------------- 查询
@core.get("/assets")
def query_assets(
    q: str = Query(..., min_length=1, description="资产查询 DSL，例如 title ~ admin and port = 443"),
    page: int = Query(1, ge=1, description="页码，从 1 开始"),
    page_size: int = Query(asset_service.DEFAULT_PAGE_SIZE, ge=1,
                           le=asset_service.MAX_PAGE_SIZE, description="每页条数"),
    task_id: int | None = Query(None, ge=1, description="只看该 task 的资产（真 scope 编译）"),
    root_domain: str | None = Query(None, description="按归属域过滤（scope.root_domains）"),
    type: str | None = Query(None, description="资产类型，逗号分隔：http_service,endpoint"),
) -> dict[str, Any]:
    """按 DSL 查询资产图，返回命中子集（分页）+ 编译后的 WHERE 与参数。"""
    scope: dict[str, Any] = {}
    if task_id is not None:
        scope["task_ids"] = [int(task_id)]
    if root_domain:
        scope["root_domains"] = [root_domain]
    types = [item.strip() for item in (type or "").split(",") if item.strip()] or None
    try:
        return asset_service.query_assets(
            q, page=page, page_size=page_size, scope=scope or None, types=types)
    except asset_dsl.DslError as exc:
        raise _bad_dsl(exc) from exc


# --------------------------------------------------------------------- 补全
@core.post("/assets")
def upsert_asset(payload: AssetUpsertRequest) -> dict[str, Any]:
    """写一条资产并立刻补全（``upsert_and_enrich`` 的 HTTP 入口）。"""
    try:
        return asset_service.upsert_and_enrich(
            asset_type=payload.type, url=payload.url, method=payload.method,
            domain=payload.domain, ip=payload.ip, app_name=payload.app_name,
            bundle_id=payload.bundle_id, port=payload.port,
            service_name=payload.service_name, record_type=payload.record_type,
            record_value=payload.record_value, technologies=payload.technologies,
            page_title=payload.page_title, status_code=payload.status_code,
            params=payload.params, bound_domains=payload.bound_domains,
            task_id=payload.task_id, enrich=payload.enrich,
            enable_c_segment=payload.enable_c_segment,
        )
    except asset_dsl.DslError as exc:
        raise _bad_dsl(exc) from exc
    except (AssetValidationError, AssetGraphError) as exc:
        raise HTTPException(status_code=422, detail=f"invalid asset: {exc}") from exc


@core.post("/assets/{asset_id}/enrich")
def enrich_asset(asset_id: int,
                 payload: EnrichRequest | None = None) -> dict[str, Any]:
    """对指定资产「再 upsert 一次 + 真补全」，返回补全结果与刷新的资产。"""
    request = payload or EnrichRequest()
    try:
        return asset_service.upsert_and_enrich(
            asset_id=int(asset_id),
            task_id=request.task_id,
            enable_c_segment=request.enable_c_segment,
        )
    except asset_service.AssetNotFoundError as exc:
        raise HTTPException(status_code=404, detail=f"asset not found: {asset_id}") from exc
    except asset_dsl.DslError as exc:
        raise _bad_dsl(exc) from exc


@core.get("/assets/{asset_id}")
def get_asset(asset_id: int) -> dict[str, Any]:
    """按 id 取一条资产（补全前后的对读都靠它）。"""
    target = asset_service.get_asset_graph().get(int(asset_id))
    if target is None:
        raise HTTPException(status_code=404, detail=f"asset not found: {asset_id}")
    return {"code": 200, "asset": target.as_dict()}


#: ``app/main.py`` 挂的就是这一个：``/assets...`` + ``/api/v1/assets...``。
router = APIRouter()
router.include_router(core)
router.include_router(core, prefix="/api/v1")
