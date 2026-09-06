import json
from typing import Any, Dict, Optional

import redis.asyncio as aioredis

from config import Config
from utils.logger import get_logger

logger = get_logger(__name__)


class DBManager:
    """
    数据管理类：基于 redis.asyncio 实现幂等去重和短期结果缓存。
    所有方法均为协程，通过异步连接池复用连接，不阻塞事件循环。
    """

    def __init__(self, config: Config):
        """
        :param config: 全局配置对象
        """
        self.config = config
        self.redis_pool = None
        self._client: Optional[aioredis.Redis] = None
        self._init_redis_pool()

    def _init_redis_pool(self) -> None:
        """初始化 Redis 异步连接池（连接延迟建立，首次命令时才真正连网）"""
        try:
            self.redis_pool = aioredis.ConnectionPool(
                host=self.config.redis_host,
                port=self.config.redis_port,
                db=self.config.redis_db,
                password=self.config.redis_password or None,
                decode_responses=True,
                max_connections=10,
                socket_timeout=3,
                socket_connect_timeout=3,
            )
            self._client = aioredis.Redis(connection_pool=self.redis_pool)
            logger.info("Redis 异步连接池已初始化")
        except Exception as e:
            logger.error(f"Redis 连接池初始化失败，将使用内存降级方案: {e}")
            self.redis_pool = None
            self._client = None

    async def ping(self) -> bool:
        """探测 Redis 连通性"""
        if self._client is None:
            return False
        try:
            await self._client.ping()
            return True
        except Exception as e:
            logger.error(f"Redis 连接失败，将使用内存降级方案: {e}")
            return False

    async def close(self) -> None:
        """关闭连接池"""
        if self._client is not None:
            try:
                await self._client.aclose()
            except Exception:
                pass
            self._client = None
        if self.redis_pool is not None:
            try:
                await self.redis_pool.disconnect()
            except Exception:
                pass
            self.redis_pool = None

    async def is_processed(self, task_id: str) -> bool:
        """
        判断任务是否已经处理过（幂等去重）。
        :param task_id: 任务唯一标识
        :return: True 表示已处理过，False 表示未处理
        """
        if self._client is None:
            # Redis 不可用时，降级为不重复检测，直接返回 False
            return False
        try:
            key = f"processed:{task_id}"
            return await self._client.exists(key) == 1
        except Exception as e:
            logger.error(f"检查幂等状态失败: {e}")
            return False

    async def mark_processed(self, task_id: str, ttl: Optional[int] = None) -> bool:
        """
        标记任务为已处理，并设置过期时间。
        :param task_id: 任务唯一标识
        :param ttl: 过期时间（秒），默认使用配置中的 idempotent_ttl
        :return: 是否标记成功
        """
        if self._client is None:
            return False
        try:
            key = f"processed:{task_id}"
            ttl = ttl if ttl is not None else self.config.idempotent_ttl
            await self._client.set(key, "1", ex=ttl)
            return True
        except Exception as e:
            logger.error(f"标记幂等状态失败: {e}")
            return False

    async def cache_result(self, task_id: str, result: Dict[str, Any], ttl: Optional[int] = None) -> bool:
        """
        缓存扫描结果，供后续查询。
        :param task_id: 任务唯一标识
        :param result: 结果字典
        :param ttl: 过期时间（秒），默认使用配置中的 idempotent_ttl
        :return: 是否缓存成功
        """
        if self._client is None:
            return False
        try:
            key = f"result:{task_id}"
            ttl = ttl if ttl is not None else self.config.idempotent_ttl
            await self._client.set(key, json.dumps(result, ensure_ascii=False), ex=ttl)
            return True
        except Exception as e:
            logger.error(f"缓存结果失败: {e}")
            return False

    async def get_cached_result(self, task_id: str) -> Optional[Dict[str, Any]]:
        """
        获取缓存的结果。
        :param task_id: 任务唯一标识
        :return: 结果字典，如果不存在或失败返回 None
        """
        if self._client is None:
            return None
        try:
            key = f"result:{task_id}"
            data = await self._client.get(key)
            if data:
                return json.loads(data)
            return None
        except Exception as e:
            logger.error(f"获取缓存结果失败: {e}")
            return None
