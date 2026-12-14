"""A9-02：per-task live activity broadcaster（ARTEX ``server/broadcast.go`` 对照）。

ARTEX 的 ``Broadcaster`` 是任务级 pub/sub：engine 在 append activity 的同一点
``Publish``，SSE handler 按 task ``Subscribe``；存储与直播流共享同一个事件源，不会
出现"库里有一条、前端没收到"或反过来的分叉。

AIAS 之前没有这层：HTTP 只能轮询任务事件。本模块补三个硬约束：

1. **非阻塞发布**：订阅者队列满时丢新事件并计数（``dropped``），绝不阻塞推理/控制
   路径；客户端重连后用游标从持久层补缺口（与 ARTEX 相同语义）。
2. **订阅生命周期**：``Subscription.close()``/``unsubscribe`` 幂等；重复关闭不会
   影响其它订阅者；任务级订阅集合清空后从 map 删除，避免长期运行内存泄漏。
3. **可注入、默认进程内**：``Broadcaster(maxsize=...)`` 的容量可配；``get_broadcaster()``
   供 task_orchestrator 发事件、runtime SSE 路由收事件；测试可整例替换。

本模块只做线程安全的进程内队列（``queue.Queue``），不依赖 asyncio 事件循环，所以
同步 worker 与控制路由都能 publish；SSE 侧用短间隔轮询 ``get_nowait`` 防止阻塞事件
循环（20-50ms 量级延迟）。
"""
from __future__ import annotations

import logging
import queue
import threading
from typing import Any

logger = logging.getLogger(__name__)

DEFAULT_MAXSIZE = 256
DEFAULT_SSE_POLL_SEC = 0.2
DEFAULT_SSE_HEARTBEAT_SEC = 15.0


class Subscription:
    """一个任务事件订阅句柄；关闭后不再接收新事件。"""

    def __init__(self, broadcaster: "Broadcaster", task_id: str, maxsize: int) -> None:
        self._broadcaster = broadcaster
        self.task_id = str(task_id)
        self._queue: queue.Queue = queue.Queue(maxsize=max(1, int(maxsize)))
        self.closed = False
        self.dropped = 0

    def get_nowait(self) -> Any:
        """取一条事件；没有事件抛 ``queue.Empty``（SSE 路由用）。"""
        return self._queue.get_nowait()

    def qsize(self) -> int:
        return self._queue.qsize()

    def close(self) -> None:
        """幂等关闭并从 broadcaster 注销。"""
        if self.closed:
            return
        self.closed = True
        self._broadcaster.unsubscribe(self)

    def __enter__(self) -> "Subscription":
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.close()

    def __repr__(self) -> str:  # pragma: no cover - 调试展示
        return f"Subscription(task_id={self.task_id!r}, qsize={self.qsize()}, closed={self.closed})"


class Broadcaster:
    """任务级发布/订阅；无订阅者时发布是 no-op（不记 dropped）。"""

    def __init__(self, maxsize: int = DEFAULT_MAXSIZE) -> None:
        self.maxsize = max(1, int(maxsize))
        self._lock = threading.RLock()
        self._subs: dict[str, set[Subscription]] = {}
        self.published = 0
        self.dropped = 0
        self._dropped_by_task: dict[str, int] = {}

    # ------------------------------------------------------------ 订阅
    def subscribe(self, task_id: str, maxsize: int | None = None) -> Subscription:
        key = str(task_id or "").strip()
        if not key:
            raise ValueError("task_id must be non-empty")
        capacity = self.maxsize if maxsize is None else max(1, int(maxsize))
        sub = Subscription(self, key, capacity)
        with self._lock:
            self._subs.setdefault(key, set()).add(sub)
        return sub

    def unsubscribe(self, subscription: Subscription) -> bool:
        if not isinstance(subscription, Subscription):
            return False
        with self._lock:
            bucket = self._subs.get(subscription.task_id)
            if not bucket or subscription not in bucket:
                return False
            bucket.discard(subscription)
            if not bucket:
                self._subs.pop(subscription.task_id, None)
            return True

    # ------------------------------------------------------------ 发布
    def publish(self, task_id: str, event: Any) -> int:
        """非阻塞广播；返回实际送达的订阅者数。满了的订阅者丢事件并计数。"""
        key = str(task_id or "").strip()
        if not key:
            return 0
        with self._lock:
            subs = list(self._subs.get(key, ()))
        if not subs:
            return 0
        delivered = 0
        for sub in subs:
            if sub.closed:
                continue
            try:
                sub._queue.put_nowait(event)
                delivered += 1
            except queue.Full:
                sub.dropped += 1
                with self._lock:
                    self.dropped += 1
                    self._dropped_by_task[key] = self._dropped_by_task.get(key, 0) + 1
        with self._lock:
            self.published += delivered
        return delivered

    # ------------------------------------------------------------ 观测
    def subscriber_count(self, task_id: str | None = None) -> int:
        with self._lock:
            if task_id is not None:
                return len(self._subs.get(str(task_id), ()))
            return sum(len(v) for v in self._subs.values())

    def stats(self) -> dict[str, Any]:
        with self._lock:
            per_task = {key: len(subs) for key, subs in self._subs.items() if subs}
            return {
                "tasks": per_task,
                "subscribers": sum(per_task.values()),
                "published": self.published,
                "dropped": self.dropped,
                "dropped_by_task": dict(self._dropped_by_task),
                "maxsize": self.maxsize,
            }

    def reset(self) -> None:
        """断开全部订阅并清零计数（测试/进程停机用）。"""
        with self._lock:
            subs = [sub for bucket in self._subs.values() for sub in bucket]
            self._subs.clear()
            self.published = 0
            self.dropped = 0
            self._dropped_by_task.clear()
        for sub in subs:
            sub.closed = True


# ---------------------------------------------------------------- 单例
_LOCK = threading.RLock()
_DEFAULT: Broadcaster | None = None


def get_broadcaster() -> Broadcaster:
    global _DEFAULT
    with _LOCK:
        if _DEFAULT is None:
            _DEFAULT = Broadcaster()
        return _DEFAULT


def set_broadcaster(broadcaster: Broadcaster | None) -> Broadcaster | None:
    global _DEFAULT
    with _LOCK:
        old = _DEFAULT
        _DEFAULT = broadcaster
        return old


def reset_broadcaster() -> None:
    global _DEFAULT
    with _LOCK:
        _DEFAULT = None


__all__ = [
    "Broadcaster", "DEFAULT_MAXSIZE", "DEFAULT_SSE_HEARTBEAT_SEC", "DEFAULT_SSE_POLL_SEC",
    "Subscription", "get_broadcaster", "reset_broadcaster", "set_broadcaster",
]
