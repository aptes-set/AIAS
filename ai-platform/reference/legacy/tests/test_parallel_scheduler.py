"""S2.5-03 并行调度器：N=3 真并发、每个意图只被执行一次、崩溃隔离、优雅停机。

判据（不是"配了常量就算并行"）：
1. 10 个意图 × 3 worker：每个意图被执行**恰好一次**（CAS 抢执行权），且峰值并发
   真的是 3 —— 执行体停在 ``await`` 上时另外两个 worker 也在跑；
2. ``max_workers=1`` 时峰值并发只能是 1（串行）；
3. 一个意图抛异常只算它失败，别的意图照样被消费（worker 协程不跟着死）；
4. ``shutdown()`` 之后 ``asyncio.all_tasks()`` 里不许留下调度器起的协程；
5. ``max_workers`` 越界（0 / 33）抛 ``ValueError``，不静默夹到边界；
6. CAS 抢不到别人持有的意图 → skip 掉去拿下一个（不重试、不重复执行）。

用 ``asyncio.run`` 显式跑协程（与 tests/test_cost_wall.py 一致的风格）。
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.runtime.intent_lease import InMemoryLeaseStore, IntentLease  # noqa: E402
from reference.legacy.scheduler import (  # noqa: E402
    DEFAULT_MAX_WORKERS,
    MAX_WORKERS,
    WorkerPhase,
    ParallelScheduler,
    SchedulerConfig,
)


def _recorder(sleep: float = 0.02, boom: set[str] | None = None):
    """执行体桩：记次数、测峰值并发、按指令抛异常。"""
    seen: dict[str, int] = {}
    live = {"now": 0, "peak": 0}
    order: list[str] = []

    async def execute(intent):
        seen[intent.intent_id] = seen.get(intent.intent_id, 0) + 1
        order.append(intent.intent_id)
        live["now"] += 1
        live["peak"] = max(live["peak"], live["now"])
        try:
            await asyncio.sleep(sleep)
            if boom and intent.intent_id in boom:
                raise RuntimeError(f"boom:{intent.intent_id}")
            return {"intent_id": intent.intent_id}
        finally:
            live["now"] -= 1

    return seen, live, order, execute


# ---------------------------------------------------------------- 1) 真并行
def test_ten_intents_are_eaten_by_three_workers_exactly_once():
    async def scenario():
        seen, live, _order, execute = _recorder()
        scheduler = ParallelScheduler(
            config=SchedulerConfig(max_workers=3, poll_interval=0.005),
            execute=execute,
            intents=[f"i{n}" for n in range(10)],
            name="t3",
        )
        stats = await scheduler.run()
        return seen, live, stats

    seen, live, stats = asyncio.run(scenario())
    assert sorted(seen) == [f"i{n}" for n in range(10)], "10 个意图都要被消费"
    assert all(count == 1 for count in seen.values()), "同一意图只许执行一次（CAS）"
    assert live["peak"] == 3, f"3 个 worker 必须同时跑，实测峰值 {live['peak']}"
    assert stats.max_workers == 3 and len(stats.workers) == 3
    assert stats.processed == 10 and stats.failed == 0
    assert stats.dispatched == 10 and stats.queued == 0


def test_single_worker_is_serial():
    async def scenario():
        seen, live, _order, execute = _recorder(sleep=0.01)
        scheduler = ParallelScheduler(
            config=SchedulerConfig(max_workers=1, poll_interval=0.005),
            execute=execute,
            intents=[f"i{n}" for n in range(5)],
            name="t1",
        )
        stats = await scheduler.run()
        return seen, live, stats

    seen, live, stats = asyncio.run(scenario())
    assert live["peak"] == 1, "N=1 时不许出现并发（峰值只能是 1）"
    assert len(seen) == 5 and stats.processed == 5


def test_planner_expands_backlog_but_never_executes():
    async def scenario():
        seen, _live, _order, execute = _recorder(sleep=0.005)
        planned = {"rounds": 0}
        planner_calls: list[str] = []

        async def plan():
            planned["rounds"] += 1
            planner_calls.append("plan")
            return ["p1", "p2"] if planned["rounds"] == 1 else []

        scheduler = ParallelScheduler(
            config=SchedulerConfig(max_workers=2, poll_interval=0.005),
            execute=execute, plan=plan, name="tp",
        )
        stats = await scheduler.run()
        return seen, planner_calls, stats

    seen, planner_calls, stats = asyncio.run(scenario())
    assert sorted(seen) == ["p1", "p2"], "planner 扩出来的意图要被 worker 执行"
    assert planner_calls, "planner 必须真被调用过（扩节点）"
    assert stats.planned == 2 and stats.planner_rounds >= 1


# ---------------------------------------------------------------- 2) 崩溃隔离
def test_one_failing_intent_does_not_stop_the_others():
    async def scenario():
        seen, _live, _order, execute = _recorder(sleep=0.005, boom={"i3"})
        scheduler = ParallelScheduler(
            config=SchedulerConfig(max_workers=3, poll_interval=0.005),
            execute=execute,
            intents=[f"i{n}" for n in range(10)],
            name="tb",
        )
        stats = await scheduler.run()
        return seen, stats, scheduler.drain_events()

    seen, stats, events = asyncio.run(scenario())
    assert len(seen) == 10, "一个意图炸了，别的 9 个照样要跑"
    assert seen["i3"] == 1
    assert stats.processed == 9 and stats.failed == 1, "失败只记在这一个意图上"
    failed = [e for e in events if e["outcome"] == "failed"]
    assert len(failed) == 1 and failed[0]["intent_id"] == "i3"
    assert "RuntimeError" in failed[0]["error"]


def test_claim_conflict_is_skipped_not_retried():
    async def scenario():
        store = InMemoryLeaseStore()
        lease = IntentLease(store)
        # 模拟"另一个 worker 已经持有 busy 的执行权"
        assert (await lease.acquire_intent("busy", "other-worker")).ok is True

        seen, _live, _order, execute = _recorder(sleep=0.005)
        scheduler = ParallelScheduler(
            config=SchedulerConfig(max_workers=2, poll_interval=0.005),
            execute=execute, lease=lease, intents=["busy", "free"], name="tc",
        )
        stats = await scheduler.run()
        return seen, stats

    seen, stats = asyncio.run(scenario())
    assert seen == {"free": 1}, "抢不到执行权的意图不许被执行（CAS 失败 → 下一个）"
    assert stats.skipped == 1 and stats.processed == 1


# ---------------------------------------------------------------- 3) 优雅停机
def test_shutdown_leaves_no_pending_tasks():
    async def scenario():
        baseline = {t for t in asyncio.all_tasks() if t is not asyncio.current_task()}
        seen, _live, _order, execute = _recorder(sleep=0.05)
        scheduler = ParallelScheduler(
            config=SchedulerConfig(max_workers=3, poll_interval=0.005),
            execute=execute, intents=[f"i{n}" for n in range(20)], name="ts",
        )
        await scheduler.start()
        await asyncio.sleep(0.02)          # 让 planner/worker 真起来并开始跑
        await scheduler.shutdown()
        leftover = [t for t in asyncio.all_tasks()
                    if t is not asyncio.current_task() and t not in baseline]
        return leftover, scheduler.stats(), seen

    leftover, stats, seen = asyncio.run(scenario())
    assert leftover == [], f"shutdown 后还有 pending task：{leftover}"
    assert all(w.phase is WorkerPhase.STOPPED for w in stats.workers)
    assert stats.queued + stats.processed + stats.skipped <= 20


# ---------------------------------------------------------------- 4) 参数校验
def test_max_workers_bounds_are_enforced():
    assert SchedulerConfig().max_workers == DEFAULT_MAX_WORKERS == 3
    assert SchedulerConfig(max_workers=1).max_workers == 1
    assert SchedulerConfig(max_workers=MAX_WORKERS).max_workers == MAX_WORKERS
    for bad in (0, -3, MAX_WORKERS + 1):
        with pytest.raises(ValueError):
            SchedulerConfig(max_workers=bad)
    with pytest.raises(TypeError):
        SchedulerConfig(max_workers=True)
    with pytest.raises(ValueError):
        SchedulerConfig(planner_slots=2)          # planner 只准一份（只扩节点）
    with pytest.raises(ValueError):
        SchedulerConfig(intent_lease_ttl=0)
    with pytest.raises(ValueError):
        SchedulerConfig(poll_interval=-1)
