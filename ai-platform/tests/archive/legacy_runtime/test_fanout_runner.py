"""B2 fan-out runner：有界并发、单子隔离、单子超时、父取消清场、去重、保序、丢租约。

判据都是"数出来的数"（不是"没抛异常就算过"）：

1. 9 个意图 × 上限 3 → 峰值并发**正好** 3（执行体停在 ``await`` 时用 live 计数测），
   且每个意图只执行一次；
2. 一个子抛异常只算它 ``failed``，兄弟照跑（done = 总数 - 1）；
3. 一个子超时只算它 ``timeout``（``wait_for`` 单子超时），兄弟照常 ``done``；
4. 父取消（``cancel`` 事件 / 外部 ``task.cancel()``）：未开始的子 ``cancelled`` 且
   ``release_lease(outcome="requeue")``，``asyncio.all_tasks()`` 里不留调度器起的协程；
5. 同一 fingerprint 的两个意图只 execute 一次，第二个 ``skipped_dup`` 且指向前者；
6. 乱序完成（sleep 反着来）时输出顺序 == 输入顺序，完成顺序只体现在 ``elapsed``；
7. ``claim_intent`` 抢不到 → ``lease_lost``，execute 一次都不调；
8. ``max_concurrency`` 越界（0 / 33）抛 ``ValueError``，不静默夹；``AIAS_FANOUT=0`` 退化串行。

风格与 ``tests/test_parallel_scheduler.py`` 一致：``asyncio.run`` 显式驱动，不打真模型/真网络。
"""
from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.runtime.exploration import ExplorationGraph  # noqa: E402
from app.runtime.fanout import (  # noqa: E402
    DEFAULT_MAX_CONCURRENCY,
    MAX_CONCURRENCY,
    FanOutConfig,
    FanOutResult,
    FanOutRunner,
)


# ------------------------------------------------------------------ 假件


def _iid(intent) -> str:
    """执行体拿到的是原始意图（str / dict），这里统一取 id。"""
    if isinstance(intent, dict):
        return str(intent.get("intent_id") or intent.get("id") or "")
    return str(intent)


def _recorder(*, sleep: float = 0.01, boom: set[str] | None = None,
              delays: dict[str, float] | None = None):
    """执行体桩：记次数、测峰值并发、按指令抛异常、按 id 指定 sleep 时长。"""
    seen: dict[str, int] = {}
    live = {"now": 0, "peak": 0}
    order: list[str] = []

    async def execute(intent):
        key = _iid(intent)
        seen[key] = seen.get(key, 0) + 1
        order.append(key)
        live["now"] += 1
        live["peak"] = max(live["peak"], live["now"])
        try:
            await asyncio.sleep((delays or {}).get(key, sleep))
            if boom and key in boom:
                raise RuntimeError(f"boom:{key}")
            return {"intent_id": key, "tokens": 7}
        finally:
            live["now"] -= 1

    return seen, live, order, execute


class _RecordingGraph:
    """图桩：记 claim/release 调用，可指定哪些意图抢不到。

    只实现 fanout 会碰的那几个方法 —— 鸭子类型调用的好处就是这里不用继承任何基类。
    """

    def __init__(self, claimed: dict[str, bool] | None = None):
        self._claimed = dict(claimed or {})
        self.claims: list[tuple[str, str, float | None]] = []
        self.releases: list[tuple[str, str, str]] = []

    def claim_intent(self, intent_id, owner: str, lease_seconds=None, force=False):
        self.claims.append((str(intent_id), str(owner), lease_seconds))
        if self._claimed.get(str(intent_id), True):
            return SimpleNamespace(claimed=True, reason="claimed", fencing_token=1)
        return SimpleNamespace(claimed=False, reason="lease_held", fencing_token=0)

    def release_lease(self, intent_id, owner=None, outcome: str = "requeue"):
        self.releases.append((str(intent_id), str(owner or ""), str(outcome)))
        return {"intent_id": intent_id, "outcome": outcome, "state": "queued"}


# ------------------------------------------------------- 1) 有界并发 + 只跑一次


