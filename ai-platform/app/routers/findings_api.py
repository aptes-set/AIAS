"""``/api/v1/exploration/findings`` 的 HTTP 面：16 条路由，全部实打实穿过 store/service。

对齐 ARTEX ``server.go`` 的 13 条（``findings`` / ``groups`` / ``asset-tree`` /
``stats`` / ``export`` / ``{id}`` / ``lineage`` / ``deepen`` / ``retests`` /
``retests/active`` / ``PATCH`` / ``DELETE``）+ 3 条证据绑定
（``GET/POST /{id}/traffic``、``DELETE /{id}/traffic/{binding_id}``）。

**路由顺序是有语义的**：``/groups``、``/stats``、``/retests/active``、``/export``、
``/asset-tree`` 必须注册在 ``/{finding_id}`` 之前。FastAPI 按注册顺序匹配，
``/{finding_id}`` 是个 int 路径参数——虽然 ``/stats`` 传不进去会 422，但把静态段
放在参数段前面是唯一稳的写法（换成 ``str`` 类型就直接吃掉，而且这种 bug 只会在
某个用户搜到「stats」这个词时炸）。

错误形状统一成 ``{"detail": {"code": ..., "message": ...}}``：
调用方按 ``code`` 分支（重试 / 刷新 / 改参数），不必解析中文文案。
映射表：

===============  ==========================================
业务码             HTTP
===============  ==========================================
``*_not_found``    404
``duplicate_active`` / ``illegal_transition`` 409
``invalid_*`` / ``verdict_invalid`` / ``*_required`` 400
===============  ==========================================

连接来自 ``app.db.open_db``（默认 ``:memory:``，``AIAS_DB_PATH`` 可覆盖），
由 :class:`app.findings.service.FindingsService` 持有；``set_service()`` 供测试注入。
"""

from __future__ import annotations

import threading
import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from app.findings.evidence import BINDING_ROLES, EvidenceError
from app.findings.models import FindingFilter
from app.findings.retest_store import RETEST_STATUSES
from app.findings.service import FindingsService, open_service
from app.findings.store import (
    DEFAULT_PAGE_SIZE,
    FINDING_STATUSES,
    MAX_PAGE_SIZE,
    SORT_ORDERS,
    FindingStoreError,
    valid_severity,
)
from app.retest.retest_service import RetestError, RetestErrorCode
from app.traffic.traffic_boot import get_active_traffic_store
from app.traffic.traffic_record import CrossTaskAccessError

router = APIRouter(tags=["Findings"])

#: 路由前缀。ARTEX 用 ``/api/exploration/findings``，本仓统一 ``/api/v1``。
PREFIX = "/api/v1/exploration/findings"

#: 业务码 → HTTP 状态码。没列到的按 400：未知即请求有问题，不假装成功。
_STATUS_BY_CODE: dict[str, int] = {
    RetestErrorCode.FINDING_NOT_FOUND: 404,
    RetestErrorCode.RETEST_NOT_FOUND: 404,
    RetestErrorCode.ILLEGAL_TRANSITION: 409,
    RetestErrorCode.DUPLICATE_ACTIVE: 409,
    RetestErrorCode.VERDICT_INVALID: 400,
    RetestErrorCode.FINDING_REQUIRED: 400,
    "finding_not_found": 404,
    "retest_not_found": 404,
    "snapshot_not_found": 404,
    "binding_not_found": 404,
}

#: 进程内单例。为什么用锁：``set_service`` 会在测试里被并发调用（pytest-xdist
#: 之外的线程也会换服务），双检加锁保证最多建一个连接。
_SERVICE: FindingsService | None = None
_SERVICE_LOCK = threading.RLock()


def get_service() -> FindingsService:
    """取当前服务（FastAPI 依赖；惰性建，双检加锁）。"""
    global _SERVICE
    with _SERVICE_LOCK:
        if _SERVICE is None:
            _SERVICE = open_service()
        return _SERVICE


def set_service(service: FindingsService | None) -> FindingsService:
    """注入服务（``None`` = 新建一个空的内存库服务）。返回注入后的实例。"""
    global _SERVICE
    with _SERVICE_LOCK:
        _SERVICE = service if service is not None else open_service()
        return _SERVICE


