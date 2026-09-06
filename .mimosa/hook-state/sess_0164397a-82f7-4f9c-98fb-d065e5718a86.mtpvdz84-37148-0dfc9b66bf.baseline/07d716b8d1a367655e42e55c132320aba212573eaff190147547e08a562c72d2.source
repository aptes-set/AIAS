import json
import sys

import pika

from config import Config
from utils.logger import get_logger

logger = get_logger(__name__)


def main() -> None:
    """发送测试任务消息"""
    config = Config()

    credentials = pika.PlainCredentials(
        config.rabbitmq_user,
        config.rabbitmq_password
    )
    parameters = pika.ConnectionParameters(
        host=config.rabbitmq_host,
        port=config.rabbitmq_port,
        credentials=credentials
    )

    connection = pika.BlockingConnection(parameters)
    channel = connection.channel()

    # 声明任务队列，确保存在
    channel.queue_declare(queue=config.task_queue, durable=True)

    # 构造测试任务消息

    # 指纹识别测试
    message = {
        "taskId": "test-fingerprint-2",
        "target": "http://www.baidu.com",
        "scanType": "web_fingerprint",
        "options": {"timeout": 10}
    }

    channel.basic_publish(
        exchange='',
        routing_key=config.task_queue,
        body=json.dumps(message, ensure_ascii=False),
        properties=pika.BasicProperties(delivery_mode=2)
    )
    logger.info(f"已发送任务消息: {message}")

    connection.close()


if __name__ == "__main__":
    main()