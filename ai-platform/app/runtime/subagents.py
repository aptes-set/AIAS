"""True parallel sub-agents: independent context, budget, tool loop and result.

A sub-agent is an execution actor, not a fan-out of planner intents and not a
report generator.  The parent spawns it, may continue working, then joins it
and receives a structured result whose evidence ids are real ledger records.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Mapping

from .agent_tools import execute_tool, native_tool_definitions
from .client import task_client_scope

logger = logging.getLogger(__name__)

_CURRENT_MANAGER: ContextVar[Any | None] = ContextVar("aias_subagent_manager", default=None)

_SUBAGENT_HIDDEN_TOOLS = {
    "spawn_agent", "wait_agent", "send_agent_message", "cancel_agent",
    "list_agents", "finish_task", "task_transition", "ask_user", "say_to_user",
    "end_turn",
}


@contextmanager
def subagent_manager_scope(manager: Any):
    token = _CURRENT_MANAGER.set(manager)
    try:
        yield manager
    finally:
        _CURRENT_MANAGER.reset(token)


def current_subagent_manager() -> Any | None:
    return _CURRENT_MANAGER.get()


def _safe_json(value: Any) -> Any:
    try:
        return json.loads(json.dumps(value, ensure_ascii=False, default=str))
    except Exception:  # noqa: BLE001
        return str(value)


def _subagent_tool_defs() -> list[dict[str, Any]]:
    return [
        tool for tool in native_tool_definitions()
        if str(((tool.get("function") or {}).get("name") or "")) not in _SUBAGENT_HIDDEN_TOOLS
    ]


class SubagentSession:
    def __init__(self, manager: "SubagentManager", *, agent_id: str, name: str,
                 role: str, brief: str, max_rounds: int, token_budget: int) -> None:
        self.manager = manager
        self.id = agent_id
        self.name = name
        self.role = role
        self.brief = brief
        self.max_rounds = max(1, int(max_rounds))
        self.token_budget = max(0, int(token_budget))
        self.status = "queued"
        self.messages: list[dict[str, Any]] = []
        self.inbox: list[str] = []
        self.evidence_ids: list[str] = []
        self.usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0, "calls": 0}
        self.result: dict[str, Any] | None = None
        self.started_at: float | None = None
        self.finished_at: float | None = None

    async def _emit(self, event_type: str, payload: Mapping[str, Any]) -> None:
        try:
            await self.manager.client.append_event(
                self.manager.task_id, event_type, {"agentId": self.id, **dict(payload)})
        except Exception as exc:  # noqa: BLE001
            logger.warning("subagent event failed %s/%s: %s", self.id, event_type, exc)

    async def _persist(self, status: str, result: dict[str, Any] | None = None) -> None:
        self.status = status
        if status in ("done", "failed", "cancelled", "interrupted"):
            self.finished_at = time.time()
        try:
            await self.manager.client.upsert_agent(self.manager.task_id, {
                "id": self.id, "parent_agent_id": "main", "name": self.name,
                "role": self.role, "brief": self.brief, "status": status,
                "result": result if result is not None else self.result,
                "usage": self.usage,
            })
        except Exception as exc:  # noqa: BLE001
            logger.warning("subagent persist failed %s: %s", self.id, exc)

    async def run(self) -> dict[str, Any]:
        from app.runtime.agent_session import SYSTEM_PROMPT

        await self._persist("running")
        await self._emit("subagent_started", {"name": self.name, "role": self.role, "brief": self.brief})
        system = (
            SYSTEM_PROMPT
            + "\n\n你是父 agent 派生出的独立子执行单元。只负责下面这项具体任务；"
              "使用工具取得真实结果，最后用简短文字返回结论。不要写报告文档，不要调用父 agent 的收尾工具。"
        )
        self.messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": self.brief},
        ]
        tools = _subagent_tool_defs()
        try:
            for round_index in range(self.max_rounds):
                while self.inbox:
                    self.messages.append({"role": "user", "content": self.inbox.pop(0)})
                if self.token_budget and self.usage["total_tokens"] >= self.token_budget:
                    raise RuntimeError(f"token_budget_exhausted:{self.usage['total_tokens']}")
                remaining = self.max_rounds - round_index
                if remaining <= 2:
                    self.messages.append({
                        "role": "user",
                        "content": (
                            f"【运行时预算提醒】只剩 {remaining} 轮模型调用。不要再发起新的工具调用，"
                            "立即基于已有证据返回简短 JSON 总结；没有结论的部分写入 limitations。"
                        ),
                    })
                response = await self.manager.llm.chat_with_tools(
                    messages=self.messages, tools=tools,
                    tool_choice="none" if remaining == 1 else "auto", preserve_context=True)
                if not isinstance(response, Mapping):
                    response = {"content": response}
                content = response.get("content")
                text = content if isinstance(content, str) else (
                    "".join(str(x) for x in content) if isinstance(content, list) else str(content or ""))
                raw_calls = response.get("tool_calls") or []
                calls = []
                for index, raw in enumerate(raw_calls):
                    raw = raw if isinstance(raw, Mapping) else {}
                    fn = raw.get("function") if isinstance(raw.get("function"), Mapping) else {}
                    args_raw = fn.get("arguments", raw.get("arguments", "{}"))
                    if isinstance(args_raw, (dict, list)):
                        args_text = json.dumps(args_raw, ensure_ascii=False, default=str)
                    else:
                        args_text = str(args_raw or "{}")
                    calls.append({
                        "id": str(raw.get("id") or f"subcall_{round_index}_{index}"),
                        "type": "function",
                        "function": {"name": str(fn.get("name") or raw.get("name") or ""), "arguments": args_text},
                    })
                usage = response.get("usage") if isinstance(response.get("usage"), Mapping) else {}
                for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
                    self.usage[key] += int(usage.get(key) or 0)
                self.usage["calls"] += 1
                if calls:
                    self.messages.append({
                        "role": "assistant", "content": response.get("content"), "tool_calls": calls,
                    })
                    for call in calls:
                        await self._run_tool_call(call)
                    continue
                self.messages.append({"role": "assistant", "content": text})
                self.result = {
                    "agent_id": self.id, "status": "done", "summary": text[:12000],
                    "findings": [], "evidence_ids": list(dict.fromkeys(self.evidence_ids)),
                    "next_steps": [], "errors": [], "usage": dict(self.usage),
                }
                await self._persist("done", self.result)
                await self._emit("subagent_finished", self.result)
                return self.result
            raise RuntimeError(f"max_rounds_exhausted:{self.max_rounds}")
        except asyncio.CancelledError:
            self.result = {
                "agent_id": self.id, "status": "cancelled", "summary": "cancelled by parent",
                "findings": [], "evidence_ids": list(dict.fromkeys(self.evidence_ids)),
                "next_steps": [], "errors": [], "usage": dict(self.usage),
            }
            await self._persist("cancelled", self.result)
            await self._emit("subagent_finished", self.result)
            raise
        except Exception as exc:  # noqa: BLE001
            detail = str(exc)
            budget_hit = detail.startswith("max_rounds_exhausted") or detail.startswith("token_budget_exhausted")
            self.result = {
                "agent_id": self.id, "status": "partial" if budget_hit else "failed",
                "summary": (
                    f"达到子任务预算上限（{detail}），保留 {len(set(self.evidence_ids))} 条真实证据，未提交最终结论。"
                    if budget_hit else ""
                ),
                "findings": [], "evidence_ids": list(dict.fromkeys(self.evidence_ids)),
                "next_steps": [], "errors": [f"{type(exc).__name__}: {exc}"],
                "usage": dict(self.usage),
            }
            await self._persist(self.result["status"], self.result)
            await self._emit("subagent_finished", self.result)
            return self.result

    async def _run_tool_call(self, call: dict[str, Any]) -> None:
        fn = call["function"]
        name = fn["name"]
        try:
            args = json.loads(fn.get("arguments") or "{}")
            if not isinstance(args, dict):
                args = {}
        except Exception as exc:  # noqa: BLE001
            args = {}
            result: dict[str, Any] = {"ok": False, "error": f"invalid_args: {exc}"}
        else:
            result = {}
        await self._emit("subagent_tool_call", {
            "tool_call_id": call["id"], "tool": name, "arguments": args,
        })
        if not result:
            with task_client_scope(self.manager.client):
                result = await execute_tool(name, args, user_id=self.manager.user_id,
                                            task_id=self.manager.task_id,
                                            extra={"agent_id": self.id})
        result = _safe_json(result)
        evidence_id = None
        recorder = getattr(self.manager.client, "record_observation", None)
        if callable(recorder):
            try:
                rec = await recorder(self.manager.task_id, {
                    "agent_id": self.id, "tool_call_id": call["id"], "tool_name": name,
                    "target": str(args.get("url") or args.get("target") or args.get("host") or "")[:512],
                    "ok": isinstance(result, Mapping) and not (result.get("error") or result.get("ok") is False),
                    "args": args, "result": result,
                    "error": str(result.get("error")) if isinstance(result, Mapping) and result.get("error") else None,
                })
                if isinstance(rec, Mapping):
                    evidence_id = rec.get("evidence_id")
                    if evidence_id:
                        self.evidence_ids.append(str(evidence_id))
                        if isinstance(result, dict):
                            result["evidence_id"] = evidence_id
            except Exception as exc:  # noqa: BLE001
                logger.warning("subagent observation failed %s: %s", self.id, exc)
        self.messages.append({
            "role": "tool", "tool_call_id": call["id"], "name": name,
            "content": json.dumps(result, ensure_ascii=False, default=str),
        })
        await self._emit("subagent_tool_result", {
            "tool_call_id": call["id"], "tool": name, "ok": isinstance(result, Mapping) and not result.get("error"),
            "evidence_id": evidence_id, "summary": str(result.get("error") or "ok")[:300] if isinstance(result, Mapping) else "ok",
        })
        try:
            await self.manager.client.post_message(
                self.manager.task_id, sender="tool", content=json.dumps(result, ensure_ascii=False, default=str)[:8000],
                kind="tool_result", tool_name=name, tool_call_id=call["id"], agent_id=self.id,
                payload={"agent_id": self.id, "evidence_id": evidence_id},
            )
        except Exception:  # noqa: BLE001
            pass


class SubagentManager:
    def __init__(self, *, task_id: str, user_id: int, llm: Any, client: Any, store: Any) -> None:
        self.task_id = task_id
        self.user_id = user_id
        self.llm = llm
        self.client = client
        self.store = store
        self.max_concurrent = max(1, min(16, int(os.getenv("AIAS_SUBAGENT_MAX_CONCURRENT", "4") or 4)))
        self.semaphore = asyncio.Semaphore(self.max_concurrent)
        self.sessions: dict[str, SubagentSession] = {}
        self.jobs: dict[str, asyncio.Task] = {}
        self.results: dict[str, dict[str, Any]] = {}

    async def spawn(self, *, brief: str, name: str | None = None, role: str = "worker",
                    budget: Mapping[str, Any] | None = None) -> dict[str, Any]:
        brief = str(brief or "").strip()
        if not brief:
            return {"ok": False, "error": "brief_required"}
        agent_id = "sa-" + uuid.uuid4().hex[:12]
        b = dict(budget or {})
        max_rounds = int(b.get("max_rounds") or b.get("rounds") or 24)
        token_budget = int(b.get("tokens") or b.get("token_budget") or 0)
        s = SubagentSession(self, agent_id=agent_id, name=(name or agent_id)[:100],
                            role=(role or "worker")[:64], brief=brief[:8000],
                            max_rounds=max_rounds, token_budget=token_budget)
        self.sessions[agent_id] = s
        await s._persist("queued")
        self.jobs[agent_id] = asyncio.create_task(self._run(s))

        async def _done(job: asyncio.Task, aid=agent_id):
            try:
                result = await job
            except asyncio.CancelledError:
                result = s.result or {"agent_id": aid, "status": "cancelled"}
            except Exception as exc:  # noqa: BLE001
                result = s.result or {"agent_id": aid, "status": "failed", "errors": [str(exc)]}
            self.results[aid] = result
        self.jobs[agent_id].add_done_callback(lambda job: asyncio.create_task(_done(job)))
        return {"ok": True, "agent_id": agent_id, "name": s.name, "role": s.role,
                "brief": s.brief, "status": "queued",
                "message": "sub-agent spawned; use wait_agent(ids=[...]) to join it"}

    async def _run(self, session: SubagentSession) -> dict[str, Any]:
        async with self.semaphore:
            return await session.run()

    async def wait(self, ids: list[str] | None = None, mode: str = "all",
                   timeout: float | None = None) -> dict[str, Any]:
        selected = [str(x) for x in (ids or list(self.jobs)) if str(x) in self.jobs]
        if not selected:
            return {"ok": False, "error": "no_matching_agents"}
        pending = [self.jobs[i] for i in selected if not self.jobs[i].done()]
        if pending:
            if mode == "any":
                await asyncio.wait(pending, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
            else:
                await asyncio.wait(pending, timeout=timeout, return_when=asyncio.ALL_COMPLETED)
        results = []
        for i in selected:
            job = self.jobs[i]
            if job.done():
                try:
                    res = job.result()
                except asyncio.CancelledError:
                    res = self.sessions[i].result or {"agent_id": i, "status": "cancelled"}
                except Exception as exc:  # noqa: BLE001
                    res = {"agent_id": i, "status": "failed", "errors": [str(exc)]}
                results.append(res)
            else:
                results.append({"agent_id": i, "status": self.sessions[i].status,
                                "summary": "", "evidence_ids": list(self.sessions[i].evidence_ids)})
        return {"ok": True, "agents": results, "completed": sum(1 for r in results if r.get("status") in ("done", "failed", "cancelled"))}

    async def send(self, agent_id: str, message: str) -> dict[str, Any]:
        s = self.sessions.get(str(agent_id))
        if s is None:
            return {"ok": False, "error": "agent_not_found"}
        if s.status != "running":
            return {"ok": False, "error": f"agent_not_running:{s.status}"}
        s.inbox.append(str(message or "")[:4000])
        return {"ok": True, "agent_id": s.id, "queued": True}

    async def cancel(self, agent_id: str) -> dict[str, Any]:
        s = self.sessions.get(str(agent_id))
        if s is None:
            return {"ok": False, "error": "agent_not_found"}
        job = self.jobs.get(s.id)
        if job and not job.done():
            job.cancel()
            try:
                await job
            except asyncio.CancelledError:
                pass
        return {"ok": True, "agent_id": s.id, "status": s.status}

    def list(self) -> dict[str, Any]:
        return {"ok": True, "agents": [
            {"agent_id": s.id, "name": s.name, "role": s.role, "status": s.status,
             "evidence_ids": list(s.evidence_ids), "usage": dict(s.usage)}
            for s in self.sessions.values()
        ]}

    async def cancel_all(self) -> None:
        for agent_id in list(self.jobs):
            await self.cancel(agent_id)

    async def recovery_sweep(self) -> None:
        """Mark orphaned ledger rows as interrupted after worker restart."""
        lister = getattr(self.client, "get_agents", None)
        if not callable(lister):
            return
        try:
            rows = await lister(self.task_id)
            for row in rows if isinstance(rows, list) else []:
                if (isinstance(row, Mapping) and str(row.get("id")) != "main"
                        and row.get("id") not in self.sessions
                        and row.get("status") in ("queued", "running")):
                    await self.client.upsert_agent(self.task_id, {
                        "id": row["id"], "parent_agent_id": row.get("parent_agent_id") or "main",
                        "name": row.get("name") or row["id"], "role": row.get("role") or "worker",
                        "brief": row.get("brief") or "", "status": "interrupted",
                        "result": {"agent_id": row["id"], "status": "interrupted", "summary": "worker restarted"},
                    })
        except Exception as exc:  # noqa: BLE001
            logger.debug("subagent recovery sweep skipped: %s", exc)