# --------------------------------------------------------------------- 请求模型


class PatchIn(BaseModel):
    """``PATCH /{finding_id}`` 的白名单字段。

    ``extra="forbid"``：多给一个字段直接 422，而不是静默忽略——静默忽略会让
    前端以为"改成功了"，而库里一个字段没动。
    """

    model_config = ConfigDict(extra="forbid")

    status: str | None = Field(None, description=f"可选：{list(FINDING_STATUSES)}")
    severity: str | None = Field(None, description=f"可选：{list(valid_severity())}")
    name: str | None = Field(None, description="标题（非空）")
    vulnclass: str | None = Field(None, description="漏洞分类（允许置空）")


class DeepenIn(BaseModel):
    """``POST /{finding_id}/deepen``：深化说明可空（空 = 只建跟进项）。"""

    model_config = ConfigDict(extra="forbid")

    description: str = Field("", description="为什么值得再挖一层（写进 evidence）")


class StartRetestIn(BaseModel):
    """``POST /{finding_id}/retests``：只带备注，不动状态（状态由状态机推）。"""

    model_config = ConfigDict(extra="forbid")

    notes: str = Field("", description="本次复测的备注")


class BindTrafficIn(BaseModel):
    """``POST /{finding_id}/traffic``：把若干快照按顺序绑到 finding 上。"""

    model_config = ConfigDict(extra="forbid")

    snapshot_ids: list[str] = Field(..., min_length=1, description="快照 id，顺序即 position")
    role: str = Field("supporting", description=f"绑定角色：{list(BINDING_ROLES)}")
    note: str = Field("", description="这张快照在结论里起什么作用")


class BindExchangeIn(BaseModel):
    """A5-01：把录制的一条流量交换自动转快照并绑到 finding。"""

    model_config = ConfigDict(extra="forbid")

    exchange_id: int = Field(..., ge=1)
    task_id: int | None = Field(None, ge=1)
    role: str = Field("supporting", description=f"绑定角色：{list(BINDING_ROLES)}")
    note: str = Field("", description="这张快照在结论里起什么作用")


# --------------------------------------------------------------------- 错误映射


def _fail(code: str, message: str, *, status: int | None = None) -> HTTPException:
    resolved = status if status is not None else _STATUS_BY_CODE.get(code, 400)
    return HTTPException(status_code=resolved, detail={"code": code, "message": message})


def _map_store_error(exc: FindingStoreError) -> HTTPException:
    if exc.code == FindingStoreError.NOT_FOUND:
        return _fail("finding_not_found", exc.message)
    return _fail(exc.code, exc.message, status=400)


def _map_evidence_error(exc: EvidenceError) -> HTTPException:
    return _fail(exc.code, exc.message)


def _map_retest_error(exc: RetestError) -> HTTPException:
    return _fail(exc.code, exc.message)


def _require_finding(svc: FindingsService, finding_id: int) -> Any:
    finding = svc.get(int(finding_id))
    if finding is None:
        raise _fail("finding_not_found", f"finding {finding_id} 不存在")
    return finding


def _split_csv(raw: str | None) -> list[str]:
    return [item.strip() for item in str(raw or "").split(",") if item.strip()]


def _filter(
    task_id: str | None,
    vulnclass: str | None,
    severity: str | None,
    status: str | None,
    q: str | None,
    sort: str,
    page: int,
    page_size: int,
    asset_ids: str | None,
    company_id: int | None,
) -> FindingFilter:
    """query string → :class:`FindingFilter`（裁剪与默认值仍只在 store 一处）。"""
    return FindingFilter(
        task_id=task_id,
        vulnclass=vulnclass,
        severity=severity,
        status=status,
        q=q,
        sort=sort,
        page=page,
        page_size=page_size,
        asset_ids=_split_csv(asset_ids) or None,
        company_id=company_id,
    )


# =============================================================== 静态段（先注册）


