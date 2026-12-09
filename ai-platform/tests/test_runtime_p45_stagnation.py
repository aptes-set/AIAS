"""P4.5 停滞检测（P45-08）：连续 N 步没有新证据 → 事件 + 换假设提示，**不终止任务**。

覆盖：
1) 3 步无新证据 → 恰好 1 条 `stagnation` 事件（payload 含 consecutive_steps/hint），
   且不 finalize、不转 waiting_user；
2) 计数落 `task_context.context.stagnation`，换一个 runtime 实例（≈重启）仍然有效；
3) 出现新 evidence 后计数归零，提示不再注入；
4) `RUNTIME_STAGNATION_STEPS` 覆盖默认阈值 N=3。
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.runtime.models import RoutedTool
from app.runtime.reasoner import Reasoner
from app.runtime.service import ReasoningRuntime
from app.runtime.tool_router import RouteOutcome


# --------------------------------------------------------------------------
# Fake doubles（确定性，无网络、无 redis、无真 LLM）
# --------------------------------------------------------------------------


class FakeLLM:
    def __init__(self):
        self.available = True
        self.model = "fake-llm"
        self.calls: list[dict] = []

    async def chat_json(self, system_prompt: str, user_payload: dict) -> dict:
        self.calls.append({
            "system": system_prompt,
            "payload": json.loads(json.dumps(user_payload, ensure_ascii=False, default=str)),
        })
        index = len(self.calls)
        return {
            "current_hypothesis": "h1",
            "claim": "目标存在可验证的边界问题",
            "required_capability": "recon.http",
            "next_action": f"采集第 {index} 组基线响应",
            "decision": "continue",
        }


class FakeRouter:
    """只返回指定工具，避免测试依赖真实 manifest 注册表。"""

    def __init__(self, *names: str):
        self.names = list(names or ("http_request",))

    def route_detailed(self, frame, context, history=None, exclude=None, **_kwargs):
        return RouteOutcome(
            tools=[RoutedTool(name=name, score=1.0) for name in self.names],
            filtered_reasons=[],
        )


NO_EVIDENCE = {
    "tool": "http_request", "ok": True, "summary": "HTTP 200 但无新证据",
    "data": {}, "verified": False, "evidence_ids": [], "artifacts": [],
}
WITH_EVIDENCE = {
    "tool": "http_request", "ok": True, "summary": "HTTP 200 发现新端点",
    "data": {}, "verified": False, "evidence_ids": ["EV-TOOL-1"], "artifacts": [],
}


class FakeExecutor:
    def __init__(self, observations: list[dict] | None = None):
        self.calls: list[dict] = []
        self.observations = list(observations or [])

    async def execute(self, frame, routed, tool_name, args, approved=None, available=None, **_kwargs):
        self.calls.append({"tool": tool_name, "args": args})
        if self.observations:
            return dict(self.observations.pop(0))
        return dict(NO_EVIDENCE, tool=tool_name)


class FakeClient:
    """Backend stand-in；带 V26 context 读写（停滞计数就落这里）。"""

    def __init__(self, task_id: str = "t1"):
        self.task_id = task_id
        self.task = {"taskId": task_id, "target": "https://app.example",
                     "state": "running", "scope": {}}
        self.tree = {
            "hypotheses": [{"id": "h1", "claim": "根假设", "status": "open",
                            "confidence": 0.5, "failure_count": 0}],
            "attempts": [],
            "target": {"tech_stack": ["nginx"]},
        }
        self.events: list[dict] = []
        self.appended: list[dict] = []
        self.state = {"steps": 0, "seconds_spent": 0, "tokens_spent": 0, "context": {}}
        self.finalized: list[tuple[str, str]] = []
        self.transitions: list[tuple[str, str, str]] = []
        self.put_calls: list[dict] = []
        self._evidence_seq = 0

    async def get_task(self, task_id):
        return dict(self.task)

    async def list_tasks(self, state="planning", limit=50):
        return [dict(self.task)] if state == self.task.get("state") else []

    async def get_events(self, task_id, since=0):
        return {"events": list(self.events)}

    async def get_tree(self, task_id):
        return json.loads(json.dumps(self.tree))

    async def append_event(self, task_id, event_type, payload):
        record = {"type": event_type, "payload": payload}
        self.appended.append(record)
        self.events.append(record)
        return {"seq": len(self.appended)}

    async def add_evidence(self, task_id, evidence_type, source, summary, payload=None):
        self._evidence_seq += 1
        item = {"id": f"EV-{self._evidence_seq}", "type": evidence_type,
                "source": source, "summary": summary}
        return item

    async def update_target_model(self, task_id, patch):
        return {"target": patch}

    async def add_hypothesis(self, task_id, claim, **kwargs):
        item = {"id": f"h{len(self.tree['hypotheses']) + 1}", "claim": claim,
                "status": kwargs.get("status", "open"), **kwargs}
        self.tree["hypotheses"].append(item)
        return item

    async def record_attempt(self, task_id, hypothesis_id, tool, fingerprint, status,
                             evidence_ids=None, args_hash=None, result_hash=None,
                             duplicate_of=None):
        self.tree["attempts"].append({"id": f"a{len(self.tree['attempts']) + 1}",
                                      "tool": tool, "status": status,
                                      "fingerprint": fingerprint})
        return {"duplicate": status == "duplicate"}

    async def verify_hypothesis(self, *args, **kwargs):
        return {"id": "f1"}

    async def transition(self, task_id, to_state, *, actor="runtime", reason="", metadata=None):
        self.transitions.append((task_id, to_state, reason))
        self.task["state"] = to_state
        return {"state": to_state}

    async def finalize(self, task_id, reason="runtime finalize"):
        self.finalized.append((task_id, reason))
        return {"taskId": task_id, "state": "completed"}

    async def get_context(self, task_id):
        return json.loads(json.dumps(self.state))

    async def put_context(self, task_id, *, context=None, steps=None,
                          seconds_spent=None, tokens_spent=None):
        self.put_calls.append({"context": context, "steps": steps})
        if context is not None:
            self.state["context"] = json.loads(json.dumps(context))
        if steps is not None:
            self.state["steps"] = int(steps)
        if seconds_spent is not None:
            self.state["seconds_spent"] = int(seconds_spent)
        if tokens_spent is not None:
            self.state["tokens_spent"] = int(tokens_spent)
        return json.loads(json.dumps(self.state))


def _runtime(client, llm=None, executor=None) -> ReasoningRuntime:
    return ReasoningRuntime(
        reasoner=Reasoner(llm if llm is not None else FakeLLM()),
        router=FakeRouter("http_request"),
        executor=executor or FakeExecutor(),
        client=client,
    )


def _stagnation_events(client) -> list[dict]:
    return [event for event in client.appended if event["type"] == "stagnation"]


# --------------------------------------------------------------------------
# 1) 三步无新证据：恰好一条事件，任务继续
# --------------------------------------------------------------------------


def test_three_steps_without_new_evidence_emit_exactly_one_event():
    client = FakeClient()
    runtime = _runtime(client)

    for _ in range(3):
        asyncio.run(runtime.step("t1"))

    events = _stagnation_events(client)
    assert len(events) == 1, "N=3 时第 3 步必须恰好出一条 stagnation 事件"
    payload = events[0]["payload"]
    assert payload["consecutive_steps"] == 3
    assert "换假设" in payload["hint"]
    assert "换机制" in payload["hint"] and "换工具族" in payload["hint"]


def test_stagnation_never_stops_the_task():
    client = FakeClient()
    runtime = _runtime(client)

    for _ in range(6):
        asyncio.run(runtime.step("t1"))

    assert client.finalized == [], "停滞检测绝不允许 finalize"
    assert client.transitions == [], "停滞检测绝不允许转 waiting_user 或改状态"
    assert client.task["state"] == "running"
    # 6 步 = 两轮阈值，事件是"到线报一次"，不是每步刷屏
    assert len(_stagnation_events(client)) == 2


# --------------------------------------------------------------------------
# 2) 提示注入下一步 Reasoner 上下文
# --------------------------------------------------------------------------


def test_stagnation_hint_reaches_the_next_reasoner_context():
    client = FakeClient()
    llm = FakeLLM()
    runtime = _runtime(client, llm)

    for _ in range(3):
        asyncio.run(runtime.step("t1"))
    asyncio.run(runtime.step("t1"))

    payload = llm.calls[-1]["payload"]
    # 第 4 步的上下文带着「前 3 步都没新证据」的计数与提示
    assert payload["stagnation"]["consecutive_steps"] == 3
    assert "换假设" in payload["stagnation"]["hint"]
    assert "STAGNATION" in llm.calls[-1]["system"], "系统提示里要有换路线的硬提示"
    assert len(_stagnation_events(client)) == 1, "第 4 步不再重复出事件"


# --------------------------------------------------------------------------
# 3) 新证据 → 计数归零
# --------------------------------------------------------------------------


def test_new_evidence_resets_the_counter():
    client = FakeClient()
    llm = FakeLLM()
    executor = FakeExecutor([dict(NO_EVIDENCE), dict(NO_EVIDENCE),
                             dict(NO_EVIDENCE), dict(WITH_EVIDENCE)])
    runtime = _runtime(client, llm, executor)

    for _ in range(4):
        asyncio.run(runtime.step("t1"))

    assert len(_stagnation_events(client)) == 1
    saved = client.state["context"]["stagnation"]
    assert saved["consecutive_steps"] == 0, "拿到新 evidence 后计数必须归零"

    asyncio.run(runtime.step("t1"))
    payload = llm.calls[-1]["payload"]
    # 归零之后不再注入：上下文里没有 stagnation 段，计数从 1 重新开始
    assert "stagnation" not in payload, "恢复有新证据后不再注入换路线提示"
    assert client.state["context"]["stagnation"]["consecutive_steps"] == 1


# --------------------------------------------------------------------------
# 4) 计数落库：换实例（≈重启）继续生效
# --------------------------------------------------------------------------


def test_counter_is_persisted_and_survives_a_restart():
    client = FakeClient()
    first = _runtime(client)

    asyncio.run(first.step("t1"))
    asyncio.run(first.step("t1"))
    assert _stagnation_events(client) == [], "两步还没到阈值"
    saved = client.state["context"]["stagnation"]
    assert saved["consecutive_steps"] == 2
    assert client.put_calls, "计数必须写回 task_context.context"

    restarted = _runtime(client)
    asyncio.run(restarted.step("t1"))

    events = _stagnation_events(client)
    assert len(events) == 1
    assert events[0]["payload"]["consecutive_steps"] == 3, "重启后必须接着算，不是从 0 开始"


# --------------------------------------------------------------------------
# 5) 阈值可配置
# --------------------------------------------------------------------------


def test_env_overrides_the_threshold(monkeypatch):
    monkeypatch.setenv("RUNTIME_STAGNATION_STEPS", "2")
    client = FakeClient()
    runtime = _runtime(client)

    asyncio.run(runtime.step("t1"))
    assert _stagnation_events(client) == []

    asyncio.run(runtime.step("t1"))
    events = _stagnation_events(client)
    assert len(events) == 1
    assert events[0]["payload"]["consecutive_steps"] == 2


# --------------------------------------------------------------------------
# 6) worker 保存计数时不能把 service 写的 context 覆盖回旧副本
# --------------------------------------------------------------------------


class _ContextWritingRuntime:
    """模拟 service.step 在一步之内写 context。"""

    def __init__(self, client):
        self.client = client

    async def step(self, task_id, budget=None, user_intent=""):
        state = await self.client.get_context(task_id)
        context = dict(state.get("context") or {})
        context["stagnation"] = {"consecutive_steps": 2, "seen_evidence_ids": [],
                                 "triggers": 0, "hint": ""}
        await self.client.put_context(task_id, context=context)
        return {"ok": True, "usage": {}, "frame": {"decision": "continue"}}


def test_worker_save_keeps_the_stagnation_counter(monkeypatch):
    from app.runtime.worker import RuntimeWorker

    monkeypatch.setenv("RUNTIME_BUDGET_MODE", "continuous")
    client = FakeClient()
    worker = RuntimeWorker(client=client, runtime=_ContextWritingRuntime(client),
                           interval=0, max_steps=50)
    worker._claim = lambda task_id: asyncio.sleep(0, result=True)  # type: ignore[assignment]
    worker._release = lambda task_id: asyncio.sleep(0, result=None)  # type: ignore[assignment]

    asyncio.run(worker.tick())

    assert client.state["context"]["stagnation"]["consecutive_steps"] == 2, (
        "worker 保存计数时不能拿 tick 开头的旧副本覆盖 service 刚写的 context"
    )
    assert client.state["steps"] == 1
