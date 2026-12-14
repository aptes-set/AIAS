"""skill 包的 HTTP 入口（S8-06 接线）。

五条路由，全部**真的穿过** ``app.skillpkg`` 的实现：

    GET    /skills                    已安装 skill 列表（含零调用、含可见性）
    POST   /skills/install            上传 zip 安装（校验失败 → 422）
    DELETE /skills/{name}             卸载（连带清计量）
    PATCH  /skills/{name}/visibility  切换可见性
    GET    /skills/usage              用量汇总（次数/耗时/最后使用/miss 缺口）

对应 ARTEX ``server_mgmt.go`` 的 ``fsListSkills`` / ``fsUploadSkill`` /
``fsDeleteSkill`` / ``pgToggleSkillVisibility`` / ``fsSkillUsage``。
差别只有一处：ARTEX 的可见性是「按 agent 绑定」的（``agent_skill_visibility``），
AIAS 这一版是「skill 级开关」。原因是本工单范围内还没有 agent 表；
接口形状（``PATCH .../visibility`` 收一个 bool）留得与将来加维度时兼容。

上传用**裸 body**（请求体就是 zip 字节）而不是 multipart：本项目的依赖里没有
``python-multipart``，用 ``UploadFile``/``File()`` 会让整个路由在挂载时抛
``RuntimeError: Form data requires "python-multipart"`` —— 一条安装端点的依赖
问题会连累 ``/skills`` 全部 404。裸 body 还顺带省掉 base64 的 33% 膨胀。

校验失败一律 422（``SkillPackageError``），同名冲突 409（``SkillExistsError``），
这两条分开是刻意的：前端对「换个包」和「确认覆盖」要给不同的按钮。
"""

from __future__ import annotations

import logging
import os
import threading
from typing import Any, Callable

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.skillpkg.skill_service import SkillInfo, SkillService, default_root
from app.skillpkg.skill_usage import SkillUsageStore, open_usage_store
from app.skillpkg.skill_zip import (
    MethodNotAllowedError,
    SkillExistsError,
    SkillNotFoundError,
    SkillPackageError,
    assert_method_allowed,
)

router = APIRouter()

logger = logging.getLogger(__name__)

#: skill 根目录（不设则用仓库根的 skills/）。
SKILL_DIR_ENV = "AIAS_SKILL_DIR"
#: 计量库路径（不设则内存计量）。
SKILL_USAGE_DB_ENV = "AIAS_SKILL_USAGE_DB"


# --------------------------------------------------------------------- 依赖注入
_LOCK = threading.RLock()
_SERVICE: SkillService | None = None


def configure(*, service: SkillService | None = None,
              root: str | None = None,
              usage_store: SkillUsageStore | None = None,
              clock: Callable[[], float] | None = None) -> SkillService:
    """注入服务。给了 ``service`` 就整块替换（测试/灰度）。"""
    global _SERVICE
    with _LOCK:
        if service is not None:
            _SERVICE = service
        else:
            directory = root or (os.getenv(SKILL_DIR_ENV) or "").strip() or default_root()
            store = usage_store or _default_usage_store()
            _SERVICE = SkillService(directory, usage_store=store, clock=clock)
        return _SERVICE


def _default_usage_store() -> SkillUsageStore:
    path = (os.getenv(SKILL_USAGE_DB_ENV) or "").strip()
    return open_usage_store(path or None)


def get_service() -> SkillService:
    """取当前服务（惰性建）。"""
    global _SERVICE
    with _LOCK:
        if _SERVICE is None:
            return configure()
        return _SERVICE


def reset_service() -> None:
    """丢弃当前服务。"""
    global _SERVICE
    with _LOCK:
        _SERVICE = None


def _service_or_503() -> SkillService:
    try:
        return get_service()
    except Exception as exc:  # noqa: BLE001 - 目录不可写要明确 503
        logger.exception("skill 服务不可用")
        raise HTTPException(status_code=503, detail=f"skill 服务不可用：{exc}") from exc


# --------------------------------------------------------------------- 请求模型


class VisibilityIn(BaseModel):
    """可见性切换入参。"""

    visible: bool = Field(..., description="True = 对 agent 可见")


class CheckMethodIn(BaseModel):
    """能力白名单试算：某个 skill 能不能调某个方法。"""

    skill: str
    method: str


# --------------------------------------------------------------------- 序列化


def _skill_out(info: SkillInfo) -> dict[str, Any]:
    return info.to_dict()


def _fail(exc: Exception) -> HTTPException:
    """异常 → HTTP。404/409/422 分开，其余 400。"""
    if isinstance(exc, SkillNotFoundError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, SkillExistsError):
        return HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, MethodNotAllowedError):
        return HTTPException(status_code=403, detail=str(exc))
    if isinstance(exc, SkillPackageError):
        return HTTPException(status_code=422, detail=str(exc))
    if isinstance(exc, ValueError):
        return HTTPException(status_code=400, detail=str(exc))
    return HTTPException(status_code=500, detail=f"skill 操作失败：{exc}")


