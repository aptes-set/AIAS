"""AI-native task session: the single default driver for task execution.

The model receives the complete tool catalogue, free-form conversation history
and native tool results.  A resident worker may call :meth:`run_turn` when a
task has a new human message or has never started; it never creates a plan or
wakes the AI because of frontier/matrix/budget state.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlparse

from app.runtime.agent_tools import (
    build_tool_catalog,
    execute_tool,
    full_tool_manifest,
    native_tool_definitions,
)
from app.runtime.client import task_client_scope

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """你是当前安全任务里的专家大脑。以下是本实现不可违背的工作原则：
1. AI 是请来的专家，工具是给它配套的设施。所有工具都向你开放，你可以直接调用任意已注册工具。
2. AI 的推理能力在正常工作中不受拘束。你不需要输出固定 JSON，不需要填写 hypothesis、capability、next_action 或 expected_result；按自己的思路自由分析、推理和行动。
3. 用户可以在任务对话框里和 AI 直接对话、随时提要求、问当前证据；AI 也可以主动对用户说话、提要求。对话就是当前任务的同一条 AI 会话。
4. 本地自研规则只做兜底、记忆、执行和事后记录，永远不冒充大脑。上下文压缩、树突假设、攻击矩阵、Verifier 都是你的记忆或可选意见，不能替你做决定，也不能否决你的结论。
5. 默认自主并行：开始网络探测前先判断是否存在两个以上彼此独立的攻击面（例如未授权接口、前端 JS/API、目录与备份、认证/越权、业务逻辑）。存在就主动调用 spawn_agent 分派，每个 brief 写清目标、范围、方法与交付物；之后用 wait_agent 汇总。不要等用户要求才并行。若只有单个请求、单条串行依赖或目标不可达，则不要派子 agent，直接串行处理并说明原因。
6. 目标连续网络超时/不可达时停止换工具反复尝试，直接汇报不可达并结束任务；运行中收到用户新消息时先简短确认，不要等到整条扫描链结束才回应。

