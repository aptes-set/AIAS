"""S8-06 触发器验收测试：六类 spec 校验 / 双存储 CRUD / 去重与冷却 / 真起任务。

这几条断言值钱的地方：

1. **cron 的「或」语义**：``0 3 1 * 1`` 必须「每月 1 号**或**每周一」触发。
   写成「且」时绝大多数表达式照样通过，只有这一条会红。
2. **已触发集合跨重启**：用真的 SQLite 文件，关掉再打开，同一个槽位不再触发。
   这是「重启不重复触发」唯一可信的验法（内存版靠进程活着，验不出来）。
3. **冷却与 key 去重是两条闸门**：分别用用例钉住。只有一条时，
   另一条失效也看不出来（例如 cooldown 写错但 key 恰好不同）。
4. **真的调了 task_factory**：断言工厂收到了触发器的 trigger_id 且返回的
   task_id 进了流水；不是断言「mock 被调用过」。

时间全部由 ``now=`` 注入，文件里不出现 sleep（与 tests/test_notify.py 同规矩）。
"""

from __future__ import annotations

from datetime import datetime

import pytest

from app.triggers import (
    CronSpec,
    FindingSpec,
    GoalSpec,
    IntervalSpec,
    ToolCallSpec,
    Trigger,
    TriggerContext,
    TriggerError,
    TriggerKind,
    TriggerNotFound,
    TriggerService,
    TriggerSpecError,
    open_store,
)


# =========================================================== 夹具


@pytest.fixture(params=["memory", "sqlite"])
def store(request, tmp_path):
    """参数化双存储：同一套 CRUD 断言跑内存版与 SQLite 版。"""
    if request.param == "memory":
        return open_store(":memory:")
    return open_store(str(tmp_path / "triggers.db"))


class FakeClock:
    """可注入时钟：只在 advance 时前进。"""

    def __init__(self, start: float = 1_800_000_000.0) -> None:
        self.t = float(start)

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> float:
        self.t += float(seconds)
        return self.t


class RecordingFactory:
    """记录被触发的 trigger_id，返回自增 task_id。"""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def __call__(self, trigger: Trigger) -> str:
        self.calls.append(trigger.trigger_id)
        return f"spawned-{len(self.calls)}"


def make_trigger(kind, spec, *, task_id="t1", **kwargs) -> Trigger:
    """构造一个 created_at 固定为基准时间的触发器（便于注入 now）。"""
    trigger = Trigger.new(f"{kind}-{task_id}", kind, spec, task_id=task_id, **kwargs)
    trigger.created_at = 1_800_000_000.0
    trigger.updated_at = trigger.created_at
    return trigger


# =========================================================== cron


def test_cron_parses_fields():
    spec = CronSpec.parse("*/15 9-18 * * 1-5")
    assert sorted(spec.minutes) == [0, 15, 30, 45]
    assert sorted(spec.hours) == list(range(9, 19))
    assert sorted(spec.weekdays) == [1, 2, 3, 4, 5]
    assert spec.dom_restricted is False
    assert spec.dow_restricted is True


def test_cron_matches_minute():
    spec = CronSpec.parse("*/15 9-18 * * 1-5")
    assert spec.matches(datetime(2026, 12, 14, 10, 15)) is True   # 周一
    assert spec.matches(datetime(2026, 12, 14, 10, 16)) is False  # 非 15 分钟点
    assert spec.matches(datetime(2026, 12, 14, 20, 15)) is False  # 小时越界


def test_cron_dom_and_dow_are_or_semantics():
    """POSIX：day-of-month 与 day-of-week 都受限时取「或」，不是「且」。"""
    spec = CronSpec.parse("0 3 1 * 1")
    assert spec.matches(datetime(2026, 12, 1, 3, 0)) is True    # 1 号（周二）
    assert spec.matches(datetime(2026, 12, 7, 3, 0)) is True    # 周一（7 号）
    assert spec.matches(datetime(2026, 12, 8, 3, 0)) is False   # 既非 1 号也非周一


def test_cron_sunday_seven_normalizes_to_zero():
    assert CronSpec.parse("0 0 * * 7").weekdays == frozenset({0})


def test_cron_next_fire_and_due_slot():
    spec = CronSpec.parse("*/15 * * * *")
    base = datetime(2026, 12, 14, 10, 20).timestamp()
    assert spec.next_fire(base) == datetime(2026, 12, 14, 10, 30).timestamp()
    slot = spec.due_slot(datetime(2026, 12, 14, 10, 31).timestamp(), base)
    assert slot == datetime(2026, 12, 14, 10, 30).timestamp()
    # 还没到下一个槽位时不算到期
    assert spec.due_slot(datetime(2026, 12, 14, 10, 21).timestamp(), base) is None


