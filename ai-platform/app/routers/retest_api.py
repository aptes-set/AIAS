"""复测 HTTP 入口（S8-05 接线）。

四条路由都**真的穿过** ``app.retest.retest_service`` 的实现，不是只 import：

    POST /retest                     起一条复测（默认立刻重跑 PoC 并判定）
    POST /retest/{retest_id}/finish  给一条 running 的复测定结论（手工补录/异步收尾）
    GET  /retest/active              活跃复测列表（已按 finding 去重）
    GET  /retest/finding/{finding_id} 某 finding 的复测历史 + 写回后的 finding 快照

错误映射是这张表的全部意义：业务错误码 → HTTP 状态码。``duplicate_active`` 给 409
而不是 400，因为请求本身合法、只是「现在不行」；``illegal_transition`` 同样 409，因为
状态冲突是并发/顺序问题，不是参数错。校验类（缺 finding_id / 认不出的 verdict）才是
422。前端据此决定「重试」「刷新」「改参数」，不必解析中文文案。

依赖注入：``configure(service=...)`` 换掉编排器（测试/灰度）；``get_service()`` 惰性取
``retest_service.default_service()``，与 ``verifier.write_back`` 的候选登记共用同一个
进程内实例——否则「写回登记了候选、复测却查不到这条 finding」。
"""
from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.retest.retest_service import (
    RetestError,
    RetestErrorCode,
    RetestService,
    default_service,
    reset_service,
)

router = APIRouter()

logger = logging.getLogger(__name__)

#: 业务错误码 → HTTP 状态码。没列到的码走 400（未知即请求有问题，不假装成功）。
_STATUS_BY_CODE: dict[str, int] = {
    RetestErrorCode.FINDING_REQUIRED: 422,
    RetestErrorCode.VERDICT_INVALID: 422,
    RetestErrorCode.FINDING_NOT_FOUND: 404,
    RetestErrorCode.RETEST_NOT_FOUND: 404,
    RetestErrorCode.ILLEGAL_TRANSITION: 409,
    RetestErrorCode.DUPLICATE_ACTIVE: 409,
    RetestErrorCode.EXECUTOR_UNAVAILABLE: 503,
}


def get_service() -> RetestService:
    """取当前编排器（惰性建，与 write_back 的候选登记共用同一个实例）。"""
    return default_service()


def configure(*, service: RetestService | None = None) -> RetestService:
    """注入编排器（``None`` = 重置为空的默认实例）。"""
    return reset_service(service)


def _fail(exc: RetestError) -> HTTPException:
    """业务错误 → HTTPException（detail 带 code，调用方按码分支）。"""
    status = _STATUS_BY_CODE.get(exc.code, 400)
    return HTTPException(status_code=status, detail=exc.as_dict())


# --------------------------------------------------------------------- 请求模型


class StartIn(BaseModel):
    """起一条复测。``finding_id`` 必填——没有 finding 就没有「复测什么」。"""

    finding_id: str = Field(..., description="复测关联的 finding id（必填）")
    task_id: str = Field("", description="留空则取 finding 上记录的 task_id")
    run: bool = Field(True, description="True = 立刻重跑 PoC 并落结论；False = 只排进队列")
    executor_hint: str = Field("", description="仅作审计备注：本次用的执行器名")


class FinishIn(BaseModel):
    """给 running 的复测定结论。"""

    verdict: str = Field(..., description="confirmed/fixed/partial/inconclusive/error")
    evidence_ref: str = Field("", description="本次复测的证据引用（留空则沿用 finding 的）")
    error: str = Field("", description="verdict=error 时的阻塞原因（原样保留）")
    result: dict[str, Any] = Field(default_factory=dict, description="执行器原始结果（审计用）")


# ------------------------------------------------------------------------- 路由


@router.post(
    "/retest",
    tags=["retest"],
    status_code=201,
    summary="起一条 finding 复测（默认立刻重跑 PoC）",
    responses={
        404: {"description": "finding 未登记"},
        409: {"description": "该 finding 已有活跃复测"},
        422: {"description": "缺少 finding_id"},
    },
)
def create_retest(body: StartIn) -> dict[str, Any]:
    service = get_service()
    try:
        retest = service.start_retest(
            body.finding_id, task_id=body.task_id, run=bool(body.run)
        )
    except RetestError as exc:
        raise _fail(exc) from exc
    if body.executor_hint:
        logger.info(
            "retest %s started finding=%s executor=%s",
            retest.retest_id, retest.finding_id, body.executor_hint,
        )
    return {"retest": retest.to_dict()}


@router.post(
    "/retest/{retest_id}/finish",
    tags=["retest"],
    summary="给一条 running 的复测定结论并写回 finding",
    responses={
        404: {"description": "复测不存在"},
        409: {"description": "状态机不允许（如 queued 直接 finish、终态再 finish）"},
        422: {"description": "verdict 非法"},
    },
)
def finish_retest(retest_id: str, body: FinishIn) -> dict[str, Any]:
    service = get_service()
    try:
        retest = service.finish_retest(
            retest_id,
            verdict=body.verdict,
            evidence_ref=body.evidence_ref,
            error=body.error,
            result=body.result,
        )
    except RetestError as exc:
        raise _fail(exc) from exc
    return {"retest": retest.to_dict()}


@router.get(
    "/retest/active",
    tags=["retest"],
    summary="活跃复测列表（queued/running，按 finding 去重）",
)
def list_active_retests() -> dict[str, Any]:
    service = get_service()
    rows = service.active_retests()
    return {
        "retests": [item.to_dict() for item in rows],
        "count": len(rows),
        "stats": service.stats(),
    }


@router.get(
    "/retest/finding/{finding_id}",
    tags=["retest"],
    summary="某 finding 的复测历史 + 写回后的 finding 快照",
    responses={404: {"description": "finding 未登记"}},
)
def list_finding_retests(finding_id: str) -> dict[str, Any]:
    service = get_service()
    finding = service.get_finding(finding_id)
    if finding is None:
        raise HTTPException(
            status_code=404,
            detail={
                "code": RetestErrorCode.FINDING_NOT_FOUND,
                "message": f"finding {finding_id} 未登记，没有复测历史",
            },
        )
    rows = service.retests_for_finding(finding_id)
    return {
        "finding": finding,
        "retests": [item.to_dict() for item in rows],
        "count": len(rows),
    }
