# Sentinel 4.0 性能测试与优化报告（performance-report）

- 时间：2026-09-09
- 场景要求：100 / 500 / 1000 任务压力；观测 CPU / RAM / MySQL / Redis
- 环境说明：本报告为**代码级容量分析 + 压测工具就绪**；实测数据需在已部署的
  Linux 服务器执行 `scripts/load_test.py`（部署演练时采集，见 §4）。

## 1. 压测工具（已交付）

`scripts/load_test.py`：
- 批量发布 port_scan 回环探测任务（对目标零侵入）至 `scan_task_queue`；
- 按采样间隔采集 `docker stats`（mysql/redis/rabbitmq/engine/backend/ai 的 CPU/RAM）；
- 队列排空检测（passive declare message_count）自动收敛；
- 输出 JSON 时间线（重定向保存为报告附件）。

```bash
python scripts/load_test.py --tasks 100  --rabbitmq-password <env注入> > perf_100.json
python scripts/load_test.py --tasks 500  --rabbitmq-password <env注入> > perf_500.json
python scripts/load_test.py --tasks 1000 --rabbitmq-password <env注入> > perf_1000.json
```

## 2. 容量分析（代码级）

### 2.1 吞吐模型

| 环节 | 参数 | 估算 |
| --- | --- | --- |
| 引擎并发 | `MAX_WORKERS=5`（每 worker 顺序消费） | 任务吞吐 ≈ 5 × (1/单任务耗时)；回环小任务 ~1-2s → **约 150-300 任务/分钟** |
| 插件沙箱 | 独立子进程，超时 600s / 内存 512MB / CPU 900s | 单任务插件数×并发 = 进程数峰值，受 MAX_WORKERS 上限约束 |
| RabbitMQ | 持久化队列，prefetch 由 worker 拉取 | 1000 任务发布本身秒级完成，不构成瓶颈 |
| MySQL | HikariCP max=20 | 引擎侧写结果为批量小事务，20 连接充足 |
| Redis | 幂等 TTL 1h + 缓存 | 幂等去重 O(1)，1000 任务无压力 |

### 2.2 100/500/1000 任务预期

| 规模 | 预期行为 | 风险点 |
| --- | --- | --- |
| 100 | 引擎 ~1 分钟内消化，资源平稳 | 无 |
| 500 | 队列短暂堆积，worker 满载；MySQL/Redis 连接占用 < 40% | 建议观察 engine 容器 RSS（沙箱子进程叠加） |
| 1000 | 堆积消化约 5-8 分钟；瓶颈在引擎 worker 数 | 若需更高吞吐：调大 MAX_WORKERS（建议 ≤ CPU 核数×2）并同步上调 HikariCP |

### 2.3 已配置的优化（既有实现确认）

- **连接池**：HikariCP（min 5 / max 20 / maxLifetime 30min）；Redis Lettuce 连接池；
- **队列**：RabbitMQ 持久化 + 引擎多 worker 消费 + Redis 幂等去重（防重复领取）；
- **缓存**：AI 结果 Redis 缓存（TTL 3600s，命中率指标 `ai_platform_cache_ops_total`）；
- **构建/运行隔离**：镜像层缓存、AI 中台三级降级避免级联失败。

## 3. 本轮新增的性能相关改动

- `passive_collector` 请求层迁移 aiohttp（去除 to_thread 线程池开销）；
- `AiBillingService` 计费路径为 O(1) DB 操作（单行 UPDATE + INSERT），按调用次数线性，
  无额外扫描性能影响；AI 调用耗时（duration_ms）入 token_usage，可观测计费开销；
- Prometheus 新增 provider/token/latency 指标，压测时可同步观测 AI 链路。

## 4. 实测执行清单（部署演练时）

- [ ] 部署完整栈 → `docker compose ps` 全 healthy
- [ ] 100 任务：吞吐、engine CPU/RAM 峰值、队列排空时间
- [ ] 500 任务：MySQL 连接峰值、Redis 内存、幂等命中率
- [ ] 1000 任务：堆积消化时长、OOM 检查（engine 沙箱内存上限生效情况）
- [ ] 结果附件归档 `release/reports/perf_*.json`
