"""触发器的 HTTP 入口（S8-06 接线）。

六条路由，全部**真的穿过** ``app.triggers`` 的实现：

    GET    /triggers                 列表（可按 enabled / kind / task_id 过滤）+ 总览
    POST   /triggers                 新建（spec 校验失败 → 422，不是 400）
    PATCH  /triggers/{trigger_id}    局部更新（改 kind 会重新解析 spec）
    DELETE /triggers/{trigger_id}    删除
    POST   /triggers/{trigger_id}/fire   手动触发（真调 task_factory 起任务）
    GET    /triggers/due             当前到点的定时触发器（cron/interval）

与 ARTEX ``server/triggers.go`` 的对应：``pgListTriggers`` / ``pgCreateTrigger`` /
``pgUpdateTrigger`` / ``pgDeleteTrigger``。多出来的 ``/fire`` 与 ``/due`` 是因为
AIAS 这一版把「评估」和「触发」拆开了（ARTEX 由调度器内部完成）：

* ``/due`` 只读，用于「这台机器的触发器还活着吗」和灰度时对时间；
* ``/fire`` 是人工强制触发，**同样走 key 去重**（槽位 = 毫秒时间戳），
  所以双击按钮不会起两个任务。

422 与 400 的分工：``spec`` 不合法是**语义**错误（cron 写了 4 段、interval 太小），
用 422 让调用方知道「请求格式对、内容不接受」；路径/字段缺失这类才是 400。
"""

from __future__ import annotations

import logging
import os
import threading
from typing import Any, Callable

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.triggers.trigger_models import (
    Trigger,
    TriggerError,
    TriggerFiring,
    TriggerKind,
    TriggerNotFound,
    TriggerSpecError,
)
from app.triggers.trigger_service import TriggerContext, TriggerService
from app.triggers.trigger_store import TriggerStore, open_store

router = APIRouter()

logger = logging.getLogger(__name__)

#: 触发器库路径（不设则内存实现；生产应指向 SQLite 文件）。
TRIGGER_DB_ENV = "AIAS_TRIGGER_DB"


# --------------------------------------------------------------------- 依赖注入
_LOCK = threading.RLock()
_SERVICE: TriggerService | None = None


def _default_store() -> TriggerStore:
    path = (os.getenv(TRIGGER_DB_ENV) or "").strip()
    return open_store(path or None)


def configure(*, service: TriggerService | None = None,
              store: TriggerStore | None = None,
              task_factory: Callable[[Trigger], str] | None = None,
              clock: Callable[[], float] | None = None) -> TriggerService:
    """注入服务。给了 ``service`` 就整块替换（测试/灰度）。"""
    global _SERVICE
    with _LOCK:
        if service is not None:
            _SERVICE = service
        elif _SERVICE is not None and task_factory is None and clock is None:
            _SERVICE = TriggerService(store or _SERVICE.store,
                                      task_factory=_SERVICE.task_factory,
                                      clock=_SERVICE._clock)
        else:
            _SERVICE = TriggerService(store or _default_store(),
                                      task_factory=task_factory, clock=clock)
        return _SERVICE


def get_service() -> TriggerService:
    """取当前服务（惰性建）。"""
    global _SERVICE
    with _LOCK:
        if _SERVICE is None:
            _SERVICE = TriggerService(_default_store())
        return _SERVICE


def reset_service() -> None:
    """丢弃当前服务。"""
    global _SERVICE
    with _LOCK:
        _SERVICE = None


def _service_or_503() -> TriggerService:
    try:
        return get_service()
    except Exception as exc:  # noqa: BLE001 - 库打不开要明确 503
        logger.exception("触发器服务不可用")
        raise HTTPException(status_code=503, detail=f"触发器服务不可用：{exc}") from exc


# --------------------------------------------------------------------- 请求模型


class TriggerIn(BaseModel):
    """新建触发器的入参。``spec`` 的字段随 ``kind`` 变化（见 trigger_models）。"""

    name: str = Field(..., description="触发器名字")
    kind: str = Field(..., description="cron|interval|finding|goal|tool_call|manual")
    spec: dict[str, Any] = Field(default_factory=dict)
    url: str = Field("", description="触发后创建任务的种子目标")
    hint: str = ""
    mode: str = Field("auto", description="recon/auto/guided/deep/continuous")
    user_id: int = 0
    task_id: str = Field("", description="绑定的任务（为空 = 全局触发器）")
    message: str = Field("", description="触发时要执行的任务意图")
    enabled: bool = True
    cooldown_seconds: float = 0.0


class TriggerPatch(BaseModel):
    """局部更新。只传要改的字段。"""

    name: str | None = None
    kind: str | None = None
    spec: dict[str, Any] | None = None
    url: str | None = None
    hint: str | None = None
    mode: str | None = None
    user_id: int | None = None
    task_id: str | None = None
    message: str | None = None
    enabled: bool | None = None
    cooldown_seconds: float | None = None


class FireIn(BaseModel):
    """手动触发的可选参数。"""

    reason: str = Field("手动触发", description="触发原因（写进流水）")
    now: float | None = Field(None, description="注入时钟（仅测试/演练用）")


class EvaluateIn(BaseModel):
    """试算一轮评估（不落库、不起任务），用于前端「为什么没触发」。"""

    task_id: str = ""
    findings: list[dict[str, Any]] = Field(default_factory=list)
    goal_status: str = ""
    tool_calls: list[dict[str, Any]] = Field(default_factory=list)
    now: float | None = None


# --------------------------------------------------------------------- 序列化


def _firing_out(firing: TriggerFiring) -> dict[str, Any]:
    return firing.to_dict()


