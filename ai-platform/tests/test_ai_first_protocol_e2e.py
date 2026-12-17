"""Protocol-level AI-first E2E: real HTTP TaskRuntimeClient + SQLite backend fixture.

The fake lives only at the model API boundary.  Worker, AgentSession, message
store, evidence queries and kernel tools are all real.
"""
from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_ai_first_agent_session import ScriptedLLM, response, tool_call  # noqa: E402

from app.runtime.agent_session import AgentSession, AgentSessionStore, reset_session_store
from app.runtime.agent_tools import execute_tool
from app.runtime.client import TaskRuntimeClient
from app.runtime.worker import RuntimeWorker


class LocalTaskBackend:
    def __init__(self, path: Path, task_id: str = "task-e2e") -> None:
        self.path = path
        self.task_id = task_id
        self.conn = sqlite3.connect(str(path), check_same_thread=False)
        self.lock = threading.RLock()
        self.conn.executescript(
            "CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT, sender TEXT,"
            "content TEXT, kind TEXT, tool_name TEXT, tool_call_id TEXT, payload TEXT, created_at TEXT);"
            "CREATE TABLE events (seq INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT, type TEXT,"
            "payload TEXT, created_at TEXT);"
        )
        self.conn.commit()
        self.task = {
            "taskId": task_id, "target": "https://target.test", "state": "running",
            "mode": "auto", "scope": {"allow_hosts": ["target.test"]},
            "userIntent": "验证实时证据",
        }
        self.evidence = [{
            "id": "EV-777", "type": "http_exchange", "source": "http_request",
            "summary": "原始响应 body=raw-proof-777",
            "payload": {"status": 200, "url": "https://target.test/api", "body": "raw-proof-777"},
        }]
        self.findings: list[dict[str, Any]] = []
        self.verifications: list[dict[str, Any]] = []
        self.report = {"reportId": "R-1", "taskId": task_id, "kind": "final",
                       "markdown": "# 当前报告草稿\n\nEV-777"}
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
        self.conn.close()

    def _rows_messages(self, task_id: str, since: int, limit: int = 100):
        with self.lock:
            rows = self.conn.execute(
                "SELECT id,task_id,sender,content,kind,tool_name,tool_call_id,payload,created_at "
                "FROM messages WHERE task_id=? AND id>? ORDER BY id LIMIT ?",
                (task_id, since, limit),
            ).fetchall()
        items = [{
            "id": r[0], "taskId": r[1], "sender": r[2], "content": r[3], "kind": r[4],
            "toolName": r[5], "toolCallId": r[6],
            "payload": json.loads(r[7]) if r[7] else None, "createdAt": r[8],
        } for r in rows]
        return {"items": items, "nextSince": items[-1]["id"] if items else since,
                "total": len(items)}

    def _append_event(self, task_id: str, event_type: str, payload: Any):
        stamp = time.strftime("%Y-%m-%dT%H:%M:%S")
        with self.lock:
            cur = self.conn.execute(
                "INSERT INTO events(task_id,type,payload,created_at) VALUES(?,?,?,?)",
                (task_id, event_type, json.dumps(payload, ensure_ascii=False, default=str), stamp),
            )
            self.conn.commit()
        return {"seq": cur.lastrowid, "type": event_type, "payload": payload, "createdAt": stamp}

    def _messages(self, task_id: str):
        rows = self.conn.execute(
            "SELECT id,content,kind,sender,tool_name FROM messages WHERE task_id=? ORDER BY id",
            (task_id,)).fetchall()
        return [{"id": r[0], "content": r[1], "kind": r[2], "sender": r[3], "toolName": r[4]}
                for r in rows]

    def _events(self, task_id: str, event_type: str | None = None):
        rows = self.conn.execute(
            "SELECT seq,type,payload FROM events WHERE task_id=? ORDER BY seq",
            (task_id,)).fetchall()
        return [{"seq": r[0], "type": r[1], "payload": json.loads(r[2])}
                for r in rows if event_type is None or r[1] == event_type]

    def _handler(self):
        backend = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                return

            def _send(self, data, status=200):
                body = json.dumps({"code": 200, "message": "ok", "data": data},
                                  ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _body(self):
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                return json.loads(raw.decode("utf-8")) if raw else {}

            def do_GET(self):
                parsed = urlparse(self.path)
                parts = parsed.path.strip("/").split("/")
                q = parse_qs(parsed.query)
                if len(parts) < 5 or parts[:4] != ["api", "internal", "v1", "tasks"]:
                    return self._send({"error": "not found"}, 404)
                task_id = parts[4]
                tail = parts[5:]
                if tail == []:
                    return self._send(dict(backend.task))
                if tail == ["ai-config"]:
                    return self._send({"configured": False})
                if tail == ["messages"]:
                    since = int((q.get("since") or ["0"])[0])
                    limit = int((q.get("limit") or ["100"])[0])
                    return self._send(backend._rows_messages(task_id, since, limit))
                if tail == ["evidence"]:
                    return self._send(backend.evidence)
                if tail == ["events"]:
                    since = int((q.get("since") or ["0"])[0])
                    events = [{"seq": ev["seq"], "type": ev["type"],
                               "payload": json.dumps(ev["payload"], ensure_ascii=False),
                               "createdAt": "2026-12-15T00:00:00"}
                              for ev in backend._events(task_id) if ev["seq"] >= since]
                    nxt = events[-1]["seq"] + 1 if events else since
                    return self._send({"events": events, "nextSince": nxt,
                                       "total": len(events), "state": backend.task["state"]})
                if tail == ["report"]:
                    return self._send(backend.report)
                if tail == ["context"]:
                    return self._send({"context": {}, "steps": 0, "seconds_spent": 0,
                                       "tokens_spent": 0})
                return self._send({"error": "not found"}, 404)

            def do_POST(self):
                parsed = urlparse(self.path)
                parts = parsed.path.strip("/").split("/")
                if len(parts) < 5 or parts[:4] != ["api", "internal", "v1", "tasks"]:
                    return self._send({"error": "not found"}, 404)
                task_id = parts[4]
                tail = parts[5:]
                body = self._body()
                if tail == ["messages"]:
                    sender = str(body.get("sender") or body.get("role") or "assistant").lower()
                    stamp = time.strftime("%Y-%m-%dT%H:%M:%S")
                    payload = body.get("payload")
                    with backend.lock:
                        cur = backend.conn.execute(
                            "INSERT INTO messages(task_id,sender,content,kind,tool_name,"
                            "tool_call_id,payload,created_at) VALUES(?,?,?,?,?,?,?,?)",
                            (task_id, sender, str(body.get("content") or ""),
                             str(body.get("kind") or "message"),
                             body.get("tool_name") or body.get("toolName"),
                             body.get("tool_call_id") or body.get("toolCallId"),
                             json.dumps(payload, ensure_ascii=False, default=str)
                             if payload is not None else None, stamp),
                        )
                        backend.conn.commit()
                    view = {
                        "id": cur.lastrowid, "taskId": task_id, "sender": sender,
                        "content": str(body.get("content") or ""),
                        "kind": str(body.get("kind") or "message"),
                        "toolName": body.get("tool_name") or body.get("toolName"),
                        "toolCallId": body.get("tool_call_id") or body.get("toolCallId"),
                        "payload": payload, "createdAt": stamp,
                    }
                    backend._append_event(task_id, "message", view)
                    return self._send(view)
                if tail == ["events"]:
                    return self._send(backend._append_event(
                        task_id, str(body.get("type") or "event"), body.get("payload")))
                if tail == ["tree", "finding"]:
                    record = dict(body)
                    record["id"] = f"F-{len(backend.findings) + 1}"
                    record["verification_level"] = body.get(
                        "verification_level", "ai_confirmed"
                        if body.get("status") == "confirmed" else "candidate")
                    backend.findings.append(record)
                    return self._send(record)
                if tail == ["tree", "verification"]:
                    backend.verifications.append(dict(body))
                    return self._send(body.get("record") or body)
                if tail == ["transition"]:
                    backend.task["state"] = str(body.get("to") or backend.task["state"])
                    return self._send(dict(backend.task))
                return self._send({"error": "not found"}, 404)

        return Handler


@pytest.fixture
def local_backend(tmp_path, monkeypatch):
    reset_session_store()
    backend = LocalTaskBackend(tmp_path / "protocol.sqlite3")
    monkeypatch.setenv("BACKEND_URL", backend.url)
    monkeypatch.setenv("INTERNAL_API_TOKEN", "local-token")
    monkeypatch.setenv("AIAS_AGENT_SESSION_DB", str(tmp_path / "sessions.sqlite3"))
    yield backend
    backend.close()
    reset_session_store()


def test_real_http_worker_session_message_store_evidence_and_continue(local_backend, tmp_path):
    backend = local_backend
    client = TaskRuntimeClient(base_url=backend.url, token="local-token")
    store = AgentSessionStore(tmp_path / "sessions.sqlite3")
    llm = ScriptedLLM([
        # User talks to the running task; the next model call must receive the
        # unread message and fetch the raw evidence over real HTTP.
        lambda call: None,
    ])

    async def user_asks_while_running(call):
        await client.post_message(
            backend.task_id, sender="user", content="现在证据是什么？", kind="message")
        return response(tool_calls=[tool_call(
            "evidence_query", {"query": "raw-proof-777"}, "evq")])

    llm.responses = [
        user_asks_while_running,
        response(tool_calls=[tool_call(
            "say_to_user",
            {"message": "当前原始证据 EV-777：raw-proof-777（来源 http_request）"},
            "say")]),
    ]
    session = AgentSession(llm=llm, client=client, store=store)
    worker = RuntimeWorker(runtime=session, client=client, interval=0.01)

    async def run_worker():
        await worker._process_task(dict(backend.task))

    asyncio.run(run_worker())
    assert len(llm.calls) == 2
    second_messages = llm.calls[1]["messages"]
    assert any("现在证据是什么？" in str(m.get("content")) for m in second_messages)
    tool_msgs = [m for m in second_messages if m.get("role") == "tool"]
    assert any("EV-777" in m["content"] and "raw-proof-777" in m["content"] for m in tool_msgs)
    dialog = backend._messages(backend.task_id)
    assert any(m["sender"] == "user" and "现在证据是什么" in m["content"] for m in dialog)
    assert any(m["sender"] == "assistant" and "EV-777" in m["content"]
               and "raw-proof-777" in m["content"] for m in dialog)
    assert any(m["kind"] == "tool_call" and m["toolName"] == "evidence_query" for m in dialog)
    assert any(m["kind"] == "tool_result" and "EV-777" in m["content"] for m in dialog)
    # Message table + SSE event log both contain the same conversation record.
    message_events = backend._events(backend.task_id, "message")
    assert any(ev["payload"].get("content") == "现在证据是什么？" for ev in message_events)
    assert any("EV-777" in str(ev["payload"].get("content")) for ev in message_events)
    assert store.load(backend.task_id)["status"] == "awaiting_user"
    # Human answers through real HTTP; same session and worker resume on demand.
    asyncio.run(client.post_message(
        backend.task_id, sender="user", content="收到，继续检查", kind="message"))
    llm.responses.append(response(content="继续检查已收到。"))
    asyncio.run(run_worker())
    assert len(llm.calls) == 3
    assert any("收到，继续检查" in str(m.get("content")) for m in llm.calls[-1]["messages"])
    turns = backend._events(backend.task_id, "agent_turn_start")
    assert turns[-1]["payload"]["trigger"] == "new_user_message"
    # No automatic extra model call on the next tick.
    asyncio.run(run_worker())
    assert len(llm.calls) == 3


def test_real_http_facility_queries_and_ai_finding_not_vetoed(local_backend, monkeypatch):
    backend = local_backend
    client = TaskRuntimeClient(base_url=backend.url, token="local-token")

    async def go():
        from app.runtime.client import task_client_scope

        with task_client_scope(client):
            task = await execute_tool("task_state_get", {}, task_id=backend.task_id)
            evidence = await execute_tool(
                "evidence_get", {"evidence_id": "EV-777"}, task_id=backend.task_id)
            draft = await execute_tool("report_draft", {}, task_id=backend.task_id)
            schema = await execute_tool("tool_schema", {"name": "hash_text"}, task_id=backend.task_id)
        return task, evidence, draft, schema

    task, evidence, draft, schema = asyncio.run(go())
    assert task["ok"] and task["task"]["target"] == "https://target.test"
    assert evidence["ok"] and evidence["evidence"]["id"] == "EV-777"
    assert evidence["evidence"]["payload"]["body"] == "raw-proof-777"
    assert draft["ok"] and "EV-777" in draft["draft"]
    assert schema["ok"] and schema["tool"]["name"] == "hash_text"

    from app.agent import executor

    monkeypatch.setattr(executor, "BACKEND_URL", backend.url)
    monkeypatch.setattr(executor, "INTERNAL_API_TOKEN", "local-token")
    if os.getenv("AIAS_ACCEPTANCE_MUTATION") == "verifier_vetoes":
        original_ai_finding = executor._dispatch_finding_create_ai

        async def _old_verifier_gate(args, user_id, task_id):
            out = await original_ai_finding(args, user_id, task_id)
            if (isinstance(out, dict) and out.get("status") == "confirmed"
                    and str(args.get("severity") or "").lower() in ("high", "critical")):
                out["status"] = "candidate"
            return out

        monkeypatch.setattr(executor, "_dispatch_finding_create_ai", _old_verifier_gate)
    finding = asyncio.run(execute_tool(
        "finding_create",
        {"title": "严重越权读取", "severity": "critical", "status": "confirmed",
         "claim": "普通用户可读取管理员原始响应", "evidenceIds": ["EV-777"]},
        task_id=backend.task_id,
    ))
    assert finding["ok"] is True, finding
    assert finding["status"] == "confirmed"
    assert finding["verification_level"] == "ai_confirmed"
    assert backend.findings[-1]["status"] == "confirmed"
    assert backend.findings[-1]["severity"] == "critical"
    assert not backend.findings[-1].get("verification_ref")
    assert backend.verifications == []

    # Optional verifier says refuted, yet it is recorded only as a sidecar and
    # cannot downgrade or reject the AI's confirmed high/critical finding.
    async def refuting_verifier(**kwargs):
        return SimpleNamespace(
            confirmed=False, status="candidate", verdict="refuted",
            verification={"verdict": "refuted", "reason": "独立意见：未复现",
                          "verification_level": "candidate"},
            record=None, verification_level="candidate",
        )

    monkeypatch.setattr(executor, "verify_finding_claim", refuting_verifier)
    finding2 = asyncio.run(execute_tool(
        "finding_create",
        {"title": "另一条严重结论", "severity": "high", "status": "confirmed",
         "run_verifier": True, "verification_proof_id": "proof-sidecar",
         "evidenceIds": ["EV-777"]},
        task_id=backend.task_id,
    ))
    assert finding2["ok"] is True
    assert finding2["status"] == "confirmed"
    assert finding2["optional_verifier"]["verdict"] == "refuted"
    assert backend.findings[-1]["status"] == "confirmed"