@pytest.mark.parametrize("expr", [
    "61 * * * *",        # 分钟越界
    "* 24 * * *",        # 小时越界
    "* * 0 * *",         # 日从 1 开始
    "* * * 13 *",        # 月份越界
    "* * * * 8",         # 星期越界（0-7）
    "* * * *",           # 段数不对
    "a * * * *",         # 非数字
    "*/0 * * * *",       # 步长为 0
    "5-1 * * * *",       # 范围颠倒
    "",                  # 空
])
def test_cron_rejects_invalid(expr):
    with pytest.raises(TriggerSpecError):
        CronSpec.parse(expr)


# =========================================================== interval


def test_interval_bounds():
    assert IntervalSpec.parse("60").interval_sec == 60.0
    with pytest.raises(TriggerSpecError):
        IntervalSpec.parse(1)                      # 小于 5 秒
    with pytest.raises(TriggerSpecError):
        IntervalSpec.parse(31 * 24 * 3600)         # 超过 30 天
    with pytest.raises(TriggerSpecError):
        IntervalSpec.parse("abc")
    with pytest.raises(TriggerSpecError):
        IntervalSpec.parse(float("nan"))


def test_interval_due_slot_fires_once_per_call():
    """错过多个周期只补一次：槽位是「最近一个周期」，不是 N 个。"""
    spec = IntervalSpec.parse(60)
    assert spec.due_slot(1059, 1000) is None
    assert spec.due_slot(1060, 1000) == 1060.0
    assert spec.due_slot(1200, 1000) == 1180.0    # 3 个周期过去，只给最后一个


# =========================================================== finding / goal / tool_call


def test_finding_filter_and_threshold():
    spec = FindingSpec.parse({
        "min_count": 2,
        "severities": ["high"],
        "filter": "confidence>=0.6 and severity>=medium",
    })
    high_a = {"id": "a", "severity": "high", "confidence": 0.9}
    high_b = {"id": "b", "severity": "high", "confidence": 0.7}
    low = {"id": "c", "severity": "low", "confidence": 0.9}
    assert spec.count([high_a, high_b, low]) == 2
    assert spec.reached([high_a, high_b, low]) is True
    assert spec.reached([high_a, low]) is False        # 只有 1 条命中
    assert spec.reached([high_a, {"id": "d", "severity": "high",
                                  "confidence": 0.1}]) is False  # 置信度不够


@pytest.mark.parametrize("spec", [
    {"severities": ["superhigh"]},     # 未知严重度
    {"filter": "eval>=1"},             # 未知字段
    {"filter": "confidence>=高"},       # 数字字段给了字符串
    {"min_count": 0},                  # 阈值至少 1
])
def test_finding_rejects_bad_spec(spec):
    with pytest.raises(TriggerSpecError):
        FindingSpec.parse(spec)


def test_goal_spec_expect():
    assert GoalSpec.parse({"expect": "met"}).reached("met") is True
    assert GoalSpec.parse("unmet").reached("met") is False
    assert GoalSpec.parse("unmet").reached("unmet") is True
    assert GoalSpec.parse("met").reached("pending") is False   # 中间态不触发
    with pytest.raises(TriggerSpecError):
        GoalSpec.parse("done")


def test_tool_call_requires_non_empty_tools():
    spec = ToolCallSpec.parse({"tools": ["submit_flag", " http_get "]})
    assert spec.matches("submit_flag") is True
    assert spec.matches("http_get") is True
    assert spec.matches("other") is False
    with pytest.raises(TriggerSpecError):
        ToolCallSpec.parse([])
    with pytest.raises(TriggerSpecError):
        ToolCallSpec.parse({"tools": []})


def test_trigger_validation_and_key():
    trigger = make_trigger("interval", {"interval_sec": 30})
    assert trigger.kind is TriggerKind.INTERVAL
    assert trigger.spec == {"interval_sec": 30.0}
    assert trigger.dedupe_key("i1").startswith("t1|interval|")
    with pytest.raises(TriggerSpecError):
        make_trigger("interval", {"interval_sec": 30}, mode="turbo")
    with pytest.raises(TriggerSpecError):
        Trigger.new("", "manual", {})


# =========================================================== store


def test_store_crud(store):
    trigger = make_trigger("cron", {"expr": "*/5 * * * *"})
    created = store.create(trigger)
    assert created.trigger_id == trigger.trigger_id
    assert store.get(trigger.trigger_id).spec["expr"] == "*/5 * * * *"
    assert [item.trigger_id for item in store.list(enabled=True)] == [trigger.trigger_id]

    updated = store.update(trigger.trigger_id, {"enabled": False, "name": "改名了"})
    assert updated.enabled is False
    assert store.list(enabled=True) == []
    assert len(store.list(enabled=False)) == 1

    assert store.delete(trigger.trigger_id) is True
    assert store.delete(trigger.trigger_id) is False
    with pytest.raises(TriggerNotFound):
        store.get(trigger.trigger_id)


