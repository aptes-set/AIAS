"""S8-07：引擎级墙钟超时收尾链 + 统一 tick 调度器。

判据不是"函数存在"，而是**链真的走完**：

1. 正常任务（没到点）一个字都不写：不收尾、不写终态、相位停在 idle；
2. 墙钟耗尽 → 四阶段 settling→drain→verdict→terminal 全部走到，终态与原因码正确；
3. 重复触发幂等：同一个任务终态只写一次（换一个 chain 共享落库标记也一样）；
4. drain 超时 → 强制收尾（不装作优雅），drain 期间的结果照记、收尾后的迟到结果丢弃并计数；
5. settling 之后不再下发新 intent；
6. dispatch 的优先级确定性 + 两个 owner 抢同一任务只有一个拿到；
7. SQLite 状态跨重开不重复派发（租约到期后自愈）；
8. 时钟注入下没有任何真实 sleep；
9. 负向用例：非法配置 / 坏状态迁移 / 租约过期不许出现"负等待"。

时间推进全部用注入时钟（``_Clock``）+ 注入 sleeper，测试本身不 sleep 真实时间；
被测对象不 mock —— 走的是真的 ``TimeoutChain`` / ``dispatch_next`` / ``RuntimeWorker.tick``。
"""
from __future__ import annotations

import asyncio
import sqlite3
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.runtime.dispatch import (  # noqa: E402
    DispatchConfig,
    MemoryDispatchStateStore,
    SQLiteDispatchStateStore,
    TickScheduler,
    classify_store_error,
    dispatch_lease_key,
    dispatch_next,
    pick_task,
)
from app.runtime.engine_timeout import (  # noqa: E402
    DeadlineConfig,
    IllegalPhaseTransition,
    MemoryTerminalStore,
    SQLiteTerminalStore,
    SettlePhase,
    SettleState,
    TaskDeadline,
    TimeoutChain,
    VerdictEvidence,
    final_verdict,
    parse_timestamp,
)
from app.runtime.intent_lease import InMemoryLeaseStore, IntentLease  # noqa: E402
from app.runtime.worker import RuntimeWorker  # noqa: E402

# ---------------------------------------------------------------- 测试桩


class _Clock:
    """注入时钟：一次"凭空过去 N 秒"（不发真实 sleep）。"""

    def __init__(self, start: float = 1_000.0) -> None:
        self.t = float(start)

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> float:
        self.t += float(seconds)
        return self.t


def _sleeper(clock: _Clock, log: list[float] | None = None):
    """注入 sleeper：把等待换成"时钟前进"，单测因此不花真实时间。"""

    def sleep(seconds: float) -> None:
        if log is not None:
            log.append(float(seconds))
        clock.advance(seconds)

    return sleep


def _recorder() -> tuple[list[tuple[str, str, str]], object]:
    calls: list[tuple[str, str, str]] = []

    def finalize(task_id: str, status: str, reason: str) -> bool:
        calls.append((task_id, status, reason))
        return True

    return calls, finalize


@pytest.fixture(autouse=True)
def _clean_engine_env(monkeypatch):
    """每个用例从"没配置"开始：默认不设墙钟预算、不进 SQLite、引擎层开启。"""
    for name in ("REDIS_URL", "AIAS_DISPATCH_STATE_DB", "AIAS_TASK_TIMEOUT_DB",
                 "AIAS_TASK_WALL_CLOCK_SEC", "AIAS_ENGINE_TICK",
                 "AIAS_DISPATCH_MAX_RETRY"):
        monkeypatch.delenv(name, raising=False)
    yield


# ---------------------------------------------------------------- 1) 正常任务


def test_normal_task_never_settles():
    """没到点的任务：不收敛、不写终态、相位停在 idle。"""
    clock = _Clock()
    calls, finalize = _recorder()
    chain = TimeoutChain(config=DeadlineConfig(wall_clock_sec=60), clock=clock,
                         finalize=finalize)
    chain.register("t-normal", created_at=clock(), now=clock())

    report = asyncio.run(chain.watchdog_scan(now=clock() + 10))

    assert report.expired == () and report.settled == ()
    assert report.checked == 1
    check = chain.check_deadline("t-normal", now=clock() + 10)
    assert check.expired is False
    assert check.reason == "deadline_not_reached"
    assert check.remaining == pytest.approx(50.0), "1000+60 的预算，过了 10 秒还剩 50"
    assert calls == [], "没到点不许写终态"
    assert chain.state("t-normal").phase is SettlePhase.IDLE
    assert chain.store.get("t-normal") is None
    assert chain.stats()["finalized"] == 0


# ---------------------------------------------------------------- 2) 四阶段