def test_peak_concurrency_is_exactly_the_limit_and_each_intent_runs_once():
    async def scenario():
        seen, live, _order, execute = _recorder(sleep=0.02)
        runner = FanOutRunner(execute, config=FanOutConfig(max_concurrency=3),
                              clock=time.monotonic, name="t3")
        results = await runner.run([f"i{n}" for n in range(9)], task_id="t-peak")
        return seen, live, results, runner.stats()

    seen, live, results, stats = asyncio.run(scenario())
    assert live["peak"] == 3, f"3 个槽必须同时压在 await 上，实测峰值 {live['peak']}"
    assert stats["peak"] == 3 and stats["max_concurrency"] == 3
    assert len(seen) == 9 and all(count == 1 for count in seen.values()), "每个意图只许执行一次"
    assert [r.intent_id for r in results] == [f"i{n}" for n in range(9)]
    assert all(r.ok() for r in results)
    assert stats["done"] == 9 and stats["inflight"] == 0
    assert stats["tokens"] == 63, "token 要按子汇总：9 × 7"


def test_disabled_fanout_degrades_to_serial_without_changing_results():
    async def scenario():
        seen, live, _order, execute = _recorder(sleep=0.005)
        config = FanOutConfig(max_concurrency=4, enabled=False)
        runner = FanOutRunner(execute, config=config, clock=time.monotonic)
        results = await runner.run([f"s{n}" for n in range(4)], task_id="t-off")
        return seen, live, results, runner.stats()

    seen, live, results, stats = asyncio.run(scenario())
    assert live["peak"] == 1, "AIAS_FANOUT=0 时不许并发（语义退化成串行）"
    assert stats["max_concurrency"] == 4 and stats["done"] == 4
    assert len(seen) == 4 and [r.status for r in results] == ["done"] * 4


# ----------------------------------------------------- 2) 单子异常不影响兄弟


def test_one_child_failure_does_not_stop_siblings():
    async def scenario():
        seen, _live, _order, execute = _recorder(sleep=0.005, boom={"i3"})
        runner = FanOutRunner(execute, config=FanOutConfig(max_concurrency=3),
                              clock=time.monotonic)
        results = await runner.run([f"i{n}" for n in range(10)], task_id="t-boom")
        return seen, results, runner.stats()

    seen, results, stats = asyncio.run(scenario())
    assert len(seen) == 10, "一个子炸了，别的 9 个照样要跑"
    statuses = {r.intent_id: r.status for r in results}
    assert statuses["i3"] == "failed"
    assert results[3].error.startswith("RuntimeError: boom:i3")
    assert stats["done"] == 9 and stats["failed"] == 1


# --------------------------------------------------------- 3) 单子超时隔离


def test_wait_for_timeout_only_affects_that_child():
    async def scenario():
        seen, _live, _order, execute = _recorder(sleep=0.01, delays={"slow": 0.30})
        config = FanOutConfig(max_concurrency=2, intent_timeout_s=0.05, task_grace_s=0.0)
        runner = FanOutRunner(execute, config=config, clock=time.monotonic)
        results = await runner.run(["slow", "a", "b"], task_id="t-timeout")
        return seen, results, runner.stats()

    seen, results, stats = asyncio.run(scenario())
    statuses = {r.intent_id: r.status for r in results}
    assert statuses == {"slow": "timeout", "a": "done", "b": "done"}
    assert "timeout after 0.050s" in results[0].error
    assert results[0].elapsed >= 0.04, "超时子的 elapsed 要能看出它真等到了上限"
    assert seen["slow"] == 1, "超时也是「执行过」，不能假装没调"
    assert stats["timeout"] == 1 and stats["done"] == 2


# ------------------------------------------------------- 4) 父取消：清场 + 回队


def test_parent_cancel_requeues_unstarted_children_and_leaves_no_tasks():
    async def scenario():
        baseline = {t for t in asyncio.all_tasks() if t is not asyncio.current_task()}
        graph = _RecordingGraph()
        cancel = asyncio.Event()
        seen, _live, _order, execute = _recorder(sleep=0.03)

        async def on_child(result):
            cancel.set()          # 第一个子一出结果，父级就"收手"

        runner = FanOutRunner(execute, graph=graph, config=FanOutConfig(max_concurrency=2),
                              clock=time.monotonic)
        out = await runner.run(["c0", "c1", "c2", "c3"], task_id="t-cancel",
                               cancel=cancel, on_child=on_child)
        leftover = [t for t in asyncio.all_tasks()
                    if t is not asyncio.current_task() and t not in baseline]
        return out, leftover, graph, seen, runner.stats()

    out, leftover, graph, seen, stats = asyncio.run(scenario())
    assert leftover == [], f"取消后不许留下 pending task：{leftover}"
    statuses = [r.status for r in out]
    assert statuses.count("done") == 2, "已经在跑的两个子跑完（有 timeout 兜底，不半途砍）"
    assert statuses.count("cancelled") == 2
    assert set(seen) == {"c0", "c1"}, "未开始的子一次都不许 execute"
    requeued = [rec for rec in graph.releases if rec[2] == "requeue"]
    assert len(requeued) == 2, f"未开始的意图必须回队列：{graph.releases}"
    assert stats["cancelled"] == 2
    assert {r.error for r in out if r.status == "cancelled"} == {"parent_cancelled"}


