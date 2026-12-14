"""A1-08：探索图进程级注册表（rerun / asset-refs 的取图入口）。

AIAS 的 ``ExplorationGraph`` 原先只存在 ``ReasoningRuntime._exploration_graphs`` 里，
HTTP 侧拿不到，因此 ARTEX 的 ``rerunIntent/rerunBlocked``（把 blocked/abandoned 意图
重新放回 queued）与 ``taskAssetRefs``（资产 → intents/facts/findings）无法实现。

这里提供一个**只做定位**的进程级 registry：

* ``ReasoningRuntime._graph_for`` 建图/取图时 ``register_graph(task_id, graph)``；
* HTTP 侧的 rerun/asset-refs 只通过 ``get_graph(task_id)`` 取同一实例（不新建第二张图）；
* ``unregister_graph`` / ``reset_graph_registry`` 供任务删除/进程回收/测试注入使用。

线程安全（RLock）；强引用图对象，避免与 ``_exploration_graphs`` 生命周期脱节。
本模块不 import exploration，避免循环依赖。
"""
from __future__ import annotations

import threading
from typing import Any


class GraphRegistry:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._graphs: dict[str, Any] = {}

    def register(self, task_id: str, graph: Any, *, replace: bool = True) -> Any | None:
        key = str(task_id or "").strip()
        if not key:
            raise ValueError("task_id must be non-empty")
        if graph is None:
            raise ValueError("graph must not be None")
        with self._lock:
            previous = self._graphs.get(key)
            if previous is not None and not replace:
                return previous
            self._graphs[key] = graph
            return previous

    def get(self, task_id: str) -> Any | None:
        with self._lock:
            return self._graphs.get(str(task_id or "").strip())

    def has(self, task_id: str) -> bool:
        with self._lock:
            return str(task_id or "").strip() in self._graphs

    def unregister(self, task_id: str) -> bool:
        with self._lock:
            return self._graphs.pop(str(task_id or "").strip(), None) is not None

    def task_ids(self) -> list[str]:
        with self._lock:
            return sorted(self._graphs)

    def reset(self) -> None:
        with self._lock:
            self._graphs.clear()


_LOCK = threading.RLock()
_DEFAULT: GraphRegistry | None = None


def get_graph_registry() -> GraphRegistry:
    global _DEFAULT
    with _LOCK:
        if _DEFAULT is None:
            _DEFAULT = GraphRegistry()
        return _DEFAULT


def set_graph_registry(registry: GraphRegistry | None) -> GraphRegistry | None:
    global _DEFAULT
    with _LOCK:
        old = _DEFAULT
        _DEFAULT = registry
        return old


def register_graph(task_id: str, graph: Any, *, replace: bool = True) -> Any | None:
    return get_graph_registry().register(task_id, graph, replace=replace)


def get_graph(task_id: str) -> Any | None:
    return get_graph_registry().get(task_id)


def has_graph(task_id: str) -> bool:
    return get_graph_registry().has(task_id)


def unregister_graph(task_id: str) -> bool:
    return get_graph_registry().unregister(task_id)


def registered_task_ids() -> list[str]:
    return get_graph_registry().task_ids()


def reset_graph_registry() -> None:
    """丢弃当前单例（下一次访问重建）；测试/停机用。"""
    global _DEFAULT
    with _LOCK:
        _DEFAULT = None


__all__ = [
    "GraphRegistry", "get_graph", "get_graph_registry", "has_graph", "register_graph",
    "registered_task_ids", "reset_graph_registry", "set_graph_registry", "unregister_graph",
]