def test_wall_clock_exhaustion_runs_all_four_phases():
    """墙钟耗尽 → settling→drain→verdict→terminal，终态 stopped + 原因码。"""
    clock = _Clock()
    calls, finalize = _recorder()
    chain = TimeoutChain(
        config=DeadlineConfig(wall_clock_sec=30, drain_grace_sec=5, drain_poll_sec=1),
        clock=clock, sleeper=_sleeper(clock), finalize=finalize,
        evidence=lambda task_id: VerdictEvidence(evidence_ids=("ev-1", "ev-2")),
    )
    chain.register("t-1", created_at=clock(), now=clock())
    clock.advance(31)
    assert chain.check_deadline("t-1").expired is True

    report = asyncio.run(chain.watchdog_scan(now=clock()))

    assert report.expired == ("t-1",)
    assert [r.task_id for r in report.settled] == ["t-1"]
    settle = report.settled[0]
    assert settle.finalized is True and settle.already is False
    assert settle.phase_history == ("idle", "settling", "drain", "verdict", "terminal")
    assert settle.status == "stopped"
    assert settle.reason == "final_verdict_goal_unmet"
    assert settle.verdict is not None and settle.verdict.evidence_count == 2
    assert "wall_clock_exhausted" in settle.verdict.codes
    assert calls == [("t-1", "stopped", "final_verdict_goal_unmet")]
    assert chain.store.get("t-1").status == "stopped"


def test_final_verdict_maps_evidence_to_status_and_reason_codes():
    """终局判定只看证据：达成 / 被卡 / 没证据 / 强停 四种出口各给的码要对。"""
    met = final_verdict("t", evidence=VerdictEvidence(goal_met=True, evidence_ids=("e",)))
    assert (met.met, met.status, met.reason) == (True, "done", "final_verdict_goal_met")

    empty = final_verdict("t", evidence=VerdictEvidence())
    assert (empty.status, empty.reason) == ("stopped", "final_verdict_no_evidence")

    blocked = final_verdict("t", evidence=VerdictEvidence(blocked_reason="需要人工登录"))
    assert (blocked.status, blocked.reason) == ("failed", "final_verdict_blocked")

    forced = final_verdict("t", evidence=VerdictEvidence(findings=2), drain_forced=True)
    assert (forced.status, forced.reason) == ("stopped", "drain_timeout_forced")
    assert "wall_clock_exhausted" in forced.codes
    assert "final_verdict_goal_unmet" in forced.codes


# ---------------------------------------------------------------- 3) 幂等


def test_repeated_timeout_finalizes_exactly_once():
    """同一任务重复超时只收尾一次：本地 + 落库两道闸门，换进程也一样。"""
    clock = _Clock()
    calls, finalize = _recorder()
    store = MemoryTerminalStore()

    def make_chain() -> TimeoutChain:
        return TimeoutChain(config=DeadlineConfig(wall_clock_sec=10), clock=clock,
                            store=store, finalize=finalize,
                            evidence=lambda task_id: VerdictEvidence(evidence_ids=("e",)))

    first = make_chain()
    first.register("t-1", created_at=clock(), now=clock())
    clock.advance(11)

    once = asyncio.run(first.settle("t-1"))
    twice = asyncio.run(first.settle("t-1"))

    assert once.finalized is True and once.already is False
    assert twice.finalized is False and twice.already is True
    assert twice.reason in ("already_terminal", "final_verdict_goal_unmet")
    assert len(calls) == 1, "终态只许写一次"
    assert len(store.all()) == 1

    # 模拟重启：新 chain 共享同一个落库标记 → 依然不写第二次
    second = make_chain()
    second.register("t-1", created_at=clock() - 100, now=clock())
    after_restart = asyncio.run(second.settle("t-1"))
    assert after_restart.finalized is False and after_restart.already is True
    assert len(calls) == 1, "跨重启也必须幂等"


# ---------------------------------------------------------------- 4) drain 强停


