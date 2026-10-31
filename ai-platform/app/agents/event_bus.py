"""
Agent 事件总线（6.0 阶段 0 · 0.8）

用途：让 FindingPersister / DagPersister 等组件在不直接依赖 task_registry 的
前提下，把事件（如 finding_created）抛出来。具体实现由调用方注入：

  - NoOpEventBus：默认，什么都不做（单测安全）
  - CallbackEventBus：包一层 callable，适合测试、简单推送
  - RegistryEventBus：写入 TaskRegistry.events，接旧 planner 的 SSE 链路

emit 是**同步**的。若目标端需要异步 IO（如 Redis publish），由实现内部
asyncio.create_task 自行处理，避免污染 persister 的 await 链。
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Optional

from app.security.redact import redact_obj

logger = logging.getLogger(__name__)


class EventBus:
    def emit(self, event: dict[str, Any]) -> None:
        raise NotImplementedError


class NoOpEventBus(EventBus):
    def emit(self, event: dict[str, Any]) -> None:
        return


class CallbackEventBus(EventBus):
    def __init__(self, fn: Callable[[dict[str, Any]], None]) -> None:
        self._fn = fn

    def emit(self, event: dict[str, Any]) -> None:
        try:
            self._fn(redact_obj(event))
        except Exception:
            logger.exception("CallbackEventBus.emit 失败")


class RegistryEventBus(EventBus):
    """
    写入 TaskRegistry.events（接旧 planner 的 SSE 链路）。
    task_id 是 registry 的 uuid 字符串，不是 scan_task.id。
    """
    def __init__(self, registry: Any, task_id: str) -> None:
        self._registry = registry
        self._task_id = task_id

    def emit(self, event: dict[str, Any]) -> None:
        try:
            self._registry.append_event(self._task_id, redact_obj(event))
        except Exception:
            logger.exception("RegistryEventBus.emit 失败")


_DEFAULT: EventBus = NoOpEventBus()


def get_default_event_bus() -> EventBus:
    return _DEFAULT