@router.get(PREFIX, summary="分页查询 findings")
def list_findings(
    svc: FindingsService = Depends(get_service),
    task_id: str | None = Query(None, description="只看该 task"),
    vulnclass: str | None = Query(None, description="漏洞分类精确匹配"),
    severity: str | None = Query(None, description="严重度精确匹配"),
    status: str | None = Query(None, description=f"状态，取值 {list(FINDING_STATUSES)}"),
    q: str | None = Query(None, description="关键词（name/summary/evidence/vulnclass，字面量匹配）"),
    sort: str = Query("created_at_desc", description=f"排序键：{sorted(SORT_ORDERS)}"),
    page: int = Query(1, ge=1, description="页码，从 1 开始"),
    page_size: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE,
                           description=f"每页条数，上限 {MAX_PAGE_SIZE}"),
    asset_ids: str | None = Query(None, description="资产 id，逗号分隔（任一命中即可）"),
    company_id: int | None = Query(None, description="只看归属该公司的资产上的 finding"),
) -> dict[str, Any]:
    f = _filter(task_id, vulnclass, severity, status, q, sort, page, page_size,
                asset_ids, company_id)
    try:
        rows, total = svc.list_page(f)
    except FindingStoreError as exc:
        raise _map_store_error(exc) from exc
    effective_page = max(1, int(page))
    effective_size = min(max(1, int(page_size)), MAX_PAGE_SIZE)
    pages = (total + effective_size - 1) // effective_size if total else 0
    return {
        "code": 200,
        "items": [item.to_dict() for item in rows],
        "count": len(rows),
        "total": total,
        "page": effective_page,
        "page_size": effective_size,
        "pages": pages,
        "filter": f.to_dict(),
    }


@router.get(PREFIX + "/groups", summary="按维度分桶（默认 task）")
def list_groups(
    svc: FindingsService = Depends(get_service),
    group_by: str = Query("task", pattern="^(task|vulnclass|severity|status)$",
                          description="分桶维度"),
    task_id: str | None = Query(None),
    vulnclass: str | None = Query(None),
    severity: str | None = Query(None),
    status: str | None = Query(None),
    q: str | None = Query(None),
    sort: str = Query("created_at_desc"),
    asset_ids: str | None = Query(None),
    company_id: int | None = Query(None),
) -> dict[str, Any]:
    f = _filter(task_id, vulnclass, severity, status, q, sort, 1, DEFAULT_PAGE_SIZE,
                asset_ids, company_id)
    try:
        groups, total_groups, total_findings = svc.groups(f, group_by=group_by)
    except FindingStoreError as exc:
        raise _map_store_error(exc) from exc
    return {
        "code": 200,
        "group_by": group_by,
        "groups": [group.to_dict() for group in groups],
        "total_groups": total_groups,
        "total_findings": total_findings,
    }


@router.get(PREFIX + "/asset-tree", summary="asset -> findings[] 两级树的截断视图")
def get_asset_tree(
    svc: FindingsService = Depends(get_service),
    task_id: str | None = Query(None),
    status: str | None = Query(None),
    severity: str | None = Query(None),
    vulnclass: str | None = Query(None),
    q: str | None = Query(None),
    asset_ids: str | None = Query(None),
    company_id: int | None = Query(None),
    max_nodes: int = Query(500, ge=1, le=5000, description="资产节点上限，超出截断并标记"),
) -> dict[str, Any]:
    f = _filter(task_id, vulnclass, severity, status, q, "created_at_desc", 1,
                DEFAULT_PAGE_SIZE, asset_ids, company_id)
    try:
        tree = svc.asset_tree(f, max_nodes=max_nodes)
    except FindingStoreError as exc:
        raise _map_store_error(exc) from exc
    return {"code": 200, "tree": tree.to_dict()}


@router.get(PREFIX + "/stats", summary="全局统计（各桶显式给零值）")
def get_stats(svc: FindingsService = Depends(get_service)) -> dict[str, Any]:
    return {"code": 200, "stats": svc.stats().to_dict()}