def _trigger_out(trigger: Trigger) -> dict[str, Any]:
    data = trigger.to_dict()
    data["description"] = trigger.describe()
    return data


def _fail(exc: Exception) -> HTTPException:
    """异常 → HTTP。spec 类错误回 422，找不到回 404，其余 400。"""
    if isinstance(exc, TriggerNotFound):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, TriggerSpecError):
        return HTTPException(status_code=422, detail=str(exc))
    if isinstance(exc, TriggerError):
        return HTTPException(status_code=400, detail=str(exc))
    return HTTPException(status_code=500, detail=f"触发器操作失败：{exc}")


# --------------------------------------------------------------------- 路由


@router.get(
    "/triggers",
    tags=["triggers"],
    summary="触发器列表 + 总览",
    responses={503: {"description": "触发器库不可用"}},
)
def list_triggers(
    enabled: bool | None = Query(None, description="只看启用/停用"),
    kind: str | None = Query(None, description="按触发条件过滤"),
    task_id: str | None = Query(None, description="按绑定任务过滤"),
) -> dict[str, Any]:
    service = _service_or_503()
    try:
        items = service.store.list(enabled=enabled, kind=kind, task_id=task_id)
    except TriggerError as exc:
        raise _fail(exc) from exc
    return {
        "triggers": [_trigger_out(item) for item in items],
        "count": len(items),
        "stats": service.stats(),
    }


@router.get(
    "/triggers/due",
    tags=["triggers"],
    summary="当前到点的定时触发器（cron / interval）",
    responses={503: {"description": "触发器库不可用"}},
)
def list_due(
    now: float | None = Query(None, description="注入时钟（不传用系统时间）"),
    task_id: str | None = Query(None, description="只看该任务可见的触发器"),
    limit: int = Query(200, ge=1, le=1000),
) -> dict[str, Any]:
    service = _service_or_503()
    entries = service.due(now=now, task_id=task_id, limit=limit)
    return {
        "due": [item.to_dict() for item in entries],
        "count": len(entries),
        "now": service.now() if now is None else float(now),
    }


@router.post(
    "/triggers",
    tags=["triggers"],
    summary="新建触发器",
    status_code=201,
    responses={422: {"description": "spec 不合法"}, 503: {"description": "触发器库不可用"}},
)
def create_trigger(body: TriggerIn) -> dict[str, Any]:
    service = _service_or_503()
    try:
        trigger = Trigger.new(
            name=body.name,
            kind=TriggerKind.parse(body.kind),
            spec=body.spec,
            url=body.url,
            hint=body.hint,
            mode=body.mode,
            user_id=body.user_id,
            task_id=body.task_id,
            message=body.message,
            enabled=body.enabled,
            cooldown_seconds=body.cooldown_seconds,
        )
        saved = service.store.create(trigger)
    except Exception as exc:  # noqa: BLE001 - 统一翻译
        raise _fail(exc) from exc
    return {"trigger": _trigger_out(saved)}


@router.patch(
    "/triggers/{trigger_id}",
    tags=["triggers"],
    summary="局部更新触发器",
    responses={
        404: {"description": "触发器不存在"},
        422: {"description": "spec 不合法"},
    },
)
def patch_trigger(trigger_id: str, body: TriggerPatch) -> dict[str, Any]:
    service = _service_or_503()
    patch = {key: value for key, value in body.model_dump().items() if value is not None}
    if not patch:
        raise HTTPException(status_code=400, detail="没有要更新的字段")
    try:
        saved = service.store.update(trigger_id, patch)
    except Exception as exc:  # noqa: BLE001
        raise _fail(exc) from exc
    return {"trigger": _trigger_out(saved)}


@router.delete(
    "/triggers/{trigger_id}",
    tags=["triggers"],
    summary="删除触发器（连带清掉它的已触发集合）",
    responses={404: {"description": "触发器不存在"}},
)
def delete_trigger(trigger_id: str) -> dict[str, Any]:
    service = _service_or_503()
    try:
        removed = service.store.delete(trigger_id)
    except Exception as exc:  # noqa: BLE001
        raise _fail(exc) from exc
    if not removed:
        raise HTTPException(status_code=404, detail=f"触发器不存在：{trigger_id}")
    # 已触发集合一并清掉：留下孤儿 key 会让「删了再建同名」的触发器永远不触发。
    cleared = service.store.clear_fired(trigger_id)
    return {"ok": True, "deleted": trigger_id, "cleared_fired": cleared}


@router.post(
    "/triggers/{trigger_id}/fire",
    tags=["triggers"],
    summary="手动触发一个触发器（真起任务，走同一套去重）",
    responses={
        404: {"description": "触发器不存在"},
        409: {"description": "本次触发已被占用"},
    },
)
def fire_trigger(trigger_id: str, body: FireIn | None = None) -> dict[str, Any]:
    service = _service_or_503()
    params = body or FireIn()
    try:
        firing = service.fire_one(trigger_id, now=params.now, reason=params.reason)
    except TriggerNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except TriggerError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise _fail(exc) from exc
    return {"ok": True, "firing": _firing_out(firing)}


@router.post(
    "/triggers/evaluate",
    tags=["triggers"],
    summary="试算一轮评估（只读：不抢槽位、不起任务）",
)
def evaluate(body: EvaluateIn) -> dict[str, Any]:
    service = _service_or_503()
    context = TriggerContext(
        task_id=body.task_id,
        now=body.now or service.now(),
        findings=tuple(body.findings or ()),
        goal_status=body.goal_status,
        tool_calls=tuple(body.tool_calls or ()),
    )
    candidates = service.evaluate(context)
    return {
        "candidates": [item.to_dict() for item in candidates],
        "count": len(candidates),
        "now": context.now,
    }