你可以用原生 tool calling 一次调用一个或多个工具；工具结果会完整回到会话。工具参数错误、命令不存在、网络或环境失败都只是工具结果，由你自行决定重试、换工具或向用户说明。需要用户响应时调用 ask_user 或 say_to_user；它们和普通文本回复都会把你这一轮交还给用户。需要读取原始证据时使用 evidence_query、evidence_get、task_state_get、asset_query、exploration_get、report_draft 或 session_history_get，不要猜测。你可以忽略或按自己的判断使用探索图、树和矩阵。"""

CONTEXT_COMPACT_RATIO = 0.82
DEFAULT_CONTEXT_WINDOW = 128_000


def _now() -> float:
    return time.time()


def _is_json_safe(value: Any) -> bool:
    try:
        json.dumps(value, ensure_ascii=False)
        return True
    except (TypeError, ValueError):
        return False


def jsonable(value: Any) -> Any:
    """Return a JSON-safe copy while keeping every field (fallback=str)."""
    if _is_json_safe(value):
        return json.loads(json.dumps(value, ensure_ascii=False))
    return json.loads(json.dumps(value, ensure_ascii=False, default=str))


def estimate_tokens(value: Any) -> int:
    try:
        text = value if isinstance(value, str) else json.dumps(
            value, ensure_ascii=False, default=str)
    except Exception:  # noqa: BLE001
        text = str(value)
    if not text:
        return 0
    return max(len(text) // 4, len(text.encode("utf-8", errors="replace")) // 3, 1)


def _default_session_db() -> Path:
    override = (os.getenv("AIAS_AGENT_SESSION_DB") or "").strip()
    if override:
        return Path(override).expanduser()
    return Path(__file__).resolve().parents[2] / "data" / "agent_sessions.sqlite3"


class AgentSessionStore:
    """Small durable transcript store (SQLite JSON document per task)."""

    def __init__(self, path: str | os.PathLike[str] | None = None) -> None:
        self.path = Path(path) if path else _default_session_db()
        self._lock = threading.RLock()
        self._conn: sqlite3.Connection | None = None

    def _connect(self) -> sqlite3.Connection:
        if self._conn is None:
            if str(self.path) != ":memory:":
                self.path.parent.mkdir(parents=True, exist_ok=True)
            self._conn = sqlite3.connect(
                str(self.path), timeout=30.0, check_same_thread=False)
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS agent_session ("
                "task_id TEXT PRIMARY KEY, state_json TEXT NOT NULL, updated_at REAL NOT NULL)"
            )
            self._conn.commit()
        return self._conn

    def load(self, task_id: str) -> dict[str, Any] | None:
        key = str(task_id or "").strip()
        if not key:
            return None
        with self._lock:
            conn = self._connect()
            row = conn.execute(
                "SELECT state_json FROM agent_session WHERE task_id = ?", (key,)
            ).fetchone()
        if not row:
            return None
        try:
            value = json.loads(row[0])
        except (TypeError, ValueError):
            return None
        return value if isinstance(value, dict) else None

    def save(self, task_id: str, state: Mapping[str, Any]) -> None:
        key = str(task_id or "").strip()
        if not key:
            raise ValueError("task_id must be non-empty")
        blob = json.dumps(jsonable(dict(state)), ensure_ascii=False, separators=(",", ":"))
        with self._lock:
            conn = self._connect()
            with conn:
                conn.execute(
                    "INSERT INTO agent_session(task_id, state_json, updated_at) VALUES (?, ?, ?) "
                    "ON CONFLICT(task_id) DO UPDATE SET "
                    "state_json=excluded.state_json, updated_at=excluded.updated_at",
                    (key, blob, _now()),
                )

    def delete(self, task_id: str) -> bool:
        with self._lock:
            conn = self._connect()
            with conn:
                cursor = conn.execute(
                    "DELETE FROM agent_session WHERE task_id = ?",
                    (str(task_id or "").strip(),),
                )
                return bool(cursor.rowcount)

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None


_DEFAULT_STORE_LOCK = threading.RLock()
_DEFAULT_STORE: AgentSessionStore | None = None
_DEFAULT_STORE_PATH: str = ""
_CURRENT_STORE: ContextVar[AgentSessionStore | None] = ContextVar(
    "aias_current_agent_session_store", default=None)


def get_session_store() -> AgentSessionStore:
    global _DEFAULT_STORE, _DEFAULT_STORE_PATH
    target = str(_default_session_db())
    with _DEFAULT_STORE_LOCK:
        if _DEFAULT_STORE is None or _DEFAULT_STORE_PATH != target:
            if _DEFAULT_STORE is not None:
                _DEFAULT_STORE.close()
            _DEFAULT_STORE = AgentSessionStore(target)
            _DEFAULT_STORE_PATH = target
        return _DEFAULT_STORE


def reset_session_store() -> None:
    global _DEFAULT_STORE, _DEFAULT_STORE_PATH
    with _DEFAULT_STORE_LOCK:
        if _DEFAULT_STORE is not None:
            _DEFAULT_STORE.close()
        _DEFAULT_STORE = None
        _DEFAULT_STORE_PATH = ""


def current_session_store() -> AgentSessionStore:
    return _CURRENT_STORE.get() or get_session_store()


@contextmanager
def session_store_scope(store: AgentSessionStore):
    token = _CURRENT_STORE.set(store)
    try:
        yield store
    finally:
        _CURRENT_STORE.reset(token)


def load_session_raw_state(task_id: str) -> dict[str, Any]:
    return current_session_store().load(task_id) or {}


_LOCKS_GUARD = threading.RLock()
_TASK_LOCKS: dict[tuple[int, str], asyncio.Lock] = {}


def _task_lock(task_id: str) -> asyncio.Lock:
    loop_id = id(asyncio.get_running_loop())
    key = (loop_id, str(task_id))
    with _LOCKS_GUARD:
        lock = _TASK_LOCKS.get(key)
        if lock is None:
            lock = asyncio.Lock()
            _TASK_LOCKS[key] = lock
        return lock


def _new_state() -> dict[str, Any]:
    now = _now()
    return {
        "version": 1,
        "initialized": False,
        "status": "new",
        "raw_messages": [],
        "active_start": 0,
        "compactions": [],
        "last_message_id": 0,
        "turn_count": 0,
        "rounds_this_turn": 0,
        "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0, "calls": 0},
        "paused_reason": "",
        "paused_error": "",
        "created_at": now,
        "updated_at": now,
    }


def _ensure_state_shape(state: dict[str, Any]) -> dict[str, Any]:
    fresh = _new_state()
    for key, value in fresh.items():
        state.setdefault(key, value)
    if not isinstance(state.get("raw_messages"), list):
        state["raw_messages"] = []
    if not isinstance(state.get("compactions"), list):
        state["compactions"] = []
    if not isinstance(state.get("usage"), dict):
        state["usage"] = fresh["usage"]
    state["active_start"] = max(0, min(int(state.get("active_start") or 0),
                                      len(state["raw_messages"])))
    return state


def _public_message(message: Mapping[str, Any]) -> dict[str, Any]:
    """Strip internal metadata before sending to an OpenAI-compatible API."""
    allowed = ("role", "content", "tool_calls", "tool_call_id", "name")
    return {key: message[key] for key in allowed if key in message and message[key] is not None}


def _message_groups(raw: list[dict[str, Any]], start: int) -> list[tuple[int, int]]:
    groups: list[tuple[int, int]] = []
    index = max(0, start)
    while index < len(raw):
        role = str(raw[index].get("role") or "")
        end = index + 1
        if role == "assistant" and raw[index].get("tool_calls"):
            while end < len(raw) and str(raw[end].get("role") or "") == "tool":
                end += 1
        groups.append((index, end))
        index = end
    return groups


def _content_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if content is None:
        return ""
    try:
        return json.dumps(content, ensure_ascii=False, default=str)
    except Exception:  # noqa: BLE001
        return str(content)


def _summarize_prefix(raw: list[dict[str, Any]], start: int, end: int) -> str:
    lines = [
        f"较早会话原文索引 [{start}..{end - 1}] 已压缩为记忆索引；原文完整保存在会话存储中，"
        f"可用 session_history_get(from_index={start}, to_index={end}) 回读。"
    ]
    for index in range(start, min(end, len(raw))):
        message = raw[index] if isinstance(raw[index], Mapping) else {}
        role = str(message.get("role") or "?")
        content = " ".join(_content_text(message.get("content")).split())
        snippet = content[:220] + ("…" if len(content) > 220 else "")
        calls = message.get("tool_calls") or []
        call_bits: list[str] = []
        if isinstance(calls, list):
            for call in calls:
                if not isinstance(call, Mapping):
                    continue
                fn = call.get("function") if isinstance(call.get("function"), Mapping) else {}
                call_bits.append(f"{fn.get('name') or call.get('name') or '?'}"
                                 f"[id={call.get('id') or '?'}]")
        tool_id = message.get("tool_call_id")
        detail = f" '{(snippet[:90] + '…') if len(snippet) > 90 else snippet}'" if snippet else ""
        if call_bits:
            detail += " calls=" + ",".join(call_bits)
        if tool_id:
            detail += f" tool_call_id={tool_id}"
        lines.append(f"#{index} {role}{detail}")
    return "\n".join(lines)


class ContextWindowExceeded(RuntimeError):
    pass


class AgentSession:
    """One native-tool-calling conversation/driver for a task."""

    def __init__(
        self,
        *,
        llm: Any | None = None,
        client: Any | None = None,
        store: AgentSessionStore | None = None,
        context_window_tokens: int | None = None,
        compact_ratio: float | None = None,
        token_limit: int | None = None,
        max_tool_rounds: int | None = None,
    ) -> None:
        if llm is None:
            from app.llm import LLMClient

            llm = LLMClient()
        if client is None:
            from app.runtime.client import TaskRuntimeClient

            client = TaskRuntimeClient()
        self.llm = llm
        self.client = client
        self.store = store or get_session_store()
        env_window = os.getenv("AIAS_MODEL_CONTEXT_TOKENS")
        self.context_window_tokens = max(
            256, int(context_window_tokens or (
                int(env_window) if env_window and env_window.isdigit() else DEFAULT_CONTEXT_WINDOW
            ))
        )
        env_ratio = os.getenv("AIAS_CONTEXT_COMPACT_RATIO")
        try:
            ratio = float(compact_ratio if compact_ratio is not None else (env_ratio or CONTEXT_COMPACT_RATIO))
        except (TypeError, ValueError):
            ratio = CONTEXT_COMPACT_RATIO
        self.compact_ratio = max(0.1, min(0.98, ratio))
        env_limit = os.getenv("AIAS_AGENT_TOKEN_LIMIT")
        self.token_limit = int(
            token_limit if token_limit is not None else (
                int(env_limit) if env_limit and env_limit.isdigit() else 0
            )
        )
        env_rounds = os.getenv("AIAS_AGENT_MAX_TOOL_ROUNDS")
        self.max_tool_rounds = int(
            max_tool_rounds if max_tool_rounds is not None else (
                int(env_rounds) if env_rounds and env_rounds.isdigit() else 128
            )
        )
        self.worker_id = os.getenv("RUNTIME_WORKER_ID") or f"aias-ai:{os.getpid()}"
        self._task_views: dict[str, dict[str, Any]] = {}
        self._subagent_managers: dict[str, Any] = {}
        self._network_failures: dict[str, dict[str, int]] = {}
        self._circuit_hosts: dict[str, set[str]] = {}
        self._circuit_completed: set[str] = set()
        try:
            self.network_failure_threshold = max(1, int(os.getenv("AIAS_NETWORK_CIRCUIT_THRESHOLD", "2")))
        except (TypeError, ValueError):
            self.network_failure_threshold = 2

    async def _manager_for(self, task_id: str, user_id: int):
        manager = self._subagent_managers.get(task_id)
        if manager is None:
            from app.runtime.subagents import SubagentManager

            manager = SubagentManager(
                task_id=task_id, user_id=user_id, llm=self.llm,
                client=self.client, store=self.store)
            self._subagent_managers[task_id] = manager
            await manager.recovery_sweep()
        return manager

    async def _heartbeat_once(self, task_id: str) -> dict[str, Any] | None:
        """Refresh backend heartbeat at a real execution boundary and cache task state."""
        fn = getattr(self.client, "heartbeat", None)
        if not callable(fn):
            return None
        try:
            view = await fn(task_id, worker_id=self.worker_id)
        except Exception as exc:  # noqa: BLE001 - a heartbeat failure is logged, not a planner
            logger.warning("agent heartbeat failed %s: %s", task_id, exc)
            return None
        if isinstance(view, Mapping):
            self._task_views[task_id] = dict(view)
            return dict(view)
        return None

    async def _heartbeat_loop(self, task_id: str) -> None:
        while True:
            await self._heartbeat_once(task_id)
            await asyncio.sleep(5.0)

    def _stop_requested(self, task_id: str) -> bool:
        view = self._task_views.get(task_id) or {}
        return bool(view.get("stopRequested")) or str(view.get("state") or "") in (
            "stopped", "done", "failed", "finalizing",
        )

    async def _mark_waiting(self, task_id: str, reason: str) -> None:
        """Project local awaiting/paused state onto the authoritative task record."""
        transition = getattr(self.client, "transition", None)
        if not callable(transition):
            return
        try:
            view = self._task_views.get(task_id) or {}
            state = str(view.get("state") or "")
            if state == "running":
                await transition(task_id, "waiting_user", actor="runtime", reason=reason)
                await self._heartbeat_once(task_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning("agent waiting projection failed %s: %s", task_id, exc)

    async def _ensure_running(self, task_id: str) -> None:
        view = await self._heartbeat_once(task_id)
        if not view:
            return
        state = str(view.get("state") or "")
        if state == "waiting_user":
            transition = getattr(self.client, "transition", None)
            if callable(transition):
                try:
                    await transition(task_id, "running", actor="runtime",
                                     reason="new user input")
                except Exception as exc:  # noqa: BLE001
                    logger.warning("agent running projection failed %s: %s", task_id, exc)

    async def _emit(self, task_id: str, event_type: str, payload: Any) -> None:
        try:
            await self.client.append_event(task_id, event_type, jsonable(payload))
        except Exception as exc:  # noqa: BLE001 - visibility failure is logged, not a veto
            logger.warning("agent event %s/%s failed: %s", task_id, event_type, exc)

    async def _post_message(
        self,
        task_id: str,
        state: dict[str, Any],
        *,
        sender: str,
        content: str,
        kind: str = "message",
        tool_name: str | None = None,
        tool_call_id: str | None = None,
        payload: Any = None,
    ) -> dict[str, Any] | None:
        poster = getattr(self.client, "post_message", None)
        view: dict[str, Any] | None = None
        if callable(poster):
            try:
                raw = await poster(
                    task_id, sender=sender, content=content, kind=kind,
                    tool_name=tool_name, tool_call_id=tool_call_id, payload=payload,
                )
                view = dict(raw) if isinstance(raw, Mapping) else None
            except Exception as exc:  # noqa: BLE001
                logger.warning("task message delivery failed: %s", exc)
                view = None
        # Never jump the *read* cursor to a message we just wrote: a human
        # message with a lower id may have arrived concurrently.  The next
        # poll will walk over our own rows (ignored by sender) and every
        # unread human message in strict id order.
        if view is None:
            # Fallback visibility when the message endpoint is unavailable.
            await self._emit(task_id, "message" if sender == "assistant" else f"{sender}_message", {
                "sender": sender, "content": content, "kind": kind,
                "toolName": tool_name, "toolCallId": tool_call_id, "payload": payload,
            })
        return view

    async def _record_observation(
        self, task_id: str, *, agent_id: str, tool_call_id: str, tool_name: str,
        args: Any, result: Any,
    ) -> dict[str, Any] | None:
        """Persist every tool outcome (success, error, invalid args) in the ledger."""
        recorder = getattr(self.client, "record_observation", None)
        if not callable(recorder):
            return None
        result_map = result if isinstance(result, Mapping) else {"value": result}
        ok = not (result_map.get("error") or result_map.get("blocked") or result_map.get("ok") is False)
        arg_map = args if isinstance(args, Mapping) else {}
        target = (arg_map.get("url") or arg_map.get("target") or arg_map.get("host")
                  or arg_map.get("domain") or "")
        error = result_map.get("error") or result_map.get("reason") or ""
        try:
            return await recorder(task_id, {
                "agent_id": agent_id,
                "tool_call_id": tool_call_id,
                "tool_name": tool_name,
                "target": str(target)[:512],
                "ok": bool(ok),
                "args": arg_map,
                "result": result_map,
                "error": str(error) if error else None,
                "summary": (f"{tool_name}: " + ("ok" if ok else str(error) or "failed"))[:500],
            })
        except Exception as exc:  # noqa: BLE001 - ledger failure must be visible but not crash the turn
            logger.warning("agent observation record failed %s/%s: %s", task_id, tool_name, exc)
            return None

    @staticmethod
    def _network_target_host(args: Mapping[str, Any]) -> str:
        """Best-effort host extraction for circuit-breaking repeated dead targets."""
        for key in ("url", "target", "host", "domain"):
            value = args.get(key) if isinstance(args, Mapping) else None
            if not isinstance(value, str) or not value.strip():
                continue
            raw = value.strip()
            try:
                parsed = urlparse(raw if "://" in raw else "http://" + raw)
                host = (parsed.hostname or "").strip().lower()
                if host:
                    return host
            except Exception:  # noqa: BLE001
                continue
        code = args.get("code") if isinstance(args, Mapping) else None
        if isinstance(code, str):
            match = re.search(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])", code)
            if match:
                return match.group(0)
        return ""

    @staticmethod
    def _network_failure_detail(name: str, result: Any) -> str:
        """Return a failure signature for network timeout/unreachable results, else empty."""
        if not isinstance(result, Mapping):
            return ""
        candidates = [
            str(result.get("error") or ""),
            str(result.get("reason") or ""),
        ]
        if name == "execute_code":
            candidates.append(str(result.get("stdout") or ""))
            candidates.append(str(result.get("stderr") or ""))
        blob = " ".join(candidates).lower()
        patterns = (
            "timed out", "timeout", "connecterror", "network is unreachable",
            "unreachable", "no route to host", "urlopen error",
        )
        if not any(p in blob for p in patterns):
            return ""
        return " ".join(blob.split())[:240]

    async def _network_circuit_check(
        self, task_id: str, state: dict[str, Any], name: str, args: Mapping[str, Any], result: Any,
    ) -> str:
        """Open a per-target circuit after repeated network failures.

        Returns the unreachable host when the task target circuit completed the
        task, otherwise an empty string.  This is deterministic runtime
        protection, not a second planner.
        """
        host = self._network_target_host(args)
        if not host:
            return ""
        detail = self._network_failure_detail(name, result)
        failures = self._network_failures.setdefault(task_id, {})
        circuit = self._circuit_hosts.setdefault(task_id, set())
        if not detail:
            # A successful network observation to the same host resets its count.
            if isinstance(result, Mapping) and not result.get("error") and not result.get("blocked"):
                failures.pop(host, None)
            return ""
        if host in circuit:
            return ""
        failures[host] = int(failures.get(host, 0)) + 1
        if failures[host] < self.network_failure_threshold:
            return ""
        circuit.add(host)
        target_view = self._task_views.get(task_id) or {}
        target_host = self._network_target_host({"url": target_view.get("target") or ""})
        if not target_host:
            # The task view is unavailable in some unit-test doubles; use the
            # failing host as the target for deterministic circuit completion.
            target_host = host
        await self._emit(task_id, "circuit_breaker_open", {
            "host": host, "failures": failures[host], "reason": detail,
            "threshold": self.network_failure_threshold,
        })
        if host != target_host:
            await self._post_message(
                task_id, state, sender="assistant",
                content=f"目标主机 {host} 连续 {failures[host]} 次不可达，已停止对该主机的后续网络探测。",
                kind="progress", payload={"source": "circuit_breaker", "host": host},
            )
            return ""
        await self._post_message(
            task_id, state, sender="assistant",
            content=(f"目标 {host} 连续 {failures[host]} 次网络不可达（{detail}），"
                     "已触发熔断并停止继续尝试，正在生成报告。"),
            kind="progress", payload={"source": "circuit_breaker", "host": host},
        )
        if task_id not in self._circuit_completed:
            self._circuit_completed.add(task_id)
            completer = getattr(self.client, "complete", None)
            if callable(completer):
                try:
                    await completer(task_id, f"目标 {host} 连续 {failures[host]} 次不可达，熔断停止并生成报告：{detail}")
                except Exception as exc:  # noqa: BLE001
                    logger.warning("circuit breaker complete failed %s: %s", task_id, exc)
        return host

    def _host_circuit_open(self, task_id: str, args: Mapping[str, Any]) -> str:
        host = self._network_target_host(args)
        if host and host in self._circuit_hosts.get(task_id, set()):
            return host
        return ""

    def _real_runtime(self) -> bool:
        """True only for the deployed HTTP LLM + backend client, not unit-test doubles."""
        llm_cls = type(self.llm)
        client_cls = type(self.client)
        return llm_cls.__name__ == "LLMClient" and client_cls.__module__.endswith("app.runtime.client")

    async def _preflight_target(self, task_id: str, state: dict[str, Any]) -> tuple[bool, str]:
        """Fast deterministic reachability gate before spending model/tool turns.

        Skipped for non-HTTP targets and test doubles. Returns (ok, detail).
        """
        if not self._real_runtime() or os.getenv("AIAS_TARGET_PREFLIGHT", "1") not in ("1", "true", "yes"):
            return True, "preflight_skipped"
        target = str((self._task_views.get(task_id) or {}).get("target") or "").strip()
        if not target.lower().startswith(("http://", "https://")):
            return True, "preflight_non_http"
        try:
            timeout = max(1.0, float(os.getenv("AIAS_TARGET_PREFLIGHT_TIMEOUT", "5")))
        except ValueError:
            timeout = 5.0
        detail = ""
        try:
            import httpx

            async with httpx.AsyncClient(timeout=timeout, follow_redirects=False, trust_env=False) as probe:
                response = await probe.get(target)
            detail = f"HTTP {response.status_code}"
        except Exception as exc:  # noqa: BLE001
            detail = f"{type(exc).__name__}: {str(exc).strip() or repr(exc)}"[:300]
            await self._emit(task_id, "target_unreachable_preflight", {
                "target": target, "error": detail, "timeout": timeout,
            })
            await self._post_message(
                task_id, state, sender="assistant",
                content=(f"目标 {target} 连通性预检失败（{detail}）。已停止探测并直接生成报告。"),
                kind="progress", payload={"source": "preflight", "target": target, "error": detail},
            )
            if task_id not in self._circuit_completed:
                self._circuit_completed.add(task_id)
                completer = getattr(self.client, "complete", None)
                if callable(completer):
                    try:
                        await completer(task_id, f"目标 {target} 连通性预检失败，停止探测并生成报告：{detail}")
                    except Exception as complete_exc:  # noqa: BLE001
                        logger.warning("preflight complete failed %s: %s", task_id, complete_exc)
            state["status"] = "done"
            state["paused_reason"] = ""
            state["updated_at"] = _now()
            self.store.save(task_id, state)
            upsert = getattr(self.client, "upsert_agent", None)
            if callable(upsert):
                try:
                    await upsert(task_id, {
                        "id": "main", "parent_agent_id": None, "name": "main",
                        "role": "supervisor", "status": "done", "brief": "",
                        "result": {"agent_id": "main", "status": "done",
                                   "summary": f"目标 {target} 连通性预检失败，已输出报告"},
                    })
                except Exception:  # noqa: BLE001
                    pass
            return False, detail
        await self._emit(task_id, "target_reachable_preflight", {
            "target": target, "detail": detail, "timeout": timeout,
        })
        return True, detail

    async def _auto_parallel_orchestrate(
        self, task_id: str, state: dict[str, Any], manager: Any, turn_index: int,
    ) -> None:
        """Pre-spawn three independent recon lanes for broad first-turn tasks.

        The parent still owns synthesis. Explicit narrow tasks and user-directed
        sub-agent choreography are left to the model.
        """
        if turn_index != 1 or state.get("auto_parallel_done"):
            return
        if not self._real_runtime() or os.getenv("AIAS_AUTO_PARALLEL", "1") not in ("1", "true", "yes"):
            return
        target = str((self._task_views.get(task_id) or {}).get("target") or "").strip()
        if not target:
            return
        hint = "\n".join(
            str(m.get("content") or "") for m in state.get("raw_messages", [])
            if isinstance(m, Mapping) and m.get("role") == "user"
        )[:6000]
        from app.runtime.auto_parallel import default_roles, should_auto_parallel

        if not should_auto_parallel(hint):
            state["auto_parallel_done"] = "skipped_by_policy"
            self.store.save(task_id, state)
            await self._emit(task_id, "auto_parallel_skipped", {"reason": "narrow_or_explicit_choreography"})
            return
        roles = default_roles(target, hint)
        spawned: list[dict[str, Any]] = []
        for role in roles:
            await self._post_message(
                task_id, state, sender="assistant",
                content=f"自动并行派工：{role['name']}（{role['role']}）— {role['brief'][:220]}",
                kind="progress", payload={"source": "auto_parallel", "role": role["role"]},
            )
            res = await manager.spawn(
                name=role["name"], role=role["role"], brief=role["brief"],
                budget={"max_rounds": role.get("max_rounds", 8)},
            )
            if isinstance(res, Mapping) and res.get("ok"):
                spawned.append(dict(res))
            else:
                await self._emit(task_id, "auto_parallel_spawn_failed", {"role": role["name"], "result": res})
        state["auto_parallel_done"] = True
        state["auto_parallel_agents"] = [a.get("agent_id") for a in spawned]
        self.store.save(task_id, state)
        if not spawned:
            return
        try:
            timeout = max(5.0, float(os.getenv("AIAS_AUTO_PARALLEL_TIMEOUT", "75")))
        except ValueError:
            timeout = 75.0
        waited = await manager.wait(ids=state["auto_parallel_agents"], mode="all", timeout=timeout)
        completed = waited.get("agents") or []
        parts = []
        for r in completed:
            name = r.get("name") or r.get("agent_id")
            status = r.get("status")
            evidence_ids = r.get("evidence_ids") or []
            summary = str(r.get("summary") or "")[:2500]
            parts.append(f"[{name} / {status}] evidence={len(evidence_ids)} summary={summary}")
        summary_text = "；".join(f"{r.get('agent_id')}: {r.get('status')}" for r in completed)
        await self._post_message(
            task_id, state, sender="assistant",
            content=f"自动并行子任务已汇总（{waited.get('completed', 0)}/{len(spawned)} 完成）：{summary_text}",
            kind="progress", payload={"source": "auto_parallel_wait", "agents": state["auto_parallel_agents"]},
        )
        state.setdefault("raw_messages", []).append({
            "role": "user",
            "content": ("【运行时自动并行侦察结果（真实子 agent 产出，请核验 evidence 后综合判断，不要当成已验证漏洞）】\n"
                        + "\n".join(parts)),
            "_auto_parallel_results": True,
        })
        self.store.save(task_id, state)

    async def _pause(
        self,
        task_id: str,
        state: dict[str, Any],
        *,
        reason: str,
        error: str,
        kind: str,
    ) -> None:
        state["status"] = "paused"
        state["paused_reason"] = reason
        state["paused_error"] = error
        state["updated_at"] = _now()
        self.store.save(task_id, state)
        await self._mark_waiting(task_id, reason)
        await self._emit(task_id, "runtime_paused", {
            "kind": kind, "reason": reason, "error": error,
            "note": "AI session paused on a real technical error; no local rule planner was substituted.",
        })
        await self._post_message(
            task_id, state, sender="assistant",
            content=(f"运行暂停（{reason}）：{error or kind}。"
                     "这不是在等你补充业务信息；问题恢复后点击“继续任务”即可重试。"),
            kind="progress",
            payload={"source": "runtime_pause", "kind": kind, "reason": reason, "error": error},
        )
        upsert_agent = getattr(self.client, "upsert_agent", None)
        if callable(upsert_agent):
            try:
                await upsert_agent(task_id, {
                    "id": "main", "parent_agent_id": None, "name": "main",
                    "role": "supervisor", "status": "paused", "brief": "",
                    "result": {"agent_id": "main", "status": "paused", "summary": error},
                })
            except Exception:  # noqa: BLE001
                pass

    async def _poll_user_messages(self, task_id: str, state: dict[str, Any]) -> int:
        getter = getattr(self.client, "get_messages", None)
        if not callable(getter):
            return 0
        cursor = int(state.get("last_message_id") or 0)
        try:
            page = await getter(task_id, since=cursor, limit=100)
        except Exception as exc:  # noqa: BLE001
            logger.warning("task messages poll failed %s: %s", task_id, exc)
            return 0
        items = page.get("items") if isinstance(page, Mapping) else []
        if not isinstance(items, list):
            return 0
        fresh = 0
        for item in items:
            if not isinstance(item, Mapping):
                continue
            try:
                mid = int(item.get("id"))
            except (TypeError, ValueError):
                continue
            if mid > cursor:
                cursor = mid
            sender = str(item.get("sender") or item.get("role") or "").lower()
            if sender != "user":
                continue
            content = _content_text(item.get("content")).strip()
            if not content:
                continue
            # Guard against an old backend replaying an already-consumed row.
            digest = hashlib.sha256(f"{mid}\n{content}".encode("utf-8")).hexdigest()
            known = {m.get("_user_message_digest") for m in state["raw_messages"]
                     if isinstance(m, Mapping)}
            if digest in known:
                continue
            stamp = item.get("createdAt") or item.get("created_at") or ""
            state["raw_messages"].append({
                "role": "user",
                "content": f"[用户消息 id={mid} {stamp}]\n{content}",
                "_user_message_digest": digest,
                "_received_at": _now(),
            })
            fresh += 1
        state["last_message_id"] = cursor
        if fresh:
            # A user reply/re-engagement is the event that resumes a paused round.
            if state.get("paused_reason"):
                state["paused_reason"] = ""
                state["paused_error"] = ""
            state["status"] = "new"
        return fresh

    async def _initial_briefing(self, task_id: str) -> None:
        getter = getattr(self.client, "get_task", None)
        task: dict[str, Any] = {}
        if callable(getter):
            try:
                raw = await getter(task_id)
                task = dict(raw) if isinstance(raw, Mapping) else {}
            except Exception as exc:  # noqa: BLE001
                task = {"_load_error": f"{type(exc).__name__}: {exc}"}
        content = (
            "[任务开始]\n"
            f"任务 ID：{task_id}\n"
            "下面是任务后端记录（完整原文，未裁剪）：\n"
            f"{json.dumps(task, ensure_ascii=False, default=str)}"
        )
        return content

    def _compacted_context(self, state: dict[str, Any]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for item in state.get("compactions") or []:
            if not isinstance(item, Mapping):
                continue
            out.append({
                "role": "system",
                "content": str(item.get("summary") or ""),
            })
        return out

    def _request_messages(
        self,
        state: dict[str, Any],
        *,
        task_id: str,
    ) -> list[dict[str, Any]]:
        start = int(state.get("active_start") or 0)
        raw = state.get("raw_messages") or []
        active = [_public_message(m) for m in raw[start:] if isinstance(m, Mapping)]
        return [
            {"role": "system", "content": SYSTEM_PROMPT},
            *self._compacted_context(state),
            *active,
        ]

    def _messages_tokens(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> int:
        return estimate_tokens(messages) + estimate_tokens(tools)

    def _compact_state(
        self,
        state: dict[str, Any],
        tools: list[dict[str, Any]],
        *,
        task_id: str,
        force: bool = False,
    ) -> int:
        """Compact oldest message groups only when over/near window; index originals."""
        raw = state.get("raw_messages") or []
        start = int(state.get("active_start") or 0)
        if start >= len(raw):
            return 0
        messages = self._request_messages(state, task_id=task_id)
        current_tokens = self._messages_tokens(messages, tools)
        threshold = int(self.context_window_tokens * self.compact_ratio)
        if not force and current_tokens <= threshold:
            return 0
        base_messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            *self._compacted_context(state),
        ]
        overhead = self._messages_tokens(base_messages, tools)
        target = int(self.context_window_tokens * (0.55 if force else self.compact_ratio * 0.72))
        available = max(1, target - overhead)
        groups = _message_groups(raw, start)
        if len(groups) <= 1:
            return 0
        kept: list[tuple[int, int]] = []
        used = 0
        for group in reversed(groups):
            g_start, g_end = group
            cost = estimate_tokens([_public_message(m) for m in raw[g_start:g_end]])
            if kept and used + cost > available:
                break
            kept.append(group)
            used += cost
        kept.reverse()
        if not kept:
            return 0
        split = kept[0][0]
        if split <= start:
            return 0
        summary = _summarize_prefix(raw, start, split)
        state.setdefault("compactions", []).append({
            "from_index": start,
            "to_index": split,
            "summary": summary,
            "created_at": _now(),
            "tokens_before": current_tokens,
            "window_tokens": self.context_window_tokens,
        })
        state["active_start"] = split
        state["updated_at"] = _now()
        self.store.save(task_id, state)
        return split - start

    def _fit_or_raise(
        self,
        state: dict[str, Any],
        tools: list[dict[str, Any]],
        *,
        task_id: str,
        force: bool = False,
    ) -> list[dict[str, Any]]:
        before = self._messages_tokens(self._request_messages(state, task_id=task_id), tools)
        if force or before > int(self.context_window_tokens * self.compact_ratio):
            self._compact_state(state, tools, task_id=task_id, force=force)
        messages = self._request_messages(state, task_id=task_id)
        tokens = self._messages_tokens(messages, tools)
        if tokens > self.context_window_tokens:
            # One last attempt to retain only the newest complete group.
            before_start = state.get("active_start")
            self._compact_state(state, tools, task_id=task_id, force=True)
            messages = self._request_messages(state, task_id=task_id)
            tokens = self._messages_tokens(messages, tools)
            if tokens > self.context_window_tokens and before_start == state.get("active_start"):
                raise ContextWindowExceeded(
                    f"context_window_exceeded: need {tokens} tokens for system/tools/recent "
                    f"messages, model window is {self.context_window_tokens}; original "
                    "transcript remains stored and readable via session_history_get"
                )
            if tokens > self.context_window_tokens:
                raise ContextWindowExceeded(
                    f"context_window_exceeded: need {tokens} tokens for system/tools/recent "
                    f"messages, model window is {self.context_window_tokens}; original "
                    "transcript remains stored and readable via session_history_get"
                )
        return messages

    def _normalise_tool_calls(self, raw_calls: Any) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        if not isinstance(raw_calls, list):
            return out
        for index, raw in enumerate(raw_calls):
            if not isinstance(raw, Mapping):
                continue
            call = dict(raw)
            fn = call.get("function") if isinstance(call.get("function"), Mapping) else {}
            name = str(fn.get("name") or call.get("name") or "").strip()
            arguments = fn.get("arguments") if "arguments" in fn else call.get("arguments")
            if isinstance(arguments, (dict, list)):
                arguments_text = json.dumps(arguments, ensure_ascii=False, default=str)
            elif arguments is None:
                arguments_text = "{}"
            else:
                arguments_text = str(arguments)
            call_id = str(call.get("id") or f"call_{int(_now() * 1000)}_{index}")
            out.append({
                "id": call_id,
                "type": "function",
                "function": {"name": name, "arguments": arguments_text},
            })
        return out

    def _parse_tool_args(self, arguments_text: str) -> tuple[dict[str, Any] | None, str]:
        if not arguments_text or not arguments_text.strip():
            return {}, ""
        try:
            parsed = json.loads(arguments_text)
        except Exception as exc:  # noqa: BLE001
            return None, f"invalid tool arguments JSON: {type(exc).__name__}: {exc}; raw={arguments_text[:1000]}"
        if not isinstance(parsed, dict):
            return None, f"tool arguments must be a JSON object, got {type(parsed).__name__}"
        return parsed, ""

    async def _check_resource_limit(self, task_id: str, state: dict[str, Any]) -> bool:
        if self.token_limit <= 0:
            return False
        usage = state.get("usage") or {}
        spent = int(usage.get("total_tokens") or usage.get("prompt_tokens", 0)
                    + usage.get("completion_tokens", 0))
        if spent < self.token_limit:
            return False
        await self._pause(
            task_id, state, reason="token_limit_reached", kind="resource_limit",
            error=f"resource limit reached: used {spent} tokens >= limit {self.token_limit}; "
                  "AI paused for user/resource decision (verdicts were not changed)",
        )
        return True

    async def run_turn(self, task_id: str, *, user_id: int = 0) -> dict[str, Any]:
        task_id = str(task_id or "").strip()
        if not task_id:
            return {"ok": False, "status": "invalid_task"}
        heartbeat = asyncio.create_task(self._heartbeat_loop(task_id))
        try:
            return await self._run_turn_impl(task_id, user_id=user_id)
        finally:
            heartbeat.cancel()
            try:
                await heartbeat
            except asyncio.CancelledError:
                pass

    async def _run_turn_impl(self, task_id: str, *, user_id: int = 0) -> dict[str, Any]:
        task_id = str(task_id or "").strip()
        if not task_id:
            return {"ok": False, "status": "invalid_task"}
        async with _task_lock(task_id):
            state = _ensure_state_shape(self.store.load(task_id) or _new_state())
            fresh_messages = 0
            has_new_input = False
            trigger = ""
            if not state.get("initialized"):
                briefing = await self._initial_briefing(task_id)
                if isinstance(briefing, str):
                    state["raw_messages"].append({
                        "role": "user", "content": briefing, "_task_briefing": True,
                    })
                state["initialized"] = True
                has_new_input = True
                trigger = "start"
                # Pre-existing human messages follow the briefing and are
                # included before the first model call.
                fresh_messages = await self._poll_user_messages(task_id, state)
                if fresh_messages:
                    trigger = "new_user_message"
            else:
                fresh_messages = await self._poll_user_messages(task_id, state)
                has_new_input = bool(fresh_messages)
                trigger = "new_user_message" if has_new_input else ""
            if not has_new_input and state.get("status") in ("awaiting_user", "paused"):
                return {
                    "ok": True,
                    "task_id": task_id,
                    "status": state.get("status"),
                    "reason": state.get("paused_reason") or "no_new_user_message",
                    "called_model": False,
                }
            if state.get("status") == "paused" and not has_new_input:
                return {
                    "ok": True, "task_id": task_id, "status": "paused",
                    "reason": state.get("paused_reason"), "called_model": False,
                }
            await self._ensure_running(task_id)
            await self._heartbeat_once(task_id)
            if self._stop_requested(task_id):
                state["status"] = "stopped"
                state["updated_at"] = _now()
                self.store.save(task_id, state)
                return {"ok": True, "task_id": task_id, "status": "stopped",
                        "reason": "stop_requested", "called_model": False}
            state["paused_reason"] = ""
            state["paused_error"] = ""
            state["status"] = "active"
            state["turn_count"] = int(state.get("turn_count") or 0) + 1
            state["rounds_this_turn"] = 0
            state["updated_at"] = _now()
            self.store.save(task_id, state)
            turn_index = state["turn_count"]
            upsert_agent = getattr(self.client, "upsert_agent", None)
            if callable(upsert_agent):
                try:
                    await upsert_agent(task_id, {
                        "id": "main", "parent_agent_id": None, "name": "main",
                        "role": "supervisor", "status": "running",
                        "brief": str(state.get("raw_messages", [{}])[0].get("content", ""))[:2000],
                    })
                except Exception as exc:  # noqa: BLE001
                    logger.warning("agent upsert main failed %s: %s", task_id, exc)
                    await self._emit(task_id, "agent_upsert_failed", {
                        "error": f"{type(exc).__name__}: {exc}", "agent_id": "main"})
            subagent_manager = await self._manager_for(task_id, user_id)
            catalog = build_tool_catalog()
            await self._emit(task_id, "agent_turn_start", {
                "turn": turn_index,
                "catalog_count": len(catalog),
                "catalog_sources": sorted({t.source for t in catalog}),
                "message_count": len(state["raw_messages"]),
                "trigger": trigger,
            })
            reachable, preflight_detail = await self._preflight_target(task_id, state)
            if not reachable:
                await self._emit(task_id, "turn_ended", {
                    "turn": turn_index, "reason": "target_unreachable_preflight",
                    "awaiting_user": False, "detail": preflight_detail,
                })
                return {"ok": True, "task_id": task_id, "status": "done",
                        "reason": "target_unreachable_preflight",
                        "model_calls": 0, "tool_calls": 0}
            await self._auto_parallel_orchestrate(task_id, state, subagent_manager, turn_index)
            model_calls = 0
            tool_calls_total = 0
            context_retry_used = False
            tool_rounds = 0
            while True:
                await self._heartbeat_once(task_id)
                if self._stop_requested(task_id):
                    state["status"] = "stopped"
                    state["updated_at"] = _now()
                    self.store.save(task_id, state)
                    await self._emit(task_id, "turn_ended", {
                        "turn": turn_index, "reason": "stop_requested",
                        "awaiting_user": False,
                    })
                    return {"ok": True, "task_id": task_id, "status": "stopped",
                            "reason": "stop_requested", "model_calls": model_calls,
                            "tool_calls": tool_calls_total}
                if await self._check_resource_limit(task_id, state):
                    return {"ok": True, "task_id": task_id, "status": "paused",
                            "reason": "token_limit_reached", "model_calls": model_calls,
                            "tool_calls": tool_calls_total}
                if tool_rounds >= self.max_tool_rounds:
                    await self._pause(
                        task_id, state, reason="tool_loop_limit", kind="resource_limit",
                        error=f"AI session exceeded {self.max_tool_rounds} consecutive tool rounds; paused for user",
                    )
                    return {"ok": True, "task_id": task_id, "status": "paused",
                            "reason": "tool_loop_limit", "model_calls": model_calls,
                            "tool_calls": tool_calls_total}
                # Human messages arriving during tool execution enter before the
                # next model call in this same turn.
                await self._poll_user_messages(task_id, state)
                tools = native_tool_definitions()
                try:
                    messages = self._fit_or_raise(state, tools, task_id=task_id)
                except ContextWindowExceeded as exc:
                    await self._pause(task_id, state, reason="context_window_exceeded",
                                      error=str(exc), kind="context_window")
                    return {"ok": True, "task_id": task_id, "status": "paused",
                            "reason": "context_window_exceeded", "error": str(exc),
                            "model_calls": model_calls, "tool_calls": tool_calls_total}
                self.store.save(task_id, state)

                async def _on_delta(kind: str, text_delta: str) -> None:
                    if kind == "content" and text_delta:
                        await self._emit(task_id, "assistant_delta", {
                            "turn": turn_index, "model_call": model_calls + 1,
                            "delta": text_delta,
                        })

                async def _call_model(active_messages: list[dict[str, Any]]) -> Any:
                    stream_fn = getattr(self.llm, "chat_with_tools_stream", None)
                    if callable(stream_fn):
                        return await stream_fn(
                            messages=active_messages, tools=tools, tool_choice="auto",
                            preserve_context=True, on_delta=_on_delta)
                    return await self.llm.chat_with_tools(
                        messages=active_messages, tools=tools, tool_choice="auto",
                        preserve_context=True,
                    )

                try:
                    transport_retry = 0
                    while True:
                        try:
                            response = await _call_model(messages)
                            break
                        except Exception as transport_exc:  # noqa: BLE001
                            transient = type(transport_exc).__name__ in (
                                "ConnectError", "ConnectTimeout", "ReadTimeout",
                                "RemoteProtocolError", "ReadError",
                            )
                            if transient and transport_retry < 2:
                                transport_retry += 1
                                await self._emit(task_id, "llm_transport_retry", {
                                    "attempt": transport_retry,
                                    "error": repr(transport_exc)[:500],
                                })
                                await asyncio.sleep(1.0 * transport_retry)
                                continue
                            raise
                except Exception as exc:  # noqa: BLE001
                    detail = str(exc).strip() or repr(exc)
                    message = f"{type(exc).__name__}: {detail}"
                    lowered = message.lower()
                    is_context_error = any(token in lowered for token in (
                        "context length", "context_length", "context window", "maximum context",
                        "too many tokens", "max_tokens", "context_window_exceeded",
                    )) or getattr(getattr(exc, "response", None), "status_code", None) in (413,)
                    if is_context_error and not context_retry_used:
                        context_retry_used = True
                        try:
                            messages = self._fit_or_raise(
                                state, tools, task_id=task_id, force=True)
                            response = await _call_model(messages)
                        except Exception as retry_exc:  # noqa: BLE001
                            await self._pause(
                                task_id, state, reason="context_window_exceeded",
                                error=f"{type(retry_exc).__name__}: {retry_exc}",
                                kind="context_window",
                            )
                            return {"ok": True, "task_id": task_id, "status": "paused",
                                    "reason": "context_window_exceeded",
                                    "error": f"{type(retry_exc).__name__}: {retry_exc}",
                                    "model_calls": model_calls, "tool_calls": tool_calls_total}
                    else:
                        await self._pause(
                            task_id, state, reason="llm_error", error=message, kind="llm_error",
                        )
                        return {"ok": True, "task_id": task_id, "status": "paused",
                                "reason": "llm_error", "error": message,
                                "model_calls": model_calls, "tool_calls": tool_calls_total}
                model_calls += 1
                state["rounds_this_turn"] = int(state.get("rounds_this_turn") or 0) + 1
                if not isinstance(response, Mapping):
                    response = {"content": response}
                content = response.get("content")
                content_text = _content_text(content)
                reasoning = response.get("reasoning_content")
                reasoning_text = _content_text(reasoning)
                raw_tool_calls = response.get("tool_calls") or []
                tool_calls = self._normalise_tool_calls(raw_tool_calls)
                usage = response.get("usage") if isinstance(response.get("usage"), Mapping) else {}
                prompt_tokens = int(usage.get("prompt_tokens") or 0)
                completion_tokens = int(usage.get("completion_tokens") or 0)
                total_tokens = int(usage.get("total_tokens") or (prompt_tokens + completion_tokens))
                agg = state["usage"]
                agg["prompt_tokens"] = int(agg.get("prompt_tokens") or 0) + prompt_tokens
                agg["completion_tokens"] = int(agg.get("completion_tokens") or 0) + completion_tokens
                agg["total_tokens"] = int(agg.get("total_tokens") or 0) + total_tokens
                agg["calls"] = int(agg.get("calls") or 0) + 1
                await self._emit(task_id, "agent_model_response", {
                    "turn": turn_index,
                    "model_call": model_calls,
                    "finish_reason": response.get("finish_reason"),
                    "tool_names": [c["function"]["name"] for c in tool_calls],
                    "has_text": bool(content_text),
                    "has_reasoning": bool(reasoning_text),
                    "usage": usage,
                    "source": "model",
                })
                if reasoning_text:
                    await self._emit(task_id, "thinking", {
                        "text": reasoning_text, "turn": turn_index, "source": "model",
                    })
                if content_text:
                    if tool_calls:
                        await self._post_message(
                            task_id, state, sender="assistant", content=content_text,
                            kind="assistant_text",
                            payload={"turn": turn_index, "with_tool_calls": True,
                                     "tool_names": [c["function"]["name"] for c in tool_calls]},
                        )
                    else:
                        await self._post_message(
                            task_id, state, sender="assistant", content=content_text,
                            kind="message", payload={"turn": turn_index},
                        )
                if tool_calls:
                    raw_assistant: dict[str, Any] = {
                        "role": "assistant",
                        "content": content if content is not None else None,
                        "tool_calls": tool_calls,
                    }
                    if reasoning_text:
                        raw_assistant["_reasoning_content"] = reasoning_text
                    state["raw_messages"].append(raw_assistant)
                    self.store.save(task_id, state)
                    handoff_to_user = False
                    end_turn = False
                    finish_requested = False
                    finish_summary = ""
                    stopped_during_tools = False
                    for call in tool_calls:
                        await self._heartbeat_once(task_id)
                        if self._stop_requested(task_id):
                            stopped_during_tools = True
                            break
                        fresh_now = await self._poll_user_messages(task_id, state)
                        if fresh_now:
                            await self._post_message(
                                task_id, state, sender="assistant",
                                content="已收到你的新消息，会在当前工具返回后立即处理。",
                                kind="progress", payload={"source": "auto_ack", "fresh": fresh_now},
                            )
                        tool_rounds += 1
                        tool_calls_total += 1
                        fn = call["function"]
                        name = fn["name"]
                        raw_arguments = fn["arguments"]
                        args, arg_error = self._parse_tool_args(raw_arguments)
                        await self._emit(task_id, "tool_call", {
                            "tool_call_id": call["id"], "name": name,
                            "arguments": args if args is not None else raw_arguments,
                            "raw_arguments": raw_arguments, "origin": "model",
                        })
                        await self._post_message(
                            task_id, state, sender="assistant", kind="tool_call",
                            content=(json.dumps(args, ensure_ascii=False) if args is not None
                                     else raw_arguments),
                            tool_name=name, tool_call_id=call["id"],
                            payload={"arguments": args if args is not None else raw_arguments,
                                     "origin": "model"},
                        )
                        if arg_error:
                            result: dict[str, Any] = {
                                "ok": False, "error": "invalid_args", "reason": arg_error,
                            }
                        elif name == "end_turn":
                            result = {"ok": True, "ended": True}
                        else:
                            blocked_host = self._host_circuit_open(task_id, args or {})
                            if blocked_host:
                                result = {
                                    "ok": False,
                                    "error": f"circuit_open: {blocked_host} 已连续不可达，停止继续探测，请直接汇总并输出报告",
                                    "blocked_by": "network_circuit_breaker",
                                    "host": blocked_host,
                                }
                            else:
                                from app.runtime.subagents import subagent_manager_scope

                                with task_client_scope(self.client), session_store_scope(self.store), subagent_manager_scope(subagent_manager):
                                    result = await execute_tool(
                                        name, args or {}, user_id=user_id, task_id=task_id,
                                    )
                        result = jsonable(result)
                        observation = await self._record_observation(
                            task_id, agent_id="main", tool_call_id=call["id"],
                            tool_name=name, args=args or {}, result=result,
                        )
                        if observation and isinstance(result, dict) and observation.get("evidence_id"):
                            result["evidence_id"] = observation["evidence_id"]
                        result_text = json.dumps(result, ensure_ascii=False, default=str)
                        await self._emit(task_id, "tool_result", {
                            "tool_call_id": call["id"], "name": name,
                            "result": result,
                            "ok": not bool(result.get("error")) if isinstance(result, Mapping) else True,
                        })
                        await self._post_message(
                            task_id, state, sender="tool", kind="tool_result",
                            content=result_text, tool_name=name, tool_call_id=call["id"],
                            payload=result if isinstance(result, Mapping) else {"result": result},
                        )
                        state["raw_messages"].append({
                            "role": "tool", "tool_call_id": call["id"],
                            "name": name, "content": result_text,
                        })
                        circuit_host = await self._network_circuit_check(
                            task_id, state, name, args or {}, result)
                        if circuit_host:
                            finish_requested = True
                            end_turn = True
                            finish_summary = f"目标 {circuit_host} 连续网络不可达，已熔断并停止重试，生成最终报告"
                        if name == "spawn_agent" and isinstance(result, Mapping) and result.get("ok"):
                            await self._post_message(
                                task_id, state, sender="assistant",
                                content=(f"启动子任务「{result.get('name') or result.get('agent_id')}」"
                                         f"（{result.get('agent_id')}）：{str(result.get('brief') or '')[:300]}"),
                                kind="progress",
                                payload={"source": "auto_subagent", "agent_id": result.get("agent_id")},
                            )
                        if name == "wait_agent" and isinstance(result, Mapping) and result.get("ok"):
                            summary_parts = []
                            for item in result.get("agents") or []:
                                if isinstance(item, Mapping):
                                    summary_parts.append(
                                        f"{item.get('agent_id')}: {item.get('status')}"
                                        + (f" evidence={len(item.get('evidence_ids') or [])}" if item.get("evidence_ids") else "")
                                    )
                            if summary_parts:
                                await self._post_message(
                                    task_id, state, sender="assistant",
                                    content="子任务汇总：" + "；".join(summary_parts),
                                    kind="progress", payload={"source": "auto_subagent_wait"},
                                )
                        if name in ("say_to_user", "ask_user"):
                            handoff_to_user = True
                        if name == "end_turn":
                            end_turn = True
                        if name == "finish_task":
                            finish_requested = True
                            end_turn = True
                            finish_summary = str((args or {}).get("summary") or (args or {}).get("reason") or "task finished")
                    state["updated_at"] = _now()
                    self.store.save(task_id, state)
                    if stopped_during_tools:
                        state["status"] = "stopped"
                        state["updated_at"] = _now()
                        self.store.save(task_id, state)
                        await self._emit(task_id, "turn_ended", {
                            "turn": turn_index, "reason": "stop_requested",
                            "awaiting_user": False,
                        })
                        return {"ok": True, "task_id": task_id, "status": "stopped",
                                "reason": "stop_requested", "model_calls": model_calls,
                                "tool_calls": tool_calls_total}
                    if finish_requested:
                        await subagent_manager.cancel_all()
                        state["status"] = "done"
                        state["updated_at"] = _now()
                        self.store.save(task_id, state)
                        upsert_done = getattr(self.client, "upsert_agent", None)
                        if callable(upsert_done):
                            try:
                                await upsert_done(task_id, {
                                    "id": "main", "parent_agent_id": None, "name": "main",
                                    "role": "supervisor", "status": "done",
                                    "brief": "", "result": {"agent_id": "main", "status": "done",
                                                             "summary": finish_summary or (str(result.get("summary") or "task finished") if isinstance(result, Mapping) else "task finished")},
                                })
                            except Exception as exc:  # noqa: BLE001
                                logger.warning("agent upsert main done failed %s: %s", task_id, exc)
                        await self._emit(task_id, "turn_ended", {
                            "turn": turn_index, "reason": "task_finished",
                            "awaiting_user": False,
                        })
                        return {"ok": True, "task_id": task_id, "status": "done",
                                "reason": "task_finished", "model_calls": model_calls,
                                "tool_calls": tool_calls_total}
                    if handoff_to_user or end_turn:
                        state["status"] = "awaiting_user"
                        state["updated_at"] = _now()
                        self.store.save(task_id, state)
                        await self._mark_waiting(
                            task_id, "ai_to_user" if handoff_to_user else "explicit_end")
                        upsert_wait = getattr(self.client, "upsert_agent", None)
                        if callable(upsert_wait):
                            try:
                                await upsert_wait(task_id, {
                                    "id": "main", "parent_agent_id": None, "name": "main",
                                    "role": "supervisor", "status": "waiting_user", "brief": ""})
                            except Exception:  # noqa: BLE001
                                pass
                        await self._emit(task_id, "turn_ended", {
                            "turn": turn_index,
                            "reason": "ai_to_user" if handoff_to_user else "explicit_end",
                            "awaiting_user": True,
                        })
                        return {"ok": True, "task_id": task_id, "status": "awaiting_user",
                                "reason": "ai_to_user" if handoff_to_user else "explicit_end",
                                "model_calls": model_calls, "tool_calls": tool_calls_total}
                    if await self._check_resource_limit(task_id, state):
                        return {"ok": True, "task_id": task_id, "status": "paused",
                                "reason": "token_limit_reached", "model_calls": model_calls,
                                "tool_calls": tool_calls_total}
                    continue
                # No native tool call: the model's ordinary text ends this round.
                state["raw_messages"].append({
                    "role": "assistant", "content": content_text,
                    **({"_reasoning_content": reasoning_text} if reasoning_text else {}),
                })
                state["status"] = "awaiting_user"
                state["updated_at"] = _now()
                self.store.save(task_id, state)
                await self._mark_waiting(task_id, "model_text")
                upsert_wait = getattr(self.client, "upsert_agent", None)
                if callable(upsert_wait):
                    try:
                        await upsert_wait(task_id, {
                            "id": "main", "parent_agent_id": None, "name": "main",
                            "role": "supervisor", "status": "waiting_user", "brief": ""})
                    except Exception:  # noqa: BLE001
                        pass
                reason = "model_text" if content_text else "empty_model_response"
                await self._emit(task_id, "turn_ended", {
                    "turn": turn_index, "reason": reason, "awaiting_user": True,
                    "has_text": bool(content_text),
                })
                return {"ok": True, "task_id": task_id, "status": "awaiting_user",
                        "reason": reason, "model_calls": model_calls,
                        "tool_calls": tool_calls_total}


__all__ = [
    "AgentSession",
    "AgentSessionStore",
    "ContextWindowExceeded",
    "SYSTEM_PROMPT",
    "estimate_tokens",
    "get_session_store",
    "load_session_raw_state",
    "reset_session_store",
]
