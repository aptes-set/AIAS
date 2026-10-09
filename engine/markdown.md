# Sentinel-X 扫描引擎（sentinel-x-engine）

Python 3.11 异步扫描引擎，从 RabbitMQ 消费扫描任务，执行子域名收集、端口扫描、指纹识别、
目录爆破、CMS 漏洞检测、参数发现与渗透测试等插件化扫描，并将结果回传。

## 技术栈与依赖

- asyncio + aiohttp（异步 HTTP 探测）
- aio-pika（异步 RabbitMQ 客户端，robust 连接 + 死信队列 DLX/DLQ）
- redis.asyncio（任务幂等去重与缓存）
- scapy / paramiko / psutil / bs4 / PyMySQL 等（见 `requirements.txt`）

## 工程结构

```
main.py            # 入口：装配 Scheduler + MQ 消费 + 心跳 + 负载控制，优雅退出
config.py          # 全部配置从环境变量读取（Config 类）
core/
├── mq_client.py       # 异步 MQ：声明 scan_task_queue(带 DLX) / scan_result_queue
├── scheduler.py       # 任务调度与并发控制
├── db_manager.py      # Redis 连接与幂等
├── heartbeat.py       # 心跳上报
├── load_control.py    # 消费 Java 下发的限速指令
├── plugin_manager.py / plugin_sandbox.py / plugin_worker.py
├── subdomain/ port_scan_engine/ fingerprint_engine/ dir_scan_engine/
├── cms_vuln_engine/ vuln_engine/ param_discovery/ pentest_engine/ ...
plugins/           # 扫描插件目录
data/              # 指纹与模板数据（fingerprints.json、vuln_templates 等）
```

## 关键环境变量（config.py）

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| RABBITMQ_HOST/PORT/USER/PASSWORD | localhost/5672/guest/guest | MQ 连接 |
| TASK_QUEUE / RESULT_QUEUE | scan_task_queue / scan_result_queue | 队列名 |
| REDIS_HOST/PORT/DB/PASSWORD | localhost/6379/0/无 | Redis 连接 |
| MAX_WORKERS | 5 | 最大并发扫描任务数 |
| TASK_TIMEOUT | 0（不限制） | 单任务超时秒数 |
| SANDBOX_ENABLED | true | 插件子进程沙箱 |
| SANDBOX_PLUGIN_TIMEOUT | 600 | 插件单次执行超时秒数 |
| SANDBOX_MAX_MEMORY_MB | 512（兼容旧变量 SANDBOX_MEMORY_LIMIT_MB） | 插件内存上限（MB） |
| SANDBOX_CPU_SECONDS | 900 | 插件 CPU 时间上限（秒） |

> 注意：MQ 连接使用默认 vhost `/`，部署时请保持 `RABBITMQ_DEFAULT_VHOST=/`。

## 授权渗透测试 options（authorized_pentest）

| options 键 | 默认 | 说明 |
| --- | --- | --- |
| token / cookie | 无 | manual 模式凭证（Bearer Token 优先，其次 Cookie 注入） |
| login_url / username / password / username_field / password_field | 无 | auto 模式表单登录 |
| enable_vertical_check | true | 是否探测垂直越权（普通用户访问 /admin/* 等管理接口） |
| admin_probe_paths | 内置列表 | 追加自定义管理路径 |
| similarity_threshold / idor_min_confidence | 0.92 / 0.6 | 水平越权判定阈值（内容相似度 + 长度相似度双因子） |

自动登录限制：登录页含验证码/动态 token（csrf 等）特征时不支持自动登录，
引擎记录"不支持"日志并跳过（每个会话最多重登一次），避免无限重试；此场景请改用 manual 模式。

## Windows 沙箱资源限制行为

- POSIX（Linux 容器）：`core/plugin_worker.py` 在子进程内通过 `resource.setrlimit`
  设置地址空间（RLIMIT_AS）与 CPU 时间（RLIMIT_CPU）硬限制，超限由内核直接终止。
- **Windows 无 resource 模块**，worker 自限不生效，改由父进程
  `core/plugin_sandbox.py._monitor_memory` 兜底：每 1 秒用 psutil 采样子进程 RSS，
  超过 `SANDBOX_MAX_MEMORY_MB`（默认 512MB）立即 kill；CPU 超限在 Windows 下不单独限制，
  依赖 `SANDBOX_PLUGIN_TIMEOUT` 总超时兜底。
- 两种平台下，沙箱失败均计入熔断器（连续 3 次失败熔断 30 分钟，冷却后半开重试一次）。

## 本地开发

```bash
pip install -r requirements.txt
python main.py
```

## Docker 部署

由 `../engine/Dockerfile` 基于 `python:3.11-slim` 构建：安装 `requirements.txt` 全部依赖，
复制 `main.py / config.py / core / utils / plugins / data / fingerprints.json / subdomain_dict.txt`，
以非 root 用户（uid 10002）运行 `python main.py`。容器依赖 redis 与 rabbitmq 健康检查通过后
启动（见 `../docker-compose.yml`）；scapy 原始套件扫描依赖 Docker 默认授予的 NET_RAW 能力。
