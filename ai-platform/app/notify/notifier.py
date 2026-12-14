"""通知编排器：emit → 过滤（渠道开关 / 静默窗口）→ 入队 → 租约投递 → 退避 → 死信。

一条事件的完整生命周期（每一步都有审计）：

    emit(event)
      ├── store.save_event          幂等落事件（重放不会翻倍）
      ├── 渠道开关                  enabled=False 的渠道直接不参与扇出
      ├── 静默窗口                  (task_id, kind, fingerprint) 窗口内只放行一条
      └── store.enqueue × N         一条事件对每个渠道一条 Delivery

    deliver_once(owner)
      ├── store.requeue_expired     上一轮（可能是死掉的进程）的过期租约先自愈
      ├── store.claim(...)          原子出队 + 加租约（attempts+1）
      ├── channel.send(...)         永不抛；结果三分类 ok / 可重试 / 不可重试
      └── mark_sent | mark_failed   失败按指数退避重排，耗尽或不可重试→死信

为什么静默放在入队**之前**：如果先入队再在发送时去重，100 条 finding 会
先长出 100 条 delivery（占表、占审计、占配额），去重只是让它们不发而已。
放在扇出之前，「刷屏」在队列层就不存在。

## A6 补齐：优先级与队列后端（开关关闭时与改动前**逐字一致**）

两个开关，都在 ``__init__`` 时解析一次，不进热路径：

* ``AIAS_NOTIFY_PRIORITY``：默认开启。开启时 ``deliver_once`` 把本批 claim 到的
  投递按 ``(优先级, next_attempt_at, created_at)`` 排序后再发，并在 ``stats()`` /
  日志里吐 ``depth_by_priority()``；``=0`` 时**不建调度器**，claim 与发送顺序
  与改动前完全一样（等价旧行为，回归用例 ``test_priority_off_is_pure_fifo``）。
* ``AIAS_NOTIFY_QUEUE``：默认 ``memory``（= 不启用队列层，直接问 store）。
  设成 ``sqlite`` / ``redis`` 时按 ``notify_queue.open_notify_queue`` 建后端；
  **只有当年后端与 ``store`` 指向同一份数据**（``queue.binds(store)``，
  例如同一个 db 文件）才由队列接管出队，否则只借它的排序能力并 warning 一次——
  队列和 store 各管一份数据时让队列接管出队，会变成「队列空 → 永远不发」。

优先级**只决定「先拿谁」**：退避、租约、死信仍由 store 决定，优先级不会把一条
还在退避里的投递提前，也不会把死信捞回来。
"""

from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Mapping, Sequence

from app.notify.notify_channels import Channel, ChannelRegistry, ChannelResult
from app.notify.notify_models import (
    ChannelConfig,
    ConfigError,
    Delivery,
    DeliveryState,
    NotifyEvent,
    NotifyKind,
    RetryPolicy,
)
from app.notify.notify_priority import (
    PRIORITY_KEY,
    NotifyPriority,
    PriorityScheduler,
    count_by_priority,
    delivery_key,
    open_scheduler,
    priority_enabled,
    priority_of,
)
from app.notify.notify_queue import QUEUE_ENV, open_notify_queue
from app.notify.notify_store import DeliveryStore, audit_entry
from app.notify.notify_templates import build_context

logger = logging.getLogger(__name__)

#: 默认租约时长（秒）。取值逻辑同 ARTEX ``notifyLease = 3min``：
#: 必须**明显大于**单次投递的超时上限，否则「还在发」就被判成「已经死了」，
#: 结果就是同一行被两个 owner 各发一次——这正是租约要防的事。
#: 单次超时默认 10s，租约 180s = 18 个超时窗口，足够宽松。
DEFAULT_LEASE_SECONDS = 180.0

#: 默认静默窗口（秒）。100 条 finding 刷屏是通知系统最典型的失效模式，
#: 5 分钟窗口能让「一次扫描的爆发」收敛成一条消息。
DEFAULT_DEDUPE_WINDOW = 300.0