@router.get(PREFIX + "/export", summary="按过滤条件导出全量 findings（不分页）")
def export_findings(
    svc: FindingsService = Depends(get_service),
    task_id: str | None = Query(None),
    vulnclass: str | None = Query(None),
    severity: str | None = Query(None),
    status: str | None = Query(None),
    q: str | None = Query(None),
    sort: str = Query("created_at_desc"),
    asset_ids: str | None = Query(None),
    company_id: int | None = Query(None),
    ids: str | None = Query(None, description="只导出这些 id，逗号分隔"),
) -> dict[str, Any]:
    f = _filter(task_id, vulnclass, severity, status, q, sort, 1, DEFAULT_PAGE_SIZE,
                asset_ids, company_id)
    wanted: list[int] = []
    for item in _split_csv(ids):
        try:
            wanted.append(int(item))
        except ValueError as exc:
            raise _fail("invalid_request", f"ids 里含有非整数：{item!r}") from exc
    try:
        rows = svc.export(f, wanted or None)
    except FindingStoreError as exc:
        raise _map_store_error(exc) from exc
    return {
        "code": 200,
        "items": [item.to_dict() for item in rows],
        "count": len(rows),
        "generated_at": time.time(),
        "filter": f.to_dict(),
    }


@router.get(PREFIX + "/retests/active", summary="活跃复测（pending/running）")
def list_active_retests(svc: FindingsService = Depends(get_service)) -> dict[str, Any]:
    rows = svc.active_retests()
    return {
        "code": 200,
        "retests": [item.to_dict() for item in rows],
        "count": len(rows),
        "statuses": list(RETEST_STATUSES),
    }


# ============================================================= 参数段（后注册）


@router.get(PREFIX + "/{finding_id}", summary="按 id 取一条 finding")
def get_finding(finding_id: int, svc: FindingsService = Depends(get_service)) -> dict[str, Any]:
    return {"code": 200, "finding": _require_finding(svc, finding_id).to_dict()}


@router.get(PREFIX + "/{finding_id}/lineage", summary="血缘：自己 + 父链 + 深化子条目")
def get_lineage(finding_id: int, svc: FindingsService = Depends(get_service)) -> dict[str, Any]:
    payload = svc.lineage(finding_id)
    if payload is None:
        raise _fail("finding_not_found", f"finding {finding_id} 不存在")
    return {"code": 200, **payload}


@router.post(PREFIX + "/{finding_id}/deepen", summary="建一条深化跟进 finding（幂等）")
def deepen_finding(
    finding_id: int,
    body: DeepenIn | None = None,
    svc: FindingsService = Depends(get_service),
) -> dict[str, Any]:
    _require_finding(svc, finding_id)
    request = body or DeepenIn()
    try:
        new_id = svc.deepen(finding_id, request.description)
    except FindingStoreError as exc:
        raise _map_store_error(exc) from exc
    fresh = svc.get(new_id)
    return {
        "code": 200,
        "parent_id": int(finding_id),
        "finding_id": new_id,
        "finding": fresh.to_dict() if fresh is not None else None,
        "created": new_id != int(finding_id),
    }


@router.get(PREFIX + "/{finding_id}/retests", summary="某 finding 的复测历史")
def list_finding_retests(
    finding_id: int, svc: FindingsService = Depends(get_service)
) -> dict[str, Any]:
    finding = _require_finding(svc, finding_id)
    rows = svc.list_retests(finding_id)
    return {
        "code": 200,
        "finding": finding.to_dict(),
        "retests": [item.to_dict() for item in rows],
        "count": len(rows),
    }


@router.post(PREFIX + "/{finding_id}/retests", status_code=201,
             summary="起一条复测（并发双开由部分唯一索引挡住 → 409）")
def create_finding_retest(
    finding_id: int,
    body: StartRetestIn | None = None,
    svc: FindingsService = Depends(get_service),
) -> dict[str, Any]:
    _require_finding(svc, finding_id)
    request = body or StartRetestIn()
    try:
        retest, created = svc.create_retest(finding_id, request.notes)
    except RetestError as exc:
        raise _map_retest_error(exc) from exc
    if not created:
        raise HTTPException(
            status_code=409,
            detail={
                "code": RetestErrorCode.DUPLICATE_ACTIVE,
                "message": (
                    f"finding {finding_id} 已有活跃复测 {retest.id}"
                    f"（状态 {retest.status}）；同一 finding 同时只允许一个活跃复测"
                ),
                "retest": retest.to_dict(),
            },
        )
    return {"code": 201, "retest": retest.to_dict(), "created": True}


