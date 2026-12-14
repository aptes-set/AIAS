"""B2 worker 任务级并发：N=1 与改动前的串行循环逐字一致，N>1 真并发，异常隔离。

判据（每条都数得出来）：

1. ``AIAS_RUNTIME_MAX_CONCURRENT_TASKS=1``：step 调用**顺序 == 任务列表顺序**、每个任务
   恰好一次、峰值并发 1、``put_context`` 次数 == 任务数 —— 与改动前的 ``for task in tasks``
   串行循环一致；
2. ``=3``：6 个任务各停 30ms → 峰值并发**正好** 3、每个任务恰好一次、计数与串行一致
   （每任务 1 步、6 次 context 写回）；
3. 一个任务抛异常：并发路径丢它并 ``logger.exception``，其余照跑；**串行路径保持旧语义**
   （异常从 ``_tick_tasks`` 冒出来）—— 这是"N=1 逐字一致"的关键一条；
4. 并发度环境变量 clamp 1..16：0/-5 → 1，99 → 16，乱码 → 默认 3。

全部在本地假件上跑：不打真模型、不连 redis（``_claim``/``_release`` 直接打桩成放行）。
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.runtime.worker import (  # noqa: E402
    DEFAULT_MAX_CONCURRENT_TASKS,
    MAX_CONCURRENT_TASKS,
    RuntimeWorker,
)


# ------------------------------------------------------------------ 假件


class _MultiClient:
    """多任务假 backend：只实现 worker 的 tick 会碰的接口。"""

    def __init__(self, task_ids: list[str]):
        self.task_ids = list(task_ids)
        self.put_calls: list[tuple[str, int | None]] = []
        self.events: list[tuple[str, str]] = []
        self.listed = 0

    async def list_tasks(self, state: str, limit: int = 50):
        self.listed += 1
        if state != "running":
            return []
        return [{"taskId": tid, "mode": "recon", "state": state} for tid in self.task_ids]

    async def get_task_ai_config(self, task_id: str):
        return {"configured": False}

    async def get_context(self, task_id: str):
        return {"steps": 0, "seconds_spent": 0, "tokens_spent": 0, "context": {}}

    async def put_context(self, task_id: str, *, context=None, steps=None,
                          seconds_spent=None, tokens_spent=None):
        self.put_calls.append((task_id, steps))
        return {"ok": True}

    async def append_event(self, task_id: str, event_type: str, payload):
        self.events.append((task_id, event_type))
        return {"type": event_type}

    async def transition(self, task_id: str, to_state: str, *, actor="runtime",
                         reason="", metadata=None):
        return {"taskId": task_id, "state": to_state}

    async def finalize(self, task_id: str, reason: str = ""):
        return {"taskId": task_id}


class _Runtime:
    """step 桩：记调用顺序/次数、测峰值并发、可指定必炸的任务、可指定 sleep。"""

    def __init__(self, *, sleep: float = 0.0, boom: set[str] | None = None):
        self.sleep = float(sleep)
        self.boom = set(boom or ())
        self.calls: list[str] = []
        self.live = {"now": 0, "peak": 0}

    async def step(self, task_id: str, budget: dict | None = None, user_intent: str = ""):
        self.calls.append(task_id)
        self.live["now"] += 1
        self.live["peak"] = max(self.live["peak"], self.live["now"])
        try:
            if self.sleep:
                await asyncio.sleep(self.sleep)
            if task_id in self.boom:
                raise RuntimeError(f"boom:{task_id}")
            return {"ok": True, "usage": {}, "frame": {"decision": "continue"},
                    "observation": {}}
        finally:
            self.live["now"] -= 1


def _worker(client, runtime, monkeypatch, tmp_path) -> RuntimeWorker:
    """造一个 worker 并把跨进程租约打桩掉（等于"没有 redis"的单进程行为）。"""
    monkeypatch.setenv("RUNTIME_PAUSE_FILE", str(tmp_path / "runtime.pause"))
    monkeypatch.delenv("REDIS_URL", raising=False)
    worker = RuntimeWorker(client=client, runtime=runtime, interval=0)

    async def _claim(task_id: str) -> bool:
        return True

    async def _release(task_id: str) -> None:
        return None

    worker._claim = _claim            # type: ignore[assignment]
    worker._release = _release        # type: ignore[assignment]
    return worker


# --------------------------------------------- 1) N=1：顺序与次数与旧行为一致


def test_single_task_concurrency_matches_legacy_serial_loop(monkeypatch, tmp_path):
    monkeypatch.setenv("AIAS_ENGINE_TICK", "0")   # 不经过引擎层排序，直接用 list 顺序
    monkeypatch.setenv("AIAS_RUNTIME_MAX_CONCURRENT_TASKS", "1")
    ids = ["t1", "t2", "t3", "t4"]
    client = _MultiClient(ids)
    runtime = _Runtime(sleep=0.005)
    worker = _worker(client, runtime, monkeypatch, tmp_path)

    asyncio.run(worker._tick_tasks())

    assert worker._task_concurrency() == 1
    assert runtime.calls == ids, f"N=1 必须按任务列表顺序逐个跑：{runtime.calls}"
    assert runtime.live["peak"] == 1, "N=1 不许并发"
    assert [tid for tid, _steps in client.put_calls] == ids, "每个任务都要写回一次 context"
    assert [steps for _tid, steps in client.put_calls] == [1, 1, 1, 1], "每任务 1 步"
    assert worker.steps == {tid: 1 for tid in ids}
    assert worker.active == set(), "跑完 active 必须是空集（finally 维护）"


def test_empty_task_list_is_a_noop(monkeypatch, tmp_path):
    monkeypatch.setenv("AIAS_ENGINE_TICK", "0")
    monkeypatch.setenv("AIAS_RUNTIME_MAX_CONCURRENT_TASKS", "3")
    client = _MultiClient([])
    runtime = _Runtime()
    worker = _worker(client, runtime, monkeypatch, tmp_path)

    asyncio.run(worker._tick_tasks())

    assert runtime.calls == [] and client.put_calls == []
    assert client.listed == 2, "planning/running 各列一次（与改动前一致）"


# --------------------------------------------------- 2) N=3：真并发 + 计数一致


def test_three_task_slots_are_really_parallel_and_each_task_runs_once(monkeypatch, tmp_path):
    monkeypatch.setenv("AIAS_ENGINE_TICK", "0")
    monkeypatch.setenv("AIAS_RUNTIME_MAX_CONCURRENT_TASKS", "3")
    ids = [f"t{n}" for n in range(6)]
    client = _MultiClient(ids)
    runtime = _Runtime(sleep=0.03)
    worker = _worker(client, runtime, monkeypatch, tmp_path)

    asyncio.run(worker._tick_tasks())

    assert runtime.live["peak"] == 3, f"3 个任务必须同时停在 await 上，实测 {runtime.live['peak']}"
    assert sorted(runtime.calls) == sorted(ids), "6 个任务都要被跑到，且各一次"
    assert len(runtime.calls) == len(ids)
    assert len(client.put_calls) == 6
    assert worker.steps == {tid: 1 for tid in ids}
    assert worker.active == set()


# ------------------------------------------------------------ 3) 异常隔离语义


def test_one_crashing_task_does_not_stop_others_when_concurrent(monkeypatch, tmp_path):
    monkeypatch.setenv("AIAS_ENGINE_TICK", "0")
    monkeypatch.setenv("AIAS_RUNTIME_MAX_CONCURRENT_TASKS", "3")
    ids = ["t1", "t2", "t3", "t4"]
    client = _MultiClient(ids)
    runtime = _Runtime(sleep=0.01, boom={"t2"})
    worker = _worker(client, runtime, monkeypatch, tmp_path)

    asyncio.run(worker._tick_tasks())      # 不抛就是通过

    assert sorted(runtime.calls) == sorted(ids), "一个任务炸了，别的照跑"
    assert [tid for tid, _steps in client.put_calls] == ["t1", "t3", "t4"], \
        "炸掉的那一步不该写回 steps（与旧行为一致：异常路径不推进预算）"
    assert worker.active == set()


def test_serial_path_keeps_legacy_exception_propagation(monkeypatch, tmp_path):
    """N=1 时异常必须照旧从 _tick_tasks 冒出来（旧代码就是这么冒的）。"""
    monkeypatch.setenv("AIAS_ENGINE_TICK", "0")
    monkeypatch.setenv("AIAS_RUNTIME_MAX_CONCURRENT_TASKS", "1")
    client = _MultiClient(["t1", "t2"])
    runtime = _Runtime()
    worker = _worker(client, runtime, monkeypatch, tmp_path)

    async def _boom(task_id: str) -> bool:
        raise RuntimeError(f"claim exploded:{task_id}")

    worker._claim = _boom       # type: ignore[assignment]
    with pytest.raises(RuntimeError):
        asyncio.run(worker._tick_tasks())
    assert runtime.calls == [], "抢租约就爆了，step 一次都不该跑"


def test_concurrent_path_swallows_task_level_crash(monkeypatch, tmp_path):
    """N=3 时同样的崩溃只是"这个任务这轮丢掉"，其余任务照跑。"""
    monkeypatch.setenv("AIAS_ENGINE_TICK", "0")
    monkeypatch.setenv("AIAS_RUNTIME_MAX_CONCURRENT_TASKS", "3")
    client = _MultiClient(["t1", "t2"])
    runtime = _Runtime()
    worker = _worker(client, runtime, monkeypatch, tmp_path)

    async def _boom(task_id: str) -> bool:
        raise RuntimeError(f"claim exploded:{task_id}")

    worker._claim = _boom       # type: ignore[assignment]
    asyncio.run(worker._tick_tasks())      # 不抛
    assert runtime.calls == []


# ------------------------------------------------------- 4) 并发度 clamp


def test_task_concurrency_env_is_clamped(monkeypatch, tmp_path):
    client = _MultiClient([])
    worker = _worker(client, _Runtime(), monkeypatch, tmp_path)

    monkeypatch.delenv("AIAS_RUNTIME_MAX_CONCURRENT_TASKS", raising=False)
    assert worker._task_concurrency() == DEFAULT_MAX_CONCURRENT_TASKS == 3

    for raw, expected in (("1", 1), ("0", 1), ("-5", 1), ("16", 16), ("99", 16),
                          ("abc", DEFAULT_MAX_CONCURRENT_TASKS)):
        monkeypatch.setenv("AIAS_RUNTIME_MAX_CONCURRENT_TASKS", raw)
        assert worker._task_concurrency() == expected, f"{raw} → {expected}"
    assert MAX_CONCURRENT_TASKS == 16

# ------------------------------------------------ 5) B2 意图级并行接进生产循环（追加）
#
# 这一节只**追加**：前面 4 节的断言一个字没动。判据（都数得出来）：
#
# 5.1 ``AIAS_FANOUT=0``：``_process_task`` 必须退回**逐字**旧单步 —— 每任务恰好一次
#     ``runtime.step``、``step_many`` 一次都不许调、``budget``/``user_intent`` 与改动前
#     逐字相同（键集都相同）；
# 5.2 并发度 1：同上（两条独立的退回路径，各自有用例）；
# 5.3 并行路径：取 frontier（上限 = 并发度）→ ``step_many`` 一次 → 合并结果落库
#     （steps += 实际执行的意图数、token 记账走聚合 usage、落 ``intent_parallel`` 事件）；
# 5.4 降级：``step_many`` 抛异常 → 不抛、落事件、退化成本轮单步；图不可用 → 直接单步；
# 5.5 并发度环境变量写错（99 / 0）→ 回落默认配置，tick 照跑。

from app.runtime.exploration import ExplorationGraph  # noqa: E402  （追加：只在 5) 用）


class _KwRuntime:
    """意图级并行接线桩：``step`` 记完整 kwargs；``step_many``/``graph_for`` 可按指令工作。"""

    def __init__(self, *, graph=None, with_many: bool = True, with_graph: bool = True,
                 many_boom: str = "", graph_boom: str = "", aggregate: dict | None = None,
                 merged: dict | None = None, budget: dict | None = None,
                 parallel: dict | None = None):
        self._graph = graph
        self.many_boom = many_boom
        self.graph_boom = graph_boom
        self.aggregate = aggregate if aggregate is not None else {
            "task_id": "t1", "usage": {"total_tokens": 5},
            "frame": {"decision": "continue"},
            "observation": {"ok": True, "summary": "aggregate"},
        }
        self.merged = merged if merged is not None else {
            "total": 3, "done": 3, "failed": 0, "skipped": 0, "tokens": 15,
            "evidence_written": 3, "duplicates": 0, "degraded": [],
        }
        self.budget = budget if budget is not None else {
            "workers": 3, "shares": {"1": 100, "2": 100, "3": 100}, "spent": {},
            "over": [], "total_share": 300, "total_spent": 15,
        }
        self.parallel = parallel if parallel is not None else {
            "concurrency": 3, "intents": 3, "shares": [100, 100, 100],
            "user_intent_shared": True, "appends": 2, "structurals": 4, "requeues": 0,
        }
        self.step_calls: list[dict] = []
        self.many_calls: list[dict] = []
        self.graph_calls: list[str] = []
        if with_many:
            self.step_many = self._step_many        # type: ignore[assignment]
        if with_graph:
            self.graph_for = self._graph_for        # type: ignore[assignment]

    async def step(self, task_id: str, **kwargs):
        self.step_calls.append({"task_id": task_id, **kwargs})
        return {"ok": True, "usage": {"total_tokens": 0},
                "frame": {"decision": "continue"}, "observation": {}}

    async def _graph_for(self, task_id: str):
        self.graph_calls.append(str(task_id))
        if self.graph_boom:
            raise RuntimeError(self.graph_boom)
        return self._graph

    async def _step_many(self, task_id: str, **kwargs):
        self.many_calls.append({"task_id": task_id, **kwargs})
        if self.many_boom:
            raise RuntimeError(self.many_boom)
        return {"task_id": str(task_id), "results": [], "merged": dict(self.merged),
                "degraded": "", "aggregate": dict(self.aggregate),
                "budget": dict(self.budget), "parallel": dict(self.parallel)}


class _TokenClient(_MultiClient):
    """在既有假 client 上**追加**记录 tokens 与事件 payload（不改既有断言用到的字段）。"""

    def __init__(self, task_ids: list[str]):
        super().__init__(task_ids)
        self.token_writes: list[tuple[str, int | None]] = []
        self.event_payloads: list[tuple[str, str, dict]] = []

    async def put_context(self, task_id: str, *, context=None, steps=None,
                          seconds_spent=None, tokens_spent=None):
        self.token_writes.append((task_id, tokens_spent))
        return await super().put_context(task_id, context=context, steps=steps,
                                         seconds_spent=seconds_spent,
                                         tokens_spent=tokens_spent)

    async def append_event(self, task_id: str, event_type: str, payload):
        self.event_payloads.append((str(task_id), str(event_type),
                                    payload if isinstance(payload, dict) else {}))
        return await super().append_event(task_id, event_type, payload)


def _note(client, name: str = "intent_parallel") -> dict:
    """取最后一条指定事件（意图级并行的收口事件）。"""
    rows = [payload for _tid, etype, payload in client.event_payloads if etype == name]
    assert rows, f"缺事件 {name}：{[entry[1] for entry in client.event_payloads]}"
    return rows[-1]


def _three_intents(task_id: str = "t1") -> ExplorationGraph:
    graph = ExplorationGraph(clock=lambda: 100.0)
    for name in ("alpha", "beta", "gamma"):
        graph.add_intent({"summary": name, "task_id": task_id})
    return graph


def _legacy_budget(worker: RuntimeWorker) -> dict:
    """改动前那一行 ``budget=`` 的字面口径（用来逐字比对）。"""
    return {**{k: 0 for k in ("steps", "seconds", "tokens")},
            **{f"max_{k}": v for k, v in worker.budgets().items()}}


DEFAULT_INTENT = "按树前沿验证；优先产出可复现证据；未完成目标不要停"


def test_fanout_disabled_keeps_the_legacy_single_step_path_verbatim(monkeypatch, tmp_path):
    monkeypatch.setenv("AIAS_ENGINE_TICK", "0")
    monkeypatch.setenv("AIAS_RUNTIME_MAX_CONCURRENT_TASKS", "1")
    monkeypatch.setenv("AIAS_FANOUT", "0")
    monkeypatch.delenv("RUNTIME_USER_INTENT", raising=False)
    ids = ["t1", "t2"]
    client = _TokenClient(ids)
    runtime = _KwRuntime(graph=_three_intents("t1"))
    worker = _worker(client, runtime, monkeypatch, tmp_path)

    asyncio.run(worker._tick_tasks())

    assert runtime.many_calls == [], "AIAS_FANOUT=0 时 step_many 一次都不许调"
    assert [call["task_id"] for call in runtime.step_calls] == ids, \
        "逐字退回：每个任务恰好一次 step，顺序 == 任务列表顺序"
    expected = _legacy_budget(worker)
    for call in runtime.step_calls:
        assert call["budget"] == expected, f"budget 必须与改动前逐字相同：{call['budget']}"
        assert call["user_intent"] == DEFAULT_INTENT, "user_intent 必须与改动前逐字相同"
        assert set(call) == {"task_id", "budget", "user_intent"}, \
            f"step 的调用形状不许变：{sorted(call)}"
    assert client.put_calls == [("t1", 1), ("t2", 1)]
    assert worker.steps == {tid: 1 for tid in ids}


def test_concurrency_one_keeps_the_legacy_single_step_path(monkeypatch, tmp_path):
    monkeypatch.setenv("AIAS_ENGINE_TICK", "0")
    monkeypatch.setenv("AIAS_RUNTIME_MAX_CONCURRENT_TASKS", "1")
    monkeypatch.setenv("AIAS_FANOUT", "1")
    monkeypatch.setenv("AIAS_FANOUT_CONCURRENCY", "1")
    client = _TokenClient(["t1"])
    runtime = _KwRuntime(graph=_three_intents())
    worker = _worker(client, runtime, monkeypatch, tmp_path)

    asyncio.run(worker._tick_tasks())

    assert runtime.many_calls == [], "并发度 1 时不许 fan-out（语义等价旧单步）"
    assert len(runtime.step_calls) == 1
    assert runtime.step_calls[0]["budget"] == _legacy_budget(worker)
    assert client.put_calls == [("t1", 1)]


def test_parallel_round_fans_out_frontier_and_persists_the_merged_result(monkeypatch, tmp_path):
    monkeypatch.setenv("AIAS_ENGINE_TICK", "0")
    monkeypatch.setenv("AIAS_RUNTIME_MAX_CONCURRENT_TASKS", "1")
    monkeypatch.setenv("AIAS_FANOUT", "1")
    monkeypatch.setenv("AIAS_FANOUT_CONCURRENCY", "3")
    monkeypatch.delenv("RUNTIME_USER_INTENT", raising=False)
    client = _TokenClient(["t1"])
    graph = _three_intents()
    runtime = _KwRuntime(graph=graph)
    worker = _worker(client, runtime, monkeypatch, tmp_path)

    asyncio.run(worker._tick_tasks())

    assert runtime.step_calls == [], "并行路径不许再单独打一次 step（否则双跑双花）"
    assert len(runtime.many_calls) == 1, "一次 tick = 一轮 fan-out"
    call = runtime.many_calls[0]
    assert call["task_id"] == "t1"
    assert call["concurrency"] == 3, "并发度 = AIAS_FANOUT_CONCURRENCY"
    assert [intent.id for intent in call["intents"]] == [1, 2, 3], \
        "取的就是本任务 frontier（上限 = 并发度）"
    assert call["user_intent"] == DEFAULT_INTENT, "任务级 user_intent 原样传给并行层"
    assert call["budget"] == _legacy_budget(worker), "串并行共用同一份 budget 口径"
    assert call["budget_shares"] == [1333333, 1333333, 1333334], \
        f"任务剩余预算按 B/N 切给每个 worker：{call['budget_shares']}"
    assert sum(call["budget_shares"]) == worker.budgets()["tokens"]

    # 2026-12-14 B2 修正：并行轮按**实际执行的意图数**记步（3 个意图 = 3 步）。
    # 原来是这里恒 +1 → 并发 3 只花 1 步，成本墙的 steps 档对并行任务等于没有。
    assert client.put_calls == [("t1", 3)], "并发 3 个意图 → 3 步"
    assert client.token_writes == [("t1", 5)], "token 记账走聚合 usage（5）"
    assert worker.steps == {"t1": 3}
    assert worker.active == set()
    note = _note(client)
    assert note["done"] == 3 and note["concurrency"] == 3
    assert note["shares"] == [1333333, 1333333, 1333334]
    assert note["degraded"] == "" and note["requeues"] == 0


def test_step_many_crash_falls_back_to_single_step_without_raising(monkeypatch, tmp_path):
    monkeypatch.setenv("AIAS_ENGINE_TICK", "0")
    monkeypatch.setenv("AIAS_RUNTIME_MAX_CONCURRENT_TASKS", "1")
    monkeypatch.setenv("AIAS_FANOUT", "1")
    monkeypatch.setenv("AIAS_FANOUT_CONCURRENCY", "3")
    client = _TokenClient(["t1"])
    runtime = _KwRuntime(graph=_three_intents(), many_boom="step_many exploded")
    worker = _worker(client, runtime, monkeypatch, tmp_path)

    asyncio.run(worker._tick_tasks())      # 不抛就是通过

    assert len(runtime.many_calls) == 1 and len(runtime.step_calls) == 1, \
        "并行层炸了 → 退化成这一轮的单步（任务继续，不停在这里）"
    note = _note(client)
    assert note["fallback"] == "single_step"
    assert note["degraded"].startswith("parallel_failed: RuntimeError"), note["degraded"]
    assert client.put_calls == [("t1", 1)]
    assert worker.active == set()


def test_unavailable_graph_degrades_to_single_step(monkeypatch, tmp_path):
    monkeypatch.setenv("AIAS_ENGINE_TICK", "0")
    monkeypatch.setenv("AIAS_RUNTIME_MAX_CONCURRENT_TASKS", "1")
    monkeypatch.setenv("AIAS_FANOUT", "1")
    monkeypatch.setenv("AIAS_FANOUT_CONCURRENCY", "3")
    client = _TokenClient(["t1"])
    runtime = _KwRuntime(graph=_three_intents(), graph_boom="graph backend exploded")
    worker = _worker(client, runtime, monkeypatch, tmp_path)

    asyncio.run(worker._tick_tasks())

    assert runtime.many_calls == [], "图取不到就不许 fan-out"
    assert len(runtime.step_calls) == 1, "降级成本轮单步（旧行为），任务继续"
    note = _note(client)
    assert note["degraded"].startswith("graph_unavailable: RuntimeError"), note["degraded"]
    assert note["fallback"] == "single_step"


def test_invalid_fanout_concurrency_env_does_not_break_the_tick(monkeypatch, tmp_path):
    monkeypatch.setenv("AIAS_ENGINE_TICK", "0")
    monkeypatch.setenv("AIAS_RUNTIME_MAX_CONCURRENT_TASKS", "1")
    monkeypatch.setenv("AIAS_FANOUT", "1")
    client = _TokenClient(["t1"])
    runtime = _KwRuntime(graph=_three_intents())
    worker = _worker(client, runtime, monkeypatch, tmp_path)

    monkeypatch.setenv("AIAS_FANOUT_CONCURRENCY", "99")     # 越界：服务层抛，tick 回落默认
    config = worker._fanout_config()
    assert config.max_concurrency == 3 and config.enabled is True
    asyncio.run(worker._tick_tasks())
    assert len(runtime.many_calls) == 1 and runtime.many_calls[0]["concurrency"] == 3

    monkeypatch.setenv("AIAS_FANOUT_CONCURRENCY", "0")      # 下界：同样回落默认
    assert worker._fanout_config().max_concurrency == 3

