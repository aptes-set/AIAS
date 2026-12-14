"""通知中心的 HTTP 入口（S8-01 接线）。

四条路由都**真的穿过** ``app.notify`` 的实现，不是只 import：

    GET  /notify/channels   渠道配置（掩码后）+ 队列统计
    POST /notify/events     入队一条事件（走事件总线 ``publish`` → ``Notifier.emit``）
    POST /notify/deliver    跑一轮真实投递（``Notifier.deliver_once``）
    GET  /notify/audit      投递审计（``Notifier.audit_log``）

事件总线：其它模块（任务收尾、finding 入库、审批）直接 ``from
app.routers.notify_api import publish`` 就能发通知，不必自己拼 store。
``publish`` 是同步函数：调用方在 worker 线程里调，投递节奏仍由
``POST /notify/deliver``（或 worker tick）控制，事件本身只入队。

依赖注入：``configure(notifier=...)`` 换掉整个编排器（测试/灰度）；
``configure(store=..., channels=...)`` 只换存储与渠道。默认惰性建
（``AIAS_NOTIFY_DB`` 指定 SQLite 路径，未指定则内存队列）。
"""
from __future__ import annotations

import logging
import os
import threading
from typing import Any, Callable

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.notify.notifier import Notifier
from app.notify.notify_channels import ChannelKind
from app.notify.notify_models import (
    ChannelConfig,
    ConfigError,
    Delivery,
    NotifyEvent,
)
from app.notify.notify_preview import preview_template
from app.notify.notify_store import (
    DeliveryStore,
    MemoryDeliveryStore,
    SQLiteDeliveryStore,
)

router = APIRouter()

logger = logging.getLogger(__name__)

#: SQLite 队列文件（不设则用内存队列；生产应指向共享卷）
DB_ENV = "AIAS_NOTIFY_DB"
#: 一条默认 webhook 渠道（生产最小可用配置）
WEBHOOK_ENV = "AIAS_NOTIFY_WEBHOOK"
WEBHOOK_SECRET_ENV = "AIAS_NOTIFY_WEBHOOK_SECRET"
WEBHOOK_ID_ENV = "AIAS_NOTIFY_WEBHOOK_ID"

DEFAULT_OWNER = "notify-api"


# --------------------------------------------------------------------- 依赖注入
_LOCK = threading.RLock()
_NOTIFIER: Notifier | None = None
_SUBSCRIBERS: list[Callable[[NotifyEvent], Any]] = []


def _default_store() -> DeliveryStore:
    """默认存储：``AIAS_NOTIFY_DB`` 有值 → SQLite，否则进程内队列。"""
    path = (os.getenv(DB_ENV) or "").strip()
    if not path:
        return MemoryDeliveryStore()
    return SQLiteDeliveryStore(path)


def _default_channels() -> list[ChannelConfig]:
    """默认渠道：只在 ``AIAS_NOTIFY_WEBHOOK`` 配了地址时建一条 webhook。"""
    url = (os.getenv(WEBHOOK_ENV) or "").strip()
    if not url:
        return []
    return [
        ChannelConfig(
            channel_id=(os.getenv(WEBHOOK_ID_ENV) or "default-webhook").strip(),
            kind=ChannelKind.WEBHOOK,
            target=url,
            secret=(os.getenv(WEBHOOK_SECRET_ENV) or "").strip(),
        )
    ]


def configure(
    *,
    notifier: Notifier | None = None,
    store=None,
    channels=None,
) -> Notifier:
    """注入依赖。给了 ``notifier`` 就用它（store/channels 被忽略）。"""
    global _NOTIFIER
    with _LOCK:
        if notifier is not None:
            _NOTIFIER = notifier
        else:
            _NOTIFIER = Notifier(
                store if store is not None else _default_store(),
                channels if channels is not None else _default_channels(),
            )
        return _NOTIFIER


def get_notifier() -> Notifier:
    """取当前编排器（惰性建）。"""
    global _NOTIFIER
    with _LOCK:
        if _NOTIFIER is None:
            _NOTIFIER = Notifier(_default_store(), _default_channels())
        return _NOTIFIER


def reset_notifier() -> None:
    """丢弃当前编排器（下一个请求重新惰性建）。"""
    global _NOTIFIER
    with _LOCK:
        _NOTIFIER = None