def test_drain_timeout_forces_settle_and_counts_late_results():
    """drain 超时 → 硬停后强制收尾；drain 中的结果照记，收尾后的迟到结果丢弃并计数。"""
    clock = _Clock()
    calls, finalize = _recorder()
    holder: dict[str, TimeoutChain] = {}
    inflight_calls = {"n": 0}

    def inflight(task_id: str) -> int:
        inflight_calls["n"] += 1
        if inflight_calls["n"] == 2:      # drain 轮询期间到账的一条结果
            holder["chain"].record_result(task_id, intent_id="i-during", outcome="done")
        return 1                          # 永远有在跑的 run → 必然撞上 drain 超时

    chain = TimeoutChain(
        config=DeadlineConfig(wall_clock_sec=10, drain_grace_sec=4, drain_poll_sec=1,
                              hard_stop_wait_sec=1, max_drain_polls=100),
        clock=clock, sleeper=_sleeper(clock), inflight=inflight, finalize=finalize,
        evidence=lambda task_id: VerdictEvidence(evidence_ids=("e-1",)),
        cancel=lambda task_id: True,
    )
    holder["chain"] = chain
    chain.register("t-slow", created_at=clock(), now=clock())
    clock.advance(11)

    settle = asyncio.run(chain.settle("t-slow"))

    assert settle.drain is not None and settle.drain.forced is True
    assert settle.status == "stopped"
    assert settle.reason == "drain_timeout_forced", "被硬停就得说实话，不许装作优雅收尾"
    assert settle.results_during_drain >= 1, "drain 期间的结果必须照样记账"
    assert calls == [("t-slow", "stopped", "drain_timeout_forced")]

    late = chain.record_result("t-slow", intent_id="i-late", outcome="done")
    assert late.dropped is True and late.counted is False
    state = chain.state("t-slow")
    assert state.late_results == 1, "收尾后的迟到结果必须被计数"
    assert chain.stats()["late_results_dropped"] == 1

    kinds = [event["kind"] for event in chain.drain_events()]
    assert "drain_forced" in kinds
    assert "result_accounted" in kinds
    assert "late_result_dropped" in kinds
    assert "settled" in kinds


# ---------------------------------------------------------------- 5) settling 闸门


def test_settling_stops_further_dispatch():
    """settling 一翻，can_dispatch/begin_operation/dispatch_next 三处都不许再下发。"""
    clock = _Clock()
    chain = TimeoutChain(config=DeadlineConfig(wall_clock_sec=10), clock=clock)
    chain.register("t-busy", created_at=clock(), now=clock())
    assert chain.can_dispatch("t-busy") is True

    assert chain.mark_settling("t-busy") is True
    assert chain.mark_settling("t-busy") is False, "只有第一个调用者拿到开关"
    assert chain.is_settling("t-busy") is True
    assert chain.can_dispatch("t-busy") is False
    assert chain.begin_operation("t-busy") is False

    executed: list[str] = []

    async def execute(candidate) -> dict:
        executed.append(candidate.task_id)
        return {"ok": True}

    result = asyncio.run(dispatch_next(
        [{"taskId": "t-busy", "state": "running"}], execute=execute, clock=clock,
        settling={"t-busy"}))

    assert result.dispatched is False and result.outcome == "empty"
    assert executed == [], "收尾中的任务不许再被下发"


# ---------------------------------------------------------------- 6) 时钟/负等待


def test_expired_deadline_remaining_is_zero_never_negative():
    """租约/期限过期 → 剩余按 0 算，不许出现"负等待"把调度器卡死。"""
    deadline = TaskDeadline("t", created_at=100.0, budget_sec=10.0)
    assert deadline.remaining(500.0) == 0.0, "过期就是 0，不是 -390"
    assert deadline.expired(500.0) is True

    clock = _Clock(500.0)
    chain = TimeoutChain(config=DeadlineConfig(wall_clock_sec=10), clock=clock)
    chain.register("t", created_at=100.0, now=clock())
    check = chain.check_deadline("t")
    assert check.expired is True and check.remaining == 0.0
    assert check.reason == "wall_clock_exhausted"

    no_budget = TaskDeadline("t2", created_at=100.0, budget_sec=0.0)
    assert no_budget.remaining(10_000.0) == float("inf")
    assert no_budget.expired(10_000.0) is False, "没预算的任务永不过期"


def test_no_real_sleep_when_clock_and_sleeper_are_injected(monkeypatch):
    """注入时钟 + 注入 sleeper 时，time.sleep / asyncio.sleep 一次都不许被调用。"""
    clock = _Clock()

    def boom(*args, **kwargs):
        raise AssertionError("真实 sleep 被调用了：注入时钟下不该 sleep")

    async def aboom(*args, **kwargs):
        raise AssertionError("asyncio.sleep 被调用了：注入 sleeper 下不该 sleep")

    monkeypatch.setattr(time, "sleep", boom)
    monkeypatch.setattr(asyncio, "sleep", aboom)

    chain = TimeoutChain(
        config=DeadlineConfig(wall_clock_sec=5, drain_grace_sec=3, drain_poll_sec=1,
                              hard_stop_wait_sec=1),
        clock=clock, sleeper=_sleeper(clock), inflight=lambda task_id: 1,
        cancel=lambda task_id: True, evidence=lambda task_id: VerdictEvidence(),
    )
    chain.register("t", created_at=clock(), now=clock())
    clock.advance(6)

    settle = asyncio.run(chain.settle("t"))

    assert settle.drain.forced is True
    assert settle.reason == "drain_timeout_forced"


