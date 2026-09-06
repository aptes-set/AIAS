import asyncio
import json
import time
import uuid
from typing import Optional

import psutil
import redis.asyncio as aioredis

from config import Config
from utils.logger import get_logger

logger = get_logger(__name__)


class HeartbeatManager:
    """异步心跳管理器：以 asyncio 任务形式每 10 秒向 Redis 写入引擎状态"""

    def __init__(self, config: Config, scheduler):
        self.config = config
        self.scheduler = scheduler
        self.engine_id = str(uuid.uuid4())
        self.started_at = int(time.time())
        self._task: Optional[asyncio.Task] = None
        self._stopping = False
        # 网络负载速率采样的上次快照
        self._last_net = psutil.net_io_counters()
        self._last_net_ts = time.time()

        # 直接创建异步 Redis 客户端，用于心跳写入
        self.redis_client = aioredis.Redis(
            host=config.redis_host,
            port=config.redis_port,
            db=config.redis_db,
            password=config.redis_password or None,
            decode_responses=True,
        )

    async def start(self):
        # 启动前清理陈旧心跳，避免污染
        await self._cleanup_stale_heartbeats()
        self._stopping = False
        self._task = asyncio.create_task(self._run())
        logger.info(f"心跳任务已启动，引擎ID: {self.engine_id}, 启动时间戳: {self.started_at}")

    async def _cleanup_stale_heartbeats(self):
        """清理过期的 engine:status:* 键，避免负载判断误判"""
        pattern = "engine:status:*"
        try:
            cursor = 0
            while True:
                cursor, keys = await self.redis_client.scan(cursor=cursor, match=pattern, count=100)
                for key in keys:
                    data = await self.redis_client.get(key)
                    if data:
                        try:
                            info = json.loads(data)
                            ts = info.get("timestamp", 0)
                            # 超过 60 秒未更新视为陈旧，删除
                            if time.time() - ts > 60:
                                await self.redis_client.delete(key)
                                logger.info(f"已删除陈旧心跳键: {key}")
                        except Exception:
                            # 数据损坏直接删除
                            await self.redis_client.delete(key)
                            logger.warning(f"心跳键数据损坏，已删除: {key}")
                if cursor == 0:
                    break
        except Exception as e:
            logger.warning(f"清理旧心跳失败: {e}")

    async def stop(self):
        self._stopping = True
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self._task = None
        try:
            await self.redis_client.aclose()
        except Exception:
            pass
        logger.info("心跳任务已停止")

    async def _run(self):
        while not self._stopping:
            try:
                await self._write_heartbeat()
            except Exception as e:
                logger.error(f"写入心跳失败: {e}")
            await asyncio.sleep(10)

    async def _write_heartbeat(self):
        running_tasks = getattr(self.scheduler, 'running_tasks', None)
        active_tasks = len(running_tasks) if running_tasks else 0
        # psutil 采样会短暂阻塞，放到线程池执行
        cpu_percent = await asyncio.to_thread(psutil.cpu_percent, 0.1)
        mem_percent = await asyncio.to_thread(lambda: psutil.virtual_memory().percent)
        # 网络负载：自上次心跳以来的收发速率（KB/s），供 Java 侧负载感知调度参考
        net_now = psutil.net_io_counters()
        now = time.time()
        elapsed = max(0.001, now - self._last_net_ts)
        net_sent_kbps = (net_now.bytes_sent - self._last_net.bytes_sent) / 1024 / elapsed
        net_recv_kbps = (net_now.bytes_recv - self._last_net.bytes_recv) / 1024 / elapsed
        self._last_net = net_now
        self._last_net_ts = now
        data = {
            "engineId": self.engine_id,
            "startedAt": self.started_at,
            "cpuPercent": cpu_percent,
            "memoryPercent": mem_percent,
            "activeTasks": active_tasks,
            "maxWorkers": self.config.max_workers,
            "netSentKbps": round(max(0.0, net_sent_kbps), 1),
            "netRecvKbps": round(max(0.0, net_recv_kbps), 1),
            "timestamp": int(now)
        }
        key = f"engine:status:{self.engine_id}"
        await self.redis_client.set(key, json.dumps(data), ex=40)
