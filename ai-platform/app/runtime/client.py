"""HTTP client for backend TaskRuntime (system of record)."""
from __future__ import annotations

import os
from typing import Any

import httpx


class RuntimeClientError(RuntimeError):
    pass


class TaskRuntimeClient:
    def __init__(self, base_url: str | None = None, token: str | None = None, timeout: float = 15.0):
        self.base_url = (base_url or os.getenv("BACKEND_URL", "http://localhost:8080")).rstrip("/")
        self.token = token or os.getenv("INTERNAL_API_TOKEN", "")
        self.timeout = timeout

    def _headers(self) -> dict[str, str]:
        return {"X-Internal-Token": self.token, "Content-Type": "application/json"}

    async def _request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=self.timeout) as client:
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

    async def list_tasks(self, state: str = "planning", limit: int = 50) -> list[dict[str, Any]]:
        data = await self._request("GET", "", params={"state": state, "limit": limit})
        return data if isinstance(data, list) else []

    async def get_events(self, task_id: str, since: int = 0) -> dict[str, Any]:
        return await self._request("GET", f"/{task_id}/events", params={"since": since})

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
        return await self._request("GET", f"/{task_id}/tree")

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
                                severity: str = "medium") -> dict[str, Any]:
        return await self._request(
            "POST",
            f"/{task_id}/tree/verify",
            json={"hypothesis_id": hypothesis_id, "evidence_ids": evidence_ids,
                  "title": title, "severity": severity},
        )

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