def _open_queue_from_env(store: DeliveryStore) -> Any | None:
    """按 ``AIAS_NOTIFY_QUEUE`` 建队列后端；未设 / ``memory`` / 打不开 → ``None``。

    ``None`` 的含义是「不启用队列层」：出队仍走 ``store.claim_realtime_deliveries``，
    也就是改动前的路径。任何异常都在这里被吃掉——队列后端是优化，不是依赖，
    它挂了不能让通知线程跟着挂。
    """
    raw = (os.getenv(QUEUE_ENV) or "").strip().lower()
    if not raw or raw == "memory":
        return None
    try:
        return open_notify_queue(
            raw,
            path=(os.getenv("AIAS_NOTIFY_DB") or "").strip(),
            store=store,
        )
    except Exception as exc:  # noqa: BLE001 - 队列后端不可用要降级，不是致命错误
        logger.warning("通知队列后端 %r 打不开（%r），回落 store 直连", raw, exc)
        return None


def _format_depth(depth: Mapping[int, int]) -> str:
    """``{0:1,1:0,2:2,3:5}`` → ``critical=1,high=0,normal=2,low=5``（一行，可 grep）。"""
    names = (("critical", NotifyPriority.CRITICAL), ("high", NotifyPriority.HIGH),
             ("normal", NotifyPriority.NORMAL), ("low", NotifyPriority.LOW))
    return ",".join(f"{label}={int(depth.get(int(priority), 0))}" for label, priority in names)


@dataclass
class DeliveryReport:
    """一轮 ``deliver_once`` 的结果汇总（也用于 drain 累计）。"""

    requeued: int = 0
    claimed: int = 0
    sent: int = 0
    retried: int = 0
    dead: int = 0
    items: list[dict[str, Any]] = field(default_factory=list)

    def merge(self, other: "DeliveryReport") -> "DeliveryReport":
        self.requeued += other.requeued
        self.claimed += other.claimed
        self.sent += other.sent
        self.retried += other.retried
        self.dead += other.dead
        self.items.extend(other.items)
        return self

    def as_dict(self) -> dict[str, Any]:
        return {
            "requeued": self.requeued,
            "claimed": self.claimed,
            "sent": self.sent,
            "retried": self.retried,
            "dead": self.dead,
            "items": list(self.items),
        }


class SilenceWindow:
    """静默窗口：同一个 (task_id, kind, fingerprint) 在窗口内只放行一次。

    记录结构是 ``key -> {first_seen, last_seen, allowed, suppressed}``。
    窗口从**第一次放行**开始算（而不是每次事件都刷新），理由是：
    如果按「最后一次」滚雪球，一个持续刷新的扫描能把窗口无限延长，
    人就永远收不到「这件事还在发生」的第二次提醒。
    """

    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self._clock = clock
        self._entries: dict[str, dict[str, Any]] = {}

    def allow(self, key: str, *, window: float, now: float) -> tuple[bool, int]:
        """返回 ``(是否放行, 窗口内已被压掉的条数)``。

        ``window <= 0`` 表示不静默（永远放行），用于「必须逐条知道」的事件。
        """
        stamp = float(now)
        if window <= 0:
            return True, 0
        entry = self._entries.get(key)
        if entry is None:
            self._entries[key] = {"first_seen": stamp, "last_seen": stamp,
                                  "allowed": 1, "suppressed": 0}
            return True, 0
        entry["last_seen"] = stamp
        if stamp - float(entry["first_seen"]) < float(window):
            entry["suppressed"] += 1
            return False, int(entry["suppressed"])
        # 窗口已过：重新开窗，这条是新消息
        entry["first_seen"] = stamp
        entry["last_seen"] = stamp
        entry["allowed"] += 1
        entry["suppressed"] = 0
        return True, 0

    def prune(self, *, window: float, now: float) -> int:
        """丢弃早已过窗的键，避免长期运行后无限增长。"""
        stamp = float(now)
        stale = [key for key, entry in self._entries.items()
                 if stamp - float(entry["first_seen"]) >= max(float(window), 0.0)]
        for key in stale:
            self._entries.pop(key, None)
        return len(stale)

    def snapshot(self) -> dict[str, dict[str, Any]]:
        return {key: dict(entry) for key, entry in self._entries.items()}

    def suppressed_total(self) -> int:
        return sum(int(entry["suppressed"]) for entry in self._entries.values())

    def __len__(self) -> int:
        return len(self._entries)