def test_external_task_cancel_drains_children_and_keeps_partial_results():
    async def scenario():
        baseline = {t for t in asyncio.all_tasks() if t is not asyncio.current_task()}
        graph = _RecordingGraph()
        _seen, _live, _order, execute = _recorder(sleep=0.20)
        runner = FanOutRunner(execute, graph=graph, config=FanOutConfig(max_concurrency=2),
                              clock=time.monotonic)
        task = asyncio.create_task(runner.run(["x0", "x1", "x2"], task_id="t-ext"))
        await asyncio.sleep(0.02)      # 让子任务真的起来
        task.cancel()
        raised = False
        try:
            await task
        except asyncio.CancelledError:
            raised = True
        leftover = [t for t in asyncio.all_tasks()
                    if t is not asyncio.current_task() and t not in baseline]
        return raised, leftover, runner, graph

    raised, leftover, runner, graph = asyncio.run(scenario())
    assert raised is True, "父任务被取消时，取消要如实往上抛（3.10 没有 uncancel）"
    assert leftover == [], f"外部取消后也不许留残留任务：{leftover}"
    assert any(rec[2] == "requeue" for rec in graph.releases), "取消掉的意图要回队列"
    assert runner.last_results(), "已经产生的结局要从 last_results 取得到"


# ------------------------------------------------------------------ 5) 去重


def test_duplicate_fingerprint_runs_execute_only_once():
    dup = {"intent_id": "d1", "tool": "http_request",
           "args": {"url": "http://target.local/", "payload": "' or 1=1--"}}
    same = {**dup, "intent_id": "d2"}          # 同一个动作，只是意图 id 不同
    other = {"intent_id": "d3", "tool": "http_request",
             "args": {"url": "http://target.local/", "payload": "<script>"}}

    async def scenario():
        seen, _live, _order, execute = _recorder(sleep=0.005)
        runner = FanOutRunner(execute, config=FanOutConfig(max_concurrency=3),
                              clock=time.monotonic)
        results = await runner.run([dup, same, other], task_id="t-dup")
        return seen, results, runner.stats()

    seen, results, stats = asyncio.run(scenario())
    assert [r.status for r in results] == ["done", "skipped_dup", "done"]
    assert results[1].duplicate_of == "d1", "重复项要指清楚「跟谁重复」"
    assert seen == {"d1": 1, "d3": 1}, "重复意图一次 execute 都不许调"
    assert stats["skipped_dup"] == 1 and stats["done"] == 2
    assert stats["tokens"] == 14, "重复项没跑，就不该有它的 token"


# ------------------------------------------------------------- 6) 保序


def test_out_of_order_completion_keeps_input_order():
    async def scenario(order_first: bool):
        # 三档 sleep 拉得足够开：Windows 的 monotonic 只有 ~15.6ms 粒度，
        # 0.01/0.03 这种差一档的量级会被量化到同一个 tick，测不出"完成顺序"。
        _seen, _live, _order, execute = _recorder(
            delays={"i0": 0.12, "i1": 0.06, "i2": 0.01})
        runner = FanOutRunner(execute,
                              config=FanOutConfig(max_concurrency=3,
                                                  retain_order=order_first),
                              clock=time.monotonic)
        return await runner.run(["i0", "i1", "i2"], task_id="t-order")

    results = asyncio.run(scenario(True))
    assert [r.intent_id for r in results] == ["i0", "i1", "i2"], "retain_order=True 必须保序"
    assert results[2].elapsed < results[1].elapsed < results[0].elapsed, \
        "完成顺序确实和输入顺序相反（elapsed 是唯一痕迹）"

    unordered = asyncio.run(scenario(False))
    assert [r.intent_id for r in unordered] == ["i2", "i1", "i0"], \
        "retain_order=False 时按完成顺序返回"


# --------------------------------------------------------- 7) 抢不到执行权


