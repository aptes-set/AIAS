"""
DAG 持久化适配器（6.0 阶段 0 · 0.2b）

把内存 Dag 的状态变更同步到 backend /api/internal/attack-state/*。
设计原则：
  1. 不侵入 dag.py —— 现有 18 例单测保持纯净
  2. 走 HTTP 而不是直连 MySQL —— 与项目现有 clients/backend.py 一致
  3. 所有方法 async —— 便于和现有 AI 流水线并发
  4. CAS 冲突抛 ConflictError，由调用方决定重试策略
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Optional

import httpx

from app.agents.dag import Dag, Node


class PersisterError(RuntimeError):
    """通用持久化错误（网络/500/反序列化）"""


class ConflictError(PersisterError):
    """CAS 版本冲突（对应 backend 409）"""


class NotFoundError(PersisterError):
    """节点不存在（对应 backend 404 / claim NOT_FOUND）"""


@dataclass
class ClaimResult:
    claimed: bool
    node: Optional[dict[str, Any]]
    reason: Optional[str]


class DagPersister:
    """
    与 backend /api/internal/attack-state 对接。
    """

    def __init__(
        self,
        task_id: int,
        user_id: int,
        *,
        backend_url: Optional[str] = None,
        internal_token: Optional[str] = None,
        timeout: float = 10.0,
    ) -> None:
        if task_id <= 0:
            raise ValueError("task_id 必须为正整数")
        if user_id <= 0:
            raise ValueError("user_id 必须为正整数")
        self.task_id = task_id
        self.user_id = user_id
        self.backend_url = (backend_url or os.getenv("BACKEND_URL", "http://backend:8080")).rstrip("/")
        self.internal_token = internal_token or os.getenv("INTERNAL_API_TOKEN", "")
        if not self.internal_token:
            raise ValueError("INTERNAL_API_TOKEN 未配置")
        self._timeout = timeout
        self._client: Optional[httpx.AsyncClient] = None

    async def __aenter__(self) -> "DagPersister":
        self._client = httpx.AsyncClient(
            base_url=self.backend_url,
            headers={
                "X-User-Id": str(self.user_id),
                "X-Internal-Token": self.internal_token,
                "Content-Type": "application/json",
            },
            timeout=self._timeout,
        )
        return self

    async def __aexit__(self, *exc) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    def _c(self) -> httpx.AsyncClient:
        if self._client is None:
            raise PersisterError("DagPersister 未初始化，请用 async with")
        return self._client

    async def _call(self, method: str, path: str, *, json: Any = None) -> Any:
        try:
            r = await self._c().request(method, path, json=json)
        except httpx.HTTPError as e:
            raise PersisterError(f"HTTP 错误 {method} {path}: {e}") from e

        if r.status_code == 409:
            raise ConflictError(self._extract_msg(r))
        if r.status_code == 404:
            raise NotFoundError(self._extract_msg(r))
        if r.status_code >= 400:
            raise PersisterError(f"{method} {path} -> {r.status_code}: {self._extract_msg(r)}")

        try:
            body = r.json()
        except Exception as e:
            raise PersisterError(f"响应非 JSON: {r.text[:200]}") from e
        if body.get("code") != 200:
            raise PersisterError(f"业务错误 code={body.get('code')} msg={body.get('message')}")
        return body.get("data")

    @staticmethod
    def _extract_msg(r: httpx.Response) -> str:
        try:
            return r.json().get("message", r.text)
        except Exception:
            return r.text[:200]

    async def create_node(self, node: Node) -> dict[str, Any]:
        payload = {
            "nodeType": node.node_type,
            "nodeId": node.node_id,
            "parentIds": list(node.parent_ids),
            "content": node.content,
            "maxAttempts": node.max_attempts,
        }
        if node.node_type == "fact":
            payload["factType"] = "generic"
        return await self._call("POST", f"/api/internal/attack-state/{self.task_id}", json=payload)

    async def get(self, node_id: str) -> Optional[dict[str, Any]]:
        try:
            return await self._call("GET", f"/api/internal/attack-state/{self.task_id}/{node_id}")
        except NotFoundError:
            return None

    async def list(self) -> list[dict[str, Any]]:
        data = await self._call("GET", f"/api/internal/attack-state/{self.task_id}")
        return data or []

    async def patch(self, node_id: str, *, expected_version: int, **fields) -> dict[str, Any]:
        payload = {"expectedVersion": expected_version}
        mapping = {
            "status": "status",
            "content": "content",
            "fact_type": "factType",
            "verification_plan": "verificationPlan",
            "confidence": "confidence",
            "evidence_ids": "evidenceIds",
            "finding_ids": "findingIds",
            "token_spent": "tokenSpent",
            "elapsed_ms": "elapsedMs",
            "attempts": "attempts",
        }
        for k, v in fields.items():
            if k not in mapping:
                raise ValueError(f"patch 不支持字段: {k}")
            if v is not None:
                payload[mapping[k]] = v
        return await self._call(
            "PATCH",
            f"/api/internal/attack-state/{self.task_id}/{node_id}",
            json=payload,
        )

    async def claim(self, node_id: str) -> ClaimResult:
        data = await self._call(
            "POST", f"/api/internal/attack-state/{self.task_id}/{node_id}/claim"
        )
        if data is None:
            raise PersisterError("claim 返回空")
        return ClaimResult(
            claimed=bool(data.get("claimed")),
            node=data.get("state"),
            reason=data.get("reason"),
        )

    async def next_claimable(self) -> Optional[dict[str, Any]]:
        return await self._call(
            "GET", f"/api/internal/attack-state/{self.task_id}/next-claimable"
        )

    async def sync_dag(self, dag: Dag) -> list[str]:
        created: list[str] = []
        for node in dag._nodes.values():  # noqa: SLF001
            existed = await self.get(node.node_id)
            if existed is None:
                await self.create_node(node)
                created.append(node.node_id)
        return created

    async def load_into(self, dag: Dag) -> int:
        rows = await self.list()
        staged: list[Node] = []
        for r in rows:
            staged.append(
                Node(
                    node_id=r["nodeId"],
                    node_type=r["nodeType"],
                    parent_ids=[],
                    status=r.get("status") or "pending",
                    attempts=int(r.get("attempts") or 0),
                    max_attempts=int(r.get("maxAttempts") or 20),
                    content=r.get("content") or "",
                    version=int(r.get("version") or 0),
                )
            )
        written = 0
        for n in staged:
            if n.node_id in dag._nodes:  # noqa: SLF001
                continue
            dag._nodes[n.node_id] = n  # noqa: SLF001
            dag._children.setdefault(n.node_id, set())  # noqa: SLF001
            written += 1
        for r in rows:
            nid = r["nodeId"]
            for pid in (r.get("parentIds") or []):
                if pid in dag._nodes:  # noqa: SLF001
                    dag._nodes[nid].parent_ids.append(pid)  # noqa: SLF001
                    dag._children.setdefault(pid, set()).add(nid)  # noqa: SLF001
        return written