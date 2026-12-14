"""自更新的 HTTP 入口（S8-02 接线）。

三条路由转身就进 ``SelfUpdateService.handle``，没有第二套逻辑：

    GET  /update/check       当前版本 vs 最新版本（只读：不建暂存目录、不写状态）
    POST /update             ``{"dry_run": true}``；**默认 dry_run**
    POST /update/rollback    退回 ``.old``；没有备份时给明确错误（409，不是 500）

硬约束：不显式 ``"dry_run": false`` 不换装。默认 dry_run 是刻意的 ——
这条路由一旦被扫到或误点，最坏结果也应该只是"打印了一份计划"。

依赖注入：``configure(service=...)`` 换掉整个服务；``reset_service()`` 丢弃。
默认惰性建：当前件路径取 ``AIAS_SELFUPDATE_CURRENT``（缺省
``<AIAS_DATA_DIR|data>/aias-update-target.bin``），发布源取
``AIAS_RELEASE_DIR``（本地目录即一次 release，未配置则 check 返回 503 说清原因）。
"""
from __future__ import annotations

import logging
import os
import threading
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.selfupdate.selfupdate_service import (
    FetcherError,
    LocalDirFetcher,
    SelfUpdateService,
    UnknownAction,
)
from app.selfupdate.selfupdate_swap import RollbackError, SelfUpdateError

router = APIRouter()

logger = logging.getLogger(__name__)

#: 正在运行的那份文件（换装目标）
CURRENT_ENV = "AIAS_SELFUPDATE_CURRENT"
#: 发布源目录（LATEST / SHA256SUMS / aias-<ver>-<target>.zip）
RELEASE_DIR_ENV = "AIAS_RELEASE_DIR"
#: 数据目录（当前件与状态文件的默认落点）
DATA_DIR_ENV = "AIAS_DATA_DIR"


# --------------------------------------------------------------------- 依赖注入
_LOCK = threading.RLock()
_SERVICE: SelfUpdateService | None = None


def _default_current_path() -> Path:
    explicit = (os.getenv(CURRENT_ENV) or "").strip()
    if explicit:
        return Path(explicit)
    return Path((os.getenv(DATA_DIR_ENV) or "data").strip() or "data") / "aias-update-target.bin"


def _default_fetcher():
    release_dir = (os.getenv(RELEASE_DIR_ENV) or "").strip()
    if not release_dir:
        return None
    return LocalDirFetcher(release_dir)


def get_service() -> SelfUpdateService:
    """取当前自更新服务（惰性建）。"""
    global _SERVICE
    with _LOCK:
        if _SERVICE is None:
            current = _default_current_path()
            _SERVICE = SelfUpdateService(
                current,
                fetcher=_default_fetcher(),
                state_file=current.with_name(f"{current.name}.update.json"),
            )
        return _SERVICE


def configure(*, service: SelfUpdateService | None = None, **kwargs: Any) -> SelfUpdateService:
    """注入服务。``service=None`` 时用 kwargs 现建一个（current 必填）。"""
    global _SERVICE
    with _LOCK:
        _SERVICE = service if service is not None else SelfUpdateService(**kwargs)
        return _SERVICE


def reset_service() -> None:
    global _SERVICE
    with _LOCK:
        _SERVICE = None


def _service_or_503() -> SelfUpdateService:
    try:
        return get_service()
    except Exception as exc:  # noqa: BLE001 - 路径/状态文件坏要 503，不能 500
        logger.exception("selfupdate service unavailable")
        raise HTTPException(status_code=503, detail=f"自更新服务不可用：{exc}") from exc


def _handle(action: str, *, dry_run: bool = False) -> dict[str, Any]:
    """统一转发：服务异常 → 明确 HTTP 状态，不让 FastAPI 兜成 500。"""
    service = _service_or_503()
    try:
        return service.handle(action, dry_run=dry_run)
    except UnknownAction as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FetcherError as exc:
        # 没有发布源 / 发布源取不到：这是"服务不可用"，不是"升级失败"
        logger.info("selfupdate %s fetcher unavailable: %s", action, exc)
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except RollbackError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except SelfUpdateError as exc:
        # 摘要不符 / 清单坏 / 冒烟失败：都是"说清楚为什么不行"
        logger.info("selfupdate %s refused: %s", action, exc)
        raise HTTPException(status_code=409, detail=str(exc)) from exc


# --------------------------------------------------------------------- 请求模型
class UpdateIn(BaseModel):
    """换装请求。**默认 dry_run**：只出计划，不下载、不换装、不写状态。"""

    dry_run: bool = Field(True, description="true = 只返回计划；false = 真的换装（危险）")
    reason: str = Field("", description="审计备注（可选）")


# --------------------------------------------------------------------- 路由
@router.get(
    "/update/check",
    tags=["update"],
    summary="检查是否有新版本（只读）",
    responses={
        409: {"description": "版本号无法比较 / 清单不可用"},
        503: {"description": "未配置发布源或当前件不可读"},
    },
)
def update_check() -> dict[str, Any]:
    payload = _handle("check")
    result = payload.get("result") or {}
    return {
        "action": "check",
        "ok": True,
        "current": result.get("current", ""),
        "latest": result.get("latest", ""),
        "needs_update": bool(result.get("needs_update")),
        "result": result,
    }


@router.post(
    "/update",
    tags=["update"],
    summary="执行升级（默认 dry_run=true，只出计划）",
    responses={
        409: {"description": "清单/摘要/冒烟失败，当前文件一字节未变"},
        503: {"description": "未配置发布源"},
    },
)
def update(body: UpdateIn | None = None) -> dict[str, Any]:
    params = body or UpdateIn()
    payload = _handle("update", dry_run=bool(params.dry_run))
    result = payload.get("result") or {}
    return {
        "action": "update",
        "ok": True,
        "dry_run": bool(params.dry_run),
        "updated": bool(result.get("updated")),
        "from": result.get("from", ""),
        "to": result.get("to", ""),
        "current_path": result.get("current_path", ""),
        "reason": result.get("reason", ""),
        "result": result,
    }


@router.post(
    "/update/rollback",
    tags=["update"],
    summary="回滚到上一版（.old）",
    responses={
        409: {"description": "没有可回滚的备份 / 当前文件不存在"},
        503: {"description": "自更新服务不可用"},
    },
)
def update_rollback() -> dict[str, Any]:
    payload = _handle("rollback")
    result = payload.get("result") or {}
    return {
        "action": "rollback",
        "ok": True,
        "restored_from": result.get("restored_from", ""),
        "to_version": result.get("to_version", ""),
        "result": result,
    }