def test_claim_conflict_is_lease_lost_and_never_executed():
    async def scenario():
        graph = _RecordingGraph(claimed={"busy": False})
        seen, _live, _order, execute = _recorder(sleep=0.005)
        runner = FanOutRunner(execute, graph=graph, config=FanOutConfig(max_concurrency=2),
                              clock=time.monotonic)
        results = await runner.run(["busy", "free"], task_id="t-lease")
        return seen, results, graph, runner.stats()

    seen, results, graph, stats = asyncio.run(scenario())
    assert results[0].status == "lease_lost" and results[0].error == "lease_held"
    assert results[1].status == "done"
    assert seen == {"free": 1}, "抢不到执行权的意图不许被执行（不重试）"
    assert stats["lease_lost"] == 1 and stats["done"] == 1
    assert len(graph.claims) == 2, "抢不到也要留下一次 claim 记录（可审计）"


def test_real_exploration_graph_intents_end_up_done():
    async def scenario():
        graph = ExplorationGraph(exploration_id=1, label="t-graph")
        ids = [graph.add_intent({"summary": f"i{n}"}) for n in range(3)]
        seen, _live, _order, execute = _recorder(sleep=0.005)
        runner = FanOutRunner(execute, graph=graph, config=FanOutConfig(max_concurrency=2),
                              clock=time.monotonic)
        results = await runner.run([str(i) for i in ids], task_id="t-graph")
        return seen, results, graph, ids

    seen, results, graph, ids = asyncio.run(scenario())
    assert len(seen) == 3 and all(r.ok() for r in results)
    states = [graph.get_intent(i).state.value for i in ids]
    assert states == ["done", "done", "done"], f"成功的意图要在图里真的收口：{states}"


# ------------------------------------------------------------- 8) 参数校验


def test_config_bounds_are_enforced_not_clamped(monkeypatch):
    assert FanOutConfig().max_concurrency == DEFAULT_MAX_CONCURRENCY == 3
    assert FanOutConfig(max_concurrency=1).limit == 1
    assert FanOutConfig(max_concurrency=MAX_CONCURRENCY).limit == MAX_CONCURRENCY
    for bad in (0, -3, MAX_CONCURRENCY + 1):
        with pytest.raises(ValueError):
            FanOutConfig(max_concurrency=bad)
    with pytest.raises(TypeError):
        FanOutConfig(max_concurrency=True)
    with pytest.raises(ValueError):
        FanOutConfig(intent_timeout_s=0)
    with pytest.raises(ValueError):
        FanOutConfig(task_grace_s=-1)
    with pytest.raises(ValueError):
        FanOutConfig(abort_after_failures=-1)


def test_from_env_reads_switches_and_still_validates(monkeypatch):
    monkeypatch.delenv("AIAS_FANOUT", raising=False)
    monkeypatch.delenv("AIAS_FANOUT_CONCURRENCY", raising=False)
    monkeypatch.delenv("AIAS_FANOUT_INTENT_TIMEOUT_SEC", raising=False)
    assert FanOutConfig.from_env().max_concurrency == 3

    monkeypatch.setenv("AIAS_FANOUT_CONCURRENCY", "5")
    assert FanOutConfig.from_env().max_concurrency == 5

    monkeypatch.setenv("AIAS_FANOUT_CONCURRENCY", "99")
    with pytest.raises(ValueError):
        FanOutConfig.from_env()

    monkeypatch.setenv("AIAS_FANOUT_CONCURRENCY", "4")
    monkeypatch.setenv("AIAS_FANOUT_INTENT_TIMEOUT_SEC", "12.5")
    monkeypatch.setenv("AIAS_FANOUT", "0")
    off = FanOutConfig.from_env()
    assert off.enabled is False and off.limit == 1
    assert off.intent_timeout_s == 12.5

    monkeypatch.setenv("AIAS_FANOUT", "1")
    on = FanOutConfig.from_env(max_concurrency=2)
    assert on.enabled is True and on.limit == 2, "显式 overrides 优先于环境变量"


def test_result_status_is_normalised_and_ok_only_for_done():
    assert FanOutResult("i1", "done").ok() is True
    for other in ("failed", "timeout", "cancelled", "skipped_dup", "lease_lost"):
        assert FanOutResult("i1", other).ok() is False
    weird = FanOutResult("i1", "DONE", tokens=-5, elapsed=-1.0)
    assert weird.status == "done" and weird.tokens == 0 and weird.elapsed == 0.0
    assert FanOutResult("i1", "whatever").status == "failed", "未知状态按 failed 记（不静默吞）"


def test_stats_shape_is_exactly_the_documented_keys():
    runner = FanOutRunner(_recorder()[3], config=FanOutConfig(max_concurrency=2))
    assert set(runner.stats()) == {
        "max_concurrency", "inflight", "peak", "done", "failed", "timeout",
        "cancelled", "skipped_dup", "lease_lost", "tokens"}
