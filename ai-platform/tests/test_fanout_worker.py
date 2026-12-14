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