# --------------------------------------------------------------------- 路由


@router.get(
    "/skills",
    tags=["skills"],
    summary="已安装 skill 列表（含用量与可见性）",
    responses={503: {"description": "skill 目录不可用"}},
)
def list_skills(
    include_hidden: bool = Query(True, description="是否包含不可见的 skill"),
    with_usage: bool = Query(True, description="是否附带用量统计"),
) -> dict[str, Any]:
    service = _service_or_503()
    try:
        items = service.list_skills(include_hidden=include_hidden, with_usage=with_usage)
    except Exception as exc:  # noqa: BLE001
        raise _fail(exc) from exc
    return {
        "skills": [_skill_out(item) for item in items],
        "count": len(items),
        "visible": sum(1 for item in items if item.visible),
        "root": str(service.root),
    }


@router.get(
    "/skills/usage",
    tags=["skills"],
    summary="用量汇总：次数 / 累计耗时 / 最后使用 / miss 缺口",
    responses={503: {"description": "skill 目录不可用"}},
)
def skill_usage(limit: int = Query(20, ge=1, le=200)) -> dict[str, Any]:
    service = _service_or_503()
    try:
        summary = service.usage_summary(limit=limit)
    except Exception as exc:  # noqa: BLE001
        raise _fail(exc) from exc
    return {"usage": summary, "recent": service.recent_calls(
        summary["skills"][0]["skill"], limit=10) if summary["skills"] else []}


@router.post(
    "/skills/install",
    tags=["skills"],
    summary="上传 zip 安装 skill（请求体即 zip 字节，校验全过才落盘）",
    status_code=201,
    responses={
        409: {"description": "同名 skill 已存在"},
        422: {"description": "包不合法（路径/体积/方法/清单）"},
    },
)
async def install_skill(
    request: Request,
    overwrite: bool = Query(False, description="同名时是否覆盖"),
    visible: bool = Query(True, description="安装后是否对 agent 可见"),
    filename: str = Query("", description="原始文件名（用于从包结构推导 skill 名）"),
) -> dict[str, Any]:
    """裸 body 收 zip 字节；不依赖 python-multipart。

    调用方这么发：``POST /skills/install?filename=api-recon.zip``，
    ``Content-Type: application/zip``，body 为 zip 原始字节。
    """
    service = _service_or_503()
    try:
        data = await request.body()
    except Exception as exc:  # noqa: BLE001 - 读取失败与包不合法不同层
        raise HTTPException(status_code=400, detail=f"读取请求体失败：{exc}") from exc
    try:
        info = service.install_bytes(data, filename=filename or "",
                                     overwrite=overwrite, visible=visible)
    except Exception as exc:  # noqa: BLE001
        raise _fail(exc) from exc
    logger.info("skill 安装完成 name=%s overwrite=%s", info.name, overwrite)
    return {"ok": True, "skill": _skill_out(info)}


@router.delete(
    "/skills/{name}",
    tags=["skills"],
    summary="卸载 skill（连带清掉计量）",
    responses={404: {"description": "skill 不存在"}},
)
def uninstall_skill(name: str) -> dict[str, Any]:
    service = _service_or_503()
    try:
        removed = service.uninstall(name)
    except Exception as exc:  # noqa: BLE001
        raise _fail(exc) from exc
    if not removed:
        raise HTTPException(status_code=404, detail=f"skill 不存在：{name}")
    return {"ok": True, "deleted": name}


@router.patch(
    "/skills/{name}/visibility",
    tags=["skills"],
    summary="切换 skill 可见性",
    responses={404: {"description": "skill 不存在"}},
)
def set_visibility(name: str, body: VisibilityIn) -> dict[str, Any]:
    service = _service_or_503()
    try:
        info = service.set_visibility(name, body.visible)
    except Exception as exc:  # noqa: BLE001
        raise _fail(exc) from exc
    return {"ok": True, "skill": _skill_out(info)}


@router.post(
    "/skills/check-method",
    tags=["skills"],
    summary="能力白名单试算：该 skill 能否调用某方法",
    responses={404: {"description": "skill 不存在"}},
)
def check_method(body: CheckMethodIn) -> dict[str, Any]:
    service = _service_or_503()
    try:
        manifest = service.manifest_of(body.skill)
        assert_method_allowed(manifest, body.method)
    except MethodNotAllowedError as exc:
        return {"allowed": False, "reason": str(exc),
                "permissions": list(manifest.permissions)}
    except Exception as exc:  # noqa: BLE001
        raise _fail(exc) from exc
    return {"allowed": True, "reason": "", "permissions": list(manifest.permissions)}
