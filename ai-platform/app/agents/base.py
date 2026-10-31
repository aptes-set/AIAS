"""四 Agent 共用基类（6.0 阶段 0 · 0.4）"""
from __future__ import annotations

import json
import logging
from abc import ABC, abstractmethod
from typing import Any

from app.agents.finding_persister import FindingPersister
from app.agents.persister import DagPersister
from app.security.redact import redact_text

logger = logging.getLogger(__name__)


class AgentError(RuntimeError):
    pass


class BaseAgent(ABC):
    def __init__(
        self,
        *,
        task_id: int,
        user_id: int,
        dag: DagPersister,
        finding: FindingPersister,
        llm: Any = None,
        execute_tool_fn: Any = None,
        max_llm_retries: int = 2,
        event_bus: Any = None,
    ) -> None:
        self.task_id = task_id
        self.user_id = user_id
        self.dag = dag
        self.finding = finding
        self.event_bus = event_bus
        if llm is None:
            from app.llm import llm as _llm
            llm = _llm
        self.llm = llm
        if execute_tool_fn is None:
            from app.agent.executor import execute_tool
            execute_tool_fn = execute_tool
        self.execute_tool_fn = execute_tool_fn
        self.max_llm_retries = max_llm_retries
        self._llm_calls: int = 0

    def _emit(self, event: dict) -> None:
        if self.event_bus is None:
            return
        try:
            self.event_bus.emit(event)
        except Exception:  # noqa: BLE001
            logger.debug("event emit failed", exc_info=True)

    async def ask_json(self, prompt: str) -> dict:
        prompt = redact_text(prompt or "")
        last = None
        for attempt in range(self.max_llm_retries + 1):
            self._llm_calls += 1
            try:
                raw = await self.llm.chat_json(
                    "You are a security testing AI assistant. Always respond with valid JSON only, no markdown fences, no explanation.",
                    prompt,
                )
                if isinstance(raw, dict):
                    return raw
                if isinstance(raw, str):
                    return json.loads(raw)
                raise AgentError(f"LLM 返回非 dict: {type(raw)}")
            except Exception as e:
                last = e
                logger.warning("%s LLM 第 %d 次失败: %s", type(self).__name__, attempt + 1, e)
        raise AgentError(f"{type(self).__name__} LLM 连续失败: {last}")

    async def _create_node(
        self,
        node_id: str,
        node_type: str,
        *,
        content: str,
        parent_ids: list[str] | None = None,
        fact_type: str | None = None,
        source: str | None = None,
        max_attempts: int | None = None,
    ) -> dict:
        payload = {
            "nodeType": node_type,
            "nodeId": node_id,
            "parentIds": parent_ids or [],
            "content": content,
        }
        if fact_type:
            payload["factType"] = fact_type
        if source:
            payload["source"] = source
        if max_attempts:
            payload["maxAttempts"] = max_attempts
        return await self.dag._call(  # noqa: SLF001
            "POST", f"/api/internal/attack-state/{self.task_id}", json=payload
        )

    @abstractmethod
    async def run(self, *args, **kwargs) -> Any:
        ...