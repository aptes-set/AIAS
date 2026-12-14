"""A7-01：LLM 重试策略与观测（退避/状态白名单/Retry-After/统计）。

``runtime_settings.llm_retry_policy`` 早已持久化 max_retries/backoff_base/backoff_cap/
retry_statuses，但 ``LLMClient._completion`` 之前只用 ``2 ** attempt`` 固定退避，也没有
统计。本模块把策略读出来并集中计算：

* ``delay_for(attempt, status, retry_after)``：指数退避（默认 base=2 → 1,2,4…），封顶
  ``backoff_cap``；HTTP 响应带合法 ``Retry-After`` 时优先按它等待；
* ``is_retryable(status)``：状态码是否在配置白名单（网络异常由调用方按 httpx 异常处理）；
* ``record_retry(...)`` / ``retry_stats()``：进程级统计（重试次数、耗尽次数、按状态计数、
  累计等待毫秒、Retry-After 命中次数）；
* ``retry_after_seconds(exc)``：从 HTTPStatusError 的响应头解析 Retry-After（秒）。

边界：策略只负责延迟与观测，不改变哪些异常该重试的既有分支；统计是进程级内存计数，
重启归零；Retry-After 只解析数字秒，不解析 HTTP-date。
"""
from __future__ import annotations

import threading
import time
from typing import Any, Mapping

from app.runtime.runtime_settings import get_runtime_settings


class RetryStats:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.reset()

    def reset(self) -> None:
        with self._lock:
            self.retries = 0
            self.exhausted = 0
            self.delay_ms_total = 0.0
            self.retry_after_hits = 0
            self.by_status: dict[str, int] = {}

    def record(self, *, status: int | None = None, delay: float = 0.0,
               retry_after: bool = False, exhausted: bool = False) -> None:
        with self._lock:
            if exhausted:
                self.exhausted += 1
            else:
                self.retries += 1
            self.delay_ms_total += max(0.0, float(delay or 0.0)) * 1000.0
            if retry_after:
                self.retry_after_hits += 1
            if status is not None:
                key = str(int(status))
                self.by_status[key] = int(self.by_status.get(key, 0)) + 1

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "retries": int(self.retries),
                "exhausted": int(self.exhausted),
                "retry_after_hits": int(self.retry_after_hits),
                "delay_ms_total": round(float(self.delay_ms_total), 2),
                "by_status": dict(sorted(self.by_status.items())),
            }


_STATS = RetryStats()


def retry_stats() -> dict[str, Any]:
    return _STATS.snapshot()


def reset_retry_stats() -> None:
    _STATS.reset()


def record_retry(*, status: int | None = None, delay: float = 0.0,
                 retry_after: bool = False, exhausted: bool = False) -> None:
    _STATS.record(status=status, delay=delay, retry_after=retry_after,
                  exhausted=exhausted)


class RetryPolicy:
    def __init__(self, policy: Mapping[str, Any] | None = None) -> None:
        data = dict(policy or {})
        raw_max = data.get("max_retries")
        self.max_retries_override: int | None = (
            None if raw_max is None else max(0, int(raw_max)))
        self.backoff_base = max(0.0, float(data.get("backoff_base", 2.0)))
        self.backoff_cap = max(self.backoff_base, float(data.get("backoff_cap", 300.0)))
        raw_statuses = data.get("retry_statuses") or []
        self.retry_statuses: frozenset[int] = frozenset(
            int(item) for item in raw_statuses)

    def max_retries(self, fallback: int) -> int:
        if self.max_retries_override is None:
            return max(1, int(fallback))
        return max(0, int(self.max_retries_override))

    def is_retryable(self, status: int | None) -> bool:
        return status is not None and int(status) in self.retry_statuses

    def delay_for(self, attempt: int, *, status: int | None = None,
                  retry_after: float | None = None) -> float:
        if retry_after is not None:
            try:
                wait = float(retry_after)
            except (TypeError, ValueError):
                wait = -1.0
            if wait >= 0:
                return min(self.backoff_cap, wait)
        if self.backoff_base <= 0:
            return 0.0
        base = max(1.0, self.backoff_base)
        return min(self.backoff_cap, base ** max(0, int(attempt)))

    def describe(self) -> dict[str, Any]:
        return {
            "max_retries": self.max_retries_override,
            "backoff_base": self.backoff_base,
            "backoff_cap": self.backoff_cap,
            "retry_statuses": sorted(self.retry_statuses),
            "stats": retry_stats(),
        }


def retry_after_seconds(exc: BaseException | None) -> float | None:
    """从 HTTPStatusError 的 Retry-After 头解析秒数；无/非法返回 None。"""
    if exc is None:
        return None
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None)
    if headers is None:
        return None
    try:
        raw = headers.get("retry-after") or headers.get("Retry-After")
    except Exception:  # noqa: BLE001
        return None
    if raw is None:
        return None
    try:
        value = float(str(raw).strip())
    except (TypeError, ValueError):
        return None
    return max(0.0, value)


def get_retry_policy() -> RetryPolicy:
    """按当前 runtime settings 构造策略（读时生效，管理面改完下一轮使用）。"""
    try:
        policy = get_runtime_settings().retry_policy()
    except Exception:  # noqa: BLE001 - 设置不可用时用默认值
        policy = {}
    return RetryPolicy(policy)


__all__ = [
    "RetryPolicy", "RetryStats", "get_retry_policy", "record_retry",
    "reset_retry_stats", "retry_after_seconds", "retry_stats",
]