def test_store_update_rejects_unknown_field(store):
    trigger = make_trigger("manual", {})
    store.create(trigger)
    with pytest.raises(TriggerSpecError):
        store.update(trigger.trigger_id, {"nope": 1})


def test_store_update_revalidates_spec(store):
    trigger = make_trigger("interval", {"interval_sec": 60})
    store.create(trigger)
    with pytest.raises(TriggerSpecError):
        store.update(trigger.trigger_id, {"spec": {"interval_sec": 1}})


def test_mark_fired_is_idempotent(store):
    assert store.mark_fired("k1", trigger_id="x", at=10.0) is True
    assert store.mark_fired("k1", trigger_id="x", at=11.0) is False
    assert store.is_fired("k1") is True
    assert store.mark_fired("k2", trigger_id="x", at=12.0) is True
    assert len(store.list_fired("x")) == 2
    assert store.clear_fired("x") == 2
    assert store.is_fired("k1") is False


def test_fired_set_survives_reopen(tmp_path):
    """重启不重复触发：SQLite 文件关掉再打开，同一个 key 仍是「已触发」。"""
    path = str(tmp_path / "trig.db")
    first = open_store(path)
    first.mark_fired("slot-1", trigger_id="t", at=10.0)
    first.close()

    second = open_store(path)
    assert second.is_fired("slot-1") is True
    assert second.mark_fired("slot-1", trigger_id="t", at=20.0) is False
    second.close()


def test_firings_ledger(store):
    trigger = make_trigger("manual", {})
    store.create(trigger)
    from app.triggers import TriggerFiring

    firing = TriggerFiring.create(trigger, "key-1", at=5.0, reason="手动",
                                  spawned_task_id="task-9")
    store.record_firing(firing)
    rows = store.list_firings(trigger.trigger_id)
    assert len(rows) == 1
    assert rows[0].spawned_task_id == "task-9"


# =========================================================== service


def test_service_fires_interval_once_per_slot():
    factory = RecordingFactory()
    service = TriggerService(open_store(":memory:"), task_factory=factory,
                             clock=FakeClock())
    service.store.create(make_trigger("interval", {"interval_sec": 60}))

    assert service.evaluate_and_fire({"task_id": "t1"}, now=1_800_000_030.0) == []
    fired = service.evaluate_and_fire({"task_id": "t1"}, now=1_800_000_061.0)
    assert len(fired) == 1
    assert fired[0].spawned_task_id == "spawned-1"
    assert factory.calls == [fired[0].trigger_id]
    # 同一个槽位重复评估：不再触发
    assert service.evaluate_and_fire({"task_id": "t1"}, now=1_800_000_062.0) == []
    # 下一个周期到点：再触发一次
    assert len(service.evaluate_and_fire({"task_id": "t1"},
                                         now=1_800_000_122.0)) == 1


def test_service_finding_dedupes_same_batch_then_refires_on_growth():
    factory = RecordingFactory()
    service = TriggerService(open_store(":memory:"), task_factory=factory)
    service.store.create(make_trigger(
        "finding", {"min_count": 1, "severities": ["high", "critical"]}, task_id="t2"))

    batch = [{"id": "n1", "severity": "high", "confidence": 0.9}]
    assert len(service.evaluate_and_fire({"task_id": "t2", "findings": batch})) == 1
    # 同一批 finding：key 不变 → 不重复
    assert service.evaluate_and_fire({"task_id": "t2", "findings": batch}) == []
    # 命中集合扩大：新 key → 再触发一次
    grown = batch + [{"id": "n2", "severity": "critical", "confidence": 0.8}]
    assert len(service.evaluate_and_fire({"task_id": "t2", "findings": grown})) == 1


def test_service_cooldown_window():
    """冷却窗口独立于 key：两条不同 finding 在窗口内只触发第一次。"""
    factory = RecordingFactory()
    service = TriggerService(open_store(":memory:"), task_factory=factory)
    service.store.create(make_trigger(
        "finding", {"min_count": 1}, task_id="t3", cooldown_seconds=300))

    first = [{"id": "a", "severity": "high"}]
    assert len(service.evaluate_and_fire({"task_id": "t3", "findings": first},
                                         now=1_800_000_100.0)) == 1
    second = first + [{"id": "b", "severity": "high"}]
    assert service.evaluate_and_fire({"task_id": "t3", "findings": second},
                                     now=1_800_000_110.0) == []
    # 冷却过去后，新的命中集合可以再触发
    assert len(service.evaluate_and_fire({"task_id": "t3", "findings": second},
                                        now=1_800_000_500.0)) == 1


