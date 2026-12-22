"""B2 步数记账修正：**并行轮按实际执行的意图数收费**（成本墙不再被并行绕过）。

背景：``_process_task`` 原来不论 N 都写 ``state["steps"] += 1``。于是并发 3 跑一轮只记
1 步——``_budget_exhausted`` 的 steps 档和上报给后端的 ``steps_spent`` 都按 1 算，
并行度越高，成本墙越形同虚设（一次 tick 花 3 份 token 却只扣 1 步）。

现在的口径（三条，逐条有用例）：

1. 串行（``AIAS_FANOUT=0`` / 并发度 1 / 前沿不够 / 图坏）→ **恰好 1 步**，
   与改动前逐字一致（``budget``/``user_intent`` 也用同一份比对）；
2. 并行 N 个意图 → **N 步**；
3. 并行层炸了退化成本轮单步 → **1 步**（真正跑的只有那一次 ``step``，
   给 N 个子意图收费是凭空的账，会让成本墙提前把任务打死）。

第 4 条是"为什么改"的证明：``RUNTIME_BUDGET_MODE`` 非 continuous 时，
并发 3 跑一轮就顶到 ``steps_limit=3``，下一轮被拦下——改之前那要跑三轮才到。
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_fanout_worker import (  # noqa: E402  （复用同一套桩件，避免两处漂移）
    _KwRuntime,
    _TokenClient,
    _three_intents,
    _worker,
)


def _setup(monkeypatch, *, concurrency: str, fanout: str = "1") -> None:
    monkeypatch.setenv("AIAS_ENGINE_TICK", "0")
    monkeypatch.setenv("AIAS_RUNTIME_MAX_CONCURRENT_TASKS", "1")
    monkeypatch.setenv("AIAS_FANOUT", fanout)
    monkeypatch.setenv("AIAS_FANOUT_CONCURRENCY", concurrency)
    monkeypatch.delenv("RUNTIME_USER_INTENT", raising=False)


# ---------------------------------------------------------------- 1) 并行 N → N 步


def test_parallel_round_charges_one_step_per_intent(monkeypatch, tmp_path):
    _setup(monkeypatch, concurrency="3")
    client = _TokenClient(["t1"])
    runtime = _KwRuntime(graph=_three_intents())
    worker = _worker(client, runtime, monkeypatch, tmp_path)

    asyncio.run(worker._tick_tasks())

    assert len(runtime.many_calls) == 1, "一次 tick = 一轮 fan-out"
    assert len(runtime.many_calls[0]["intents"]) == 3
    assert client.put_calls == [("t1", 3)], f"3 个意图 → 3 步，实际 {client.put_calls}"
    assert worker.steps == {"t1": 3}


def test_parallel_round_with_two_intents_charges_two(monkeypatch, tmp_path):
    """并发度 3 但前沿只有 2 个：按**真的派发出去**的意图数收，不按并发度上限收。"""
    from app.runtime.exploration import ExplorationGraph

    _setup(monkeypatch, concurrency="3")
    graph = ExplorationGraph(clock=lambda: 100.0)
    for name in ("alpha", "beta"):          # 只有两个意图 → frontier 长度 2
        graph.add_intent({"summary": name, "task_id": "t1"})
    client = _TokenClient(["t1"])
    runtime = _KwRuntime(graph=graph)
    worker = _worker(client, runtime, monkeypatch, tmp_path)

    asyncio.run(worker._tick_tasks())

    assert len(runtime.many_calls[0]["intents"]) == 2
    assert client.put_calls == [("t1", 2)], f"2 个意图 → 2 步，实际 {client.put_calls}"
    assert worker.steps == {"t1": 2}


# ------------------------------------------------- 2) 串行 / 并发 1 → 恰好 1 步


def test_serial_round_charges_exactly_one_step(monkeypatch, tmp_path):
    _setup(monkeypatch, concurrency="1")
    client = _TokenClient(["t1"])
    runtime = _KwRuntime(graph=_three_intents())
    worker = _worker(client, runtime, monkeypatch, tmp_path)

    asyncio.run(worker._tick_tasks())

    assert runtime.many_calls == [], "并发度 1 不走 fan-out"
    assert len(runtime.step_calls) == 1
    assert client.put_calls == [("t1", 1)], "串行 = 1 步（逐字等价旧行为）"
    assert worker.steps == {"t1": 1}


def test_fanout_disabled_charges_exactly_one_step(monkeypatch, tmp_path):
    _setup(monkeypatch, concurrency="3", fanout="0")
    client = _TokenClient(["t1", "t2"])
    runtime = _KwRuntime(graph=_three_intents())
    worker = _worker(client, runtime, monkeypatch, tmp_path)

    asyncio.run(worker._tick_tasks())

    assert runtime.many_calls == []
    assert client.put_calls == [("t1", 1), ("t2", 1)]
    assert worker.steps == {"t1": 1, "t2": 1}


# ------------------------------------------- 3) 并行退化单步 → 只算 1 步（不凭空收费）


def test_degraded_parallel_round_charges_one_step(monkeypatch, tmp_path):
    _setup(monkeypatch, concurrency="3")
    client = _TokenClient(["t1"])
    runtime = _KwRuntime(graph=_three_intents(), many_boom="step_many exploded")
    worker = _worker(client, runtime, monkeypatch, tmp_path)

    asyncio.run(worker._tick_tasks())

    assert len(runtime.step_calls) == 1, "退化成本轮单步"
    assert client.put_calls == [("t1", 1)], \
        f"真正只跑了一次 step → 只能算 1 步，实际 {client.put_calls}"
    assert worker.steps == {"t1": 1}


# ------------------------------------------- 4) 成本墙真的会咬：并行一轮顶到 steps_limit


def test_budget_wall_now_bites_after_a_single_parallel_round(monkeypatch, tmp_path):
    """``steps_limit=3`` + 并发 3：一轮就到顶，第二轮被拦。

    改之前（恒 +1）同样的配置要跑三轮才停 —— 这就是「并行等于免费」的现场。
    """
    _setup(monkeypatch, concurrency="3")
    monkeypatch.setenv("RUNTIME_BUDGET_MODE", "capped")     # 非 continuous 才查 steps 档
    monkeypatch.setenv("RUNTIME_MAX_STEPS_PER_TASK", "3")
    client = _TokenClient(["t1"])
    runtime = _KwRuntime(graph=_three_intents())
    worker = _worker(client, runtime, monkeypatch, tmp_path)

    asyncio.run(worker._tick_tasks())
    assert worker.steps == {"t1": 3}
    assert len(runtime.many_calls) == 1

    state = {"steps": 3, "seconds": 0, "tokens": 0, "context": {}}
    limits = {"steps": 3, "seconds": 999, "tokens": 999}
    assert worker._budget_exhausted(state, limits) == "steps(3/3)"

    # 第二轮：预算已尽，不许再跑（step_many 不再被调用）
    asyncio.run(worker._tick_tasks())
    assert len(runtime.many_calls) == 1, "预算耗尽后不许再 fan-out"
    assert len(runtime.step_calls) == 0, "也不许偷偷退回单步继续烧"
    # 超额处理后 worker 会把本地账本交给后端（`steps` 里这条被 pop 掉），
    # 所以这里断言的是"没有再产生新的步数"，而不是"账本还留着 3"。
    assert ("t1", 3) in client.put_calls, f"上报名必须是 3 步：{client.put_calls}"
    assert worker.steps.get("t1", 0) in (0, 3)
