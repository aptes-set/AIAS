# P10 归档（2026-12-09）：本文件断言的是已删除的旧栈 app.agents.Orchestrator（停止条件）。
# 对应能力现由 现行编排在 app/agent/planner.py，停止条件见 app/runtime/stagnation.py 与 tests/test_runtime_p45_stagnation.py；本目录被 tests/conftest.py 的 collect_ignore 排除收集，保留断言原文以备追溯。
"""0.6 终止软着陆单测（8 例，mock backend + dag + finding）"""
from __future__ import annotations

import asyncio

import pytest

from app.agents import Orchestrator
from app.agents.finding_persister import FindingPersister  # noqa: F401
from app.agents.persister import DagPersister  # noqa: F401


class FakeLLM:
    def __init__(self, responses):
        self.responses = list(responses)

    async def chat_json(self, system_prompt=None, user_payload=None, *args, **kwargs):
        if not self.responses:
            return {"intents": [], "vuln": None, "decision": "needs_human"}
        return self.responses.pop(0)


class FakeDag:
    def __init__(self, n_pending=3):
        self.created = []
        self.status = {}
        self._seq = 0
        self._pending_left = n_pending

    async def _call(self, method, path, json=None):
        self._seq += 1
        node = dict(json or {})
        node["version"] = 0; node["status"] = "pending"; node["attempts"] = 0
        node["id"] = self._seq
        self.created.append(node)
        self.status[node["nodeId"]] = node
        return node

    async def list(self):
        return list(self.status.values())

    async def claim(self, node_id):
        class R:
            def __init__(s, ok, node=None, reason=None):
                s.claimed = ok; s.node = node; s.reason = reason
        n = self.status.get(node_id)
        if not n or n["status"] != "pending":
            return R(False, reason="STATUS_NOT_PENDING")
        n["status"] = "verifying"; n["attempts"] += 1; n["version"] += 1
        return R(True, node=n)

    async def next_claimable(self):
        if self._pending_left <= 0:
            return None
        for n in self.status.values():
            if n["status"] == "pending" and n.get("nodeType") == "intent":
                return n
        return None


class FakeFinding:
    def __init__(self):
        self.created = []; self._seq = 0

    async def create(self, f):
        self._seq += 1
        row = dict(f); row["id"] = self._seq; row["status"] = "candidate"
        self.created.append(row)
        return row

    async def get(self, fid):
        for f in self.created:
            if f["id"] == fid: return f
        return None

    async def transition(self, fid, to, *, from_status=None, verified_by=None):
        for f in self.created:
            if f["id"] == fid:
                f["status"] = to
                return f
        raise RuntimeError("not found")


class FakeTool:
    async def __call__(self, name, args, user_id=0, task_id=""):
        return {"status": 200}


def _setup_backend(monkeypatch, *, status="RUNNING", token_used=0,
                   token_budget=None, max_duration=None):
    calls = {"stop": [], "tokens": []}

    async def fake_get_status(task_id, user_id=0):
        return {
            "status": status,
            "stopReason": None,
            "tokenBudget": token_budget,
            "tokenUsed": token_used,
            "maxDurationSeconds": max_duration,
        }

    async def fake_report_stop(task_id, reason):
        calls["stop"].append(reason)
        return {"stopped": True}

    async def fake_report_tokens(task_id, delta):
        calls["tokens"].append(delta)
        return {"tokenUsed": token_used + sum(calls["tokens"])}

    monkeypatch.setattr("app.clients.backend.get_task_status", fake_get_status)
    monkeypatch.setattr("app.clients.backend.report_stop", fake_report_stop)
    monkeypatch.setattr("app.clients.backend.report_token_usage", fake_report_tokens)
    return calls


@pytest.mark.asyncio
async def test_user_stop_event_triggers_user_stop(monkeypatch):
    calls = _setup_backend(monkeypatch)
    dag = FakeDag(); finding = FakeFinding()
    stop_ev = asyncio.Event(); stop_ev.set()
    orch = Orchestrator(task_id=1, user_id=1, llm=FakeLLM([]),
                        execute_tool_fn=FakeTool(),
                        stop_event=stop_ev, dag=dag, finding=finding)
    stats = await orch.run("http://t")
    assert stats["stop_reason"] == "user_stop"
    assert calls["stop"] == ["user_stop"]
    assert stats["facts"] == 0