# ---------------------------------------------------------------- 7) 负向：配置/迁移


def test_invalid_deadline_config_is_rejected():
    """非法配置必须炸：负数、越界上限、bool 冒充数字。"""
    for kwargs in ({"wall_clock_sec": -1}, {"drain_grace_sec": -5},
                   {"drain_poll_sec": -0.1}, {"hard_stop_wait_sec": -1},
                   {"max_drain_polls": -1}):
        with pytest.raises(ValueError):
            DeadlineConfig(**kwargs)
    with pytest.raises(TypeError):
        DeadlineConfig(wall_clock_sec=True)


def test_invalid_dispatch_config_is_rejected():
    for kwargs in ({"stagnation_k": 0}, {"max_retry": -1}, {"max_per_tick": 0},
                   {"heartbeat_sec": -1}, {"retry_backoff_sec": -1}):
        with pytest.raises(ValueError):
            DispatchConfig(**kwargs)
    with pytest.raises(TypeError):
        DispatchConfig(max_per_tick=True)


def test_illegal_phase_transition_raises():
    """坏状态迁移必须抛 IllegalPhaseTransition（跳阶段 / 未 settling 就 drain）。"""
    state = SettleState(task_id="t")
    assert state.phase is SettlePhase.IDLE
    with pytest.raises(IllegalPhaseTransition):
        state.advance(SettlePhase.TERMINAL)          # 跳阶段
    with pytest.raises(IllegalPhaseTransition):
        state.advance("nonsense")                    # 不存在的相位

    chain = TimeoutChain(config=DeadlineConfig(wall_clock_sec=10), clock=_Clock())
    chain.register("t", created_at=1_000.0, now=1_000.0)
    with pytest.raises(IllegalPhaseTransition):
        asyncio.run(chain.drain("t"))                # 没 settling 不许 drain

    chain.mark_settling("t")
    report = asyncio.run(chain.drain("t"))           # 合法路径不抛
    assert report.forced is False and report.remaining_inflight == 0


def test_parse_timestamp_is_strict_but_tolerates_iso():
    assert parse_timestamp(1000.0) == 1000.0
    assert parse_timestamp(1_000_000_000_000) == 1_000_000_000.0     # 毫秒
    assert parse_timestamp("1000") == 1000.0
    a = parse_timestamp("2026-12-14T00:00:00Z")
    b = parse_timestamp("2026-12-15T00:00:00Z")
    assert a is not None and b is not None and b - a == 86_400.0
    assert parse_timestamp("garbage", default=None) is None


# ---------------------------------------------------------------- 8) 落库幂等


def test_sqlite_terminal_store_claims_once_across_reopen(tmp_path):
    """终态标记落 SQLite：跨重开也只有一个调用者能抢到写权（复活要显式 forget）。"""
    db = tmp_path / "terminal.db"
    first = SQLiteTerminalStore(str(db))
    assert first.claim("t1", status="stopped", reason="wall_clock_exhausted",
                       at=1.0, codes=("wall_clock_exhausted",)) is True
    assert first.claim("t1", status="done", reason="x", at=2.0) is False
    first.close()

    second = SQLiteTerminalStore(str(db))
    record = second.get("t1")
    assert record is not None and record.status == "stopped"
    assert second.claim("t1", status="done", reason="y", at=3.0) is False
    assert second.forget("t1") is True
    assert second.claim("t1", status="done", reason="revived", at=4.0) is True
    second.close()


# ---------------------------------------------------------------- 9) 挑选/派发


def test_pick_task_orders_by_priority_then_creation_then_id():
    """确定性排序：优先级降序 → 先来 → 按 id；输入顺序不影响结果。"""
    clock = _Clock()
    tasks = [
        {"taskId": "b", "state": "running", "priority": 5, "createdAt": 200.0},
        {"taskId": "a", "state": "running", "priority": 5, "createdAt": 100.0},
        {"taskId": "z", "state": "running", "priority": 9, "createdAt": 900.0},
        {"taskId": "c", "state": "running", "priority": 0, "createdAt": 50.0},
    ]

    def drain_order(items):
        order: list[str] = []
        excluded: set[str] = set()
        for _ in range(len(items)):
            decision = pick_task(items, now=clock(), busy=excluded)
            order.append(decision.task_id)
            excluded.add(decision.task_id)
        return order

    assert drain_order(tasks) == ["z", "a", "b", "c"]
    assert drain_order(list(reversed(tasks))) == ["z", "a", "b", "c"], "输入顺序不影响结果"

    second = pick_task(tasks, now=clock(), busy={"z"})
    assert second.task_id == "a"
    assert dict(second.skipped)["z"] == "busy"


