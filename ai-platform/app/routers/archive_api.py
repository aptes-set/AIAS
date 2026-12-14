"""任务归档的 HTTP 入口（S8-04 接线）。

六条路由都**真的穿过** ``app.archive`` 的实现，不是只 import：

    POST   /archive/export            导出一个（或一批）任务 → 写 zip + 索引行
    POST   /archive/import            导入一个 zip 包（冲突策略 rename/overwrite/skip）
    GET    /archive/list              列归档（状态/任务过滤 + 配额用量）
    GET    /archive/{archive_id}      详情（索引行 + 包内清单摘要 + 完整性探针）
    POST   /archive/restore           恢复一个或一批归档（依赖在前）
    DELETE /archive/{archive_id}      删除归档（两阶段：改名 → 删行 → 删文件）
    POST   /archive/recover           收拾 staging / 删除残留（启动或运维手动）

依赖注入
--------
``configure(service=...)`` 换掉整个服务（测试/灰度）；不传就走惰性默认：
``AIAS_ARCHIVE_DB`` 指定 SQLite 索引，``AIAS_ARCHIVE_DIR`` 指定归档目录，
``AIAS_ARCHIVE_TASKS_DIR`` 指定**真实任务存储**目录（默认 ``data/agent_tasks``）。
惰性默认而不是模块级构造：导入本模块不该因为磁盘路径不可写就失败。

错误映射
--------
``ArchiveError`` 带错误码，状态码由 ``ERROR_HTTP_STATUS`` 决定（404/409/422/413/500），
响应体里同时给 ``code`` 与中文 ``message``。前端按 ``code`` 分支（例如
``archive_quota_exceeded`` 引导去删旧包），文案给人看，码给程序看。
"""

from __future__ import annotations

import logging
import os
import threading
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.archive.archive_models import (
    ERROR_HTTP_STATUS,
    ArchiveError,
    ArchiveState,
)
from app.archive.archive_service import (
    CONFLICT_POLICIES,
    DEFAULT_CONFLICT,
    ENV_TASKS_DIR,
    ArchiveService,
    default_tasks_dir,
    resolve_defaults,
)
from app.archive.archive_store import SQLiteArchiveStore

router = APIRouter()

logger = logging.getLogger(__name__)

#: 惰性默认服务（进程内单例，``reset_service()`` 可丢弃）
_LOCK = threading.RLock()
_SERVICE: ArchiveService | None = None


# --------------------------------------------------------------------- 依赖注入


def _default_service() -> ArchiveService:
    """按环境变量建默认服务。

    索引一律用 SQLite：归档索引是**跨进程**的（API 与 worker 都要看），
    内存版只适合单测。任务目录默认 ``data/agent_tasks``，与
    ``TaskRegistry`` 的落盘位置一致——归档读写的就是这个真实存储。
    """
    tasks_dir = (os.getenv(ENV_TASKS_DIR) or "").strip() or str(default_tasks_dir())
    root, db = resolve_defaults(tasks_dir)
    store = SQLiteArchiveStore(str(db))
    return ArchiveService(store, tasks_dir=tasks_dir, archive_root=str(root))


def configure(*, service: ArchiveService | None = None) -> ArchiveService:
    """注入依赖：给了 ``service`` 就用它，否则按环境变量重建默认服务。"""
    global _SERVICE
    with _LOCK:
        _SERVICE = service if service is not None else _default_service()
        return _SERVICE


def get_service() -> ArchiveService:
    """取当前服务（惰性建）。"""
    global _SERVICE
    with _LOCK:
        if _SERVICE is None:
            _SERVICE = _default_service()
        return _SERVICE


def reset_service() -> None:
    """丢弃当前服务（下一个请求重新惰性建）。"""
    global _SERVICE
    with _LOCK:
        _SERVICE = None


