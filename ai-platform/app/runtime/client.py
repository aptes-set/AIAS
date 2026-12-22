"""HTTP client for backend TaskRuntime (system of record)."""
from __future__ import annotations

import logging
import os
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

import httpx

logger = logging.getLogger(__name__)

_CURRENT_TASK_CLIENT: ContextVar[Any | None] = ContextVar(
    "aias_current_task_client", default=None)


def current_task_client() -> Any | None:
    return _CURRENT_TASK_CLIENT.get()


@contextmanager
def task_client_scope(client: Any):
    """Bind the AgentSession's task-runtime transport for facility tools."""
    token = _CURRENT_TASK_CLIENT.set(client)
    try:
        yield client
    finally:
        _CURRENT_TASK_CLIENT.reset(token)


class RuntimeClientError(RuntimeError):
    pass


def _empty_ai_config() -> dict[str, Any]:
    """契约里的“未配置”形态：只要 configured=False，worker 就按 env 兜底/转 waiting_user。"""
    return {"configured": False}


def _text(value: Any) -> str:
    return str(value or "").strip()


# S2-02：假设树的状态口径从 ``dead`` 改名为 ``exhausted``。
# 存量 task_tree.tree（V20 的 JSON 列）和后端 P1-3 仍会给出旧值，所以读取侧做一次
# **只读兼容**映射：读旧写新，写入路径只有 ``exhausted`` 一种，不留反向映射。
LEGACY_HYPOTHESIS_STATUS = "dead"
HYPOTHESIS_STATUS = "exhausted"


def normalize_tree_statuses(tree: Any) -> Any:
    """把后端/存量树里的旧状态 ``dead`` 就地映射成 ``exhausted``（只读兼容，不回写）。

    * ``hypotheses[].status`` / ``edges[].status``：旧值 → 新值；
    * ``stats.dead``：搬到 ``stats.exhausted``，旧 key 删除（避免两套计数并存）。

    只处理这两个已知层级：别处的 ``dead`` 属于别的口径（例如 finding 的
    ``false_positive`` 别名），不在这里猜测。
    """
    if not isinstance(tree, dict):
        return tree
    for key in ("hypotheses", "edges"):
        items = tree.get(key)
        if not isinstance(items, list):
            continue
        for item in items:
            if isinstance(item, dict) and _text(item.get("status")) == LEGACY_HYPOTHESIS_STATUS:
                item["status"] = HYPOTHESIS_STATUS
    stats = tree.get("stats")
    if isinstance(stats, dict) and LEGACY_HYPOTHESIS_STATUS in stats:
        stats.setdefault(HYPOTHESIS_STATUS, stats[LEGACY_HYPOTHESIS_STATUS])
        stats.pop(LEGACY_HYPOTHESIS_STATUS, None)
    return tree