def test_pick_task_reports_why_each_candidate_is_skipped():
    clock = _Clock()
    tasks = [
        {"taskId": "done", "state": "done"},
        {"taskId": "login", "state": "running", "mode": "login"},
        {"taskId": "busy", "state": "running"},
        {"taskId": "settling", "state": "running"},
        {"taskId": "expired", "state": "running", "timeoutSeconds": 10, "createdAt": 900.0},
        {"taskId": "broke", "state": "running", "budget": {"tokens_remaining": 0}},
    ]
    decision = pick_task(tasks, now=clock(), busy={"busy"}, settling={"settling"})
    assert decision.picked is False and decision.reason == "all_skipped"
    assert decision.examined == 6
    reasons = dict(decision.skipped)
    assert reasons["done"] == "not_runnable"
    assert reasons["login"] == "human_handoff"
    assert reasons["busy"] == "busy"
    assert reasons["settling"] == "settling"
    assert reasons["expired"] == "wall_clock_exhausted"
    assert reasons["broke"] == "tokens_exhausted"

    with_ok = pick_task(tasks + [{"taskId": "ok", "state": "running"}], now=clock(),
                        busy={"busy"}, settling={"settling"})
    assert with_ok.task_id == "ok", "有可跑的就要挑出来"


def test_dispatch_next_returns_empty_result_instead_of_raising():
    """没有可跑任务是正常结局：返回空结果、不抛异常。"""
    clock = _Clock()
    executed: list[str] = []

    async def execute(candidate) -> dict:
        executed.append(candidate.task_id)
        return {"ok": True}

    empty = asyncio.run(dispatch_next([], execute=execute, clock=clock,
                                      store=MemoryDispatchStateStore()))
    assert empty.dispatched is False and empty.outcome == "empty"
    assert bool(empty) is False

    filtered = asyncio.run(dispatch_next([{"taskId": "x", "state": "done"}],
                                         execute=execute, clock=clock))
    assert filtered.outcome == "empty" and filtered.reason == "all_skipped"
    assert executed == []


def test_two_owners_race_and_only_one_gets_the_task():
    """两个 owner 抢同一任务：租约 CAS 只有一个拿到，执行体只跑一次。"""
    clock = _Clock()
    store = MemoryDispatchStateStore()
    lease = IntentLease(InMemoryLeaseStore(), clock=clock)   # 租约也用注入时钟
    executed: list[str] = []

    async def execute(candidate) -> dict:
        executed.append(candidate.task_id)
        return {"ok": True}

    config = DispatchConfig(dispatch_lease_ttl=60.0)
    task = [{"taskId": "t-race", "state": "running"}]

    async def scenario():
        a = await dispatch_next(task, execute=execute, lease=lease, store=store,
                                config=config, clock=clock, holder="w-a")
        b = await dispatch_next(task, execute=execute, lease=lease, store=store,
                                config=config, clock=clock, holder="w-b")
        holder = await lease.lease_holder(dispatch_lease_key("t-race"))
        return a, b, holder

    a, b, holder = asyncio.run(scenario())
    assert a.dispatched is True and a.outcome == "dispatched"
    assert b.dispatched is False and b.outcome == "lease_lost"
    assert executed == ["t-race"], "同一任务只许被执行一次"
    assert holder == "w-a"
    assert store.get("t-race") is not None


def test_expired_dispatch_lease_lets_the_next_owner_in():
    """租约过期后必须能再派（"负等待"会把任务永久卡死）。"""
    clock = _Clock()
    lease = IntentLease(InMemoryLeaseStore(), clock=clock)   # 租约也用注入时钟
    store = MemoryDispatchStateStore()
    config = DispatchConfig(dispatch_lease_ttl=30.0)
    executed: list[str] = []

    async def execute(candidate) -> dict:
        executed.append(candidate.task_id)
        return {"ok": True}

    task = [{"taskId": "t", "state": "running"}]

    async def scenario():
        first = await dispatch_next(task, execute=execute, lease=lease, store=store,
                                    config=config, clock=clock, holder="w-a")
        clock.advance(5)                       # 租约内
        still = await dispatch_next(task, execute=execute, lease=lease, store=store,
                                    config=config, clock=clock, holder="w-b")
        clock.advance(100)                     # 租约早过期
        after = await dispatch_next(task, execute=execute, lease=lease, store=store,
                                    config=config, clock=clock, holder="w-b")
        return first, still, after

    first, still, after = asyncio.run(scenario())
    assert first.dispatched is True
    assert still.outcome == "lease_lost"
    assert after.dispatched is True, "租约过期后必须能再派"
    assert executed == ["t", "t"]