def _service_or_503() -> ArchiveService:
    """存储打不开是「依赖不可用」，必须是 503 而不是 500。"""
    try:
        return get_service()
    except Exception as exc:  # noqa: BLE001 - 索引库打不开要明确 503
        logger.exception("archive service unavailable")
        raise HTTPException(status_code=503,
                            detail={"code": "archive_unavailable",
                                    "message": f"归档服务不可用：{exc}"}) from exc


def _http_error(exc: ArchiveError) -> HTTPException:
    """``ArchiveError`` → ``HTTPException``（状态码 + 错误码字符串）。"""
    return HTTPException(status_code=exc.http_status, detail=exc.to_dict())


# --------------------------------------------------------------------- 请求模型


class ExportIn(BaseModel):
    """导出请求。``task_ids`` 非空时走批量（派生任务先归档）。"""

    task_id: str = Field("", description="单个任务 ID；与 task_ids 二选一")
    task_ids: list[str] = Field(default_factory=list,
                                description="批量任务 ID（一次最多 100 个）")
    label: str = Field("", description="自由备注，写进索引行与清单")
    source_task_ids: list[str] = Field(
        default_factory=list,
        description="显式依赖（本任务派生自哪些任务）；留空则从任务快照里推断",
    )


class ImportIn(BaseModel):
    """导入请求。``package_path`` 必须是服务端可见的路径。"""

    package_path: str = Field(..., description="zip 包路径（服务端文件系统）")
    task_id: str = Field("", description="装成哪个任务 ID；留空用包内 ID")
    conflict: str = Field(DEFAULT_CONFLICT,
                          description=f"冲突策略：{'/'.join(CONFLICT_POLICIES)}")
    expected_sha256: str = Field("", description="整包 sha256（给定时强校验）")


class RestoreIn(BaseModel):
    """恢复请求。单条用 ``archive_id``，批量用 ``archive_ids``。"""

    archive_id: str = Field("", description="单个归档 ID")
    archive_ids: list[str] = Field(default_factory=list, description="批量归档 ID")
    conflict: str = Field(DEFAULT_CONFLICT,
                          description=f"冲突策略：{'/'.join(CONFLICT_POLICIES)}")

    def merged_ids(self) -> list[str]:
        out = [item for item in ([self.archive_id] if self.archive_id else [])]
        out.extend(item for item in self.archive_ids if item)
        return out


def _check_conflict(policy: str) -> str:
    """校验冲突策略（大小写不敏感），非法值给 422。"""
    text = (policy or DEFAULT_CONFLICT).strip().lower()
    if text not in CONFLICT_POLICIES:
        raise HTTPException(
            status_code=422,
            detail={"code": "archive_bad_request",
                    "message": f"未知冲突策略 {policy!r}",
                    "detail": {"allowed": list(CONFLICT_POLICIES)}},
        )
    return text


# --------------------------------------------------------------------- 路由


@router.post(
    "/archive/export",
    tags=["archive"],
    summary="导出任务归档（单条或批量）",
    responses={404: {"description": "任务不存在"},
               413: {"description": "超过配额或单包上限"},
               503: {"description": "归档服务不可用"}},
)
def export_task(body: ExportIn) -> dict[str, Any]:
    service = _service_or_503()
    try:
        if body.task_ids:
            items = service.archive_many(body.task_ids, label=body.label)
            return {"batch": [item.to_dict() for item in items],
                    "count": len(items),
                    "ok": sum(1 for item in items if item.ok),
                    "stats": service.quota_status()}
        if not body.task_id:
            raise HTTPException(
                status_code=400,
                detail={"code": "archive_bad_request",
                        "message": "task_id 与 task_ids 至少给一个"},
            )
        record = service.export_task(
            body.task_id,
            label=body.label,
            source_task_ids=body.source_task_ids or None,
        )
        return {"archive": record.detail(), "stats": service.quota_status()}
    except ArchiveError as exc:
        raise _http_error(exc) from exc


