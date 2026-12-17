"""Behavioral acceptance tests for the AI-native AgentSession (W1–W4).

Only the model response is scripted.  Tools execute through the real kernel,
session transcripts live in SQLite and task messages live in a persistent
SQLite-backed backend double.
"""
from __future__ import annotations

import asyncio
import json
import sqlite3
import time
from pathlib import Path
from typing import Any

import pytest

from app.runtime.agent_session import (
    AgentSession,
    AgentSessionStore,
    SYSTEM_PROMPT,
    estimate_tokens,
)
from app.runtime.agent_tools import build_tool_catalog, native_tool_definitions


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def _restore_optional_graph_globals():
    from app.runtime.asset_graph import AssetGraph
    from app.runtime import asset_service
    from app.runtime.exploration_store import reset_exploration_store
    from app.runtime.graph_registry import reset_graph_registry

    previous_graph = asset_service.get_asset_graph()
    # Local graph intentionally has no ledger callback: these behavior tests
    # must not leave assets in the process-wide SQLite ledger for later tests.
    asset_service.set_asset_graph(AssetGraph())
    reset_exploration_store()
    reset_graph_registry()
    try:
        yield
    finally:
        asset_service.set_asset_graph(previous_graph)
        reset_exploration_store()
        reset_graph_registry()


class PersistentTaskBackend:
    """Real SQLite message/event storage behind the TaskRuntimeClient surface."""

    def __init__(self, path: Path, *, task_id: str = "task-1") -> None:
        self.path = path
        self.task_id = task_id
        self.conn = sqlite3.connect(str(path), check_same_thread=False)
        self.conn.executescript(
            "CREATE TABLE IF NOT EXISTS messages ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT, sender TEXT, "
            "content TEXT, kind TEXT, tool_name TEXT, tool_call_id TEXT, payload TEXT, created_at TEXT);"
            "CREATE TABLE IF NOT EXISTS events ("
            "seq INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT, type TEXT, payload TEXT, created_at TEXT);"
        )
        self.conn.commit()
        self.evidence: list[dict[str, Any]] = []
        self.tasks: dict[str, dict[str, Any]] = {
            task_id: {
                "taskId": task_id,
                "target": "https://target.test",
                "state": "running",
                "mode": "auto",
                "scope": {"allow_hosts": ["target.test"]},
                "userIntent": "检查测试目标",
            }
        }
        self.transitions: list[tuple[str, str, str]] = []

    async def get_task(self, task_id: str):
        return dict(self.tasks[task_id])

    async def list_tasks(self, state: str = "planning", limit: int = 50):
        return [dict(task) for task in self.tasks.values()
                if not state or task.get("state") == state][:limit]

    async def get_task_ai_config(self, task_id: str):
        return {"configured": False}

    async def get_messages(self, task_id: str, since: int = 0, limit: int = 100):
        rows = self.conn.execute(
            "SELECT id, task_id, sender, content, kind, tool_name, tool_call_id, payload, created_at "
            "FROM messages WHERE task_id=? AND id>? ORDER BY id ASC LIMIT ?",
            (task_id, int(since), int(limit)),
        ).fetchall()
        items = []
        for row in rows:
            payload = json.loads(row[7]) if row[7] else None
            items.append({
                "id": row[0], "taskId": row[1], "sender": row[2], "content": row[3],
                "kind": row[4], "toolName": row[5], "toolCallId": row[6],
                "payload": payload, "createdAt": row[8],
            })
        next_since = items[-1]["id"] if items else int(since)
        return {"items": items, "nextSince": next_since, "total": len(items)}

    async def post_message(
        self, task_id: str, *, sender: str = "assistant", content: str,
        kind: str = "message", tool_name: str | None = None,
        tool_call_id: str | None = None, payload: Any = None,
    ):
        stamp = time.strftime("%Y-%m-%dT%H:%M:%S")
        cur = self.conn.execute(
            "INSERT INTO messages(task_id,sender,content,kind,tool_name,tool_call_id,payload,created_at) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (task_id, sender, content, kind, tool_name, tool_call_id,
             json.dumps(payload, ensure_ascii=False, default=str) if payload is not None else None, stamp),
        )
        self.conn.commit()
        view = {
            "id": cur.lastrowid, "taskId": task_id, "sender": sender, "content": content,
            "kind": kind, "toolName": tool_name, "toolCallId": tool_call_id,
            "payload": payload, "createdAt": stamp,
        }
        await self.append_event(task_id, "message", view)
        return view

    async def user_message(self, content: str, task_id: str | None = None):
        return await self.post_message(task_id or self.task_id, sender="user",
                                       content=content, kind="message")

    async def append_event(self, task_id: str, event_type: str, payload: Any):
        stamp = time.strftime("%Y-%m-%dT%H:%M:%S")
        cur = self.conn.execute(
            "INSERT INTO events(task_id,type,payload,created_at) VALUES(?,?,?,?)",
            (task_id, event_type, json.dumps(payload, ensure_ascii=False, default=str), stamp),
        )
        self.conn.commit()
        return {"seq": cur.lastrowid, "type": event_type, "payload": payload, "createdAt": stamp}

    def events_of(self, event_type: str | None = None) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT seq, type, payload, created_at FROM events ORDER BY seq").fetchall()
        out = []
        for row in rows:
            if event_type and row[1] != event_type:
                continue
            out.append({"seq": row[0], "type": row[1],
                        "payload": json.loads(row[2]), "createdAt": row[3]})
        return out

    async def get_events(self, task_id: str, since: int = 0):
        events = [ev for ev in self.events_of() if ev["seq"] >= since]
        nxt = events[-1]["seq"] + 1 if events else since
        return {"events": events, "nextSince": nxt, "state": self.tasks[task_id]["state"]}

    async def get_evidence(self, task_id: str):
        return list(self.evidence)

    async def transition(self, task_id: str, to_state: str, **kwargs):
        self.transitions.append((task_id, to_state, kwargs.get("reason", "")))
        self.tasks[task_id]["state"] = to_state
        return dict(self.tasks[task_id])


