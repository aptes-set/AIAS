"""FULL-REPAIR runtime tests: streaming events, evidence recording, real sub-agents."""
from __future__ import annotations

import asyncio
import json

from app.runtime.agent_session import AgentSession, reset_session_store
from app.runtime.subagents import SubagentManager


class FakeClient:
    def __init__(self):
        self.events = []
        self.messages = []
        self.observations = []
        self.agents = {}
        self.transitions = []
        self.posted = 0
        self.completed = []

    async def heartbeat(self, task_id, worker_id="runtime"):
        return {"taskId": task_id, "state": "running", "stopRequested": False}

    async def transition(self, task_id, to_state, **kwargs):
        self.transitions.append((to_state, kwargs))
        return {"taskId": task_id, "state": to_state}

    async def upsert_agent(self, task_id, body):
        self.agents[body["id"]] = dict(body)
        return dict(body)

    async def append_event(self, task_id, event_type, payload):
        self.events.append((event_type, payload))
        return {"seq": len(self.events)}

    async def post_message(self, task_id, **kwargs):
        self.posted += 1
        item = {"id": self.posted, **kwargs}
        self.messages.append(item)
        return item

    async def get_messages(self, task_id, since=0, limit=100):
        return {"items": [], "nextSince": since, "total": 0}

    async def record_observation(self, task_id, body):
        eid = f"EV-{len(self.observations) + 1}"
        self.observations.append((eid, body))
        return {"evidence_id": eid, "attempt_id": f"AT-{len(self.observations)}", "ok": body.get("ok")}

    async def get_task(self, task_id):
        return {"taskId": task_id, "state": "running", "target": "http://lab.local/"}

    async def complete(self, task_id, reason=""):
        self.completed.append((task_id, reason))
        return {"taskId": task_id, "state": "done"}


class StreamingLLM:
    def __init__(self):
        self.calls = 0

    async def chat_with_tools_stream(self, messages, tools=None, tool_choice="auto",
                                     preserve_context=True, on_delta=None):
        self.calls += 1
        if self.calls == 1:
            await on_delta("content", "正在检查目标。")
            return {"content": "正在检查目标。", "tool_calls": [{
                "id": "call-1", "type": "function",
                "function": {"name": "tool_schema", "arguments": json.dumps({"name": "http_request"})},
            }], "finish_reason": "tool_calls", "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}}
        await on_delta("content", "检查完成")
        return {"content": "检查完成", "tool_calls": None, "finish_reason": "stop",
                "usage": {"prompt_tokens": 12, "completion_tokens": 4, "total_tokens": 16}}


def _task_id(name):
    return f"test-{name}-{id(name):x}"


def test_streaming_deltas_and_observation_recorded():
    async def run():
        tid = _task_id("stream")
        reset_session_store()
        client = FakeClient()
        session = AgentSession(llm=StreamingLLM(), client=client)
        result = await session.run_turn(tid)
        assert result["status"] == "awaiting_user"
        types = [e[0] for e in client.events]
        assert "assistant_delta" in types
        assert any(x == "assistant_delta" and p.get("delta") == "正在检查目标。" for x, p in client.events)
        assert any("tool_result" == e[0] for e in client.events)
        assert client.observations and client.observations[0][1]["tool_name"] == "tool_schema"
        tool_results = [m for m in client.messages if m.get("kind") == "tool_result"]
        assert tool_results and json.loads(tool_results[0]["content"]).get("evidence_id") == "EV-1"
        assert any(kind == "waiting_user" for kind, _ in client.transitions)
    asyncio.run(run())


class ChildLLM:
    """Deterministic child: one tool round then final answer; latency 0.25s per call."""

    async def chat_with_tools(self, messages, tools=None, tool_choice="auto", preserve_context=True):
        has_tool = any(m.get("role") == "tool" for m in messages)
        await asyncio.sleep(0.25)
        if not has_tool:
            return {"content": None, "tool_calls": [{
                "id": f"call-{len(messages)}", "type": "function",
                "function": {"name": "tool_schema", "arguments": json.dumps({"name": "http_request"})},
            }], "usage": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7}}
        return {"content": "child done", "tool_calls": None,
                "usage": {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8}}


def test_three_subagents_run_in_parallel_with_independent_evidence():
    async def run():
        client = FakeClient()
        manager = SubagentManager(task_id=_task_id("agents"), user_id=1, llm=ChildLLM(), client=client, store=None)
        started = asyncio.get_running_loop().time()
        spawned = await asyncio.gather(*[
            manager.spawn(brief=f"test child {i}", name=f"w{i}") for i in range(3)
        ])
        assert all(item["ok"] for item in spawned)
        ids = [item["agent_id"] for item in spawned]
        assert len(set(ids)) == 3
        joined = await manager.wait(ids, mode="all", timeout=10)
        elapsed = asyncio.get_running_loop().time() - started
        assert len(joined["agents"]) == 3
        assert all(a["status"] == "done" and a["summary"] == "child done" for a in joined["agents"])
        assert all(len(a["evidence_ids"]) == 1 for a in joined["agents"])
        assert len({a["evidence_ids"][0] for a in joined["agents"]}) == 3
        # Serial would be 3 * (2 * 0.25 + overhead) > 1.5s; parallel is ~0.5-0.9s.
        assert elapsed < 1.5, elapsed
        # Evidence attribution stays isolated per child.
        obs_agents = [body["agent_id"] for _, body in client.observations]
        assert sorted(obs_agents) == sorted(ids)
        assert all(client.agents[i]["status"] == "done" for i in ids)
    asyncio.run(run())


def test_unreachable_target_trips_circuit_and_completes(monkeypatch):
    import app.runtime.agent_session as session_module

    class TimeoutLLM:
        def __init__(self):
            self.calls = 0

        async def chat_with_tools(self, messages, tools=None, tool_choice="auto", preserve_context=True):
            self.calls += 1
            return {"content": None, "tool_calls": [{
                "id": f"call-{self.calls}", "type": "function",
                "function": {"name": "http_request", "arguments": json.dumps({"url": "http://10.0.0.9:8088/"})},
            }], "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}

    async def fake_execute_tool(name, args, user_id=0, task_id="", **kwargs):
        return {"ok": False, "error": "timeout: timed out"}

    monkeypatch.setattr(session_module, "execute_tool", fake_execute_tool)

    async def run():
        tid = _task_id("circuit")
        reset_session_store()
        client = FakeClient()
        llm = TimeoutLLM()
        session = AgentSession(llm=llm, client=client)
        result = await session.run_turn(tid)
        assert result["status"] == "done"
        assert llm.calls == 2
        assert len(client.completed) == 1
        types = [e[0] for e in client.events]
        assert "circuit_breaker_open" in types
        assert any(m.get("kind") == "progress" and "熔断" in m.get("content", "") for m in client.messages)
    asyncio.run(run())