class TaskRuntimeClient:
    def __init__(self, base_url: str | None = None, token: str | None = None, timeout: float = 15.0):
        self.base_url = (base_url or os.getenv("BACKEND_URL", "http://localhost:8080")).rstrip("/")
        self.token = token or os.getenv("INTERNAL_API_TOKEN", "")
        self.timeout = timeout

    def _headers(self) -> dict[str, str]:
        # P14：内部调用带上租户身份，让 backend 侧也能按租户审计/判定。
        # 无身份时不带（对端同样 fail-closed，不默认 public）。
        from app.tenant import outbound_tenant_headers

        headers = {"X-Internal-Token": self.token, "Content-Type": "application/json"}
        headers.update(outbound_tenant_headers())
        return headers

    async def _request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        async with httpx.AsyncClient(trust_env=False, timeout=self.timeout) as client:
            response = await client.request(
                method,
                f"{self.base_url}/api/internal/v1/tasks{path}",
                headers=self._headers(),
                **kwargs,
            )
        if response.status_code >= 400:
            raise RuntimeClientError(
                f"task runtime {method} {path} -> {response.status_code}: {response.text[:300]}"
            )
        body = response.json()
        if body.get("code") != 200:
            raise RuntimeClientError(body.get("message") or "task runtime error")
        return body.get("data")

    async def get_task(self, task_id: str) -> dict[str, Any]:
        return await self._request("GET", f"/{task_id}")

    async def heartbeat(self, task_id: str, worker_id: str = "runtime") -> dict[str, Any]:
        """Refresh the authoritative worker heartbeat and return task state/stop flags."""
        return await self._request(
            "POST", f"/{task_id}/heartbeat", json={"worker_id": worker_id})

    async def get_task_ai_config(self, task_id: str) -> dict[str, Any]:
        """S5 BYOK：取任务所属用户的 AI 配置（后端解密后的 key）。

        契约（docs/contracts/v8/SCAN-AI-RESTORE-CONTRACT.md §6）：
        `GET /api/internal/v1/tasks/{taskId}/ai-config`
        → `{configured: true, provider, base_url, model, api_key}` 或 `{configured: false}`

        worker 的 tick 每步都会调它，所以这里**永不抛**：404（后端还没上线这个端点）、
        500、超时、契约不符、body 不是 dict —— 一律降级成 `{configured: False}`，
        让 worker 走 env 兜底或转 waiting_user，而不是把整轮 tick 打断。
        """
        try:
            data = await self._request("GET", f"/{task_id}/ai-config")
        except Exception as exc:  # noqa: BLE001 端点缺失/后端抖动都不能影响推理循环
            logger.info("runtime ai-config %s unavailable: %s", task_id, exc)
            return _empty_ai_config()
        if not isinstance(data, dict):
            logger.info("runtime ai-config %s malformed: %r", task_id, type(data).__name__)
            return _empty_ai_config()

        api_key = _text(data.get("api_key"))
        configured = bool(data.get("configured")) and bool(api_key)
        if not configured:
            # 保留 provider/model 便于事件 payload 提示用户去哪查（不含 key）
            out = _empty_ai_config()
            if _text(data.get("provider")):
                out["provider"] = _text(data.get("provider"))
            if _text(data.get("model")):
                out["model"] = _text(data.get("model"))
            return out
        return {
            "configured": True,
            "provider": _text(data.get("provider")),
            "base_url": _text(data.get("base_url")),
            "model": _text(data.get("model")),
            "api_key": api_key,
        }

    async def list_tasks(self, state: str = "planning", limit: int = 50) -> list[dict[str, Any]]:
        data = await self._request("GET", "", params={"state": state, "limit": limit})
        return data if isinstance(data, list) else []

    async def get_events(self, task_id: str, since: int = 0) -> dict[str, Any]:
        return await self._request("GET", f"/{task_id}/events", params={"since": since})

    async def get_messages(self, task_id: str, since: int = 0, limit: int = 100) -> dict[str, Any]:
        """Task conversation cursor: returns rows with id > since.

        ``nextSince`` is the last returned message id (unchanged on an empty
        page), so feeding it back never skips or duplicates a message.
        """
        return await self._request(
            "GET", f"/{task_id}/messages",
            params={"since": int(since or 0), "limit": int(limit or 100)},
        )

    async def post_message(
        self,
        task_id: str,
        *,
        sender: str = "assistant",
        content: str,
        kind: str = "message",
        tool_name: str | None = None,
        tool_call_id: str | None = None,
        agent_id: str | None = None,
        payload: Any = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "sender": sender,
            "role": sender,
            "content": str(content),
            "kind": kind,
        }
        if tool_name:
            body["tool_name"] = tool_name
            body["toolName"] = tool_name
        if tool_call_id:
            body["tool_call_id"] = tool_call_id
            body["toolCallId"] = tool_call_id
        if payload is not None:
            body["payload"] = payload
        if agent_id:
            body["agent_id"] = agent_id
            body["agentId"] = agent_id
        return await self._request("POST", f"/{task_id}/messages", json=body)

    async def get_report(self, task_id: str) -> dict[str, Any]:
        return await self._request("GET", f"/{task_id}/report")

    async def get_context(self, task_id: str) -> dict[str, Any]:
        """P4.5：读任务运行时状态（预算计数 + 上下文投影）。"""
        return await self._request("GET", f"/{task_id}/context")

    async def put_context(self, task_id: str, *, context: dict[str, Any] | None = None,
                          steps: int | None = None, seconds_spent: int | None = None,
                          tokens_spent: int | None = None) -> dict[str, Any]:
        """P4.5：写任务运行时状态；预算策略在 worker，这里只持久化。"""
        payload: dict[str, Any] = {}
        if context is not None:
            payload["context"] = context
        if steps is not None:
            payload["steps"] = int(steps)
        if seconds_spent is not None:
            payload["seconds_spent"] = int(seconds_spent)
        if tokens_spent is not None:
            payload["tokens_spent"] = int(tokens_spent)
        return await self._request("PUT", f"/{task_id}/context", json=payload)

    async def get_tree(self, task_id: str) -> dict[str, Any]:
        return normalize_tree_statuses(await self._request("GET", f"/{task_id}/tree"))

    async def add_hypothesis(self, task_id: str, claim: str, *,
                             dimension: str = "business", parent_id: str = "",
                             confidence: float = 0.5, impact: float = 0.6,
                             cost: float = 0.3, precondition: str = "",
                             effect: str = "") -> dict[str, Any]:
        return await self._request(
            "POST",
            f"/{task_id}/tree/hypothesis",
            json={"claim": claim, "dimension": dimension,
                  "parent_id": parent_id, "confidence": confidence,
                  "impact": impact, "cost": cost,
                  "precondition": precondition, "effect": effect},
        )

    async def update_target_model(self, task_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        return await self._request(
            "POST", f"/{task_id}/tree/target", json=patch
        )

    async def add_evidence(self, task_id: str, evidence_type: str, source: str,
                           summary: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        return await self._request(
            "POST",
            f"/{task_id}/tree/evidence",
            json={"type": evidence_type, "source": source,
                  "summary": summary, "payload": payload or {}},
        )

    async def verify_hypothesis(self, task_id: str, hypothesis_id: str,
                                evidence_ids: list[str], title: str = "",
                                severity: str = "medium",
                                verification_ref: str = "") -> dict[str, Any]:
        body = {"hypothesis_id": hypothesis_id, "evidence_ids": evidence_ids,
                "title": title, "severity": severity}
        if verification_ref:
            body["verification_ref"] = verification_ref
        return await self._request(
            "POST",
            f"/{task_id}/tree/verify",
            json=body,
        )

    async def add_verification(self, task_id: str, record: dict[str, Any]) -> dict[str, Any]:
        """把独立验证记录写到 backend 事实表（不是只存本地 SQLite）。"""
        return await self._request(
            "POST", f"/{task_id}/tree/verification", json={"record": record})

    async def create_finding(self, task_id: str, *, title: str, severity: str,
                             status: str, evidence_ids: list[str] | None = None,
                             hypothesis_id: str = "", verification_ref: str = "",
                             verification_level: str = "", verification_verdict: str = "") -> dict[str, Any]:
        body = {
            "title": title, "severity": severity, "status": status,
            "evidence_ids": list(evidence_ids or []),
            "verification_ref": verification_ref,
            "verification_level": verification_level,
            "verification_verdict": verification_verdict,
        }
        if hypothesis_id:
            body["hypothesis_id"] = hypothesis_id
        return await self._request("POST", f"/{task_id}/tree/finding", json=body)

    async def get_attack_chain(self, task_id: str) -> dict[str, Any]:
        return await self._request("GET", f"/{task_id}/attack-chain")

    async def get_evidence(self, task_id: str) -> list[dict[str, Any]]:
        data = await self._request("GET", f"/{task_id}/evidence")
        return data if isinstance(data, list) else []

    async def record_attempt(self, task_id: str, hypothesis_id: str, tool: str,
                             fingerprint: str, status: str,
                             evidence_ids: list[str] | None = None,
                             args_hash: str | None = None,
                             result_hash: str | None = None,
                             duplicate_of: str | None = None) -> dict[str, Any]:
        # P4-03: duplicate_of travels with the attempt for UI/audit; the backend
        # recomputes it authoritatively from the fingerprint it already stores.
        return await self._request(
            "POST",
            f"/{task_id}/tree/attempt",
            json={"hypothesis_id": hypothesis_id, "tool": tool,
                  "fingerprint": fingerprint, "status": status,
                  "evidence_ids": evidence_ids or [],
                  "args_hash": args_hash, "result_hash": result_hash,
                  "duplicate_of": duplicate_of},
        )

    async def append_event(self, task_id: str, event_type: str, payload: Any) -> dict[str, Any]:
        return await self._request(
            "POST",
            f"/{task_id}/events",
            json={"type": event_type, "payload": payload},
        )

    async def record_observation(self, task_id: str, body: dict[str, Any]) -> dict[str, Any]:
        return await self._request("POST", f"/{task_id}/observations", json=body)

    async def upsert_agent(self, task_id: str, body: dict[str, Any]) -> dict[str, Any]:
        return await self._request("POST", f"/{task_id}/agents", json=body)

    async def get_agents(self, task_id: str) -> list[dict[str, Any]]:
        data = await self._request("GET", f"/{task_id}/agents")
        return data if isinstance(data, list) else []

    async def get_investigation(self, task_id: str) -> dict[str, Any]:
        return await self._request("GET", f"/{task_id}/investigation")

    async def transition(
        self,
        task_id: str,
        to_state: str,
        *,
        actor: str = "runtime",
        reason: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return await self._request(
            "POST",
            f"/{task_id}/transition",
            json={"to": to_state, "actor": actor, "reason": reason, "metadata": metadata or {}},
        )

    async def finalize(self, task_id: str, reason: str = "runtime finalize") -> dict[str, Any]:
        return await self._request(
            "POST",
            f"/{task_id}/finalize",
            json={"reason": reason},
        )

    async def complete(self, task_id: str, reason: str = "task completed by AI") -> dict[str, Any]:
        return await self._request(
            "POST", f"/{task_id}/complete", json={"reason": reason})