@pytest.mark.asyncio
async def test_remote_status_stopped(monkeypatch):
    calls = _setup_backend(monkeypatch, status="STOPPED")
    dag = FakeDag(); finding = FakeFinding()
    orch = Orchestrator(task_id=1, user_id=1, llm=FakeLLM([]),
                        execute_tool_fn=FakeTool(), dag=dag, finding=finding)
    stats = await orch.run("http://t")
    assert stats["stop_reason"] == "user_stop"
    assert calls["stop"] == ["user_stop"]


@pytest.mark.asyncio
async def test_token_budget_exhausted(monkeypatch):
    calls = _setup_backend(monkeypatch, token_used=5000, token_budget=5000)
    dag = FakeDag(); finding = FakeFinding()
    orch = Orchestrator(task_id=1, user_id=1, llm=FakeLLM([]),
                        execute_tool_fn=FakeTool(), dag=dag, finding=finding)
    stats = await orch.run("http://t")
    assert stats["stop_reason"] == "token_budget"
    assert calls["stop"] == ["token_budget"]


@pytest.mark.asyncio
async def test_duration_budget_exhausted(monkeypatch):
    calls = _setup_backend(monkeypatch, max_duration=10)
    dag = FakeDag(); finding = FakeFinding()
    fake_clock_value = [0.0]
    def fake_clock():
        fake_clock_value[0] += 100.0
        return fake_clock_value[0]
    orch = Orchestrator(task_id=1, user_id=1, llm=FakeLLM([]),
                        execute_tool_fn=FakeTool(), dag=dag, finding=finding,
                        duration_clock=fake_clock)
    stats = await orch.run("http://t")
    assert stats["stop_reason"] == "duration_budget"
    assert calls["stop"] == ["duration_budget"]


@pytest.mark.asyncio
async def test_intent_exhausted(monkeypatch):
    calls = _setup_backend(monkeypatch)
    dag = FakeDag(); finding = FakeFinding()
    llm = FakeLLM([
        {"tech_stack": {}, "endpoints": []},
        {"intents": []},
    ])
    orch = Orchestrator(task_id=1, user_id=1, llm=llm,
                        execute_tool_fn=FakeTool(), dag=dag, finding=finding)
    stats = await orch.run("http://t", max_exploits=3)
    assert stats["stop_reason"] == "intent_exhausted"
    assert calls["stop"] == ["intent_exhausted"]


@pytest.mark.asyncio
async def test_no_stop_runs_clean(monkeypatch):
    calls = _setup_backend(monkeypatch)
    dag = FakeDag(); finding = FakeFinding()
    llm = FakeLLM([
        {"tech_stack": {}, "endpoints": []},
        {"intents": [{"description": "i1", "parent_facts": []}]},
        {"tool": "http_request", "args": {"url": "u", "method": "GET"}, "vuln": None},
        {"decision": "needs_human"},
    ])
    orch = Orchestrator(task_id=1, user_id=1, llm=llm,
                        execute_tool_fn=FakeTool(), dag=dag, finding=finding)
    stats = await orch.run("http://t", max_exploits=1)
    assert stats["exploits"] >= 1
    assert calls["stop"] in ([], ["intent_exhausted"])


@pytest.mark.asyncio
async def test_stop_reason_persisted(monkeypatch):
    calls = _setup_backend(monkeypatch)
    stop_ev = asyncio.Event(); stop_ev.set()
    dag = FakeDag(); finding = FakeFinding()
    orch = Orchestrator(task_id=1, user_id=1, llm=FakeLLM([]),
                        execute_tool_fn=FakeTool(),
                        stop_event=stop_ev, dag=dag, finding=finding)
    await orch.run("http://t")
    assert len(calls["stop"]) == 1
    assert calls["stop"][0] == "user_stop"


@pytest.mark.asyncio
async def test_token_usage_flushed(monkeypatch):
    calls = _setup_backend(monkeypatch)
    dag = FakeDag(); finding = FakeFinding()
    llm = FakeLLM([
        {"tech_stack": {}, "endpoints": []},
        {"intents": [{"description": "i", "parent_facts": []}]},
    ])
    orch = Orchestrator(task_id=1, user_id=1, llm=llm,
                        execute_tool_fn=FakeTool(), dag=dag, finding=finding)
    await orch.run("http://t", max_exploits=0)
    assert len(calls["tokens"]) >= 1
    assert all(isinstance(d, int) and d > 0 for d in calls["tokens"])