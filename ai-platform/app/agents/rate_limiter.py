"""
LLM 速率限流器（6.0 阶段 0 · 0.14）

令牌桶实现，管控 LLM API 的 RPM（requests per minute）。
与 concurrency.py 的 ConcurrencyLimiter 正交：
  - ConcurrencyLimiter 管「同时几个在跑」
  - TokenBucket 管「每分钟发几个请求」
两者都要过才能调 LLM。

单机单进程部署下，进程内令牌桶即为全局（多进程时需要上 Redis，6.1 再做）。
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Optional

from app.config import settings

logger = logging.getLogger(__name__)


class RateLimitTimeout(Exception):
    """等待令牌超时"""


class TokenBucket:
    """
    异步令牌桶：容量 burst，每 interval 秒补充 1 个，最多补到 burst。
    rate <= 0 表示禁用（永远放行）。
    """

    def __init__(
        self,
        rate_per_minute: int,
        burst: int,
        *,
        clock=None,
        sleep=None,
    ) -> None:
        self.rate_per_minute = max(0, int(rate_per_minute))
        self.burst = max(1, int(burst))
        self._tokens = float(self.burst)
        self._last_refill = (clock or time.monotonic)()
        self._clock = clock or time.monotonic
        self._sleep = sleep or asyncio.sleep
        self._lock = asyncio.Lock()
        self._interval = 60.0 / self.rate_per_minute if self.rate_per_minute > 0 else 0.0

    def _refill(self) -> None:
        if self.rate_per_minute <= 0:
            return
        now = self._clock()
        elapsed = now - self._last_refill
        if elapsed <= 0:
            return
        added = elapsed / self._interval
        if added > 0:
            self._tokens = min(float(self.burst), self._tokens + added)
            self._last_refill = now

    async def acquire(self, timeout: float = 30.0) -> None:
        if self.rate_per_minute <= 0:
            return

        deadline = self._clock() + timeout
        while True:
            async with self._lock:
                self._refill()
                if self._tokens >= 1.0:
                    self._tokens -= 1.0
                    return
                missing = 1.0 - self._tokens
                wait_s = missing * self._interval

            now = self._clock()
            if now + wait_s > deadline:
                raise RateLimitTimeout(
                    f"限流等待超时（rate={self.rate_per_minute}/min, burst={self.burst}）"
                )
            await self._sleep(min(wait_s, 0.1))


_llm_bucket: Optional[TokenBucket] = None


def get_llm_bucket() -> TokenBucket:
    global _llm_bucket
    if _llm_bucket is None:
        _llm_bucket = TokenBucket(
            rate_per_minute=int(getattr(settings, "llm_rpm", 60)),
            burst=int(getattr(settings, "llm_burst", 10)),
        )
    return _llm_bucket


def reset_llm_bucket(bucket: Optional[TokenBucket] = None) -> None:
    """测试用：重置或替换全局桶"""
    global _llm_bucket
    _llm_bucket = bucket