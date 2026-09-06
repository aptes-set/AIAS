import json
import pika
import time
from config import Config

def send_task(task_id, target, scan_type, options):
    config = Config()
    credentials = pika.PlainCredentials(config.rabbitmq_user, config.rabbitmq_password)
    parameters = pika.ConnectionParameters(
        host=config.rabbitmq_host,
        port=config.rabbitmq_port,
        credentials=credentials
    )
    connection = pika.BlockingConnection(parameters)
    channel = connection.channel()
    channel.queue_declare(queue=config.task_queue, durable=True)

    message = {
        "taskId": task_id,
        "target": target,
        "scanType": scan_type,
        "options": options
    }
    channel.basic_publish(
        exchange='',
        routing_key=config.task_queue,
        body=json.dumps(message, ensure_ascii=False),
        properties=pika.BasicProperties(delivery_mode=2)
    )
    print(f"[+] 已发送任务: {message}")
    connection.close()

if __name__ == "__main__":
    # 使用时间戳生成不重复的数字 taskId
    base_id = int(time.time())

    # 1. SQL注入测试：需要目标 URL 带参数，这里用示例
    send_task(
        task_id=base_id,
        target="http://testphp.vulnweb.com/listproducts.php?cat=1",
        scan_type="sql_injection",
        options={"timeout": 10}
    )

    # 2. 未授权访问测试：目标为 IP 或域名（引擎会自动检测常见端口）
    send_task(
        task_id=base_id + 1,
        target="127.0.0.1",
        scan_type="unauthorized_access",
        options={"timeout": 5}
    )

    # 3. XSS 测试：目标 URL 带参数
    send_task(
        task_id=base_id + 2,
        target="http://testphp.vulnweb.com/search.php?test=query",
        scan_type="xss",
        options={"timeout": 10}
    )

    print("[*] 所有测试任务已发送，请观察引擎日志")