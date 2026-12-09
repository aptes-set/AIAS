"""
Redis 租约锁工厂（6.0 阶段 0 · 0.5）

从 REDIS_URL 环境变量构造 RedisLeaseBackend，统一所有入口。
"""
from __future__ import annotations

import os
from typing import Optional

from redis.asyncio import Redis

from app.agents.tool_lock import LeaseBackend, RedisLeaseBackend

DEFAULT_PREFIX = "lock:"


def make_redis_client(url: Optional[str] = None) -> Redis:
    url = url or os.getenv("REDIS_URL")
    if not url:
        raise ValueError("REDIS_URL 未配置")
    return Redis.from_url(url, decode_responses=False)


def make_lease_backend(
    url: Optional[str] = None,
    *,
    prefix: str = DEFAULT_PREFIX,
    client: Optional[Redis] = None,
) -> LeaseBackend:
    c = client if client is not None else make_redis_client(url)
    return RedisLeaseBackend(c, prefix=prefix)