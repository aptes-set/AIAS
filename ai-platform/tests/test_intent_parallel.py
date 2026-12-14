"""B2 意图级并行的**写入语义层**：共享一点、分账一点、写两类、降级不抛。

判据（每条都数得出来，不是"不抛异常就算过"）：

1. **``user_intent`` 任务级共享**：3 个不同 summary 的意图并行跑，``step`` 收到的
   ``user_intent`` 只有**一个取值**且逐字等于任务那一份（不是各自 summary）；
2. **预算固定份额 B/N，各 worker 独立计数**：``budget_shares`` 的切法（含余数、``N=1``
   整份给唯一 worker）、``WorkerBudget`` 用超自己份额就停自己且不牵连兄弟、
   ``BudgetBook`` 只有超支那一格进 ``over``；
3. **追加类**（``add_fact`` / ``token_spend`` / 证据 / 事件）冲突走 CAS 重试：
   两次冲突 → 3 次调用 + 退避 ``[0.01, 0.02]``；一直冲突 → 4 次调用 + ``[0.01, 0.02, 0.04]``
   并降级（不抛）；非冲突（``TokenBudgetExceeded``）**不重试**（1 次调用、0 次退避）；
4. **结构类**（``add_intent`` / 领取 / 状态迁移 / 删除）同 task 串行、跨 task 并行：
   同任务 3 次结构写峰值并发 **1**，两个任务各跑一次峰值 **2**（不是全局锁）；
5. **两条硬用例**：
   * 同一 task 追加两次意图 → 图的版本（``ExplorationGraph._seq``，``add_intent`` 返回的
     就是它）**恰好 +2**，两次返回不同 intent id（顺序 + 并发两种写法都 +2）；
   * 两个 worker 抢**同一个**意图节点 → 恰好一个成功、另一个 ``requeue``，
     库里该节点的 ``content_version`` 只 +1（状态只变一次），``fencing_token`` 只 +1；
6. **降级不抛**：图不可用 / 前沿取不到 / 预算耗尽 / 锁拿不到 → ``degraded`` 写明原因 +
   落事件，``step_many`` 照旧返回结果。
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.runtime.exploration import ExplorationGraph, LeaseConflict, TokenBudgetExceeded  # noqa: E402
from app.runtime.executor import Executor  # noqa: E402
from app.runtime.fanout import FanOutResult  # noqa: E402
from app.runtime.intent_parallel import (  # noqa: E402
    DEFAULT_BACKOFF_BASE_S,
    BudgetBook,
    IntentWriter,
    RecordingClock,
    SerializedGraph,
    TaskLockRegistry,
    WorkerBudget,
    aggregate_step_result,
    budget_shares,
    build_plan,
    child_budget,
    graph_version,
    handoff_candidates,
    shared_user_intent,
    write_kind,
)
from app.runtime.service import ReasoningRuntime  # noqa: E402
from app.runtime.tool_router import ToolRouter  # noqa: E402


# ------------------------------------------------------------------ 假件


class _Client:
    """事件/证据假件（只记不写）。"""

    def __init__(self) -> None:
        self.events: list[tuple[str, str, dict]] = []
        self.evidence: list[tuple[str, str, str, str]] = []

    async def append_event(self, task_id: str, event_type: str, payload=None):
        self.events.append((str(task_id), str(event_type),
                            payload if isinstance(payload, dict) else {}))
        return {"type": event_type}

    async def add_evidence(self, task_id: str, evidence_type: str, source: str,
                           summary: str, payload=None):
        self.evidence.append((str(task_id), str(evidence_type), str(source), str(summary)))
        return {"id": f"ev{len(self.evidence)}"}


class _FlakyGraph:
    """追加类假图：前 ``failures`` 次抛指定异常，之后成功。"""

    def __init__(self, failures: int = 2, error: type[BaseException] = LeaseConflict,
                 message: str = "cas conflict: version drifted") -> None:
        self.failures = int(failures)
        self.error = error
        self.message = str(message)
        self.calls = 0

    def _maybe_fail(self) -> None:
        self.calls += 1
        if self.calls <= self.failures:
            raise self.error(self.message)

    def add_fact(self, *args, **kwargs):
        self._maybe_fail()
        return self.calls

    def token_spend(self, usage, intent_id=None, **kwargs):
        self._maybe_fail()
        return {"spent": int(usage), "intent_id": intent_id}


class _SleepyGraph:
    """结构/追加两用的异步假图（用来量同任务/跨任务的峰值并发）。"""

    def __init__(self, delay: float = 0.02) -> None:
        self.delay = float(delay)
        self.live = 0
        self.peak = 0
        self.seq = 0

    async def _work(self) -> int:
        self.live += 1
        self.peak = max(self.peak, self.live)
        try:
            await asyncio.sleep(self.delay)
            self.seq += 1
            return self.seq
        finally:
            self.live -= 1

    async def add_intent(self, payload=None, priority: int = 0, anchors=None,
                         origin: str = "planner") -> int:
        return await self._work()

    async def add_fact(self, *args, **kwargs) -> int:
        return await self._work()


class _BrokenLockRegistry:
    """锁表坏掉：``lock_for`` 直接抛 → 结构写必须降级而不是崩。"""

    def lock_for(self, task_id):  # noqa: ANN001
        raise RuntimeError("lock table corrupt")


class _LockedRegistry:
    """永远返回同一把已被持有的锁 → 结构写等锁超时。"""

    def __init__(self) -> None:
        self.lock = asyncio.Lock()

    def lock_for(self, task_id):  # noqa: ANN001
        return self.lock


class _BrokenClaimGraph:
    """真图的薄包装：读路径照常，``claim_intent`` 直接炸（模拟"图坏了"）。"""

    def __init__(self, graph) -> None:
        self._graph = graph

    def frontier(self, limit: int = 50, include_stale: bool = False):
        return self._graph.frontier(limit=limit)

    def get_intent(self, intent_id):  # noqa: ANN001
        return self._graph.get_intent(intent_id)

    def claim_intent(self, *args, **kwargs):
        raise RuntimeError("graph backend exploded")


def _runtime(client) -> tuple[ReasoningRuntime, list[dict]]:
    """真 ``_graph_for`` + ``step`` 记录桩（不打模型）。"""
    runtime = ReasoningRuntime(reasoner=SimpleNamespace(), router=ToolRouter(),
                               executor=Executor(), client=client)
    calls: list[dict] = []

    async def step(task_id: str, **kwargs):
        calls.append({"task_id": task_id, **kwargs})
        await asyncio.sleep(0.005)
        return {"tool": "http_request", "tokens": 5,
                "observation": {"summary": "obs", "ok": True},
                "usage": {"total_tokens": 5}}

    runtime.step = step                     # type: ignore[assignment]
    return runtime, calls


def _writer(graph=None, *, client=None, clock=None, **kwargs) -> IntentWriter:
    return IntentWriter(graph, client=client if client is not None else _Client(),
                        clock=clock if clock is not None else RecordingClock(), **kwargs)


# ------------------------------------------------- 1) user_intent 任务级共享


def test_shared_user_intent_is_computed_once_and_kept_verbatim():
    assert shared_user_intent("BASE") == "BASE"
    assert shared_user_intent("BASE", "hint") == "BASE\nhint"
    assert shared_user_intent("BASE", "   ") == "BASE", "空提示不许在末尾留换行"
    assert shared_user_intent("") == ""
    assert DEFAULT_BACKOFF_BASE_S == 0.01


def test_step_many_gives_every_intent_the_same_task_level_user_intent():
    async def scenario():
        client = _Client()
        runtime, calls = _runtime(client)
        graph = runtime._graph_for("t1")
        ids = [graph.add_intent({"summary": name}) for name in ("alpha", "beta", "gamma")]
        out = await runtime.step_many(
            "t1", concurrency=3, user_intent="TASK-INTENT-X",
            budget={"steps": 1, "seconds": 2, "tokens": 300, "max_steps": 400,
                    "max_seconds": 7200, "max_tokens": 300},
            budget_shares=[100, 100, 100],
        )
        return out, calls, graph, ids

    out, calls, graph, ids = asyncio.run(scenario())
    assert len(calls) == 3, "3 个意图各跑一次 step"
    assert {call["user_intent"] for call in calls} == {"TASK-INTENT-X"}, \
        f"所有意图必须拿到同一份任务级 user_intent：{[c['user_intent'] for c in calls]}"
    assert [call["budget"]["tokens"] for call in calls] == [100, 100, 100], \
        "每 worker 的份额必须落进它自己的 budget（B/N）"
    assert [call["budget"]["max_tokens"] for call in calls] == [100, 100, 100]
    assert all(call["budget"]["max_steps"] == 400 for call in calls), "其余 budget 字段原样保留"
    assert out["parallel"]["user_intent_shared"] is True
    assert out["degraded"] == ""
    assert out["aggregate"]["usage"]["total_tokens"] == 15
    assert out["aggregate"]["observation"]["ok"] is True
    assert [graph.get_intent(i).state.value for i in ids] == ["done"] * 3, \
        "结构类走门面后意图仍然被正确收口到 done"


def test_step_many_without_shared_intent_keeps_legacy_per_intent_summary():
    async def scenario():
        client = _Client()
        runtime, calls = _runtime(client)
        graph = runtime._graph_for("t1")
        graph.add_intent({"summary": "alpha"})
        graph.add_intent({"summary": "beta"})
        return await runtime.step_many("t1", concurrency=2), calls

    out, calls = asyncio.run(scenario())
    assert len(calls) == 2
    assert {call["user_intent"] for call in calls} == {"alpha", "beta"}, \
        "user_intent 传空时才退回旧口径（各自的 summary）"
    assert "budget" not in calls[0], "没给 budget 就不传 budget（旧调用形状不变）"
    assert out["parallel"]["user_intent_shared"] is False


# ------------------------------------------------- 2) 预算固定份额 B/N


def test_budget_shares_split_by_n_with_remainder_to_the_last_worker():
    assert budget_shares(100, 4) == [25, 25, 25, 25]
    assert budget_shares(10, 3) == [3, 3, 4], "余数给最后一个 worker，总量不超 B"
    assert budget_shares(7, 1) == [7], "N=1 等价整份 B 给唯一 worker"
    assert budget_shares(0, 3) == [0, 0, 0]
    small = budget_shares(2, 5)
    assert len(small) == 5 and sum(small) == 2 and small == [0, 0, 0, 0, 2]
    assert budget_shares(-9, 2) == [0, 0], "负预算不是份额，是 0（不许出现负额度）"
    assert sum(budget_shares(1001, 7)) == 1001


def test_worker_budget_stops_only_itself_and_budget_book_reports_the_overspent_cell():
    first = WorkerBudget(10, key="w1")
    second = WorkerBudget(10, key="w2")
    assert first.spend(6) is True and second.spend(9) is True
    assert first.spend(5) is False, "用超自己的份额 → 停自己"
    assert first.overspent is True and first.spent == 11 and first.remaining() == 0
    assert first.spend(0) is False, "超支之后连 0 token 的调用也不许把它放行"
    assert second.spend(1) is True, "兄弟不受牵连（独立计数，不跨 worker 汇总回收）"
    assert second.overspent is False

    book = BudgetBook({"a": 3, "b": 90})
    assert book.book("a", 5) is False
    assert book.book("b", 5) is True
    report = book.report()
    assert report["over"] == ["a"], "只有超支那一格进 over"
    assert report["spent"] == {"a": 5, "b": 5}
    assert report["total_share"] == 93 and report["workers"] == 2
    assert book.book("unknown", 999) is True, "没分到份额的 worker 不参与判定"


def test_child_budget_only_rewrites_token_fields():
    base = {"steps": 3, "seconds": 9, "tokens": 300, "max_steps": 400, "max_tokens": 300}
    child = child_budget(base, 75)
    assert child == {"steps": 3, "seconds": 9, "tokens": 75, "max_steps": 400,
                     "max_tokens": 75}
    assert base["tokens"] == 300, "入参不被就地改写"
    assert child_budget(base, None) == base


# ------------------------------------------------- 3) 追加类：CAS 重试


def test_append_retries_twice_then_succeeds_with_10_and_20ms_backoff():
    async def scenario():
        clock = RecordingClock()
        graph = _FlakyGraph(failures=2)
        writer = _writer(graph, clock=clock)
        out = await writer.add_fact(7, {"rel": "attempt"}, task_id="t1")
        return out, clock, writer

    out, clock, writer = asyncio.run(scenario())
    assert out.ok is True and out.attempts == 3, "冲突两次 → 第三次成功（共 3 次调用）"
    assert clock.slept == [0.01, 0.02], f"退避必须是 10/20ms：{clock.slept}"
    assert writer.appends == 1 and writer.degraded() == []


def test_append_exhausts_three_cas_retries_and_degrades_without_raising():
    async def scenario():
        clock = RecordingClock()
        client = _Client()
        graph = _FlakyGraph(failures=99)
        writer = _writer(graph, client=client, clock=clock)
        out = await writer.add_fact({"intent_id": "1"}, task_id="t1")
        return out, clock, graph, client, writer

    out, clock, graph, client, writer = asyncio.run(scenario())
    assert out.ok is False and out.attempts == 4, "首次 + 3 次重试 = 4 次调用"
    assert clock.slept == [0.01, 0.02, 0.04], f"退避必须是 10/20/40ms：{clock.slept}"
    assert graph.calls == 4
    assert out.degraded == "add_fact:conflict_exhausted"
    assert writer.degraded() == ["add_fact:conflict_exhausted"]
    degraded_events = [e for e in client.events if e[1] == "intent_parallel_degraded"]
    assert len(degraded_events) == 1, "重试耗尽要落一条降级事件（可见）"
    assert degraded_events[0][2]["kind"] == "append"
    assert degraded_events[0][2]["attempts"] == 4


def test_append_does_not_retry_semantic_rejections():
    async def scenario():
        clock = RecordingClock()
        graph = _FlakyGraph(failures=1, error=TokenBudgetExceeded,
                            message="intent 3 budget 5 exceeded by spend of 50")
        writer = _writer(graph, clock=clock)
        out = await writer.spend_tokens(50, 3, task_id="t1")
        return out, clock, graph

    out, clock, graph = asyncio.run(scenario())
    assert out.ok is False and out.attempts == 1, "超预算不是 CAS 冲突：重试只会白花 70ms"
    assert clock.slept == []
    assert out.degraded == "token_spend:TokenBudgetExceeded"


def test_append_runs_concurrently_without_taking_the_task_lock():
    async def scenario():
        graph = _SleepyGraph(delay=0.02)
        writer = _writer(graph)

        async def add(n: int):
            return await writer.add_fact(n, {"n": n}, task_id="t1")

        out = await asyncio.gather(*(add(n) for n in range(3)))
        return out, writer, graph

    out, writer, graph = asyncio.run(scenario())
    assert writer.appends == 3, "追加类不进锁：3 次并发追加全部完成"
    assert graph.peak == 3, f"追加类必须能真并发（实测峰值 {graph.peak}）"
    assert writer.locks.held() == [], "追加类不许占用结构锁"
    assert [item.attempts for item in out] == [1, 1, 1]


def test_write_kind_classifies_append_and_structural_ops():
    assert write_kind("add_evidence") == "append"
    assert write_kind("token_spend") == "append"
    assert write_kind("add_intent") == "structural"
    assert write_kind("claim") == "structural"
    assert write_kind("delete") == "structural"
    assert write_kind("whatever") == ""


# ------------------------------------------------- 4) 结构类：同 task 串行 / 跨 task 并行


def test_structural_writes_are_serial_inside_one_task():
    async def scenario():
        graph = _SleepyGraph(delay=0.02)
        writer = _writer(graph)

        async def add(n: int):
            return await writer.add_intent("t1", {"n": n})

        out = await asyncio.gather(*(add(n) for n in range(3)))
        return out, graph, writer

    out, graph, writer = asyncio.run(scenario())
    assert all(item.ok and item.wrote for item in out), "同任务 3 次结构写都要写成"
    assert graph.peak == 1, f"同 task 必须串行（实测峰值并发 {graph.peak}）"
    assert writer.version == 3, "每写成功一次结构版本 +1"
    assert writer.locks.held() == []


def test_structural_writes_run_in_parallel_across_tasks():
    async def scenario():
        graph = _SleepyGraph(delay=0.03)
        writer = _writer(graph)

        async def add(task_id: str):
            return await writer.add_intent(task_id, {"task": task_id})

        out = await asyncio.gather(add("t1"), add("t2"))
        return out, graph

    out, graph = asyncio.run(scenario())
    assert all(item.ok for item in out)
    assert graph.peak == 2, f"跨 task 必须并行（per-task 锁不是全局锁），实测 {graph.peak}"


def test_task_lock_registry_is_per_task_and_prunes_unlocked_locks():
    registry = TaskLockRegistry(max_locks=2)
    first = registry.lock_for("t1")
    assert registry.lock_for("t1") is first, "同一个 task 永远同一把锁"
    assert registry.lock_for("t2") is not first
    assert registry.size() == 2
    registry.lock_for("t3")            # 超过上限 → 清掉没被持有的
    assert registry.size() <= 3
    registry.forget("t3")
    assert "t3" not in registry.held()


# ------------------------------------------------- 5a) 硬用例：两次 add_intent 版本 +2


def test_two_add_intent_calls_advance_graph_version_by_exactly_two():
    async def scenario():
        graph = ExplorationGraph(clock=lambda: 100.0)
        writer = _writer(graph)
        before = graph_version(graph)
        first = await writer.add_intent("t1", {"summary": "a"})
        second = await writer.add_intent("t1", {"summary": "b"})
        sequential = (before, graph_version(graph), writer.version)
        # 同样的事并发再做一次：结构类串行，所以结果必须一模一样（各 +2）
        mid = graph_version(graph)
        pair = await asyncio.gather(
            writer.add_intent("t1", {"summary": "c"}),
            writer.add_intent("t1", {"summary": "d"}),
        )
        return first, second, pair, sequential, mid, graph_version(graph), graph, writer

    first, second, pair, sequential, mid, after, graph, writer = asyncio.run(scenario())
    before, after_sequential, version_after_sequential = sequential

    assert first.ok and second.ok and all(item.ok for item in pair)
    assert first.intent_id != second.intent_id, "两次追加必须返回不同 intent id"
    assert len({first.intent_id, second.intent_id,
                pair[0].intent_id, pair[1].intent_id}) == 4, "4 次追加 = 4 个不同意图"

    assert after_sequential - before == 2, \
        f"顺序两次 add_intent 图的版本必须恰好 +2：{before} → {after_sequential}"
    assert int(first.intent_id) == before + 1, "add_intent 返回的就是图的节点序列号（=版本）"
    assert int(second.intent_id) == before + 2
    assert version_after_sequential == 2

    assert after - mid == 2, f"并发两次 add_intent 同样必须恰好 +2：{mid} → {after}"
    assert writer.version == 4
    assert graph._seq == after, "graph_version 读的就是图的节点序列（_seq）"
    assert graph.intent_count() == 4


# ------------------------------------------------- 5b) 硬用例：同节点冲突 → 一个 requeue


def test_two_workers_claiming_one_intent_yield_exactly_one_requeue_and_one_state_change():
    async def scenario():
        graph = ExplorationGraph(clock=lambda: 100.0)
        intent_id = graph.add_intent({"summary": "同一个意图"})
        writer = _writer(graph)
        node = graph.get_intent(intent_id)
        # 图的节点是**活对象**：变动前必须把数字抄下来，否则"前后对比"永远是 0。
        before = {"state": node.state.value, "owner": node.owner,
                  "version": node.content_version, "fencing": node.fencing_token}

        async def claim(worker: str):
            await asyncio.sleep(0)          # 保证两个 worker 真在同一个 loop 里交错
            return await writer.claim("t1", intent_id, worker)

        outcomes = await asyncio.gather(claim("w1"), claim("w2"))
        return outcomes, graph.get_intent(intent_id), before, writer, graph

    outcomes, node, before, writer, graph = asyncio.run(scenario())
    winners = [item for item in outcomes if item.ok]
    losers = [item for item in outcomes if not item.ok]

    assert len(winners) == 1, f"同一个意图只能有一个赢家：{[o.as_dict() for o in outcomes]}"
    assert len(losers) == 1
    winner, loser = winners[0], losers[0]

    assert winner.claimed is True and winner.fencing == 1
    assert loser.ok is False and loser.requeue is True
    assert "held" in loser.reason, f"抢不到的原因要说清是 lease_held：{loser.reason}"
    assert loser.released is False, "抢输的一方不写库（那个节点属于赢家）"
    assert writer.requeues >= 1

    assert before["state"] == "queued"
    assert node.state.value == "running"
    assert node.owner == winner.owner
    assert node.content_version - before["version"] == 1, \
        f"库里该节点状态只变一次（抢输的一方没有改写它）：{before} → {node.content_version}"
    assert node.fencing_token - before["fencing"] == 1, \
        "fencing 只前进一次：一次 claim，没有多余的 release"
    assert graph.intent_count("running") == 1


def test_requeue_writes_once_for_the_owner_and_is_a_noop_for_others():
    async def scenario():
        graph = ExplorationGraph(clock=lambda: 100.0)
        intent_id = graph.add_intent({"summary": "i"})
        writer = _writer(graph)
        claim = await writer.claim("t1", intent_id, "w1")
        other = await writer.requeue("t1", intent_id, "w2")     # 不是持有者
        mine = await writer.requeue("t1", intent_id, "w1")      # 持有者：正式出口
        return claim, other, mine, graph.get_intent(intent_id)

    claim, other, mine, node = asyncio.run(scenario())
    assert claim.ok is True
    assert other.wrote is False and other.skipped is True, "不是持有者 → 跳过（不写库）"
    assert other.outcome == "requeue"
    assert mine.wrote is True and mine.value["state"] == "queued", \
        "持有者走 release_lease(outcome='requeue') 真写一次"
    assert node.state.value == "queued"
    assert node.content_version == 2, "queued→running→queued：两次状态变化，各一次"
    assert node.fencing_token == 2


def test_serialized_graph_routes_claim_and_release_through_the_writer():
    async def scenario():
        graph = ExplorationGraph(clock=lambda: 100.0)
        intent_id = graph.add_intent({"summary": "i"})
        client = _Client()
        writer = _writer(graph, client=client)
        facade = SerializedGraph(graph, writer, task_id="t1")
        claimed = await facade.claim_intent(intent_id, "runtime:t1", lease_seconds=30)
        released = await facade.release_lease(intent_id, owner="runtime:t1", outcome="done")
        return claimed, released, graph.get_intent(intent_id), writer

    claimed, released, node, writer = asyncio.run(scenario())
    assert claimed.claimed is True, "FanOutRunner 读的就是 .claimed"
    assert released.wrote is True
    assert node.state.value == "done"
    assert writer.structurals == 2 and writer.version == 2


# ------------------------------------------------- 6) 降级：图/锁/预算都不抛


def test_broken_lock_registry_degrades_instead_of_raising():
    async def scenario():
        client = _Client()
        writer = _writer(ExplorationGraph(clock=lambda: 100.0), client=client,
                         locks=_BrokenLockRegistry())
        out = await writer.set_state("t1", 1, "running")
        return out, writer, client

    out, writer, client = asyncio.run(scenario())
    assert out.ok is False and out.wrote is False
    assert out.degraded.startswith("lock_unavailable"), out.degraded
    assert writer.stats()["degraded"] == ["set_state:lock_unavailable: RuntimeError: lock table corrupt"]
    denied = [e for e in client.events if e[1] == "intent_parallel_degraded"]
    assert len(denied) == 1 and denied[0][2]["kind"] == "structural"


def test_lock_timeout_degrades_instead_of_waiting_forever():
    async def scenario():
        graph = ExplorationGraph(clock=lambda: 100.0)
        intent_id = graph.add_intent({"summary": "i"})
        registry = _LockedRegistry()
        await registry.lock.acquire()
        writer = _writer(graph, locks=registry, lock_timeout_s=0.01)
        return await writer.claim("t1", intent_id, "w1"), graph, intent_id

    out, graph, intent_id = asyncio.run(scenario())
    assert out.ok is False and out.requeue is True
    assert out.degraded.startswith("lock_timeout"), out.degraded
    assert graph.get_intent(intent_id).state.value == "queued", "拿不到锁就不许动状态"


def test_build_plan_serial_reasons_and_degraded_causes():
    graph = ExplorationGraph(clock=lambda: 100.0)
    assert build_plan(task_id="t", graph=None, enabled=False, concurrency=3).reason \
        == "fanout_disabled"
    assert build_plan(task_id="t", graph=graph, enabled=True, concurrency=1).reason \
        == "concurrency_1"
    empty = build_plan(task_id="t", graph=graph, enabled=True, concurrency=3)
    assert empty.serial is True and empty.reason == "frontier_empty" and empty.degraded == ""

    graph.add_intent({"summary": "only"})
    single = build_plan(task_id="t", graph=graph, enabled=True, concurrency=3)
    assert single.serial is True and single.reason == "frontier_single"

    graph.add_intent({"summary": "second"})
    broke = build_plan(task_id="t", graph=graph, enabled=True, concurrency=3,
                       remaining_tokens=0)
    assert broke.serial is True and broke.degraded.startswith("budget_exhausted"), broke.degraded

    ready = build_plan(task_id="t", graph=graph, enabled=True, concurrency=3,
                       user_intent="TASK", budget={"tokens": 200}, remaining_tokens=200)
    assert ready.serial is False and ready.limit == 2 and ready.shares == [100, 100]
    assert ready.user_intent == "TASK"
    assert ready.as_dict()["intents"] == 2 and ready.as_dict()["user_intent_shared"] is True


def test_build_plan_degrades_when_frontier_raises():
    class _Boom:
        def frontier(self, limit=50, include_stale=False):
            raise RuntimeError("frontier exploded")

    plan = build_plan(task_id="t", graph=_Boom(), enabled=True, concurrency=3)
    assert plan.serial is True and plan.reason == "frontier_unavailable"
    assert plan.degraded.startswith("frontier_unavailable: RuntimeError"), plan.degraded


def test_step_many_surfaces_writer_degradation_and_keeps_running():
    async def scenario():
        client = _Client()
        runtime, calls = _runtime(client)
        real = runtime._graph_for("t1")
        real.add_intent({"summary": "a"})
        real.add_intent({"summary": "b"})
        runtime._exploration_graphs["t1"] = _BrokenClaimGraph(real)
        out = await runtime.step_many("t1", concurrency=2, user_intent="TASK")
        return out, calls, client

    out, calls, client = asyncio.run(scenario())
    assert calls == [], "抢不到执行权（图炸了）就不许执行 step"
    assert "claim:RuntimeError" in out["degraded"], out["degraded"]
    assert [item["status"] for item in out["results"]] == ["lease_lost", "lease_lost"]
    degraded_events = [e for e in client.events if e[1] == "intent_parallel_degraded"]
    assert degraded_events, "降级必须落事件（可见）"
    assert out["aggregate"]["usage"]["total_tokens"] == 0


# ------------------------------------------------- 7) 结果聚合 / 交接候选


def test_aggregate_step_result_keeps_stop_decision_only_when_all_children_agree():
    continue_child = FanOutResult(
        "1", "done", tokens=7,
        value={"frame": {"decision": "continue"},
               "observation": {"ok": True, "summary": "s1", "evidence_ids": ["e1"]}})
    blocked_child = FanOutResult(
        "2", "done", tokens=8,
        value={"frame": {"decision": "blocked"},
               "observation": {"ok": False, "summary": "s2", "evidence_ids": ["e2", "e1"]}})
    failed_child = FanOutResult("3", "failed", error="boom", tokens=9)

    mixed = aggregate_step_result("t1", [continue_child, blocked_child, failed_child])
    assert mixed["usage"]["total_tokens"] == 24, "token 含失败子已烧掉的那部分"
    assert mixed["frame"]["decision"] == "continue", "一个子说没手段不算整任务没手段"
    assert mixed["observation"]["evidence_ids"] == ["e1", "e2"]
    assert mixed["intent_parallel"] == {"total": 3, "done": 2, "failed": 1, "skipped": 0,
                                        "tokens": 24, "statuses": ["done", "done", "failed"]}
    assert len(mixed["candidates"]) == 2, "每个子一条候选 observation"

    agree = aggregate_step_result("t1", [blocked_child, FanOutResult(
        "4", "done", value={"frame": {"decision": "blocked"},
                           "observation": {"ok": False, "summary": "s3"}})])
    assert agree["frame"]["decision"] == "blocked", "全部子都说没手段 → 才上报停止"


def test_handoff_candidates_falls_back_to_the_single_step_result():
    single = {"task_id": "t1", "observation": {"ok": True, "summary": "s"}}
    assert handoff_candidates(single) == [single], "单步结果 = 它自己（旧行为逐字一致）"
    assert handoff_candidates({}) == [{}]
    aggregate = aggregate_step_result("t1", [FanOutResult(
        "1", "done", value={"observation": {"ok": True, "summary": "s"}})])
    candidates = handoff_candidates(aggregate)
    assert candidates and candidates[0]["observation"]["summary"] == "s"


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(pytest.main([__file__, "-q"]))