@router.post(
    "/archive/import",
    tags=["archive"],
    summary="导入归档包（冲突策略可配）",
    responses={404: {"description": "包文件不存在"},
               409: {"description": "同名任务冲突"},
               422: {"description": "包损坏 / 校验失败 / 路径不安全"},
               413: {"description": "包超过上限"}},
)
def import_package(body: ImportIn) -> dict[str, Any]:
    service = _service_or_503()
    conflict = _check_conflict(body.conflict)
    try:
        result = service.import_package(
            body.package_path,
            task_id=body.task_id or None,
            conflict=conflict,
            expected_sha256=body.expected_sha256,
        )
        return {"result": result.to_dict()}
    except ArchiveError as exc:
        raise _http_error(exc) from exc


@router.get(
    "/archive/list",
    tags=["archive"],
    summary="归档列表（创建时间倒序）",
    responses={422: {"description": "状态取值非法"}},
)
def list_archives(
    state: str = Query("", description="按状态过滤：ready/restored/failed…"),
    task_id: str = Query("", description="按任务 ID 过滤"),
    limit: int = Query(100, ge=1, le=500),
) -> dict[str, Any]:
    service = _service_or_503()
    try:
        parsed = ArchiveState.coerce(state) if state else None
        records = service.list_archives(state=parsed,
                                        task_id=task_id or None, limit=limit)
        return {"archives": [record.summary() for record in records],
                "count": len(records),
                "stats": service.stats()}
    except ArchiveError as exc:
        raise _http_error(exc) from exc


@router.post(
    "/archive/restore",
    tags=["archive"],
    summary="恢复归档（批量按依赖顺序：被依赖的先恢复）",
    responses={404: {"description": "归档或包文件不存在"},
               409: {"description": "状态不允许恢复"},
               422: {"description": "包校验失败"}},
)
def restore_archives(body: RestoreIn) -> dict[str, Any]:
    service = _service_or_503()
    conflict = _check_conflict(body.conflict)
    ids = body.merged_ids()
    if not ids:
        raise HTTPException(
            status_code=400,
            detail={"code": "archive_bad_request",
                    "message": "archive_id 与 archive_ids 至少给一个"},
        )
    try:
        if len(ids) == 1:
            result = service.restore_archive(ids[0], conflict=conflict)
            return {"result": result.to_dict()}
        items = service.restore_many(ids, conflict=conflict)
        return {"batch": [item.to_dict() for item in items],
                "count": len(items),
                "ok": sum(1 for item in items if item.ok)}
    except ArchiveError as exc:
        raise _http_error(exc) from exc


@router.get(
    "/archive/{archive_id}",
    tags=["archive"],
    summary="归档详情（索引行 + 清单摘要 + 完整性探针）",
    responses={404: {"description": "归档不存在"}},
)
def get_archive(archive_id: str) -> dict[str, Any]:
    service = _service_or_503()
    try:
        return {"archive": service.get_archive(archive_id)}
    except ArchiveError as exc:
        raise _http_error(exc) from exc


@router.delete(
    "/archive/{archive_id}",
    tags=["archive"],
    summary="删除归档（两阶段，崩溃可续删）",
    responses={404: {"description": "归档不存在"},
               409: {"description": "状态不允许删除"}},
)
def delete_archive(archive_id: str) -> dict[str, Any]:
    service = _service_or_503()
    try:
        return {"deleted": service.delete_archive(archive_id),
                "stats": service.quota_status()}
    except ArchiveError as exc:
        raise _http_error(exc) from exc


@router.post(
    "/archive/recover",
    tags=["archive"],
    summary="收拾 staging / 删除残留（运维手动入口，也可在启动时调用）",
)
def recover_archives() -> dict[str, Any]:
    service = _service_or_503()
    try:
        return {"recovery": service.recover(), "stats": service.stats()}
    except ArchiveError as exc:
        raise _http_error(exc) from exc


def error_codes() -> dict[str, int]:
    """本模块能吐出的错误码 → HTTP 状态（给前端做联调自测）。"""
    return dict(ERROR_HTTP_STATUS)


__all__ = [
    "router",
    "configure",
    "get_service",
    "reset_service",
    "error_codes",
    "ExportIn",
    "ImportIn",
    "RestoreIn",
]
