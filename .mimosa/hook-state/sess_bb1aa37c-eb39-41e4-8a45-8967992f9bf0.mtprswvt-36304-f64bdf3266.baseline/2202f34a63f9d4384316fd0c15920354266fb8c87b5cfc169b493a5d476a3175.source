"""TTL 结果缓存：Redis 后端 + 进程内降级实现。

- 配置 REDIS_URL 且连接成功时使用 Redis（跨进程/跨实例共享）；
- 否则降级为进程内字典缓存（仅本进程有效，测试与单机开发使用）。
- 所有方法异步化：Redis 走 redis.asyncio，内存实现无 IO。
"""
from __future__ import annotations

import json
import logging
import time

from app.config import settings
from app.metrics import cache_op

logger = logging.getLogger(__name__)


class TTLCache:
    def __init__(self) -> None:
        self._redis = None
        self._memory: dict[str, tuple[float, str]] = {}
        if settings.redis_url:
            try:
                import redis.asyncio as aioredis

                # 短超时：Redis 故障时快速失败并降级内存缓存，不拖慢主流程
                self._redis = aioredis.from_url(
                    settings.redis_url,
                    decode_responses=True,
                    socket_connect_timeout=2,
                    socket_timeout=2,
                )
                logger.info("缓存后端：Redis（%s）", settings.redis_url.split("@")[-1])
            except Exception as exc:
                logger.warning("Redis 初始化失败，降级进程内缓存：%s", exc)
                self._redis = None
        else:
            logger.info("缓存后端：进程内 TTL 缓存（未配置 REDIS_URL）")

    @property
    def backend(self) -> str:
        return "redis" if self._redis is not None else "memory"

    async def get(self, key: str) -> dict | None:
        try:
            if self._redis is not None:
                raw = await self._redis.get(key)
                value = json.loads(raw) if raw else None
                cache_op("hit" if value is not None else "miss")
                return value
            entry = self._memory.get(key)
            if entry and entry[0] > time.monotonic():
                cache_op("hit")
                return json.loads(entry[1])
            if entry:
                self._memory.pop(key, None)
            cache_op("miss")
        except Exception as exc:
            # 缓存故障不影响主流程：视为未命中
            logger.warning("缓存读取失败（key=%s）：%s", key, exc)
            cache_op("miss")
        return None

    async def set(self, key: str, value: dict, ttl: int | None = None) -> None:
        ttl = ttl or settings.cache_ttl_seconds
        try:
            if self._redis is not None:
                await self._redis.set(key, json.dumps(value, ensure_ascii=False), ex=ttl)
            else:
                # 容量保护：超过 1000 条时清空过期项，仍超限则整表清空
                if len(self._memory) >= 1000:
                    now = time.monotonic()
                    self._memory = {k: v for k, v in self._memory.items() if v[0] > now}
                    if len(self._memory) >= 1000:
                        self._memory.clear()
                self._memory[key] = (time.monotonic() + ttl, json.dumps(value, ensure_ascii=False))
        except Exception as exc:
            logger.warning("缓存写入失败（key=%s）：%s", key, exc)


# 进程级缓存单例
cache = TTLCache()
