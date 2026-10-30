"""
Sentinel-X AI Platform V4

统一缓存层。

支持:

- Redis Backend
- Local Memory Fallback
- TTL
- Async API

AI分析服务禁止直接操作Redis。
"""

import time
import json
import asyncio
import logging
from typing import Any


logger = logging.getLogger(__name__)



try:

    import redis.asyncio as redis


except Exception:

    redis = None



from app.config import settings




class LocalTTLCache:


    """
    进程内降级缓存。
    """


    def __init__(self):

        self.store = {}

        self.lock = asyncio.Lock()



    async def get(
            self,
            key: str
    ):


        async with self.lock:


            item = self.store.get(
                key
            )


            if not item:

                return None



            value, expire = item



            if expire < time.time():

                del self.store[key]

                return None



            return value



    async def set(
            self,
            key: str,
            value: Any,
            ttl: int
    ):


        async with self.lock:


            self.store[key] = (

                value,

                time.time()
                +
                ttl

            )

            # 进程内缓存必须有界：旧实现只写不删，实测 999/1000 长期驻留
            if len(self.store) > 2000:
                now = time.time()
                for k in [k for k, (_v, exp) in self.store.items() if exp < now]:
                    self.store.pop(k, None)
                overflow = len(self.store) - 2000
                if overflow > 0:
                    for k, _ in sorted(self.store.items(), key=lambda kv: kv[1][1])[:overflow]:
                        self.store.pop(k, None)



    async def delete(
            self,
            key: str
    ):


        async with self.lock:


            self.store.pop(
                key,
                None
            )



    async def clear(self):


        async with self.lock:

            self.store.clear()





class CacheManager:



    def __init__(self):


        self.redis = None

        self.local = LocalTTLCache()

        self.enabled = False



    async def init(self):


        """
        初始化Redis。

        失败不影响服务。
        """


        url = getattr(

            settings,

            "redis_url",

            None

        )


        if not url:


            logger.warning(

                "Redis disabled, using local cache"

            )

            return



        if redis is None:


            logger.warning(

                "redis package missing"

            )

            return



        try:


            self.redis = redis.from_url(

                url,

                encoding="utf-8",

                decode_responses=True

            )


            await self.redis.ping()



            self.enabled = True



            logger.info(

                "Redis cache ready"

            )



        except Exception:


            logger.warning(

                "Redis unavailable, fallback local cache"

            )


            self.redis = None

            self.enabled = False





    async def get(
            self,
            key: str
    ):


        if self.enabled:


            try:


                value = await self.redis.get(
                    key
                )


                if value is None:

                    return None



                return json.loads(
                    value
                )


            except Exception:


                logger.warning(

                    "Redis get failed"

                )



        return await self.local.get(
            key
        )




    async def set(
            self,
            key: str,
            value: Any,
            ttl: int = 3600
    ):


        if self.enabled:


            try:


                await self.redis.set(

                    key,

                    json.dumps(

                        value,

                        ensure_ascii=False

                    ),

                    ex=ttl

                )


                return



            except Exception:


                logger.warning(

                    "Redis set failed"

                )



        await self.local.set(

            key,

            value,

            ttl

        )





    async def delete(
            self,
            key: str
    ):


        if self.enabled:


            try:


                await self.redis.delete(
                    key
                )


            except Exception:

                pass



        await self.local.delete(
            key
        )




    async def close(self):


        if self.redis:


            try:


                await self.redis.close()


            except Exception:


                pass



        await self.local.clear()





cache = CacheManager()




async def init_cache():

    await cache.init()




async def close_cache():

    await cache.close()




async def cache_get(
        key: str
):

    return await cache.get(
        key
    )




async def cache_set(
        key: str,
        value: Any,
        ttl: int = 3600
):

    await cache.set(

        key,

        value,

        ttl

    )




async def cache_delete(
        key: str
):

    await cache.delete(
        key
    )

# =====================================================
# Compatibility Layer
# V3 tests compatibility
# =====================================================

TTLCache = LocalTTLCache