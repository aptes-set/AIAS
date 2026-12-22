"""P4.5 语义：预算是“问用户”，不是“替用户停”。

用户要求：模型没完成目标前应能一直工作；是否暂停由用户决定。
因此默认 `RUNTIME_BUDGET_MODE=ask`：超预算 → waiting_user + 事件 `budget_exceeded`，
不 finalize；用户 resume 时后端追加 chunk。`auto_extend` 自动续额；`off` 完全不管；
`RUNTIME_HARD_STOP=1` 才保留旧的 finalize（逃生阀，默认关）。

覆盖：
1) 预算足够时，连续跑 10 步不会停（旧实现第 7 步就掐断）
2) ask 模式：超预算 → transition(waiting_user) + budget_exceeded 事件，且不 finalize
3) auto_extend：超预算自动追加额度并继续
4) off：完全忽略预算
5) hard_stop=1：逃生阀，finalize
6) 每步把计数写回 backend（续跑依据）
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.runtime.worker import RuntimeWorker, enabled


class _FakeClient:
    def __init__(self, task_id: str = "t1", state: dict | None = None):
        self.task_id = task_id
        self.state = state or {"steps": 0, "seconds_spent": 0, "tokens_spent": 0, "context": {}}
        self.finalized: list[tuple[str, str]] = []
        self.transitions: list[tuple[str, str, str]] = []
        self.events: list[tuple[str, str, dict]] = []
        self.put_calls: list[dict] = []

    async def list_tasks(self, state: str, limit: int = 50):
        if state != "running":
            return []
        return [{"taskId": self.task_id, "mode": "recon", "state": state}]

    async def finalize(self, task_id: str, reason: str):
        self.finalized.append((task_id, reason))
        return {"taskId": task_id}

    async def transition(self, task_id: str, to_state: str, *, actor="runtime", reason="", metadata=None):
        self.transitions.append((task_id, to_state, reason))
        return {"taskId": task_id, "state": to_state}

    async def append_event(self, task_id: str, event_type: str, payload):
        self.events.append((task_id, event_type, payload if isinstance(payload, dict) else {"payload": payload}))
        return {"type": event_type}

    async def get_context(self, task_id: str):
        return dict(self.state)

    async def put_context(self, task_id: str, *, context=None, steps=None,
                          seconds_spent=None, tokens_spent=None):
        self.put_calls.append({"context": context, "steps": steps,
                               "seconds_spent": seconds_spent, "tokens_spent": tokens_spent})
        if steps is not None:
            self.state["steps"] = steps
        if seconds_spent is not None:
            self.state["seconds_spent"] = seconds_spent
        if tokens_spent is not None:
            self.state["tokens_spent"] = tokens_spent
        if context is not None:
            self.state["context"] = context
        return dict(self.state)


class _FakeRuntime:
    def __init__(self, usage: dict | None = None, decision: str = "continue"):
        self.steps: list[dict] = []
        self.usage = usage or {}
        self.decision = decision

    async def step(self, task_id: str, budget: dict | None = None, user_intent: str = ""):
        self.steps.append({"task_id": task_id, **(budget or {})})
        return {"ok": True, "usage": dict(self.usage),
                "frame": {"decision": self.decision}}


def _worker(client, runtime, **kwargs) -> RuntimeWorker:
    worker = RuntimeWorker(client=client, runtime=runtime, interval=0, **kwargs)
    worker._claim = lambda task_id: asyncio.sleep(0, result=True)  # type: ignore[assignment]
    worker._release = lambda task_id: asyncio.sleep(0, result=None)  # type: ignore[assignment]
    return worker


def test_more_than_six_steps_are_not_cut_off():
    client = _FakeClient()
    runtime = _FakeRuntime()
    worker = _worker(client, runtime, max_steps=50)

    for _ in range(10):
        asyncio.run(worker.tick())

    assert client.finalized == [], "旧实现会在第 7 步 finalize；预算制不应掐断"
    assert len(runtime.steps) == 10
    assert client.put_calls[-1]["steps"] == 10


def test_budget_overrun_pauses_for_user_instead_of_finalizing(monkeypatch):
    monkeypatch.setenv("RUNTIME_BUDGET_MODE", "ask")
    client = _FakeClient()
    runtime = _FakeRuntime()
    worker = _worker(client, runtime, max_steps=3)

    for _ in range(4):
        asyncio.run(worker.tick())

    assert len(runtime.steps) == 3
    assert client.finalized == [], "超预算不能替用户停"
    assert client.transitions and client.transitions[0][1] == "waiting_user"
    assert "budget_exceeded" in client.transitions[0][2]
    assert any(e[1] == "budget_exceeded" for e in client.events)


def test_auto_extend_keeps_working(monkeypatch):
    monkeypatch.setenv("RUNTIME_BUDGET_MODE", "auto_extend")
    client = _FakeClient()
    runtime = _FakeRuntime()
    worker = _worker(client, runtime, max_steps=2)

    for _ in range(4):
        asyncio.run(worker.tick())

    assert client.finalized == []
    assert not client.transitions, "auto_extend 不应暂停"
    assert len(runtime.steps) == 4, "自动续额后应继续执行"
    budget = client.put_calls[-1]["context"].get("budget") or {}
    assert budget.get("steps_limit", 0) > 2


def test_off_mode_ignores_budget(monkeypatch):
    monkeypatch.setenv("RUNTIME_BUDGET_MODE", "off")
    client = _FakeClient(state={"steps": 10_000, "seconds_spent": 10_000_000,
                               "tokens_spent": 10_000_000, "context": {}})
    runtime = _FakeRuntime()
    worker = _worker(client, runtime, max_steps=1)

    asyncio.run(worker.tick())

    assert runtime.steps, "off 模式必须继续工作（是否暂停由用户决定）"
    assert client.finalized == [] and not client.transitions


def test_hard_stop_escape_hatch(monkeypatch):
    monkeypatch.setenv("RUNTIME_BUDGET_MODE", "ask")
    monkeypatch.setenv("RUNTIME_HARD_STOP", "1")
    client = _FakeClient()
    runtime = _FakeRuntime()
    worker = _worker(client, runtime, max_steps=1)

    for _ in range(2):
        asyncio.run(worker.tick())

    assert client.finalized and "budget_exhausted" in client.finalized[0][1]


def test_seconds_and_tokens_still_counted(monkeypatch):
    monkeypatch.setenv("RUNTIME_BUDGET_MODE", "ask")
    client = _FakeClient(state={"steps": 1, "seconds_spent": 99_999, "tokens_spent": 0, "context": {}})
    runtime = _FakeRuntime()
    worker = _worker(client, runtime, max_steps=50)

    asyncio.run(worker.tick())

    assert runtime.steps == []
    assert client.transitions and "seconds" in client.transitions[0][2]


def test_continuous_mode_only_stops_on_token_exhaustion(monkeypatch):
    """默认 continuous：步数/秒数超了也继续跑，只有 token 耗尽才请用户决定。"""
    monkeypatch.setenv("RUNTIME_BUDGET_MODE", "continuous")
    client = _FakeClient(state={"steps": 5000, "seconds_spent": 10_000_000,
                                "tokens_spent": 0, "context": {}})
    runtime = _FakeRuntime()
    worker = _worker(client, runtime, max_steps=1)

    asyncio.run(worker.tick())

    assert runtime.steps, "steps/seconds 只是提示，不该阻止继续工作"
    assert not client.transitions and not client.finalized


def test_continuous_mode_pauses_when_tokens_exhausted(monkeypatch):
    monkeypatch.setenv("RUNTIME_BUDGET_MODE", "continuous")
    client = _FakeClient(state={"steps": 10, "seconds_spent": 10,
                                "tokens_spent": 9_999_999, "context": {}})
    runtime = _FakeRuntime()
    worker = _worker(client, runtime, max_steps=2000)

    asyncio.run(worker.tick())

    assert runtime.steps == [], "token 耗尽时不继续调用模型"
    assert client.transitions and client.transitions[0][1] == "waiting_user"
    assert "token_budget_exhausted" in client.transitions[0][2]
    assert any(e[1] == "token_budget_exhausted" for e in client.events)


def test_usage_is_added_to_token_budget(monkeypatch):
    monkeypatch.setenv("RUNTIME_BUDGET_MODE", "continuous")
    client = _FakeClient(state={"steps": 0, "seconds_spent": 0, "tokens_spent": 1000, "context": {}})
    runtime = _FakeRuntime(usage={"prompt_tokens": 700, "completion_tokens": 300, "total_tokens": 1000})
    worker = _worker(client, runtime, max_steps=2000)

    asyncio.run(worker.tick())

    assert client.put_calls[-1]["tokens_spent"] == 2000, "LLM usage 必须累加进 token 预算"


def test_decision_blocked_hands_off_to_user(monkeypatch):
    monkeypatch.setenv("RUNTIME_BUDGET_MODE", "continuous")
    client = _FakeClient()
    runtime = _FakeRuntime(decision="blocked")
    worker = _worker(client, runtime, max_steps=2000)

    asyncio.run(worker.tick())

    assert client.transitions and client.transitions[0][1] == "waiting_user"
    assert "decision_blocked" in client.transitions[0][2]
    assert any(e[1] == "decision_blocked" for e in client.events)


def test_decision_ready_to_report_only_records_event(monkeypatch):
    monkeypatch.setenv("RUNTIME_BUDGET_MODE", "continuous")
    client = _FakeClient()
    runtime = _FakeRuntime(decision="ready_to_report")
    worker = _worker(client, runtime, max_steps=2000)

    asyncio.run(worker.tick())

    assert any(e[1] == "ready_to_report" for e in client.events)
    assert not client.transitions, "收尾由 P5 的 ReportFinalizer 做，不是 worker 直接改状态"


def test_state_is_persisted_every_step():
    client = _FakeClient()
    runtime = _FakeRuntime()
    worker = _worker(client, runtime, max_steps=50)

    asyncio.run(worker.tick())
    asyncio.run(worker.tick())

    assert len(client.put_calls) == 2
    assert client.put_calls[0]["steps"] == 1
    assert client.put_calls[1]["steps"] == 2
    assert client.put_calls[-1]["seconds_spent"] is not None


def test_worker_gate_is_importable():
    """app/main.py 的 lifespan 直接 `from app.runtime.worker import enabled`。

    这个符号缺了 → ImportError 被 except 吞掉 → 真栈里 RUNTIME_WORKER_ENABLED=1
    也永远起不来 worker（预算/续跑在真栈不生效）。
    """
    from app.runtime import worker as worker_module

    assert callable(worker_module.enabled)
    assert callable(enabled)


def test_worker_gate_reads_the_env(monkeypatch):
    monkeypatch.delenv("RUNTIME_WORKER_ENABLED", raising=False)
    assert enabled() is False, "默认必须是关的，避免测试/演示意外起 worker"

    for value in ("0", "false", "False", "off", ""):
        monkeypatch.setenv("RUNTIME_WORKER_ENABLED", value)
        assert enabled() is False, value

    for value in ("1", "true", "TRUE", "on"):
        monkeypatch.setenv("RUNTIME_WORKER_ENABLED", value)
        assert enabled() is True, value