# --------------------------------------------------------------------- 事件总线
def subscribe(handler: Callable[[NotifyEvent], Any]) -> Callable[[], None]:
    """订阅事件总线；返回退订函数。订阅者异常不影响入队。"""
    with _LOCK:
        _SUBSCRIBERS.append(handler)

    def _unsubscribe() -> None:
        with _LOCK:
            if handler in _SUBSCRIBERS:
                _SUBSCRIBERS.remove(handler)

    return _unsubscribe


def publish(event: NotifyEvent) -> list[Delivery]:
    """事件总线唯一入口：一条事件 → 入队（真的调 ``Notifier.emit``）。

    返回真正创建的 Delivery 列表（静默窗口内可能为空）。其它模块可以直接
    ``from app.routers.notify_api import publish`` 而不必知道 store/渠道细节。
    """
    notifier = get_notifier()
    deliveries = notifier.emit(event)
    with _LOCK:
        handlers = list(_SUBSCRIBERS)
    for handler in handlers:
        try:
            handler(event)
        except Exception:  # noqa: BLE001 - 订阅者是旁路，不能影响入队结果
            logger.exception("notify subscriber failed: %s", handler)
    return deliveries


# --------------------------------------------------------------------- 请求模型
class EventIn(BaseModel):
    """一条待通知事件。``kind`` 见 ``NotifyKind``（task_finished / finding_created ...）。"""

    kind: str = Field(..., description="事件类型：task_started/task_finished/task_failed/"
                                       "finding_created/approval_requested/budget_alert")
    severity: str = Field("info", description="info/low/medium/high/critical")
    task_id: str = ""
    finding_id: str = ""
    payload: dict[str, Any] = Field(default_factory=dict)
    event_id: str = Field("", description="留空则自动生成；重放同一 id 不会重复扇出")


class DeliverIn(BaseModel):
    """一轮投递的参数。``rounds`` 只为方便手工补发，调度仍由 worker tick 决定。"""

    owner: str = DEFAULT_OWNER
    limit: int | None = Field(None, ge=1, le=200)
    rounds: int = Field(1, ge=1, le=20)


def _notifier_or_503() -> Notifier:
    try:
        return get_notifier()
    except Exception as exc:  # noqa: BLE001 - 存储打不开要明确 503，不能 500
        logger.exception("notify notifier unavailable")
        raise HTTPException(status_code=503,
                            detail=f"通知中心不可用：{exc}") from exc


# --------------------------------------------------------------------- 路由
@router.get(
    "/notify/channels",
    tags=["notify"],
    summary="通知渠道清单（凭据掩码）",
    responses={503: {"description": "通知存储不可用"}},
)
def list_channels() -> dict[str, Any]:
    notifier = _notifier_or_503()
    configs = notifier.channel_configs
    return {
        "channels": [cfg.masked() for cfg in configs],
        "count": len(configs),
        "enabled": sum(1 for cfg in configs if cfg.enabled),
        "stats": notifier.stats(),
    }


class ChannelIn(BaseModel):
    channel_id: str = Field(..., min_length=1, max_length=128)
    kind: str = Field(..., min_length=1, max_length=32)
    target: str = Field(default="", max_length=4096)
    secret: str = Field(default="", max_length=4096)
    template: str = Field(default="", max_length=16000)
    enabled: bool = True
    dry_run: bool = False
    timeout: float = Field(10.0, gt=0, le=300)
    extra: dict[str, Any] = Field(default_factory=dict)


class EnabledIn(BaseModel):
    enabled: bool


@router.post("/notify/channels", status_code=201, tags=["notify"],
             summary="新增/覆盖通知渠道配置（空 secret 保留旧值，响应掩码）")
def upsert_channel(body: ChannelIn) -> dict[str, Any]:
    notifier = _notifier_or_503()
    existing = next((cfg for cfg in notifier.channel_configs
                     if cfg.channel_id == body.channel_id), None)
    try:
        cfg = ChannelConfig(
            channel_id=body.channel_id, kind=body.kind, target=body.target,
            secret=body.secret or (existing.secret if existing is not None else ""),
            template=body.template, enabled=body.enabled, dry_run=body.dry_run,
            timeout=body.timeout, extra=dict(body.extra))
        cfg.validate()
        saved = notifier.register_channel(cfg)
    except (ConfigError, TypeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"channel": saved.masked(), "created": existing is None}


