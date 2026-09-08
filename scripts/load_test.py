#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Sentinel 4.0 压测脚本：批量发布扫描任务并采样容器资源。

用途：performance-report.md 中 100/500/1000 任务压力场景的数据采集。
前提：完整栈已运行（docker compose up -d），RabbitMQ 可达。

用法（在 projects 目录）：
    python scripts/load_test.py --tasks 100 --sample-interval 5

说明：
- 目标统一使用本地回环探测任务（对目标系统零侵入），仅测队列/引擎吞吐；
- CPU/RAM 采样自 docker stats（mysql/redis/rabbitmq/engine/backend）；
- 结果输出 JSON（stdout 重定向保存，作为报告附件）。
"""
import argparse
import json
import subprocess
import time

CONTAINERS = ["sentinel-mysql", "sentinel-redis", "sentinel-rabbitmq",
              "sentinel-engine", "sentinel-backend", "sentinel-ai"]


def sample_stats() -> dict:
    """docker stats 单次采样（--no-stream）。"""
    out = {}
    for name in CONTAINERS:
        try:
            raw = subprocess.run(
                ["docker", "stats", "--no-stream",
                 "--format", "{{.CPUPerc}} {{.MemUsage}}", name],
                capture_output=True, text=True, timeout=15,
            ).stdout.strip()
            if raw:
                cpu, mem = raw.split(" ", 1)
                out[name] = {"cpu_percent": cpu, "mem": mem}
        except Exception:
            out[name] = None
    return out


def publish_tasks(count: int, host: str, port: int, user: str, password: str) -> int:
    """向扫描任务队列发布 count 个回环探测任务，返回成功条数。"""
    import pika  # 引擎运行时依赖，压测机需 pip install pika

    credentials = pika.PlainCredentials(user, password)
    params = pika.ConnectionParameters(host=host, port=port,
                                       credentials=credentials,
                                       heartbeat=300)
    connection = pika.BlockingConnection(params)
    channel = connection.channel()
    channel.queue_declare(queue="scan_task_queue", durable=True)

    published = 0
    for i in range(count):
        task = {
            "task_id": f"loadtest-{int(time.time())}-{i}",
            "scan_type": "port_scan",
            "target": "127.0.0.1",
            "ports": "80",
            "timeout": 1,
            "enable_ai": False,
        }
        try:
            channel.basic_publish(
                exchange="",
                routing_key="scan_task_queue",
                body=json.dumps(task),
                properties=pika.BasicProperties(delivery_mode=2),
            )
            published += 1
        except Exception as e:
            print(f"[WARN] 发布失败 i={i}: {e}", file=__import__("sys").stderr)
            break
    connection.close()
    return published


def main() -> int:
    parser = argparse.ArgumentParser(description="Sentinel 压测：批量任务 + 资源采样")
    parser.add_argument("--tasks", type=int, default=100, help="发布任务数")
    parser.add_argument("--sample-interval", type=int, default=5, help="资源采样间隔(秒)")
    parser.add_argument("--rabbitmq-host", default="localhost")
    parser.add_argument("--rabbitmq-port", type=int, default=5672)
    parser.add_argument("--rabbitmq-user", default="sentinel")
    parser.add_argument("--rabbitmq-password", default="")
    args = parser.parse_args()

    if not args.rabbitmq_password:
        print("[FAIL] 请通过 --rabbitmq-password 提供 RabbitMQ 密码（勿写入脚本/源码）")
        return 1

    print(f"==== 压测开始：tasks={args.tasks}, interval={args.sample_interval}s ====")
    timeline = [{"phase": "before", "stats": sample_stats(), "ts": time.time()}]

    published = publish_tasks(args.tasks, args.rabbitmq_host, args.rabbitmq_port,
                              args.rabbitmq_user, args.rabbitmq_password)
    print(f"已发布任务：{published}/{args.tasks}")

    # 发布后持续采样，直到队列排空或达到超时
    deadline = time.time() + max(300, args.tasks)  # 粗略上限
    idle_rounds = 0
    while time.time() < deadline and idle_rounds < 6:
        timeline.append({"phase": "running", "stats": sample_stats(), "ts": time.time()})
        time.sleep(args.sample_interval)
        try:
            idle_rounds = idle_rounds + 1 if queue_idle(args) else 0
        except Exception:
            pass

    timeline.append({"phase": "after", "stats": sample_stats(), "ts": time.time()})
    print(json.dumps({"published": published, "timeline": timeline},
                     ensure_ascii=False, indent=1))
    print("==== 压测结束（数据已输出，重定向保存后作为 performance-report 附件）====")
    return 0


def queue_idle(args) -> bool:
    """检查任务队列是否排空（pika 被动声明获取消息数）。"""
    import pika

    connection = pika.BlockingConnection(pika.ConnectionParameters(
        host=args.rabbitmq_host, port=args.rabbitmq_port,
        credentials=pika.PlainCredentials(args.rabbitmq_user, args.rabbitmq_password)))
    channel = connection.channel()
    ok = channel.queue_declare(queue="scan_task_queue", durable=True,
                               passive=True).method.message_count == 0
    connection.close()
    return ok


if __name__ == "__main__":
    raise SystemExit(main())