# ---------------------------------------------------------------- 10) 落库/重启


def test_sqlite_dispatch_state_survives_reopen_without_duplicate(tmp_path):
    """SQLite 落库：重开之后租约还活着 → 拒绝重复派发；判 stale 之后自愈。"""
    db = tmp_path / "dispatch.db"
    first = SQLiteDispatchStateStore(str(db))
    record = first.claim_dispatch("t-1", holder="w-a", at=100.0, lease_seconds=60.0)
    assert record is not None and record.attempts == 1
    assert first.claim_dispatch("t-1", holder="w-b", at=110.0, lease_seconds=60.0) is None
    first.close()

    second = SQLiteDispatchStateStore(str(db))
    assert second.dispatched_ids() == ("t-1",)
    assert second.claim_dispatch("t-1", holder="w-b", at=120.0,
                                 lease_seconds=60.0) is None, "重开也不许重复派发"
    assert second.get("t-1").holder == "w-a"
    assert second.reset_stale(now=400.0) == ("t-1",)
    reclaimed = second.claim_dispatch("t-1", holder="w-b", at=401.0, lease_seconds=60.0)
    assert reclaimed is not None and reclaimed.attempts == 2
    second.close()


@pytest.mark.parametrize("kind", ["memory", "sqlite"])
def test_dispatch_store_implementations_agree(tmp_path, kind):
    """内存版与 SQLite 版逐点一致（同一套断言跑两边）。"""
    store = (MemoryDispatchStateStore() if kind == "memory"
             else SQLiteDispatchStateStore(str(tmp_path / "d.db")))
    assert store.get("t") is None
    assert store.claim_dispatch("t", holder="w", at=10.0, lease_seconds=5.0).attempts == 1
    assert store.claim_dispatch("t", holder="w2", at=12.0, lease_seconds=5.0) is None
    store.mark_failed("t", at=13.0, reason="boom", retry_at=30.0)
    assert store.get("t").state == "failed"
    assert store.claim_dispatch("t", holder="w", at=20.0, lease_seconds=5.0) is None
    assert store.claim_dispatch("t", holder="w", at=31.0, lease_seconds=5.0).attempts == 2
    store.mark_done("t", at=32.0)
    assert store.get("t").state == "done"
    assert store.claim_dispatch("t", holder="w", at=33.0, lease_seconds=5.0) is not None
    store.close()


# ---------------------------------------------------------------- 11) 错误分类/重试


def test_store_error_classification_retryable_vs_not():
    """FK/唯一冲突可重试；NOT NULL/表不存在/权限/未知错误不可重试。"""
    unique = sqlite3.IntegrityError("UNIQUE constraint failed: dispatch_state.task_id")
    assert classify_store_error(unique).retryable is True
    assert classify_store_error(unique).code == "unique_violation"

    foreign = sqlite3.IntegrityError("FOREIGN KEY constraint failed")
    assert classify_store_error(foreign).retryable is True
    assert classify_store_error(foreign).code == "foreign_key_violation"

    not_null = sqlite3.IntegrityError("NOT NULL constraint failed: dispatch_state.state")
    assert classify_store_error(not_null).retryable is False

    locked = sqlite3.OperationalError("database is locked")
    assert classify_store_error(locked).retryable is True

    class _PgConflict(Exception):
        pgcode = "23505"

    class _PgUndefined(Exception):
        pgcode = "42P01"

    assert classify_store_error(_PgConflict("duplicate key")).retryable is True
    assert classify_store_error(_PgUndefined("relation does not exist")).retryable is False
    assert classify_store_error(ConnectionError("reset by peer")).retryable is True
    assert classify_store_error(ValueError("boom")).retryable is False


def test_dispatch_retries_retryable_store_error_then_succeeds():
    """可重试的存储错误要退避重试（唯一冲突多半是对面先写了），不该判成故障。"""
    clock = _Clock()

    class _FlakyStore(MemoryDispatchStateStore):
        def __init__(self) -> None:
            super().__init__()
            self.failures = 1

        def claim_dispatch(self, task_id, *, holder, at, lease_seconds=0.0):
            if self.failures:
                self.failures -= 1
                raise sqlite3.IntegrityError("UNIQUE constraint failed: dispatch_state.task_id")
            return super().claim_dispatch(task_id, holder=holder, at=at,
                                          lease_seconds=lease_seconds)

    store = _FlakyStore()
    events: list[dict] = []

    async def execute(candidate) -> dict:
        return {"ok": True}

    result = asyncio.run(dispatch_next(
        [{"taskId": "t", "state": "running"}], execute=execute, store=store,
        config=DispatchConfig(max_retry=2), clock=clock, sleeper=_sleeper(clock),
        on_event=events.append))

    assert result.dispatched is True
    assert store.get("t").state == "done"
    assert any(event["kind"] == "store_error" for event in events)