@router.patch(PREFIX + "/{finding_id}", summary="白名单字段更新（status/severity/name/vulnclass）")
def patch_finding(
    finding_id: int,
    body: PatchIn,
    svc: FindingsService = Depends(get_service),
) -> dict[str, Any]:
    _require_finding(svc, finding_id)
    given = {key: getattr(body, key) for key in body.model_fields_set}
    if not given:
        raise _fail("invalid_request", "至少提供一个字段：status/severity/name/vulnclass")
    try:
        result = svc.patch(finding_id, given)
    except FindingStoreError as exc:
        raise _map_store_error(exc) from exc
    if result is None:  # pragma: no cover - 上面已经确认存在，双保险
        raise _fail("finding_not_found", f"finding {finding_id} 不存在")
    return {"code": 200, "applied": result["applied"], "finding": result["finding"]}


@router.delete(PREFIX + "/{finding_id}", summary="删除 finding（复测/绑定级联）")
def delete_finding(finding_id: int, svc: FindingsService = Depends(get_service)) -> dict[str, Any]:
    deleted = svc.delete(finding_id)
    if not deleted:
        raise _fail("finding_not_found", f"finding {finding_id} 不存在")
    return {"code": 200, "deleted": deleted, "finding_id": int(finding_id)}


@router.get(PREFIX + "/{finding_id}/traffic", summary="该 finding 的证据绑定（按 position）")
def list_traffic(finding_id: int, svc: FindingsService = Depends(get_service)) -> dict[str, Any]:
    _require_finding(svc, finding_id)
    bindings = svc.list_traffic(finding_id)
    return {"code": 200, "bindings": bindings, "count": len(bindings)}


@router.post(PREFIX + "/{finding_id}/traffic", status_code=201,
             summary="按传入顺序绑定证据快照（重复绑定幂等）")
def bind_traffic(
    finding_id: int,
    body: BindTrafficIn,
    svc: FindingsService = Depends(get_service),
) -> dict[str, Any]:
    _require_finding(svc, finding_id)
    try:
        bindings = svc.bind_traffic(
            finding_id, body.snapshot_ids, role=body.role, note=body.note
        )
    except EvidenceError as exc:
        raise _map_evidence_error(exc) from exc
    return {
        "code": 201,
        "bindings": bindings,
        "count": len(bindings),
        "bound": len(set(body.snapshot_ids)),
    }


@router.post(PREFIX + "/{finding_id}/traffic/auto", status_code=201,
             summary="把一条流量交换自动转快照并绑定（幂等）")
def bind_traffic_auto(
    finding_id: int,
    body: BindExchangeIn,
    svc: FindingsService = Depends(get_service),
) -> dict[str, Any]:
    finding = _require_finding(svc, finding_id)
    store = get_active_traffic_store()
    if store is None:
        raise _fail("traffic_unavailable", "traffic recorder is not running", status=503)
    task_id = body.task_id
    if task_id is None:
        try:
            task_id = int(str(finding.task_id))
        except (TypeError, ValueError) as exc:
            raise _fail("invalid_request", "finding task_id 不是流量 task id，请传 task_id") from exc
    try:
        exchange = store.get(int(task_id), int(body.exchange_id))
    except CrossTaskAccessError as exc:
        raise _fail("traffic_not_found", str(exc), status=404) from exc
    except (KeyError, IndexError, ValueError) as exc:
        raise _fail("traffic_not_found", str(exc), status=404) from exc
    try:
        result = svc.bind_exchange(finding_id, exchange, role=body.role, note=body.note)
    except EvidenceError as exc:
        raise _map_evidence_error(exc) from exc
    return {"code": 201, **result, "count": len(result.get("bindings") or [])}


@router.delete(PREFIX + "/{finding_id}/traffic/{binding_id}", summary="解绑一条证据")
def unbind_traffic(
    finding_id: int,
    binding_id: int,
    svc: FindingsService = Depends(get_service),
) -> dict[str, Any]:
    _require_finding(svc, finding_id)
    deleted = svc.unbind(finding_id, binding_id)
    if not deleted:
        raise _fail("binding_not_found", f"finding {finding_id} 下没有绑定 {binding_id}")
    return {"code": 200, "deleted": deleted, "binding_id": int(binding_id)}


__all__ = [
    "PREFIX",
    "get_service",
    "router",
    "set_service",
]
