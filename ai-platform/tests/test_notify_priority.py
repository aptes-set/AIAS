"""A6「通知补齐」验收：投递优先级、防饿死、水位可观测、以及**开关关闭的回归**。

这一层最容易出的错不是「排序写错」，而是「为了加优先级，把原有语义顺手改了」。
所以这里的用例分两类：

* **新语义**：``priority_of`` 的四级来源、调度器三元组排序、防饿死、水位统计；
* **回归**：``AIAS_NOTIFY_PRIORITY=0`` 时 **与改动前逐字一致**——claim 走的还是
  ``store.claim_realtime_deliveries``、发送顺序还是 store 的 FIFO、投递行里
  连一个多余字段都不多写（``test_priority_off_matches_legacy_fifo`` 就是这条证据）。

数字全部硬断言：出队顺序写死成 ``[0, 2, 3]``、水位写死成 ``{0: 1, 1: 0, 2: 1, 3: 2}``。
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.notify import (  # noqa: E402
    ChannelConfig,
    ChannelKind,
    ChannelResult,
    MemoryDeliveryStore,
    MemoryNotifyQueue,
    NotifyEvent,
    NotifyKind,
    NotifyPriority,
    Notifier,
    PRIORITY_BY_KIND,
    PRIORITY_ENV,
    PRIORITY_KEY,
    PriorityScheduler,
    SQLiteDeliveryStore,
    SqliteNotifyQueue,
    count_by_priority,
    delivery_key,
    priority_enabled,
    priority_of,
)
from app.notify.notify_queue import QueueEntry  # noqa: E402


# ================================================================ 桩与工具


class FakeClock:
    def __init__(self, start: float = 1_000_000.0) -> None:
        self.t = float(start)

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> float:
        self.t += float(seconds)
        return self.t


class RecordingChannel:
    """记录发送顺序的假渠道（真实协议已由 test_notify.py 的 HTTP 用例覆盖）。"""

    kind = ChannelKind.WEBHOOK
    display = "录制渠道"

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.kinds: list[str] = []

    def send(self, delivery, cfg):
        self.calls.append(delivery.delivery_id)
        self.kinds.append(delivery.event_kind.value)
        return ChannelResult.sent(status="200", latency_ms=0.5)


def make_event(kind=NotifyKind.FINDING_CREATED, *, event_id="", finding_id="F-1",
               payload=None, severity="info", task_id="T-1"):
    return NotifyEvent.create(kind, severity=severity, task_id=task_id,
                              finding_id=finding_id, payload=dict(payload or {}),
                              event_id=event_id)


CONFIG = ChannelConfig("hook", ChannelKind.WEBHOOK, target="http://127.0.0.1:1/h")


def build(store=None, clock=None, **kwargs):
    clock = clock or FakeClock()
    store = store if store is not None else MemoryDeliveryStore()
    channel = RecordingChannel()
    kwargs.setdefault("channel_impls", {"webhook": channel})
    kwargs.setdefault("dedupe_window_seconds", 0.0)
    notifier = Notifier(store, [CONFIG], clock=clock, **kwargs)
    return notifier, store, channel, clock


# ================================================================ 优先级模型


def test_priority_values_are_ordered_ranks():
    assert (int(NotifyPriority.CRITICAL), int(NotifyPriority.HIGH),
            int(NotifyPriority.NORMAL), int(NotifyPriority.LOW)) == (0, 1, 2, 3)


@pytest.mark.parametrize(("raw", "expected"), [
    ("critical", 0), ("high", 1), ("NORMAL", 2), ("low", 3),
    (0, 0), (3, 3), ("0", 0), ("3", 3),
    (9, 2), ("nope", 2), (None, 2), ("", 2), (True, 2),
])
def test_priority_coerce_never_raises(raw, expected):
    """优先级写错不能让通知入队失败：解析不了就 normal。"""
    assert int(NotifyPriority.coerce(raw)) == expected


def test_explicit_priority_beats_channel_and_mapping():
    event = make_event(NotifyKind.TASK_FAILED, payload={"priority": "critical"})
    channel = ChannelConfig("c", ChannelKind.WEBHOOK, extra={"priority": "low"})
    assert priority_of(event) == 0
    assert priority_of(event, channel=channel) == 0


def test_channel_declaration_beats_kind_mapping():
    event = make_event(NotifyKind.TASK_FAILED)  # 映射表里是 high(1)
    channel = ChannelConfig("c", ChannelKind.WEBHOOK, extra={"priority": "low"})
    assert priority_of(event, channel=channel) == 3
    assert priority_of(event) == 1


def test_kind_mapping_and_default():
    assert priority_of("task_failed") == 1
    assert priority_of("runtime_stalled") == 1
    assert priority_of("approval_requested") == 1
    assert priority_of("budget_alert") == 0
    assert priority_of("skill_installed") == 3
    assert priority_of("task_finished") == 2
    assert priority_of("完全没登记过的事件") == 2  # 映射缺失 → normal
    assert priority_of(make_event(NotifyKind.TASK_STARTED)) == 2
    # 映射表本身是模块常量（可被运维/后续域覆盖）
    assert PRIORITY_BY_KIND["task_failed"] == 1


def test_delivery_priority_reads_persisted_context():
    delivery = type("D", (), {
        "payload": {}, "context": {PRIORITY_KEY: 0}, "event_kind": NotifyKind.TASK_FINISHED,
        "next_attempt_at": 5.0, "created_at": 4.0,
    })()
    assert priority_of(delivery) == 0
    assert delivery_key(delivery) == (0, 5.0, 4_000_000)


# ================================================================= 调度器


def _entries(*specs) -> list[QueueEntry]:
    return [QueueEntry(item_id=label, event_id=f"e-{label}", priority=priority,
                       available_at=available, seq=seq)
            for label, priority, available, seq in specs]


def test_scheduler_orders_priority_then_time_then_seq():
    rows = _entries(("low", 3, 100.0, 1), ("crit", 0, 500.0, 4),
                    ("normal", 2, 100.0, 2), ("crit-earlier", 0, 50.0, 9))
    scheduler = PriorityScheduler(enabled=True, window=50)
    selected = scheduler.select(rows, 4)
    assert [row.item_id for row in selected] == ["crit-earlier", "crit", "normal", "low"]
    assert [row.priority for row in selected] == [0, 0, 2, 3]


def test_scheduler_disabled_is_pure_fifo():
    """``AIAS_NOTIFY_PRIORITY=0`` 时只看到达序：优先级字段一律不参与。"""
    rows = _entries(("low", 3, 100.0, 1), ("crit", 0, 100.0, 2), ("normal", 2, 100.0, 3))
    scheduler = PriorityScheduler(enabled=False)
    assert [row.item_id for row in scheduler.select(rows, 3)] == ["low", "crit", "normal"]
    assert scheduler.low_skipped == 0


def test_scheduler_starvation_window_and_reset():
    scheduler = PriorityScheduler(enabled=True, window=3)
    rows = _entries(*[(f"h{index}", 1, 100.0, index) for index in range(5)],
                    ("low", 3, 100.0, 99))
    remaining = list(rows)
    served = []
    for _ in range(3):
        picked = scheduler.select(remaining, 1)[0]
        served.append(picked.item_id)
        remaining.remove(picked)  # 选中的条目离开候选（队列里是加了租约）
    assert served == ["h0", "h1", "h2"]
    assert scheduler.low_skipped == 3

    forced = scheduler.select(remaining, 1)
    assert [row.item_id for row in forced] == ["low"]
    assert scheduler.forced_low == 1 and scheduler.low_skipped == 0

    scheduler.reset()
    assert (scheduler.low_skipped, scheduler.forced_low, scheduler.selections) == (0, 0, 0)


def test_scheduler_force_low_due_probe():
    scheduler = PriorityScheduler(enabled=True, window=2)
    rows = _entries(("h0", 1, 100.0, 0), ("low", 3, 100.0, 1))
    assert scheduler.force_low_due(rows) is False
    scheduler.select(rows, 1)
    scheduler.select(rows, 1)
    assert scheduler.low_skipped == 2
    assert scheduler.force_low_due(rows) is True
    assert PriorityScheduler(enabled=False, window=2).force_low_due(rows) is False


def test_count_by_priority_always_has_four_buckets():
    rows = _entries(("a", 0, 1.0, 1), ("b", 3, 1.0, 2))
    assert count_by_priority(rows) == {0: 1, 1: 0, 2: 0, 3: 1}


# ============================================================== 环境开关


@pytest.mark.parametrize(("raw", "expected"), [
    (None, True), ("1", True), ("true", True), ("0", False), ("false", False),
    ("off", False), ("no", False), ("", False),
])
def test_priority_enabled_env(monkeypatch, raw, expected):
    if raw is None:
        monkeypatch.delenv(PRIORITY_ENV, raising=False)
    else:
        monkeypatch.setenv(PRIORITY_ENV, raw)
    assert priority_enabled() is expected


# ============================================ 回归：开关关闭 == 改动前行为


def test_priority_off_matches_legacy_fifo(monkeypatch):
    """``AIAS_NOTIFY_PRIORITY=0``：claim 原路径 + FIFO 发送 + 不多写一个字段。

    三条断言合起来就是「逐字一致」的证据：
    1. 不建调度器（``priority_on is False``），出队不问队列（``queue_backend == "none"``）；
    2. 发送顺序 == store 的 claim 顺序（同刻入队时按 delivery_id 稳定排序）；
    3. 投递快照里没有 ``__priority__`` 键——数据库里的行与改动前完全一样。
    """
    monkeypatch.setenv(PRIORITY_ENV, "0")
    notifier, store, channel, clock = build()

    notifier.emit(make_event(NotifyKind.TASK_FINISHED, event_id="e1", finding_id="F1",
                             payload={"priority": "low"}))
    notifier.emit(make_event(NotifyKind.BUDGET_ALERT, event_id="e2", finding_id="F2",
                             payload={"priority": "critical"}))
    notifier.emit(make_event(NotifyKind.TASK_STARTED, event_id="e3", finding_id="F3"))

    report = notifier.deliver_once("w")

    assert notifier.priority_on is False
    assert notifier.scheduler is None
    assert notifier.queue_backend == "none"
    assert report.claimed == 3 and report.sent == 3
    # 纯 FIFO：emitted 顺序 e1 → e2 → e3（临界事件没插队）
    assert [item["delivery_id"] for item in report.items] == [
        "e1:hook", "e2:hook", "e3:hook",
    ]
    assert channel.kinds == ["task_finished", "budget_alert", "task_started"]
    # 关掉时不写优先级键：行内容与改动前逐字一致
    for delivery_id in ("e1:hook", "e2:hook", "e3:hook"):
        assert PRIORITY_KEY not in store.get(delivery_id).context


def test_priority_off_puts_everything_in_normal_bucket(monkeypatch):
    monkeypatch.setenv(PRIORITY_ENV, "0")
    notifier, _store, _channel, _clock = build()
    notifier.emit(make_event(NotifyKind.BUDGET_ALERT, event_id="e1", finding_id="F1"))
    notifier.emit(make_event(NotifyKind.TASK_FINISHED, event_id="e2", finding_id="F2",
                             payload={"priority": "low"}))

    assert notifier.depth_by_priority() == {0: 0, 1: 0, 2: 2, 3: 0}
    assert notifier.stats()["depth_by_priority"] == {"0": 0, "1": 0, "2": 2, "3": 0}
    assert notifier.stats()["priority_enabled"] is False


def test_priority_on_orders_batch_by_priority():
    notifier, store, channel, clock = build()
    notifier.emit(make_event(NotifyKind.BUDGET_ALERT, event_id="e1", finding_id="F1"))
    notifier.emit(make_event(NotifyKind.TASK_STARTED, event_id="e2", finding_id="F2"))
    notifier.emit(make_event(NotifyKind.TASK_FINISHED, event_id="e3", finding_id="F3",
                             payload={"priority": "low"}))

    report = notifier.deliver_once("w")

    assert notifier.priority_on is True
    assert [item["delivery_id"] for item in report.items] == [
        "e1:hook", "e2:hook", "e3:hook",
    ]
    assert channel.kinds == ["budget_alert", "task_started", "task_finished"]
    # 优先级落在投递快照里（跨进程/重启可读），模板变量不受影响
    assert store.get("e1:hook").context[PRIORITY_KEY] == 0
    assert store.get("e3:hook").context[PRIORITY_KEY] == 3
    assert "task_name" in store.get("e1:hook").context


def test_priority_on_reorders_late_enqueued_critical_first():
    """乱序入队：后到的 critical 在同一批里先发（这就是「优先级」的目的）。"""
    notifier, _store, channel, _clock = build()
    notifier.emit(make_event(NotifyKind.TASK_FINISHED, event_id="e1", finding_id="F1",
                             payload={"priority": "low"}))
    notifier.emit(make_event(NotifyKind.TASK_STARTED, event_id="e2", finding_id="F2"))
    notifier.emit(make_event(NotifyKind.APPROVAL_REQUESTED, event_id="e3", finding_id="F3"))
    notifier.emit(make_event(NotifyKind.TASK_FAILED, event_id="e4", finding_id="F4"))
    notifier.emit(make_event(NotifyKind.BUDGET_ALERT, event_id="e5", finding_id="F5"))

    report = notifier.deliver_once("w")

    assert [item["delivery_id"] for item in report.items] == [
        "e5:hook",  # critical (0)
        "e3:hook",  # high (1)
        "e4:hook",  # high (1)
        "e2:hook",  # normal (2)
        "e1:hook",  # low (3)
    ]
    assert channel.kinds == ["budget_alert", "approval_requested", "task_failed",
                            "task_started", "task_finished"]


# ============================================================== 可观测性


def test_depth_by_priority_and_stats():
    notifier, _store, _channel, _clock = build()
    notifier.emit(make_event(NotifyKind.BUDGET_ALERT, event_id="e1", finding_id="F1"))
    notifier.emit(make_event(NotifyKind.TASK_STARTED, event_id="e2", finding_id="F2"))
    notifier.emit(make_event(NotifyKind.TASK_FINISHED, event_id="e3", finding_id="F3",
                             payload={"priority": "low"}))
    notifier.emit(make_event(NotifyKind.TASK_FINISHED, event_id="e4", finding_id="F4",
                             payload={"priority": "low"}))

    assert notifier.depth_by_priority() == {0: 1, 1: 0, 2: 1, 3: 2}
    stats = notifier.stats()
    assert stats["depth_by_priority"] == {"0": 1, "1": 0, "2": 1, "3": 2}
    assert stats["queue_backend"] == "none"
    assert stats["priority_enabled"] is True

    notifier.deliver_once("w")
    assert notifier.depth_by_priority() == {0: 0, 1: 0, 2: 0, 3: 0}


def test_tick_logs_one_line_with_depth(caplog):
    """一行汇总：3 条通知只允许 1 行 tick 日志，且带按优先级展开的水位。"""
    caplog.set_level(logging.INFO, logger="app.notify.notifier")
    notifier, _store, _channel, _clock = build()
    for index in range(3):
        notifier.emit(make_event(NotifyKind.FINDING_CREATED, event_id=f"e{index}",
                                 finding_id=f"F{index}"))

    notifier.deliver_once("worker-log")

    tick_lines = [r for r in caplog.records if "notify tick" in r.getMessage()]
    assert len(tick_lines) == 1
    message = tick_lines[0].getMessage()
    assert "claimed=3 sent=3" in message
    assert "depth=critical=0,high=0,normal=0,low=0" in message
    assert "backend=none" in message
    assert tick_lines[0].name == "app.notify.notifier"


# ================================================= 队列后端接管（sqlite 同库）


def test_bound_sqlite_queue_claims_in_priority_order(tmp_path):
    """队列与 store 指向同一个文件 → 出队真的按优先级走（不是批内排序）。"""
    clock = FakeClock()
    path = str(tmp_path / "shared.db")
    store = SQLiteDeliveryStore(path)
    queue = SqliteNotifyQueue(path, store=store, clock=clock)
    channel = RecordingChannel()
    try:
        notifier = Notifier(store, [CONFIG], clock=clock, dedupe_window_seconds=0.0,
                            channel_impls={"webhook": channel}, queue=queue)
        assert notifier.queue_bound is True
        assert notifier.queue_backend == "sqlite"

        notifier.emit(make_event(NotifyKind.TASK_FINISHED, event_id="e1", finding_id="F1",
                                 payload={"priority": "low"}))
        notifier.emit(make_event(NotifyKind.TASK_FINISHED, event_id="e2", finding_id="F2",
                                 payload={"priority": "low"}))
        notifier.emit(make_event(NotifyKind.BUDGET_ALERT, event_id="e3", finding_id="F3"))

        order = []
        for _ in range(3):
            report = notifier.deliver_once("w", limit=1)
            assert report.claimed == 1
            order.append(channel.kinds[-1])  # 本轮发出的那一条

        assert order == ["budget_alert", "task_finished", "task_finished"]
        # 租约与 attempts 都在 store 的同一张表里（队列没另造一套）
        assert store.stats()["sent"] == 3
        assert store.stats()["leased"] == 0
        assert notifier.depth_by_priority() == {0: 0, 1: 0, 2: 0, 3: 0}
    finally:
        queue.close()
        store.close()


def test_memory_queue_injected_does_not_take_over_claims(caplog):
    """内存队列与 store 不是同一份数据：不接管出队（否则等于永远不发）。"""
    caplog.set_level(logging.WARNING, logger="app.notify.notifier")
    notifier, _store, channel, _clock = build(queue=MemoryNotifyQueue())

    assert notifier.queue_bound is False
    assert notifier.queue_backend == "memory"
    assert any("不接管出队" in record.getMessage() for record in caplog.records)

    notifier.emit(make_event(NotifyKind.TASK_FAILED, event_id="e1", finding_id="F1"))
    report = notifier.deliver_once("w")
    assert report.sent == 1 and channel.kinds == ["task_failed"]


# ============================================ 环境变量驱动：notifier 自动接队列


def test_notifier_auto_opens_sqlite_queue_and_binds(tmp_path, monkeypatch):
    """``AIAS_NOTIFY_QUEUE=sqlite`` + 同一个 db 文件 → notifier 自动接管并按优先级出队。"""
    monkeypatch.setenv("AIAS_NOTIFY_QUEUE", "sqlite")
    path = str(tmp_path / "auto.db")
    store = SQLiteDeliveryStore(path)
    try:
        notifier, _store, channel, _clock = build(store=store)
        assert notifier.queue_backend == "sqlite"
        assert notifier.queue_bound is True

        notifier.emit(make_event(NotifyKind.TASK_FINISHED, event_id="e1", finding_id="F1",
                                 payload={"priority": "low"}))
        notifier.emit(make_event(NotifyKind.BUDGET_ALERT, event_id="e2", finding_id="F2"))
        report = notifier.deliver_once("w", limit=1)
        assert report.sent == 1
        assert channel.kinds == ["budget_alert"]  # 先发 critical
        assert notifier.queue is not None
    finally:
        if notifier.queue is not None:
            notifier.queue.close()
        store.close()


def test_notifier_survives_failed_redis_from_env(tmp_path, monkeypatch, caplog):
    """``AIAS_NOTIFY_QUEUE=redis`` 连不上：notifier 构造不抛、投递照常、有降级 warning。"""
    from app.notify import notify_queue as queue_mod

    caplog.set_level(logging.WARNING, logger="app.notify.notify_queue")
    monkeypatch.setenv("AIAS_NOTIFY_QUEUE", "redis")
    monkeypatch.setenv("AIAS_NOTIFY_DB", str(tmp_path / "env.db"))

    def explode(url, timeout=0.5):
        raise ConnectionRefusedError("目标计算机积极拒绝")

    monkeypatch.setattr(queue_mod, "redis_client", explode)

    notifier, _store, channel, _clock = build()
    try:
        assert notifier.queue_backend == "sqlite"  # 已降级
        assert notifier.queue_bound is False  # 降级后的 sqlite 与内存 store 不同源
        assert any("降级" in record.getMessage() for record in caplog.records)

        notifier.emit(make_event(NotifyKind.TASK_FAILED, event_id="e1", finding_id="F1"))
        report = notifier.deliver_once("w")
        assert report.sent == 1 and channel.kinds == ["task_failed"]
    finally:
        if notifier.queue is not None:
            notifier.queue.close()