def test_dispatch_classifies_execute_failures():
    """执行体报错也走同一套分类：不可重试 → abandoned；可重试 → 退避等下一轮。"""
    clock = _Clock()
    store = MemoryDispatchStateStore()

    async def bad(candidate) -> dict:
        raise ValueError("bad task payload")

    failed = asyncio.run(dispatch_next([{"taskId": "t1", "state": "running"}],
                                       execute=bad, store=store, clock=clock))
    assert failed.dispatched is False and failed.outcome == "failed"
    assert store.get("t1").state == "abandoned"

    def locked(candidate) -> dict:
        raise sqlite3.OperationalError("database is locked")

    retry = asyncio.run(dispatch_next([{"taskId": "t2", "state": "running"}],
                                      execute=locked, store=store, clock=clock))
    assert retry.outcome == "retry"
    assert store.get("t2").state == "failed"
    assert store.get("t2").not_before > clock()


# ---------------------------------------------------------------- 12) 空转/心跳/tick


def test_stagnation_marks_task_and_hands_off_to_timeout_chain():
    """连续 k 次无进展 → stagnation 标记 + 交给超时链（不自己终止任务）。"""
    clock = _Clock()
    chain = TimeoutChain(config=DeadlineConfig(wall_clock_sec=10, drain_grace_sec=3),
                         clock=clock)
    scheduler = TickScheduler(config=DispatchConfig(stagnation_k=2, heartbeat_sec=10),
                              clock=clock, timeout=chain)
    chain.register("t-stuck", created_at=clock(), now=clock())

    first = scheduler.note_progress("t-stuck", progressed=False, now=clock())
    assert first.consecutive == 1 and first.triggers == 0
    second = scheduler.note_progress("t-stuck", progressed=False, now=clock())
    assert second.consecutive == 2 and second.triggers == 1

    assert "stagnation" in [event["kind"] for event in scheduler.drain_events()]
    assert "stagnation_handoff" in [event["kind"] for event in chain.drain_events()]
    assert scheduler.stats()["stagnations"] == 1
    assert chain.stats()["tasks"] == 1, "空转只交接，不许自己收尾"
    assert chain.store.get("t-stuck") is None

    recovered = scheduler.note_progress("t-stuck", progressed=True, now=clock())
    assert recovered.consecutive == 0


def test_heartbeat_respects_interval_and_reports_stale():
    clock = _Clock(1_000.0)
    scheduler = TickScheduler(config=DispatchConfig(heartbeat_sec=10), clock=clock)
    assert scheduler.heartbeat()["beats"] == 1
    clock.advance(5)
    assert scheduler.heartbeat()["beats"] == 1, "间隔内不刷拍"
    assert scheduler.heartbeat_stale() is False
    clock.advance(6)
    assert scheduler.heartbeat()["beats"] == 2
    clock.advance(11)
    assert scheduler.heartbeat_stale() is True


def test_tick_reports_heartbeat_dispatch_and_timeouts_together():
    """一次 tick 把心跳、派发、超时扫描都走一遍，结论都在 TickReport 里。"""
    clock = _Clock()
    calls, finalize = _recorder()
    chain = TimeoutChain(config=DeadlineConfig(wall_clock_sec=10), clock=clock,
                         finalize=finalize,
                         evidence=lambda task_id: VerdictEvidence(evidence_ids=("e",)))
    scheduler = TickScheduler(config=DispatchConfig(heartbeat_sec=30), clock=clock,
                              timeout=chain)

    async def execute(candidate) -> dict:
        return {"ok": True}

    chain.register("t-old", created_at=clock() - 100, now=clock())
    report = asyncio.run(scheduler.tick(
        [{"taskId": "t-new", "state": "running"}], execute=execute, scan_timeouts=True,
        tasks=[{"taskId": "t-old", "state": "running", "createdAt": clock() - 100}]))

    assert report.heartbeat["beats"] == 1
    assert report.dispatch.dispatched is True
    assert report.settled_ids == ("t-old",)
    assert calls == [("t-old", "stopped", "final_verdict_goal_unmet")]
    assert scheduler.stats()["settled"] == 1


# ---------------------------------------------------------------- 13) worker 接线