def test_service_scopes_by_task():
    factory = RecordingFactory()
    service = TriggerService(open_store(":memory:"), task_factory=factory)
    service.store.create(make_trigger("goal", {"expect": "met"}, task_id="t1"))
    # 别的任务上下文：不评估
    assert service.evaluate_and_fire({"task_id": "other", "goal_status": "met"}) == []
    assert len(service.evaluate_and_fire({"task_id": "t1",
                                          "goal_status": "met"})) == 1


def test_service_tool_call_trigger():
    service = TriggerService(open_store(":memory:"), task_factory=RecordingFactory())
    service.store.create(make_trigger("tool_call",
                                      {"tools": ["submit_flag"]}, task_id="t4"))
    context = TriggerContext(task_id="t4", tool_calls=(
        {"id": "c1", "name": "submit_flag"},
        {"id": "c2", "name": "http_request"},
    ))
    fired = service.evaluate_and_fire(context)
    assert len(fired) == 1
    assert "工具 submit_flag" in fired[0].reason


def test_service_due_listing():
    service = TriggerService(open_store(":memory:"), task_factory=RecordingFactory(),
                             clock=FakeClock())
    trigger = make_trigger("interval", {"interval_sec": 60})
    service.store.create(trigger)
    assert service.due(now=1_800_000_030.0) == []
    due = service.due(now=1_800_000_061.0)
    assert len(due) == 1
    assert due[0].slot == "i1800000060"
    service.evaluate_and_fire({"task_id": "t1"}, now=1_800_000_061.0)
    assert service.due(now=1_800_000_062.0) == []   # 已触发，槽位前移


def test_service_manual_fire_and_double_click():
    factory = RecordingFactory()
    service = TriggerService(open_store(":memory:"), task_factory=factory)
    trigger = make_trigger("manual", {})
    service.store.create(trigger)

    firing = service.fire_one(trigger.trigger_id, now=1_800_000_500.0)
    assert firing.spawned_task_id == "spawned-1"
    # 同一毫秒重复点：槽位相同 → 拒绝（不会起两个任务）
    with pytest.raises(TriggerError):
        service.fire_one(trigger.trigger_id, now=1_800_000_500.0)
    # 下一毫秒是新的槽位
    assert service.fire_one(trigger.trigger_id,
                            now=1_800_000_501.0).spawned_task_id == "spawned-2"


def test_service_manual_fire_disabled():
    service = TriggerService(open_store(":memory:"), task_factory=RecordingFactory())
    trigger = make_trigger("manual", {}, enabled=False)
    service.store.create(trigger)
    with pytest.raises(TriggerError):
        service.fire_one(trigger.trigger_id)


def test_service_factory_failure_is_recorded():
    """工厂炸了也要留下流水（否则日志里看不出「为什么没起任务」）。"""
    def boom(trigger):
        raise RuntimeError("任务工厂炸了")

    service = TriggerService(open_store(":memory:"), task_factory=boom)
    trigger = make_trigger("interval", {"interval_sec": 60})
    service.store.create(trigger)
    fired = service.evaluate_and_fire({"task_id": "t1"}, now=1_800_000_061.0)
    assert len(fired) == 1
    assert fired[0].spawned_task_id == ""
    assert "任务工厂炸了" in fired[0].error
    assert len(service.store.list_firings(trigger.trigger_id)) == 1


def test_service_restart_does_not_refire(tmp_path):
    """跨进程重启：同一个 SQLite 文件，第二次评估不再触发。"""
    path = str(tmp_path / "restart.db")
    first = TriggerService(open_store(path), task_factory=RecordingFactory())
    trigger = make_trigger("interval", {"interval_sec": 60})
    first.store.create(trigger)
    assert len(first.evaluate_and_fire({"task_id": "t1"}, now=1_800_000_061.0)) == 1
    first.store.close()

    second = TriggerService(open_store(path), task_factory=RecordingFactory())
    # 即便 now 没前进（同一个槽位），也不该再触发
    assert second.evaluate_and_fire({"task_id": "t1"}, now=1_800_000_061.0) == []
    # 槽位前进才允许再次触发
    assert len(second.evaluate_and_fire({"task_id": "t1"}, now=1_800_000_122.0)) == 1
    second.store.close()


def test_service_stats():
    factory = RecordingFactory()
    service = TriggerService(open_store(":memory:"), task_factory=factory)
    service.store.create(make_trigger("interval", {"interval_sec": 60}, task_id="t1"))
    service.store.create(make_trigger("manual", {}, task_id="t2"))
    stats = service.stats()
    assert stats["total"] == 2
    assert stats["enabled"] == 2
    assert stats["by_kind"]["interval"] == 1