@router.patch("/notify/channels/{channel_id}/enabled", tags=["notify"],
              summary="启用/停用通知渠道")
def toggle_channel(channel_id: str, body: EnabledIn) -> dict[str, Any]:
    notifier = _notifier_or_503()
    try:
        cfg = notifier.set_enabled(channel_id, body.enabled)
    except KeyError as exc:
        raise HTTPException(status_code=404,
                            detail=f"notify channel not found: {channel_id}") from exc
    return {"channel": cfg.masked(), "enabled": bool(cfg.enabled)}


@router.delete("/notify/channels/{channel_id}", tags=["notify"],
               summary="删除通知渠道配置")
def delete_channel(channel_id: str) -> dict[str, Any]:
    notifier = _notifier_or_503()
    if not notifier.remove_channel(channel_id):
        raise HTTPException(status_code=404,
                            detail=f"notify channel not found: {channel_id}")
    return {"deleted": channel_id, "ok": True}


@router.post(
    "/notify/events",
    tags=["notify"],
    summary="投一条事件（入队，等 deliver 或 worker tick 发出）",
    responses={
        422: {"description": "事件类型/载荷非法"},
        503: {"description": "通知存储不可用"},
    },
)
def create_event(body: EventIn) -> dict[str, Any]:
    try:
        event = NotifyEvent.create(
            kind=body.kind,
            severity=body.severity,
            task_id=body.task_id,
            finding_id=body.finding_id,
            payload=body.payload,
            event_id=body.event_id,
        )
    except ConfigError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ValueError as exc:  # 未知 kind / severity
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    deliveries = publish(event)
    return {
        "event": {
            "event_id": event.event_id,
            "kind": event.kind.value,
            "severity": event.severity.value,
            "task_id": event.task_id,
            "finding_id": event.finding_id,
            "dedupe_key": event.dedupe_key(),
        },
        "queued": len(deliveries),
        "deliveries": [
            {
                "delivery_id": item.delivery_id,
                "channel_id": item.channel_id,
                "channel_kind": item.channel_kind.value,
                "state": item.state.value,
            }
            for item in deliveries
        ],
    }


class TemplatePreviewIn(BaseModel):
    kind: str = Field("webhook", min_length=1, max_length=32)
    template: str = Field(default="", max_length=16000)
    subject_template: str = Field(default="", max_length=2000)
    context: dict[str, Any] = Field(default_factory=dict)


@router.post(
    "/notify/templates/preview",
    tags=["notify"],
    summary="预览通知模板渲染（不投递、不落库）",
)
def preview_notify_template(body: TemplatePreviewIn) -> dict[str, Any]:
    try:
        return preview_template(body.kind, body.template,
                                body.subject_template, body.context)
    except (ConfigError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post(
    "/notify/deliver",
    tags=["notify"],
    summary="跑一轮投递（claim → send → 重试/死信 → 审计）",
    responses={503: {"description": "通知存储不可用"}},
)
def deliver(body: DeliverIn | None = None) -> dict[str, Any]:
    notifier = _notifier_or_503()
    params = body or DeliverIn()
    owner = (params.owner or DEFAULT_OWNER).strip() or DEFAULT_OWNER
    rounds: list[dict[str, Any]] = []
    for _ in range(int(params.rounds)):
        report = notifier.deliver_once(owner, limit=params.limit)
        rounds.append(report.as_dict())
    return {
        "owner": owner,
        "rounds": rounds,
        "sent": sum(item["sent"] for item in rounds),
        "claimed": sum(item["claimed"] for item in rounds),
        "stats": notifier.stats(),
    }


@router.get(
    "/notify/audit",
    tags=["notify"],
    summary="投递审计（谁发的、发没发出去、为什么失败）",
    responses={503: {"description": "通知存储不可用"}},
)
def notify_audit(limit: int = Query(50, ge=1, le=500)) -> dict[str, Any]:
    notifier = _notifier_or_503()
    entries = notifier.audit_log(limit)
    return {"entries": entries, "count": len(entries), "stats": notifier.stats()}
