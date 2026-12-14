"""A6「通知补齐」验收：队列后端抽象（memory / sqlite / redis）+ 工厂降级。

这些用例要证明的四件事（否则「加了外部队列后端」只是加了一个文件）：

1. **三实现行为一致**：同一套出队断言跑 memory 与 sqlite；
   sqlite 版真的复用 ``notify_store`` 的 ``events/deliveries`` 表与租约列
   （用例直接开一个 ``SQLiteDeliveryStore`` 读同一份数据来证明）。
2. **降级不炸**：``AIAS_NOTIFY_QUEUE=redis`` 且连不上 → 降级 sqlite、只 warning
   一次、``enqueue/dequeue/ack`` 照常可用；未知值回落 memory。
3. **出队顺序**：先优先级、再 ``available_at``、最后入队序号（稳定）。
4. **防饿死**：连续 50 次跳过 low 后，第 51 次必须出 low（窗口可注入、计数器可复位）。

数字都是硬断言（顺序就写死成 ``[0, 2, 3, 3]`` 这种），不用「大概按优先级」的模糊判据。
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.notify import (  # noqa: E402
    ExternalNotifyQueue,
    MemoryNotifyQueue,
    MemoryDeliveryStore,
    NotifyEvent,
    NotifyKind,
    NotifyPriority,
    PriorityScheduler,
    QueueEntry,
    QUEUE_CHANNEL,
    QUEUE_ENV,
    SQLiteDeliveryStore,
    SqliteNotifyQueue,
    priority_of,
)
from app.notify import notify_queue as queue_mod  # noqa: E402


# ================================================================ 桩与工具


class FakeClock:
    """可注入时钟：只有显式 advance 才前进，绝不跟真实时间走。"""

    def __init__(self, start: float = 1_000_000.0) -> None:
        self.t = float(start)

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> float:
        self.t += float(seconds)
        return self.t


class FakeRedis:
    """够用的 Redis 替身：只实现 ``ExternalNotifyQueue`` 用到的 9 个命令。

    刻意自己写而不是 ``fakeredis``：本仓不新增第三方依赖，而队列用到的命令面
    很小（zset + hash + incr），手写一个还能顺带把「ZREM 抢锁」的语义写清楚。
    """

    def __init__(self) -> None:
        self.hashes: dict[str, dict[str, str]] = {}
        self.zsets: dict[str, dict[str, float]] = {}
        self.strings: dict[str, int] = {}
        self.pings = 0
        self.closed = False

    # ---- 连接
    def ping(self):
        self.pings += 1
        return True

    def close(self):
        self.closed = True

    # ---- string
    def incr(self, key):
        self.strings[key] = int(self.strings.get(key, 0)) + 1
        return self.strings[key]

    # ---- hash
    def hset(self, key, field, value):
        self.hashes.setdefault(key, {})[field] = value
        return 1

    def hget(self, key, field):
        return self.hashes.get(key, {}).get(field)

    def hgetall(self, key):
        return dict(self.hashes.get(key, {}))

    def hdel(self, key, *fields):
        bucket = self.hashes.get(key, {})
        removed = 0
        for field in fields:
            if field in bucket:
                del bucket[field]
                removed += 1
        return removed

    def hincrby(self, key, field, amount=1):
        bucket = self.hashes.setdefault(key, {})
        bucket[field] = int(bucket.get(field, 0)) + int(amount)
        return bucket[field]

    # ---- zset
    def zadd(self, key, mapping):
        bucket = self.zsets.setdefault(key, {})
        added = 0
        for member, score in mapping.items():
            if member not in bucket:
                added += 1
            bucket[member] = float(score)
        return added

    def zrem(self, key, *members):
        bucket = self.zsets.get(key, {})
        removed = 0
        for member in members:
            if member in bucket:
                del bucket[member]
                removed += 1
        return removed

    def zcard(self, key):
        return len(self.zsets.get(key, {}))

    def zrangebyscore(self, key, low, high, start=None, num=None):
        def _bound(value, fallback):
            text = str(value)
            if text in ("-inf", "+inf", "inf"):
                return fallback
            return float(text)

        lo = _bound(low, float("-inf"))
        hi = _bound(high, float("inf"))
        bucket = self.zsets.get(key, {})
        members = sorted(((score, member) for member, score in bucket.items()
                          if lo <= score <= hi), key=lambda pair: (pair[0], pair[1]))
        out = [member for _, member in members]
        if start is not None:
            out = out[int(start):]
        if num is not None:
            out = out[: int(num)]
        return out


def make_event(kind=NotifyKind.TASK_STARTED, *, event_id="", task_id="T-1",
               finding_id="", payload=None, severity="info"):
    return NotifyEvent.create(kind, severity=severity, task_id=task_id,
                              finding_id=finding_id, payload=dict(payload or {}),
                              event_id=event_id)


def enqueue_four(queue, *, now: float = 1_000_000.0):
    """乱序入队：low → critical → low → normal（四种里少一个 high）。

    返回 ``[(标签, item_id)]``，方便断言"出队的是谁"而不只是"优先级对不对"。
    """
    plan = [
        ("low-a", NotifyKind.TASK_FINISHED, "low", "A"),
        ("critical", NotifyKind.BUDGET_ALERT, "critical", "B"),
        ("low-b", NotifyKind.TASK_FINISHED, "low", "C"),
        ("normal", NotifyKind.FINDING_CREATED, "normal", "D"),
    ]
    out = []
    for label, kind, priority, suffix in plan:
        event = make_event(kind, event_id=f"e-{suffix}", task_id=f"T-{suffix}",
                           finding_id=f"F-{suffix}", payload={"priority": priority})
        entry = queue.enqueue(event, now=now)
        out.append((label, entry.item_id))
    return out


@pytest.fixture(params=["memory", "sqlite"])
def queue(request, tmp_path):
    """同一套出队断言跑两个后端：行为分叉必须立刻红。"""
    clock = FakeClock()
    if request.param == "memory":
        instance = MemoryNotifyQueue(clock=clock)
    else:
        instance = SqliteNotifyQueue(str(tmp_path / "queue.db"), clock=clock)
    try:
        yield instance
    finally:
        instance.close()


# ============================================================== 工厂与降级


def test_factory_builds_all_three_kinds(tmp_path, monkeypatch):
    """memory / sqlite / redis 各造一个：``kind`` 与类型都要对得上。"""
    fake = FakeRedis()
    monkeypatch.setattr(queue_mod, "redis_client", lambda url, timeout=0.5: fake)

    memory = queue_mod.open_notify_queue("memory")
    sqlite = queue_mod.open_notify_queue("sqlite", path=str(tmp_path / "q.db"))
    redis = queue_mod.open_notify_queue("redis")

    assert isinstance(memory, MemoryNotifyQueue) and memory.kind == "memory"
    assert isinstance(sqlite, SqliteNotifyQueue) and sqlite.kind == "sqlite"
    assert isinstance(redis, ExternalNotifyQueue)
    assert redis.kind == "redis" and redis.degraded is False
    assert redis._client is fake  # 工厂确实用了我们注入的客户端
    for instance in (memory, sqlite, redis):
        instance.close()
    assert fake.closed is True


def test_factory_unknown_kind_falls_back_to_memory(monkeypatch, caplog):
    caplog.set_level(logging.WARNING, logger="app.notify.notify_queue")
    monkeypatch.setenv(QUEUE_ENV, "kafka")

    queue = queue_mod.open_notify_queue()

    assert isinstance(queue, MemoryNotifyQueue)
    assert queue.kind == "memory"
    assert any("kafka" in record.getMessage() for record in caplog.records)
    queue.close()


def test_factory_default_env_is_memory(monkeypatch):
    monkeypatch.delenv(QUEUE_ENV, raising=False)
    queue = queue_mod.open_notify_queue()
    assert isinstance(queue, MemoryNotifyQueue)
    queue.close()


def test_redis_unavailable_degrades_to_sqlite_without_raising(tmp_path, monkeypatch, caplog):
    """``AIAS_NOTIFY_QUEUE=redis`` 且连接抛错：降级 sqlite、只 warning 一次、功能可用。"""
    caplog.set_level(logging.WARNING, logger="app.notify.notify_queue")

    def explode(url, timeout=0.5):
        raise ConnectionRefusedError("[WinError 10061] 目标计算机积极拒绝")

    monkeypatch.setattr(queue_mod, "redis_client", explode)
    monkeypatch.setenv(QUEUE_ENV, "redis")

    queue = queue_mod.open_notify_queue(fallback_path=str(tmp_path / "fallback.db"))

    assert isinstance(queue, ExternalNotifyQueue)
    assert queue.degraded is True
    assert "ConnectionRefusedError" in queue.degraded_reason
    assert isinstance(queue.impl, SqliteNotifyQueue)
    assert queue.kind == "sqlite"  # 降级后对外报的就是兜底后端的 kind
    warnings = [r for r in caplog.records if "降级" in r.getMessage()]
    assert len(warnings) == 1

    # 降级不是「摆设」：入队/出队/ack 全都得能用
    entry = queue.enqueue(make_event(event_id="e-degraded", finding_id="F-1"))
    assert queue.depth() == 1
    claimed = queue.dequeue(10)  # 不注入 now：走兜底后端自己的时钟
    assert [item.item_id for item in claimed] == [entry.item_id]
    assert queue.ack(entry.item_id) is True
    assert queue.depth() == 0
    queue.close()


# ================================================================ 出队顺序


def test_dequeue_orders_critical_then_normal_then_low(queue):
    """乱序入队 low/critical/low/normal → 出队顺序 ``[critical, normal, low, low]``。"""
    now = 1_000_000.0
    ids = dict(enqueue_four(queue, now=now))

    claimed = queue.dequeue(10, now=now)

    assert [item.priority for item in claimed] == [0, 2, 3, 3]
    assert [item.item_id for item in claimed] == [
        ids["critical"], ids["normal"], ids["low-a"], ids["low-b"],
    ]
    assert [item.kind for item in claimed] == [
        NotifyKind.BUDGET_ALERT.value, NotifyKind.FINDING_CREATED.value,
        NotifyKind.TASK_FINISHED.value, NotifyKind.TASK_FINISHED.value,
    ]


def test_stable_order_within_same_priority(queue):
    """同优先级 + 同 available_at → 按入队序号（sqlite 用 created_at/delivery_id 定序）。"""
    now = 1_000_000.0
    shipped = []
    for index in range(3):
        event = make_event(NotifyKind.FINDING_CREATED, event_id=f"s{index}",
                           task_id=f"T-{index}", finding_id=f"F-{index}")
        shipped.append(queue.enqueue(event, now=now).item_id)

    claimed = queue.dequeue(10, now=now)

    assert [item.item_id for item in claimed] == shipped
    assert [item.priority for item in claimed] == [2, 2, 2]


def test_dequeue_respects_available_at_before_priority(queue):
    """还没到点的 critical 不能插队：优先级只决定「先拿谁」，不决定「能不能拿」。"""
    now = 1_000_000.0
    later = queue.enqueue(make_event(NotifyKind.BUDGET_ALERT, event_id="e-late",
                                     finding_id="F-late"),
                          now=now, available_at=now + 60.0)
    sooner = queue.enqueue(make_event(NotifyKind.TASK_FINISHED, event_id="e-soon",
                                      finding_id="F-soon", payload={"priority": "low"}),
                           now=now)

    first = queue.dequeue(10, now=now)
    assert [item.item_id for item in first] == [sooner.item_id]
    assert [item.priority for item in first] == [int(NotifyPriority.LOW)]

    # 到点之后 critical 才出现（退避/到点时间优先于优先级）
    second = queue.dequeue(10, now=now + 60.0)
    assert [item.item_id for item in second] == [later.item_id]


def test_dequeue_skips_item_held_by_live_lease_and_purge_releases_it(queue):
    now = 1_000_000.0
    entry = queue.enqueue(make_event(NotifyKind.TASK_FAILED, event_id="e1"), now=now)

    first = queue.dequeue(1, now=now, owner="worker-1")
    assert [item.item_id for item in first] == [entry.item_id]
    assert first[0].attempts == 1
    assert first[0].lease_owner == "worker-1"

    # 租约还在：同一批不会二次出队（这就是「不重」）
    assert queue.dequeue(1, now=now, owner="worker-2") == []

    assert queue.purge_expired(now=now + 10_000.0) == 1
    again = queue.dequeue(1, now=now + 10_000.0, owner="worker-2")
    assert [item.item_id for item in again] == [entry.item_id]
    assert again[0].attempts == 2


def test_nack_hides_until_retry_at_then_comes_back(queue):
    now = 1_000_000.0
    entry = queue.enqueue(make_event(NotifyKind.TASK_FAILED, event_id="e-nack"), now=now)
    queue.dequeue(1, now=now, owner="w1")

    assert queue.nack(entry.item_id, retry_at=now + 30.0) is True
    assert queue.dequeue(1, now=now + 29.0) == []
    back = queue.dequeue(1, now=now + 30.0)
    assert [item.item_id for item in back] == [entry.item_id]
    assert back[0].attempts == 2  # 尝试次数在出队时累加，nack 不清零
    assert queue.nack("no-such-item", 1.0) is False


def test_depth_by_priority_counts_all_four_buckets(queue):
    now = 1_000_000.0
    enqueue_four(queue, now=now)

    assert queue.depth() == 4
    assert queue.depth_by_priority() == {0: 1, 1: 0, 2: 1, 3: 2}

    # 出队即被租走：`depth` 口径是「现在就能出队」，所以水位掉到 2（两个 low）
    queue.dequeue(2, now=now)
    assert queue.depth() == 2
    assert queue.depth_by_priority() == {0: 0, 1: 0, 2: 0, 3: 2}


def test_enqueue_is_idempotent_per_event_and_channel(queue):
    event = make_event(NotifyKind.FINDING_CREATED, event_id="dup", finding_id="F-dup")
    first = queue.enqueue(event)
    second = queue.enqueue(event)
    assert first.item_id == second.item_id
    assert queue.depth() == 1


# ================================================================== 防饿死


def test_low_starvation_forces_low_after_fifty_skips(queue):
    """60 条 high + 1 条 low：前 50 次全是 high，第 51 次必须喂 low。"""
    now = 1_000_000.0
    for index in range(60):
        queue.enqueue(make_event(NotifyKind.TASK_FAILED, event_id=f"h{index:02d}",
                                 finding_id=f"F-h{index:02d}"), now=now)
    low = queue.enqueue(make_event(NotifyKind.TASK_FINISHED, event_id="low",
                                   finding_id="F-low", payload={"priority": "low"}),
                        now=now)

    priorities = []
    for _ in range(50):
        batch = queue.dequeue(1, now=now)
        assert len(batch) == 1
        priorities.append(batch[0].priority)

    assert priorities == [int(NotifyPriority.HIGH)] * 50
    assert queue.scheduler.low_skipped == 50
    assert queue.scheduler.forced_low == 0

    forced = queue.dequeue(1, now=now)
    assert [item.item_id for item in forced] == [low.item_id]
    assert forced[0].priority == int(NotifyPriority.LOW)
    assert queue.scheduler.forced_low == 1
    assert queue.scheduler.low_skipped == 0  # 喂过就清零

    # 之后再回到优先级顺序（low 只有一条，接着应是 high）
    assert queue.dequeue(1, now=now)[0].priority == int(NotifyPriority.HIGH)


def test_starve_window_is_configurable_and_resettable():
    """窗口可注入、计数器可重置——否则「防饿死」只能靠等 50 轮才能测。"""
    now = 1_000_000.0
    scheduler = PriorityScheduler(enabled=True, window=3)
    queue = MemoryNotifyQueue(clock=FakeClock(now), scheduler=scheduler)
    for index in range(5):
        queue.enqueue(make_event(NotifyKind.TASK_FAILED, event_id=f"h{index}",
                                 finding_id=f"F-h{index}"))
    queue.enqueue(make_event(NotifyKind.TASK_FINISHED, event_id="low",
                             payload={"priority": "low"}))

    assert [queue.dequeue(1)[0].priority for _ in range(3)] == [1, 1, 1]
    assert scheduler.low_skipped == 3
    assert queue.dequeue(1)[0].priority == int(NotifyPriority.LOW)  # 第 4 次就喂
    assert scheduler.forced_low == 1

    scheduler.reset()
    assert scheduler.snapshot()["low_skipped"] == 0
    assert scheduler.snapshot()["forced_low"] == 0
    queue.close()


def test_starve_window_read_from_env(monkeypatch):
    from app.notify.notify_priority import STARVE_ENV, starve_window

    monkeypatch.delenv(STARVE_ENV, raising=False)
    assert starve_window() == 50
    monkeypatch.setenv(STARVE_ENV, "7")
    assert starve_window() == 7
    assert PriorityScheduler().window == 7
    monkeypatch.setenv(STARVE_ENV, "not-a-number")
    assert starve_window() == 50


# ============================================ sqlite 复用 notify_store 的表


def test_sqlite_queue_reuses_store_tables_and_lease(tmp_path):
    """关键证据：队列没有自己的表——同一份 deliveries 行，store 读得到、租约也是真的。"""
    path = str(tmp_path / "shared.db")
    queue = SqliteNotifyQueue(path)
    store = SQLiteDeliveryStore(path)
    try:
        event = make_event(NotifyKind.TASK_FAILED, event_id="e-share", finding_id="F-share")
        entry = queue.enqueue(event, now=1_000_000.0)

        row = store.get(entry.item_id)
        assert row is not None
        assert (row.channel_id, row.state.value, row.attempts) == (QUEUE_CHANNEL, "queued", 0)
        assert store.get_event(event.event_id) is not None  # events 表也是同一张

        claimed = queue.dequeue(1, now=1_000_000.0, owner="worker-9")
        assert [item.item_id for item in claimed] == [entry.item_id]
        leased = store.get(entry.item_id)
        assert leased.state.value == "leased"
        assert leased.lease_owner == "worker-9"
        assert leased.attempts == 1  # store 的 attempts 语义原样保留

        assert queue.binds(store) is True
        assert queue.ack(entry.item_id) is True
        assert store.get(entry.item_id).state.value == "sent"
    finally:
        queue.close()
        store.close()


def test_sqlite_queue_does_not_bind_to_memory_store():
    store = MemoryDeliveryStore()
    queue = SqliteNotifyQueue(":memory:")
    try:
        assert queue.binds(store) is False
    finally:
        queue.close()
        store.close()


def test_sqlite_queue_reads_priority_from_delivery_context(tmp_path):
    """优先级落在 ``deliveries.context.__priority__``：不改表结构，跨进程可读。"""
    path = str(tmp_path / "ctx.db")
    store = SQLiteDeliveryStore(path)
    queue = SqliteNotifyQueue(path, store=store)
    try:
        # 模拟 notifier.emit 写的行（context 里带保留键），而不是 queue.enqueue
        from app.notify import ChannelConfig, ChannelKind
        config = ChannelConfig("hook", ChannelKind.WEBHOOK, target="http://127.0.0.1:1/h")
        event = make_event(NotifyKind.TASK_STARTED, event_id="e-ctx", finding_id="F-ctx",
                           payload={"priority": "critical"})
        delivery = store.enqueue(event, config, dedupe_key="k",
                                 context={"task_name": "x", "__priority__": 0},
                                 now=1_000_000.0)
        entry = queue.entry(delivery.delivery_id)
        assert entry is not None and entry.priority == 0
        assert queue.dequeue(1, now=1_000_000.0)[0].priority == 0
        # 优先级真的落在这行的 context 里（不改表结构，也不碰模板变量）
        assert store.get(delivery.delivery_id).context["__priority__"] == 0
        assert store.get(delivery.delivery_id).context["task_name"] == "x"
    finally:
        queue.close()
        store.close()


# =========================================================== Redis 后端本身


def test_redis_backend_orders_and_leases_without_server():
    """Redis 后端逻辑（zset 抢锁 + 租约 hash）用假客户端验，不依赖本机 redis。"""
    fake = FakeRedis()
    clock = FakeClock()
    queue = ExternalNotifyQueue(client=fake, clock=clock, key_prefix="t:notify")
    try:
        assert queue.degraded is False and queue.kind == "redis"
        ids = dict(enqueue_four(queue, now=clock()))
        assert queue.depth() == 4
        assert queue.depth_by_priority() == {0: 1, 1: 0, 2: 1, 3: 2}

        claimed = queue.dequeue(2, now=clock(), owner="w-r")
        assert [item.priority for item in claimed] == [0, 2]
        assert [item.item_id for item in claimed] == [ids["critical"], ids["normal"]]
        assert claimed[0].attempts == 1
        # 已被 ZREM 拿走的两条不在 zset 里了：可出队水位剩 2
        assert queue.depth() == 2
        assert queue.dequeue(10, now=clock(), owner="w-other") != []

        assert queue.ack(claimed[0].item_id) is True
        assert queue.nack(claimed[1].item_id, retry_at=clock() + 5.0) is True
        assert fake.zsets[f"t:notify:q:2"][claimed[1].item_id] == clock() + 5.0
    finally:
        queue.close()


def test_queue_entry_record_roundtrip():
    entry = QueueEntry(item_id="i-1", event_id="e-1", kind="task_failed", priority=3,
                       available_at=5.0, seq=7, payload={"k": "v"})
    restored = QueueEntry.from_record(entry.to_json())
    assert restored.to_record() == entry.to_record()
    assert restored.key == (3, 5.0, 7)
    assert priority_of("task_failed") == int(NotifyPriority.HIGH)
