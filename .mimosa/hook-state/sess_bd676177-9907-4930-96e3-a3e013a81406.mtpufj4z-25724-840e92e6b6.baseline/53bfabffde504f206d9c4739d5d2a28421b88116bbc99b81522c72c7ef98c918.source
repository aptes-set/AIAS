import asyncio
import json
import time
from typing import Any, Callable, Dict, Optional

import aio_pika
from aio_pika.exceptions import AMQPConnectionError

from config import Config
from utils.logger import get_logger

logger = get_logger(__name__)

DLX_NAME = "scan.task.dlx"
DLQ_NAME = "scan_task_dlq"
RECONNECT_INTERVAL = 5


class AsyncMqClient:
    """基于 aio-pika 的异步 RabbitMQ 客户端"""

    def __init__(self, config: Config):
        self.config = config
        self.connection: Optional[aio_pika.abc.AbstractRobustConnection] = None
        self.channel = None
        self._consuming = False
        self._closing = False

    async def connect(self) -> bool:
        """建立连接并声明队列，成功返回 True"""
        try:
            self.connection = await aio_pika.connect_robust(
                host=self.config.rabbitmq_host,
                port=self.config.rabbitmq_port,
                login=self.config.rabbitmq_user,
                password=self.config.rabbitmq_password,
                heartbeat=60,
                reconnect_interval=RECONNECT_INTERVAL,
            )
            self.channel = await self.connection.channel()

            dlx = await self.channel.declare_exchange(DLX_NAME, aio_pika.ExchangeType.DIRECT, durable=True)
            dlq = await self.channel.declare_queue(DLQ_NAME, durable=True)
            await dlq.bind(dlx, routing_key=DLQ_NAME)

            task_queue_args = {
                "x-dead-letter-exchange": DLX_NAME,
                "x-dead-letter-routing-key": DLQ_NAME,
            }
            await self.channel.declare_queue(self.config.task_queue, durable=True, arguments=task_queue_args)
            await self.channel.declare_queue(self.config.result_queue, durable=True)

            logger.info(f"RabbitMQ 连接成功，任务队列: {self.config.task_queue}")
            return True
        except Exception as e:
            logger.error(f"RabbitMQ 连接失败: {e}")
            self.connection = None
            self.channel = None
            return False

    async def start_consuming(self, on_message_callback: Callable[[Dict[str, Any]], Any]) -> None:
        """
        持续消费任务队列。回调为异步方法，接收解析后的 JSON 字典。
        连接断开时自动重连（依赖 aio-pika robust connection + 外层重试）。
        """
        self._consuming = True
        while self._consuming and not self._closing:
            if self.connection is None or self.connection.is_closed:
                logger.info("尝试连接 RabbitMQ...")
                if not await self.connect():
                    logger.error("连接失败，5 秒后重试...")
                    await asyncio.sleep(RECONNECT_INTERVAL)
                    continue

            try:
                await self.channel.set_qos(prefetch_count=1)
                task_queue = await self.channel.get_queue(self.config.task_queue)

                async def safe_callback(message: aio_pika.IncomingMessage):
                    async with message.process(ignore_processed=True):
                        try:
                            body = message.body
                            if isinstance(body, bytes):
                                body = body.decode("utf-8")
                            try:
                                msg = json.loads(body)
                            except (json.JSONDecodeError, TypeError) as parse_error:
                                logger.error(f"消息体不是合法 JSON，丢弃消息: {parse_error}, body={body!r}")
                                # message.process 已在退出时 ack；坏消息标记后由下方 nack 丢弃
                                await message.nack(requeue=False)
                                return
                            await on_message_callback(msg)
                        except Exception as e:
                            logger.error(f"消息处理异常: {e}")
                            await message.nack(requeue=False)

                await task_queue.consume(safe_callback)
                logger.info(f"开始消费任务队列: {self.config.task_queue}")

                # robust connection 会自动恢复 channel/queue，此处只需挂起等待关闭
                while self._consuming and not self._closing \
                        and self.connection is not None and not self.connection.is_closed:
                    await asyncio.sleep(1)
            except (AMQPConnectionError, ConnectionError) as e:
                logger.warning(f"RabbitMQ 连接异常: {e}，准备重连...")
                await self._safe_close()
                await asyncio.sleep(RECONNECT_INTERVAL)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.error(f"消费过程中发生未知异常: {e}")
                await self._safe_close()
                await asyncio.sleep(RECONNECT_INTERVAL)

        logger.info("消费循环已退出")

    async def publish_result(self, task_id, result=None, status="SUCCESS") -> bool:
        """发布扫描结果到结果队列（状态：SUCCESS / PARTIAL / FAILED / STOPPED）"""
        message = {
            "type": "result",
            "taskId": task_id,
            "status": status,
            "result": result,
            "timestamp": int(time.time()),
        }
        return await self._publish(message)

    async def publish_progress(self, task_id, stage, progress, payload=None) -> bool:
        """发布扫描进度/增量结果到结果队列，由后端实时入库供前端展示"""
        message = {
            "type": "progress",
            "taskId": task_id,
            "stage": stage,
            "progress": progress,
            "payload": payload,
            "timestamp": int(time.time()),
        }
        return await self._publish(message)

    async def _publish(self, message: Dict[str, Any]) -> bool:
        if self.connection is None or self.channel is None or self.connection.is_closed:
            logger.error("RabbitMQ 连接不可用，无法发布消息")
            return False
        try:
            await self.channel.default_exchange.publish(
                aio_pika.Message(
                    body=json.dumps(message, ensure_ascii=False, default=str).encode("utf-8"),
                    delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
                ),
                routing_key=self.config.result_queue,
            )
            return True
        except Exception as e:
            logger.error(f"发布消息失败: {e}")
            return False

    async def stop_consuming(self) -> None:
        """停止接收新消息（不关闭连接），消费循环会在下个轮询周期内退出"""
        self._consuming = False
        self._closing = True
        logger.info("已请求停止消息消费")

    async def _safe_close(self) -> None:
        try:
            if self.connection and not self.connection.is_closed:
                await self.connection.close()
        except Exception:
            pass
        self.connection = None
        self.channel = None

    async def close(self) -> None:
        if self._closing:
            return
        self._closing = True
        self._consuming = False
        await self._safe_close()
        logger.info("RabbitMQ 连接已关闭")


# 兼容旧导入名
MqClient = AsyncMqClient