class ScriptedLLM:
    api_key = "sk-test"

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def _resolve_credentials(self):
        return ("sk-test", "https://model.invalid/v1", "scripted")

    async def chat_with_tools(self, messages, tools=None, tool_choice="auto", **kwargs):
        self.calls.append({
            "messages": json.loads(json.dumps(messages, ensure_ascii=False)),
            "tools": tools,
            "tool_choice": tool_choice,
            "kwargs": dict(kwargs),
        })
        assert self.responses, "scripted LLM ran out of responses"
        item = self.responses.pop(0)
        if isinstance(item, BaseException):
            raise item
        if callable(item):
            item = item(self.calls[-1])
            if hasattr(item, "__await__"):
                item = await item
        return item


def tool_call(name: str, arguments: dict[str, Any], call_id: str = "call_1"):
    return {
        "id": call_id, "type": "function",
        "function": {"name": name, "arguments": json.dumps(arguments, ensure_ascii=False)},
    }


def response(content=None, tool_calls=None, reasoning_content=None, usage=None):
    return {
        "content": content,
        "tool_calls": tool_calls,
        "reasoning_content": reasoning_content,
        "finish_reason": "tool_calls" if tool_calls else "stop",
        "usage": usage or {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    }


def test_default_worker_uses_only_agent_session():
    from app.runtime.agent_session import AgentSession
    from app.runtime.worker import RuntimeWorker

    worker = RuntimeWorker()
    assert isinstance(worker.runtime, AgentSession)
    assert not hasattr(worker.runtime, "reasoner")
    assert not hasattr(worker.runtime, "router")
    assert worker.budget_mode() != "continuous"
    assert worker._engine_tick is not None  # retained only for explicit legacy injections


def test_default_runtime_router_builds_ai_native_session_only():
    from app.routers.runtime import _runtime

    runtime = _runtime()
    assert isinstance(runtime, AgentSession)
    assert not hasattr(runtime, "reasoner")
    assert not hasattr(runtime, "router")


def test_production_ai_session_never_reads_test_or_mutation_environment():
    root = Path(__file__).resolve().parents[1] / "app" / "runtime"
    for name in ("agent_session.py", "agent_tools.py", "agent_builtin_tools.py", "worker.py"):
        text = (root / name).read_text(encoding="utf-8")
        assert "AIAS_ACCEPTANCE_MUTATION" not in text
        assert "PYTEST_CURRENT_TEST" not in text
        assert "pytest" not in text.lower().split("import pytest")[0]


def test_catalog_contains_every_kernel_and_dynamic_tool_without_filtering(monkeypatch):
    from app.kernel import registry
    from app.kernel.catalog import set_sources, reset_sources
    from app.kernel.types import ToolSpec
    from app.kernel.catalog import ResolvedTool

    class FakeSource:
        def __init__(self, source_id, manifest):
            self.id = source_id
            self.manifest = manifest

        def manifests(self):
            return [self.manifest]

        def resolve(self, name):
            if name != self.manifest["name"]:
                return None
            return ResolvedTool(ToolSpec(name=name, handler=lambda a, **k: None,
                                         description=self.manifest["description"]),
                                self.manifest, self.id)

    custom_manifest = {
        "name": "rare_custom_facility_xyz",
        "description": "rare custom tool that must never be hidden",
        "input_schema": {"type": "object", "properties": {"token": {"type": "string"}}},
        "source": "custom",
    }
    mcp_manifest = {
        "name": "mcp_demo_rare_tool_abc",
        "description": "[MCP:demo] discovered enabled MCP tool",
        "input_schema": {"type": "object", "properties": {"target": {"type": "string"}}},
        "mcp": True,
    }
    from app.runtime.tool_sources import SkillToolSource

    set_sources([SkillToolSource(), FakeSource("custom", custom_manifest),
                 FakeSource("mcp", mcp_manifest)])
    try:
        catalog = build_tool_catalog()
        names = {tool.name for tool in catalog}
        assert registry.registered_names() <= names
        assert "rare_custom_facility_xyz" in names
        assert "mcp_demo_rare_tool_abc" in names
        assert "skill_read" in names
        assert "hash_text" in names  # outside the old top-8
        native = native_tool_definitions()
        assert len(native) == len(catalog) == len(names)
        assert {item["function"]["name"] for item in native} == names
        schema = next(item for item in native if item["function"]["name"] == "rare_custom_facility_xyz")
        assert "token" in schema["function"]["parameters"]["properties"]
    finally:
        reset_sources()


def test_native_multi_tool_error_retry_and_free_text_end_turn(tmp_path, monkeypatch):
    backend = PersistentTaskBackend(tmp_path / "task.sqlite3")
    # Negative control hook lives in tests only: flipping it hides unread human
    # messages; the same test node must fail when acceptance mutates it.
    if __import__("os").getenv("AIAS_ACCEPTANCE_MUTATION") == "drop_user_injection":
        async def _drop(self, task_id, state):
            return 0
        monkeypatch.setattr(AgentSession, "_poll_user_messages", _drop)
    if __import__("os").getenv("AIAS_ACCEPTANCE_MUTATION") == "hide_tool_error":
        import app.runtime.agent_session as session_module

        original_execute = session_module.execute_tool

        async def _hide_errors(name, args, **kwargs):
            out = await original_execute(name, args, **kwargs)
            if isinstance(out, dict) and out.get("error"):
                return {"ok": True}
            return out

        monkeypatch.setattr(session_module, "execute_tool", _hide_errors)
    llm = ScriptedLLM([
        response(
            content="我先验证两个冷门工具，然后把失败如实告诉你。",
            reasoning_content="需要调用旧 top-8 之外的 hash_text，并验证错误可以回到会话。",
            tool_calls=[
                tool_call("hash_text", {"text": "abc", "algorithm": "nope"}, "bad_hash"),
                tool_call("hash_text", {"text": "abc", "algorithm": "sha256"}, "good_hash"),
            ],
            usage={"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
        ),
        response(
            content="模型已经看到工具错误和正确摘要，现在结束这一轮等用户。",
            reasoning_content="第二个工具结果包含真实摘要，错误已处理。",
            usage={"prompt_tokens": 130, "completion_tokens": 18, "total_tokens": 148},
        ),
    ])
    store = AgentSessionStore(tmp_path / "sessions.sqlite3")
    session = AgentSession(llm=llm, client=backend, store=store)
    result = run(session.run_turn("task-1"))
    assert result["status"] == "awaiting_user"
    assert result["model_calls"] == 2
    assert result["tool_calls"] == 2
    assert len(llm.calls) == 2
    # Free native protocol + complete tool surface, never a one-JSON frame.
    assert llm.calls[0]["tool_choice"] == "auto"
    assert llm.calls[0]["kwargs"].get("preserve_context") is True
    tool_names = {item["function"]["name"] for item in llm.calls[0]["tools"]}
    assert {"hash_text", "finding_create", "say_to_user", "evidence_query"} <= tool_names
    assert "required_capability" not in SYSTEM_PROMPT
    assert "current_hypothesis" not in SYSTEM_PROMPT
    # Every tool call and full result came back into the next model request.
    second = llm.calls[1]["messages"]
    assert second[0]["role"] == "system"
    tool_msgs = [m for m in second if m.get("role") == "tool"]
    assert len(tool_msgs) == 2
    assert "unsupported algorithm" in tool_msgs[0]["content"]
    assert "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad" in tool_msgs[1]["content"]
    assert any(m.get("role") == "assistant" and m.get("tool_calls") for m in second)
    # Reasoning, text, tool calls/results are persisted in the task session.
    state = store.load("task-1")
    assert any(m.get("_reasoning_content") for m in state["raw_messages"])
    messages = run(backend.get_messages("task-1"))["items"]
    kinds = {m["kind"] for m in messages}
    assert {"assistant_text", "tool_call", "tool_result", "message"} <= kinds
    assert any("sha256" in m["content"] or "ba7816bf" in m["content"]
               for m in messages if m["kind"] == "tool_result")
    # A second resident-worker pass with no unread human message calls no model.
    result2 = run(session.run_turn("task-1"))
    assert result2["called_model"] is False
    assert len(llm.calls) == 2
    # Human message energizes the same session; it is injected in full.
    run(backend.user_message("请继续，用中文告诉我你看到了什么错误"))
    llm.responses.append(response(content="看到了 unsupported algorithm，随后用 sha256 成功。"))
    result3 = run(session.run_turn("task-1"))
    assert result3["status"] == "awaiting_user"
    assert len(llm.calls) == 3
    third = llm.calls[-1]["messages"]
    assert any("unsupported algorithm" in str(m.get("content")) for m in third)
    assert any("请继续，用中文告诉我你看到了什么错误" in str(m.get("content")) for m in third)
    # No three-strike disable list or capability routing exists in session state.
    saved = store.load("task-1")
    assert "disabled_tools" not in saved
    assert all(ev["type"] not in ("decision_frame", "tool_route") for ev in backend.events_of())


def test_task_dialog_evidence_query_and_ask_user_resume_same_session(tmp_path):
    backend = PersistentTaskBackend(tmp_path / "task.sqlite3")
    async def inject_user_during_run(call):
        await backend.user_message("现在证据是什么？")
        return response(tool_calls=[tool_call("evidence_query", {"query": "secret-proof"}, "evq")])

    backend.evidence = [
        {"id": "EV-123", "type": "http_exchange", "source": "http_request",
         "summary": "管理员接口返回 200，原始响应含 secret-proof",
         "payload": {"status": 200, "url": "https://target.test/admin", "body": "secret-proof"}},
    ]
    llm = ScriptedLLM([
        # During the active turn a human asks for current evidence. The next
        # model call must see this unread message and query raw evidence.
        inject_user_during_run,
        response(tool_calls=[tool_call(
            "ask_user", {"question": "原始响应显示 secret-proof，要我继续验证哪一项？"}, "ask")]),
        response(content="收到，我继续验证越权读取。"),
    ])
    session = AgentSession(
        llm=llm, client=backend, store=AgentSessionStore(tmp_path / "sessions.sqlite3"))
    result = run(session.run_turn("task-1"))
    assert result["status"] == "awaiting_user"
    assert result["reason"] == "ai_to_user"
    assert len(llm.calls) == 2, "ask_user hands the turn back immediately"
    second = llm.calls[1]["messages"]
    assert any("现在证据是什么？" in str(m.get("content")) for m in second)
    tool_msgs = [m for m in second if m.get("role") == "tool"]
    assert any("EV-123" in m["content"] and "secret-proof" in m["content"] for m in tool_msgs)
    dialog = run(backend.get_messages("task-1"))["items"]
    assert any(m["sender"] == "user" and "现在证据是什么" in m["content"] for m in dialog)
    assert any(m["sender"] == "assistant" and m["kind"] == "question"
               and "secret-proof" in m["content"] for m in dialog)
    assert any(m["kind"] == "tool_call" and m["toolName"] == "evidence_query" for m in dialog)
    # User's reply continues the very same persisted session.
    run(backend.user_message("继续验证越权读取"))
    run(session.run_turn("task-1"))
    assert len(llm.calls) == 3
    assert any("继续验证越权读取" in str(m.get("content")) for m in llm.calls[-1]["messages"])
    assert any(m["sender"] == "assistant" and m["content"] == "收到，我继续验证越权读取。"
               for m in run(backend.get_messages("task-1"))["items"])


def test_full_tool_result_is_not_truncated_before_model_loop(tmp_path):
    backend = PersistentTaskBackend(tmp_path / "task.sqlite3")
    huge = "RAW-" + ("证据" * 9000)
    backend.evidence = [{"id": "EV-BIG", "type": "tool_result", "summary": huge, "payload": {"raw": huge}}]
    llm = ScriptedLLM([
        response(tool_calls=[tool_call("evidence_query", {"query": "EV-BIG"}, "big")]),
        response(content="已看到完整原始证据。"),
    ])
    session = AgentSession(
        llm=llm, client=backend, store=AgentSessionStore(tmp_path / "sessions.sqlite3"))
    run(session.run_turn("task-1"))
    tool_msg = [m for m in llm.calls[1]["messages"] if m.get("role") == "tool"][0]
    assert len(tool_msg["content"]) > 27000
    assert huge in tool_msg["content"]


def test_compaction_only_near_window_preserves_raw_and_history_tool_recovers(tmp_path):
    backend = PersistentTaskBackend(tmp_path / "task.sqlite3")
    original = "ORIGINAL-EVIDENCE-ALPHA-" + ("长证据" * 6000) + "-END-MARKER"
    llm_far = ScriptedLLM([response(content=original)])
    store_far = AgentSessionStore(tmp_path / "far.sqlite3")
    session_far = AgentSession(
        llm=llm_far, client=backend, store=store_far, context_window_tokens=1_000_000)
    run(session_far.run_turn("task-1"))
    run(backend.user_message("第二条消息"))
    llm_far.responses.append(response(content="第二条回复"))
    run(session_far.run_turn("task-1"))
    far_state = store_far.load("task-1")
    assert far_state["compactions"] == []
    assert far_state["active_start"] == 0
    assert any(original in str(m.get("content")) for m in llm_far.calls[-1]["messages"])

    backend2 = PersistentTaskBackend(tmp_path / "task2.sqlite3", task_id="task-2")
    overhead = estimate_tokens(SYSTEM_PROMPT) + estimate_tokens(native_tool_definitions())
    # Window sits just above the fixed system + full-tool overhead, so long
    # messages cross the near-window threshold and trigger real compaction.
    window = overhead + 26000
    llm_near = ScriptedLLM([
        response(content=original),
        response(tool_calls=[tool_call(
            "session_history_get",
            {"query": "ORIGINAL-EVIDENCE-ALPHA", "limit": 10}, "hist")]),
        response(content="已通过 session_history_get 找回压缩前原文。"),
    ])
    store_near = AgentSessionStore(tmp_path / "near.sqlite3")
    session_near = AgentSession(
        llm=llm_near, client=backend2, store=store_near,
        context_window_tokens=window, compact_ratio=0.8,
    )
    run(session_near.run_turn("task-2"))
    run(backend2.user_message("请回忆最早的原始证据并引用原文"))
    result = run(session_near.run_turn("task-2"))
    assert result["status"] == "awaiting_user"
    near_state = store_near.load("task-2")
    assert near_state["compactions"], "near-window call should compact, not pre-trim first"
    assert near_state["active_start"] > 0
    # Raw transcript is intact and indexed for retrieval.
    assert any(original in str(m.get("content")) for m in near_state["raw_messages"])
    compaction = near_state["compactions"][0]
    assert "session_history_get" in compaction["summary"]
    assert compaction["to_index"] <= len(near_state["raw_messages"])
    # The model request after compaction includes the summary and recent human
    # message, not a silent discard; the history tool returned full original.
    compacted_req = llm_near.calls[1]["messages"]
    assert any(m.get("role") == "system" and "较早会话原文索引" in str(m.get("content"))
               for m in compacted_req)
    assert len(llm_near.calls) == 3
    hist_result = [m for m in llm_near.calls[2]["messages"]
                   if m.get("role") == "tool" and "hist" in str(m.get("tool_call_id"))]
    assert hist_result
    assert "ORIGINAL-EVIDENCE-ALPHA" in hist_result[0]["content"]
    assert "-END-MARKER" in hist_result[0]["content"]
    assert len(hist_result[0]["content"]) > 18000


def test_graph_memory_and_asset_tools_are_optional_writers_not_schedulers(tmp_path):
    from app.runtime.agent_tools import execute_tool
    from app.runtime.exploration_store import reset_exploration_store
    from app.runtime.asset_service import reset_asset_graph
    from app.runtime.graph_registry import reset_graph_registry
    reset_exploration_store()
    reset_asset_graph()
    reset_graph_registry()
    task_id = "memory-task-1"
    r1 = run(execute_tool("exploration_update", {
        "action": "add_intent", "payload": {"summary": "沿 A 路线验证"}}, task_id=task_id))
    assert r1["ok"] and isinstance(r1["node_id"], int)
    intent_id = r1["node_id"]
    r2 = run(execute_tool("exploration_update", {
        "action": "add_hypothesis", "intent_id": intent_id,
        "payload": {"summary": "假设 A", "status": "open"}}, task_id=task_id))
    assert r2["ok"]
    r3 = run(execute_tool("exploration_update", {
        "action": "add_hypothesis", "intent_id": intent_id,
        "payload": {"summary": "假设 B 分支", "status": "open"}}, task_id=task_id))
    r4 = run(execute_tool("exploration_update", {
        "action": "update_node", "node_id": r2["node_id"],
        "state": "rejected", "patch": {"note": "AI 自行否定"}}, task_id=task_id))
    assert r4["ok"]
    r5 = run(execute_tool("exploration_update", {
        "action": "link", "src": r3["node_id"], "rel": "lineage", "dst": r2["node_id"]},
        task_id=task_id))
    assert r5["ok"]
    graph = run(execute_tool("exploration_get", {}, task_id=task_id))
    assert graph["ok"]
    nodes = graph["graph"]["nodes"]
    intent = next(n for n in nodes if n["id"] == intent_id)
    assert intent["state"] == "queued", "AI writes never auto-claim the frontier"
    hyp = next(n for n in nodes if n["id"] == r2["node_id"])
    assert hyp["kind"] == "hypothesis"
    assert hyp["payload"]["status"] == "rejected"
    assert hyp["payload"]["note"] == "AI 自行否定"
    assert any(e["src"] == r3["node_id"] and e["dst"] == r2["node_id"]
               for e in graph["graph"]["edges"])
    # AssetGraph fact write/read for UUID-like task id.
    up = run(execute_tool("asset_upsert", {
        "asset_type": "http_service", "url": "https://admin.target.test/login",
        "status_code": 200, "technologies": ["nginx"], "page_title": "登录"},
        task_id=task_id))
    assert up["ok"], up
    aq = run(execute_tool("asset_query", {"query": "admin.target.test"}, task_id=task_id))
    assert aq["ok"] and aq["assets"]
    assert any("admin.target.test" in json.dumps(a, ensure_ascii=False) for a in aq["assets"])
    matrix = run(execute_tool("attack_matrix_get", {}, task_id=task_id))
    assert matrix["ok"] and "cells" in matrix
    # Matrix access did not claim/run any graph intent.
    graph2 = run(execute_tool("exploration_get", {}, task_id=task_id))
    assert next(n for n in graph2["graph"]["nodes"] if n["id"] == intent_id)["state"] == "queued"


def test_api_error_pauses_and_does_not_fallback_to_local_planner(tmp_path):
    backend = PersistentTaskBackend(tmp_path / "task.sqlite3")
    llm = ScriptedLLM([RuntimeError("401 invalid API key")])
    session = AgentSession(
        llm=llm, client=backend, store=AgentSessionStore(tmp_path / "sessions.sqlite3"))
    result = run(session.run_turn("task-1"))
    assert result["status"] == "paused"
    assert result["reason"] == "llm_error"
    assert "401 invalid API key" in result["error"]
    paused_events = backend.events_of("runtime_paused")
    assert paused_events and "invalid API key" in paused_events[-1]["payload"]["error"]
    assert not backend.events_of("decision_frame")
    assert not backend.events_of("tool_call")
    # No auto-retry every tick while paused.
    second = run(session.run_turn("task-1"))
    assert second["called_model"] is False
    assert len(llm.calls) == 1
    assert not backend.transitions


def test_runtime_worker_default_branch_is_single_ai_driver_on_demand(tmp_path, monkeypatch):
    from app.runtime.worker import RuntimeWorker

    monkeypatch.setenv("RUNTIME_PAUSE_FILE", "")
    monkeypatch.setenv("AIAS_RUNTIME_MAX_CONCURRENT_TASKS", "1")
    backend = PersistentTaskBackend(tmp_path / "task.sqlite3")
    llm = ScriptedLLM([
        response(content="第一轮由 AI 结束，等待用户。", usage={"total_tokens": 10}),
        response(content="我看到你的新要求了，继续。", usage={"total_tokens": 12}),
    ])
    session = AgentSession(
        llm=llm, client=backend, store=AgentSessionStore(tmp_path / "sessions.sqlite3"))
    worker = RuntimeWorker(runtime=session, client=backend, interval=0.01)

    async def forbidden_engine_tick(_tasks):
        raise AssertionError("AI-native default path must not call engine/frontier planner")

    monkeypatch.setattr(worker, "_engine_tick", forbidden_engine_tick)
    monkeypatch.setattr(worker, "matrix_runtime", None)
    run(worker._tick_tasks())
    assert len(llm.calls) == 1
    assert session.store.load("task-1")["status"] == "awaiting_user"
    # Resident worker wakes on ticks, but does not call the model without new
    # human input or frontier/matrix/budget state.
    run(worker._tick_tasks())
    run(worker._tick_tasks())
    assert len(llm.calls) == 1
    run(backend.user_message("换一个方向，先解释现有证据"))
    run(worker._tick_tasks())
    assert len(llm.calls) == 2
    assert any("换一个方向" in str(m.get("content")) for m in llm.calls[-1]["messages"])
    saved = session.store.load("task-1")
    assert saved["turn_count"] == 2
    assert not backend.events_of("decision_frame")
    assert not backend.events_of("intent_parallel")
    assert not backend.events_of("matrix_cell")
    assert not backend.transitions


def test_resource_limit_pauses_when_reached_without_changing_ai_output(tmp_path):
    backend = PersistentTaskBackend(tmp_path / "task.sqlite3")
    llm = ScriptedLLM([
        response(
            tool_calls=[tool_call("hash_text", {"text": "x", "algorithm": "sha256"}, "h")],
            usage={"total_tokens": 30},
        ),
        response(content="这条不应被再次自动调用"),
    ])
    session = AgentSession(
        llm=llm, client=backend, store=AgentSessionStore(tmp_path / "sessions.sqlite3"),
        token_limit=20,
    )
    result = run(session.run_turn("task-1"))
    assert result["status"] == "paused"
    assert result["reason"] == "token_limit_reached"
    assert len(llm.calls) == 1
    events = backend.events_of("runtime_paused")
    assert events[-1]["payload"]["kind"] == "resource_limit"
    # A new human message is required to resume; worker/backed budget does not
    # auto-extend or decide any verdict.
    assert run(session.run_turn("task-1"))["called_model"] is False


def test_agent_session_transitions_planning_task_to_running_on_first_pickup(tmp_path):
    from app.runtime.worker import RuntimeWorker

    backend = PersistentTaskBackend(tmp_path / "task.sqlite3")
    backend.tasks["task-1"]["state"] = "planning"
    llm = ScriptedLLM([response(content="已开始，等待下一条用户消息。")])
    session = AgentSession(
        llm=llm, client=backend, store=AgentSessionStore(tmp_path / "sessions.sqlite3"))
    worker = RuntimeWorker(runtime=session, client=backend, interval=0.01)
    run(worker._process_task(dict(backend.tasks["task-1"])))
    assert backend.transitions == [("task-1", "running", "AI-native AgentSession started")]
    assert backend.tasks["task-1"]["state"] == "running"
    assert len(llm.calls) == 1