class _WiringClient:
    """backend 最小桩：list/finalize/get_context 都要有（引擎层真的会调它们）。"""

    def __init__(self, tasks: list[dict]) -> None:
        self.tasks = [dict(task) for task in tasks]
        self.finalized: list[tuple[str, str]] = []
        self.transitions: list[tuple[str, str]] = []
        self.state = {"steps": 0, "seconds_spent": 0, "tokens_spent": 0,
                      "context": {"evidence_ids": ["ev-1"]}}

    async def list_tasks(self, state: str, limit: int = 50) -> list[dict]:
        return [task for task in self.tasks if task.get("state") == state]

    async def finalize(self, task_id: str, reason: str) -> dict:
        self.finalized.append((task_id, reason))
        return {"taskId": task_id}

    async def transition(self, task_id: str, to_state: str, *, actor: str = "runtime",
                         reason: str = "", metadata=None) -> dict:
        self.transitions.append((task_id, to_state))
        return {"taskId": task_id, "state": to_state}

    async def append_event(self, task_id: str, event_type: str, payload) -> dict:
        return {"type": event_type}

    async def get_context(self, task_id: str) -> dict:
        return dict(self.state)

    async def put_context(self, task_id: str, *, context=None, steps=None,
                          seconds_spent=None, tokens_spent=None) -> dict:
        return dict(self.state)


class _WiringRuntime:
    """执行体桩：只记调了哪些任务、按什么顺序（用来验证派发顺序）。"""

    def __init__(self) -> None:
        self.steps: list[str] = []

    async def step(self, task_id: str, budget: dict | None = None,
                   user_intent: str = "") -> dict:
        self.steps.append(task_id)
        return {"ok": True, "usage": {}, "frame": {"decision": "continue"}}


def _worker(client, runtime) -> RuntimeWorker:
    return RuntimeWorker(client=client, runtime=runtime, interval=0)


def test_worker_tick_settles_expired_task_and_writes_terminal_once(monkeypatch):
    """接线实证：worker.tick 真的把超时任务收尾（client.finalize 被调用），且幂等。"""
    monkeypatch.setenv("AIAS_TASK_WALL_CLOCK_SEC", "5")
    now = time.time()
    client = _WiringClient([{"taskId": "t-exp", "mode": "recon", "state": "running",
                             "createdAt": now - 100.0}])
    runtime = _WiringRuntime()
    worker = _worker(client, runtime)

    asyncio.run(worker.tick())

    assert len(client.finalized) == 1, "到点的任务必须真的被写回终态"
    task_id, reason = client.finalized[0]
    assert task_id == "t-exp"
    assert reason.startswith("engine_timeout:")
    assert "wall_clock_exhausted" in reason
    assert runtime.steps == [], "已收尾的任务不许再下发新 intent"

    asyncio.run(worker.tick())
    assert len(client.finalized) == 1, "第二 tick 不许重复写终态"
    assert runtime.steps == []


def test_worker_tick_processes_tasks_in_dispatch_priority_order():
    """接线实证：本 tick 的处理顺序由 dispatch 决定（不是后端返回顺序）。"""
    client = _WiringClient([
        {"taskId": "low", "state": "running", "priority": 1},
        {"taskId": "high", "state": "running", "priority": 9},
        {"taskId": "mid", "state": "running", "priority": 5},
    ])
    runtime = _WiringRuntime()
    worker = _worker(client, runtime)

    asyncio.run(worker.tick())

    assert runtime.steps == ["high", "mid", "low"]


def test_engine_tick_switch_off_keeps_legacy_behaviour(monkeypatch):
    """AIAS_ENGINE_TICK=0：不收起尾、不排序，行为与接线前一致。"""
    monkeypatch.setenv("AIAS_TASK_WALL_CLOCK_SEC", "5")
    monkeypatch.setenv("AIAS_ENGINE_TICK", "0")
    now = time.time()
    client = _WiringClient([
        {"taskId": "t-exp", "state": "running", "priority": 3, "createdAt": now - 100.0},
        {"taskId": "t-b", "state": "running", "priority": 9},
    ])
    runtime = _WiringRuntime()
    worker = _worker(client, runtime)

    asyncio.run(worker.tick())

    assert client.finalized == [], "关掉引擎层就不许有超时收尾"
    assert runtime.steps == ["t-exp", "t-b"], "关掉引擎层就按后端原顺序处理"


def test_engine_tick_degrades_when_worker_client_breaks():
    """引擎层异常不许拖垮推理 tick：照旧处理任务（降级可见但不致命）。"""

    class _Broken(_WiringClient):
        async def get_context(self, task_id: str) -> dict:
            raise RuntimeError("backend down")

    client = _Broken([{"taskId": "t1", "state": "running"}])
    runtime = _WiringRuntime()
    worker = _worker(client, runtime)

    asyncio.run(worker.tick())

    assert runtime.steps == ["t1"]
