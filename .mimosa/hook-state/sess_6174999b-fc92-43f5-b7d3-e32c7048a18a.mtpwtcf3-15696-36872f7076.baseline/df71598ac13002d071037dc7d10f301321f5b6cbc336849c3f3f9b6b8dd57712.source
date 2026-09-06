"""
Sentinel-X 引擎负载控制（双向闭环的消费端）。

Java 调度层通过 Redis 键 `engine:control` 下发限速指令：
    {"dispatchRate": 3.5, "availableSlots": 6, "updatedAt": 1690000000}
本模块周期轮询该键，向调度器提供：
    - max_concurrent_tasks：引擎可同时运行的任务数上限（依据 availableSlots 调节）
    - dispatch_delay：消费新任务前的附加延迟（依据 dispatchRate 调节）

Redis 不可用或控制键过期时，回退到本地配置 max_workers，保证引擎始终可工作。
"""

import asyncio
import json
from typing import Any, Dict, Optional

import redis.asyncio as aioredis

from config import Config
from utils.logger import get_logger

logger = get_logger(__name__)

CONTROL_KEY = "engine:control"
POLL_INTERVAL = 5


class LoadControl:
    """引擎负载控制状态：轮询 Java 下发的限速指令"""

    def __init__(self, config: Config):
        self.config = config
        # 当前生效的并发上限（默认本地配置）
        self.max_concurrent_tasks: int = config.max_workers
        # 消费新任务前的附加延迟（秒），dispatchRate 越小延迟越大
        self.dispatch_delay: float = 0.0
        self._client: Optional[aioredis.Redis] = None
        self._task: Optional[asyncio.Task] = None
        self._stopping = False

    def _init_client(self) -> Optional[aioredis.Redis]:
        try:
            return aioredis.Redis(
                host=self.config.redis_host,
                port=self.config.redis_port,
                db=self.config.redis_db,
                password=self.config.redis_password or None,
                decode_responses=True,
                socket_timeout=3,
                socket_connect_timeout=3,
            )
        except Exception as e:
            logger.warning(f"LoadControl Redis 客户端初始化失败: {e}")
            return None

    async def start(self) -> None:
        self._stopping = False
        self._client = self._init_client()
        self._task = asyncio.create_task(self._run())
        logger.info("负载控制监视器已启动")

    async def stop(self) -> None:
        self._stopping = True
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self._task = None
        if self._client is not None:
            try:
                await self._client.aclose()
            except Exception:
                pass
            self._client = None
        logger.info("负载控制监视器已停止")

    async def _run(self) -> None:
        while not self._stopping:
            try:
                await self._poll()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.debug(f"轮询限速指令失败: {e}")
            await asyncio.sleep(POLL_INTERVAL)

    async def _poll(self) -> None:
        if self._client is None:
            return
        raw = await self._client.get(CONTROL_KEY)
        if not raw:
            # 控制键过期（Java 60s 内未刷新）：逐步恢复本地默认值
            self._relax()
            return
        try:
            control: Dict[str, Any] = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            return

        # 并发上限：跟随 Java 计算的可用槽位，但不低于 1、不高于本地配置
        slots = control.get("availableSlots")
        if isinstance(slots, (int, float)):
            target = max(1, min(int(slots), self.config.max_workers))
            if target != self.max_concurrent_tasks:
                logger.info(f"收到限速指令，任务并发上限调整: {self.max_concurrent_tasks} -> {target}")
                self.max_concurrent_tasks = target

        # 消费延迟：dispatchRate（条/秒）-> 每条任务间隔
        rate = control.get("dispatchRate")
        if isinstance(rate, (int, float)) and rate > 0:
            self.dispatch_delay = round(min(10.0, 1.0 / rate), 2)
        else:
            self.dispatch_delay = 10.0

    def _relax(self) -> None:
        """无控制指令时缓慢恢复默认容量，避免限速卡死"""
        if self.max_concurrent_tasks < self.config.max_workers:
            self.max_concurrent_tasks += 1
        if self.dispatch_delay > 0:
            self.dispatch_delay = max(0.0, self.dispatch_delay - 1.0)
