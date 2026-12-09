"""0.14 令牌桶限流单测（7 例）"""
from __future__ import annotations

import asyncio
import time

import pytest

from app.services.rate_limiter import (
    RateLimitTimeout,
    TokenBucket,
    get_llm_bucket,
    reset_llm_bucket,
)


def _make_clock(start=0.0, step=0.0):
    val = [start]
    def clock():
        if step:
            val[0] += step
        return val[0]
    return clock, val


def _make_sleep():
    """假的 sleep：立即推进时间（配合假 clock）"""
    logs: list[float] = []
    async def _sleep(d):
        logs.append(d)
        await asyncio.sleep(0)
    return _sleep, logs


@pytest.mark.asyncio
async def test_burst_allows_instant():
    b = TokenBucket(rate_per_minute=60, burst=5)
    for _ in range(5):
        await b.acquire(timeout=0.1)


@pytest.mark.asyncio
async def test_over_burst_blocks():
    """超出 burst 后必须等待"""
    clock, val = _make_clock()
    b = TokenBucket(rate_per_minute=60, burst=2, clock=clock)
    b._sleep = _make_sleep()[0]
    await b.acquire(0.01)
    await b.acquire(0.01)
    with pytest.raises(RateLimitTimeout):
        await b.acquire(timeout=0.01)


@pytest.mark.asyncio
async def test_refill_recovers():
    clock, val = _make_clock()
    b = TokenBucket(rate_per_minute=60, burst=1, clock=clock)
    await b.acquire(0.1)
    val[0] += 1.0  # 过去 1 秒 → 应补 1 个
    await b.acquire(0.1)


@pytest.mark.asyncio
async def test_zero_rate_disables():
    b = TokenBucket(rate_per_minute=0, burst=1)
    for _ in range(100):
        await b.acquire(timeout=0)


@pytest.mark.asyncio
async def test_timeout_raises_rate_limit_timeout():
    clock, _ = _make_clock()
    b = TokenBucket(rate_per_minute=1, burst=1, clock=clock)
    b._sleep = _make_sleep()[0]
    await b.acquire(0.01)
    with pytest.raises(RateLimitTimeout):
        await b.acquire(timeout=0.01)


@pytest.mark.asyncio
async def test_concurrent_serializes():
    """20 个并发，burst=5，rate=6000/min（interval=10ms）→ 全部过但要等"""
    b = TokenBucket(rate_per_minute=6000, burst=5)
    async def one():
        await b.acquire(timeout=5.0)
    await asyncio.gather(*[one() for _ in range(20)])


@pytest.mark.asyncio
async def test_singleton_reused():
    reset_llm_bucket()
    a = get_llm_bucket()
    b = get_llm_bucket()
    assert a is b
    reset_llm_bucket()