class Notifier:
    """编排器主体。持有 store + 渠道配置 + 渠道实现表。"""

    def __init__(
        self,
        store: DeliveryStore,
        channels: Iterable[ChannelConfig] | Mapping[str, ChannelConfig] = (),
        *,
        clock: Callable[[], float] = time.time,
        lease_seconds: float = DEFAULT_LEASE_SECONDS,
        dedupe_window_seconds: float = DEFAULT_DEDUPE_WINDOW,
        dedupe_windows: Mapping[NotifyKind | str, float] | None = None,
        default_retry: RetryPolicy | None = None,
        max_sends_per_tick: int = 20,
        registry: ChannelRegistry | None = None,
        channel_impls: Mapping[str, Channel] | None = None,
        queue: Any | None = None,
        scheduler: PriorityScheduler | None = None,
        priority: bool | None = None,
        starve_window: int | None = None,
    ) -> None:
        self.store = store
        self._clock = clock
        self.lease_seconds = float(lease_seconds)
        self.dedupe_window_seconds = float(dedupe_window_seconds)
        self.default_retry = default_retry or RetryPolicy()
        self.max_sends_per_tick = int(max_sends_per_tick)
        self._configs: dict[str, ChannelConfig] = {}
        for config in self._iter_configs(channels):
            self._configs[config.channel_id] = config
        self._registry = registry or ChannelRegistry()
        # 测试注入的假渠道按 kind 覆盖真实实现（不经过网络）
        self._impls: dict[str, Channel] = {str(k).lower(): v
                                           for k, v in (channel_impls or {}).items()}
        self._silence = SilenceWindow(clock=clock)
        self._kind_windows: dict[NotifyKind, float] = {}
        for kind, window in (dedupe_windows or {}).items():
            self._kind_windows[NotifyKind.coerce(kind)] = float(window)
        self._suppressed_events = 0

        # ---- A6：优先级与队列后端（都不设 → 完全不启用，走改动前路径）
        enabled = priority_enabled() if priority is None else bool(priority)
        self._scheduler: PriorityScheduler | None = None
        if enabled or scheduler is not None:
            self._scheduler = scheduler or open_scheduler(enabled=enabled,
                                                          window=starve_window, clock=clock)
        self._queue = queue if queue is not None else _open_queue_from_env(store)
        self._queue_bound = bool(
            self._queue is not None and getattr(self._queue, "binds", lambda _s: False)(store)
        )
        if self._queue is not None and not self._queue_bound:
            logger.warning(
                "通知队列后端 %r 与当前 store 不是同一份数据，不接管出队（仅用优先级排序）",
                getattr(self._queue, "kind", type(self._queue).__name__),
            )

    @staticmethod
    def _iter_configs(channels: Iterable[ChannelConfig] | Mapping[str, ChannelConfig]
                      ) -> list[ChannelConfig]:
        if isinstance(channels, Mapping):
            return list(channels.values())
        return list(channels)

    # ------------------------------------------------------------ 渠道管理

    @property
    def channel_configs(self) -> list[ChannelConfig]:
        return list(self._configs.values())

    def register_channel(self, config: ChannelConfig) -> ChannelConfig:
        """新增/覆盖渠道配置（热更新入口）。"""
        self._configs[config.channel_id] = config
        return config

    def set_enabled(self, channel_id: str, enabled: bool) -> ChannelConfig:
        config = self._configs[channel_id]
        config.enabled = bool(enabled)
        return config

    def remove_channel(self, channel_id: str) -> bool:
        """B4-02：删除渠道配置；不存在返回 False。"""
        return self._configs.pop(str(channel_id or ""), None) is not None

    def channel_impl(self, config: ChannelConfig) -> Channel:
        """取渠道实现：先查注入表，再查注册表（按 kind 缓存实例）。"""
        injected = self._impls.get(config.kind.value)
        if injected is not None:
            return injected
        return self._registry.get(config.kind)

    def window_for(self, kind: NotifyKind) -> float:
        return float(self._kind_windows.get(kind, self.dedupe_window_seconds))

    # ------------------------------------------------------- 队列/优先级视图

    @property
    def queue(self) -> Any | None:
        """队列后端实例（未启用为 None）。"""
        return self._queue

    @property
    def queue_backend(self) -> str:
        """队列后端名字：``none``（走 store 直连）/ ``memory`` / ``sqlite`` / ``redis``。"""
        if self._queue is None:
            return "none"
        return str(getattr(self._queue, "kind", type(self._queue).__name__))

    #: ``queue_backend`` 的别名（日志里用，读起来更像「后端类型」）
    queue_kind = queue_backend

    @property
    def queue_bound(self) -> bool:
        """队列是否真的接管了出队（与 store 共享同一份数据）。"""
        return bool(self._queue_bound)

    @property
    def scheduler(self) -> PriorityScheduler | None:
        return self._scheduler

    @property
    def priority_on(self) -> bool:
        """优先级是否生效（``AIAS_NOTIFY_PRIORITY=0`` 时为 False）。"""
        return self._scheduler is not None and self._scheduler.enabled

    def depth_by_priority(self) -> dict[int, int]:
        """待投递队列按优先级的水位：``{0:…,1:…,2:…,3:…}``（四个桶恒定出现）。

        队列接管出队时问队列（口径 = 现在就能出队的条目，不含已租走的在途）；
        否则从 store 的 queued/failed/leased 行现算（口径 = 未到终态）。优先级
        关闭时**一律记在 normal 桶**——那正是「所有投递同一个优先级」的意思，
        也免得运维在关闭状态下还看到紧急桶。
        """
        if self._queue is not None and self._queue_bound:
            return dict(self._queue.depth_by_priority())
        rows = self.pending()
        if self._scheduler is None:
            empty = {int(member): 0 for member in NotifyPriority}
            empty[int(NotifyPriority.NORMAL)] = len(rows)
            return empty
        return count_by_priority(rows, key=delivery_key)

    # ------------------------------------------------------------ 事件入口

    def emit(
        self,
        event: NotifyEvent,
        *,
        channels: Sequence[ChannelConfig] | None = None,
        context: Mapping[str, Any] | None = None,
    ) -> list[Delivery]:
        """入队一条事件的所有投递。返回被真正创建的 Delivery（可能为空）。"""
        if not isinstance(event, NotifyEvent):
            raise ConfigError("emit 只接受 NotifyEvent")

        now = float(self._clock())
        self.store.save_event(event)

        targets = [cfg for cfg in (channels if channels is not None else self._configs.values())
                   if cfg.enabled]
        if not targets:
            self.store.record_audit(audit_entry(
                action="emit", result="no_channel", at=now,
                event_id=event.event_id, event_kind=event.kind.value,
                detail="没有启用的渠道",
            ))
            return []

        window = self.window_for(event.kind)
        key = event.dedupe_key()
        allowed, suppressed = self._silence.allow(key, window=window, now=now)
        if not allowed:
            self._suppressed_events += 1
            self.store.record_audit(audit_entry(
                action="suppressed", result="silenced", at=now,
                event_id=event.event_id, event_kind=event.kind.value,
                detail=f"静默窗口 {window:g}s 内同类事件已通知，本批第 {suppressed} 条被压掉",
            ))
            return []

        frozen = dict(context) if context is not None else build_context(event)
        created: list[Delivery] = []
        for config in targets:
            snapshot = frozen
            if self._scheduler is not None:
                # 优先级必须**落在投递快照里**：跨进程、跨重启都要能读到，
                # 而事件对象（payload 里可能带显式优先级）比投递活得短。
                # 不改表结构：写进 deliveries.context 的保留键，store 从不解释它；
                # 优先级关闭时不写，投递行与改动前逐字一致。
                snapshot = dict(frozen)
                snapshot[PRIORITY_KEY] = int(priority_of(event, channel=config))
            delivery = self.store.enqueue(event, config, dedupe_key=key, context=snapshot,
                                          now=now)
            created.append(delivery)
            self.store.record_audit(audit_entry(
                action="enqueue", result="queued", at=now, delivery=delivery,
                event_id=event.event_id, event_kind=event.kind.value,
                detail=f"channel={config.channel_id}",
            ))
        return created

    # ------------------------------------------------------------ 投递入口

    def deliver_once(self, owner: str, *, limit: int | None = None,
                     now: float | None = None) -> DeliveryReport:
        """一轮投递：自愈过期租约 → claim → 发送 → 记账。

        整轮**不 sleep**、不等待：调度节奏由调用方（worker tick）决定，
        「什么时候该重试」由 ``next_attempt_at`` 决定。这样测试可以用注入时钟
        精确验证退避，而不必真等 1 秒。
        """
        stamp = float(self._clock() if now is None else now)
        report = DeliveryReport()

        # 1) 自愈：上一轮可能崩在 send 中途，过期租约在这里被放回队列
        report.requeued = self.store.requeue_expired(
            now=stamp, max_attempts=self.default_retry.max_attempts
        )
        if report.requeued:
            self.store.record_audit(audit_entry(
                action="requeue", result=str(report.requeued), at=stamp,
                detail=f"回收过期租约 {report.requeued} 条",
            ))

        # 2) 原子出队 + 加租约
        claimed = self._claim(owner, self.max_sends_per_tick if limit is None else int(limit),
                              stamp)
        report.claimed = len(claimed)

        # 3) 逐条发送并记账
        for delivery in claimed:
            self._deliver_one(delivery, owner, report)
        self._log_tick(owner, report, stamp)
        return report

    def _claim(self, owner: str, limit: int, stamp: float) -> list[Delivery]:
        """出队取一批投递。三条路径，互相隔离：

        1. 队列后端接管（``queue.binds(store)`` 为真，例如同一个 SQLite 文件）：
           由队列按**优先级**出队并加租约，这里只把条目 id 换回 ``Delivery``。
           租约/attempts 已经写在 store 的同一张表里，所以后面的
           ``mark_sent``/``mark_failed`` 与原来完全一致。
        2. 优先级开启但不接管：先走 store 的原子出队（**逐字不变**），再按优先级
           重排本批。批内重排不会饿死任何一条——整批都会被发出去。
        3. 优先级关闭：原样返回 store 的出队结果（等价改动前）。
        """
        if self._queue_bound:
            entries = self._queue.dequeue(limit, now=stamp, owner=owner)
            rows = [self.store.get(entry.item_id) for entry in entries]
            return [row for row in rows if row is not None]

        claimed = self.store.claim_realtime_deliveries(owner, self.lease_seconds, limit,
                                                      now=stamp)
        if self._scheduler is not None:
            claimed = self._scheduler.select(claimed, len(claimed), key=delivery_key)
        return claimed

    def _log_tick(self, owner: str, report: DeliveryReport, stamp: float) -> None:
        """一行汇总（**不给每条事件单独打日志**）：队列水位按优先级展开。"""
        if not (report.claimed or report.requeued or report.sent or report.retried
                or report.dead):
            return
        logger.info(
            "notify tick owner=%s claimed=%d sent=%d retried=%d dead=%d requeued=%d "
            "backend=%s depth=%s",
            owner, report.claimed, report.sent, report.retried, report.dead,
            report.requeued, self.queue_kind, _format_depth(self.depth_by_priority()),
        )

    def _deliver_one(self, delivery: Delivery, owner: str, report: DeliveryReport) -> None:
        config = self._configs.get(delivery.channel_id)
        if config is None:
            stamp = float(self._clock())
            self.store.mark_dead_letter(
                delivery.delivery_id, "渠道配置已被删除", now=stamp, status="missing_channel"
            )
            report.dead += 1
            self.store.record_audit(audit_entry(
                action="dead_letter", result="missing_channel", at=stamp, delivery=delivery,
                error="渠道配置已被删除",
            ))
            return

        try:
            result = self.channel_impl(config).send(delivery, config)
        except Exception as exc:  # noqa: BLE001 - 渠道实现出 bug 不能打死投递循环
            result = ChannelResult.failed(f"渠道实现异常: {exc!r}", retryable=True,
                                          status="channel_exception")

        stamp = float(self._clock())
        if result.ok:
            updated = self.store.mark_sent(
                delivery.delivery_id, latency_ms=result.latency_ms, status=result.status,
                now=stamp, response=result.response,
            )
            report.sent += 1
            action, outcome = "sent", "ok"
        else:
            updated = self.store.mark_failed(
                delivery.delivery_id, result.error, retryable=result.retryable,
                policy=config.retry_policy, now=stamp, status=result.status,
            )
            if updated is not None and updated.state is DeliveryState.DEAD_LETTER:
                report.dead += 1
                action, outcome = "dead_letter", "dead_letter"
            else:
                report.retried += 1
                action, outcome = "failed", "retryable"

        attempt_count = int(getattr(updated, "attempts", delivery.attempts) or 0)
        self.store.record_audit(audit_entry(
            action=action, result=outcome, at=stamp, delivery=delivery,
            latency_ms=result.latency_ms, error=result.error,
            attempt=attempt_count, detail=f"status={result.status};owner={owner}",
        ))
        report.items.append({
            "delivery_id": delivery.delivery_id,
            "channel_id": delivery.channel_id,
            "channel_kind": delivery.channel_kind.value,
            "event_kind": delivery.event_kind.value,
            "ok": result.ok,
            "retryable": result.retryable,
            "status": result.status,
            "latency_ms": result.latency_ms,
            "error": result.error,
            "attempts": attempt_count,
            "state": getattr(updated, "state", delivery.state).value,
        })

    def drain(self, owner: str, *, rounds: int = 8, limit: int | None = None) -> DeliveryReport:
        """连续投递直到队列空（或轮数用尽）。给单进程 worker / 测试用。"""
        total = DeliveryReport()
        for _ in range(max(1, int(rounds))):
            report = self.deliver_once(owner, limit=limit)
            total.merge(report)
            if report.claimed == 0:
                break
        return total

    # ------------------------------------------------------------ 恢复/运维

    def recover(self, owner: str) -> int:
        """进程重启后主动释放自己名下的租约（不必等租约自然过期）。"""
        stamp = float(self._clock())
        released = self.store.recover_crash(owner, now=stamp)
        if released:
            self.store.record_audit(audit_entry(
                action="recover", result=str(released), at=stamp,
                detail=f"owner={owner} 释放 {released} 条租约",
            ))
        return released

    def pending(self) -> list[Delivery]:
        """还没到终态的投递（含等待退避的 failed）。"""
        items = self.store.list_deliveries(state=DeliveryState.QUEUED, limit=1000)
        items += self.store.list_deliveries(state=DeliveryState.FAILED, limit=1000)
        items += self.store.list_deliveries(state=DeliveryState.LEASED, limit=1000)
        return items

    # ------------------------------------------------------------ 审计/统计

    def audit_log(self, limit: int = 200) -> list[dict[str, Any]]:
        return self.store.audit_log(limit=limit)

    def stats(self) -> dict[str, Any]:
        """队列 + 静默 + 渠道的合并视图，供 /notify/stats 直接吐出去。"""
        data: dict[str, Any] = dict(self.store.stats())
        data.update({
            "channels": len(self._configs),
            "channels_enabled": sum(1 for c in self._configs.values() if c.enabled),
            "silenced_events": self._suppressed_events,
            "silenced_keys": len(self._silence),
            "lease_seconds": self.lease_seconds,
            "dedupe_window_seconds": self.dedupe_window_seconds,
        })
        data["pending"] = data.get("queued", 0) + data.get("failed", 0) + data.get("leased", 0)
        # A6：队列水位按优先级展开 + 后端/开关状态，供 /notify/stats 一眼看清「堵在谁身上」
        data["depth_by_priority"] = {str(k): int(v)
                                     for k, v in self.depth_by_priority().items()}
        data["queue_backend"] = self.queue_backend
        data["priority_enabled"] = self.priority_on
        return data

    def silence_snapshot(self) -> dict[str, dict[str, Any]]:
        return self._silence.snapshot()

    def prune_silence(self, *, window: float | None = None) -> int:
        stamp = float(self._clock())
        return self._silence.prune(
            window=self.dedupe_window_seconds if window is None else float(window), now=stamp
        )


def build_notifier(
    store: DeliveryStore,
    channels: Iterable[ChannelConfig] = (),
    **kwargs: Any,
) -> Notifier:
    """便捷工厂：把「store + 配置」装配成 Notifier。"""
    return Notifier(store, channels, **kwargs)


__all__ = [
    "DEFAULT_DEDUPE_WINDOW",
    "DEFAULT_LEASE_SECONDS",
    "DeliveryReport",
    "Notifier",
    "SilenceWindow",
    "build_notifier",
]