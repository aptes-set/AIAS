# Sentinel-X 性能压测计划

> 目标：验证平台在"1 万+ 资产、100 并发扫描任务"规模下的稳定性与资源水位。
> 本文档只提供可执行方案与预期指标，不包含实际压测结果。

## 1. 压测范围与场景

| 场景 | 描述 | 关注点 |
| --- | --- | --- |
| S1 资产规模 | 预置 10,000 资产（分 100 组），列表页分页查询 | 分页接口 P95 延迟、MySQL 查询计划 |
| S2 并发任务 | 100 个扫描任务同时提交（port_scan / dir_scan 等轻量类型为主） | MQ 堆积、引擎消费速率、backend 线程池 |
| S3 API 并发 | 登录态用户并发调用资产/漏洞/仪表盘 API（100 并发，持续 10 分钟） | API P95、错误率、连接池水位 |
| S4 图谱接口 | 对含 200+ 证据的漏洞反复拉取 evidence-graph（分页参数生效） | 单接口延迟、内存稳定（无 OOM） |
| S5 混合长稳 | S1-S3 混合负载运行 2 小时 | 内存泄漏、连接泄漏、任务失败率 |

## 2. 环境准备

- 建议压测环境：backend/engine 与 MySQL/Redis/RabbitMQ 同机或同网段部署，
  机器规格不低于 8C16G；压测机（JMeter/Locust 所在机器）独立部署，避免互相争抢。
- 通过 `.env.production` 部署；`MAX_WORKERS` 按目标规格设置（8C16G 建议 10）。
- 开启 Prometheus + Grafana（见 README「监控告警」），采集 JVM、MySQL、MQ 指标。

### 2.1 数据准备（模拟 10000+ 资产）

方式 A：使用后端导入接口批量导入（`POST /api/assets/import`），
用脚本生成 10,000 条 JSON（target 使用 `10.0.x.y` / `host-0001.example.com` 组合）。

方式 B：直接 SQL 灌数（更快，压测专用库）：

```sql
-- 每次生成 2000 条，执行 5 轮
INSERT INTO asset (asset_name, target, asset_type, group_id, user_id, status, create_time, update_time)
SELECT
  CONCAT('asset-', n), CONCAT('10.0.', FLOOR(n/255), '.', n % 255), 'IP', 1 + (n % 100), 1, 1, NOW(), NOW()
FROM (
  SELECT (@row := @row + 1) + <offset> AS n FROM information_schema.columns a,
         information_schema.columns b, (SELECT @row := 0) c LIMIT 2000
) t;
```

同时为压测用户（user_id=1）预生成漏洞与证据若干（含 200+ 证据的漏洞用于 S4）。

### 2.2 工具建议

- **API 并发**：JMeter（CSV Data Set Config 驱动 token）或 Locust（Python 脚本更灵活）：
  ```python
  # locustfile.py 骨架
  from locust import HttpUser, task, between

  class SentinelUser(HttpUser):
      wait_time = between(1, 3)
      def on_start(self):
          resp = self.client.post("/api/auth/login", json={...}).json()
          self.headers = {"Authorization": f"Bearer {resp['data']['accessToken']}"}
      @task(5)
      def list_assets(self):
          self.client.get("/api/assets?pageNum=1&pageSize=20", headers=self.headers)
      @task(2)
      def dashboard(self):
          self.client.get("/api/dashboard/overview", headers=self.headers)
  ```
  注意：登录接口带验证码，压测前请让管理员在测试环境临时关闭验证码校验，或使用
  token 直填（从一次登录复制 accessToken，压测期间保持有效）。
- **任务并发**：直接通过后端 API 批量创建任务（脚本循环调用 `POST /api/scan-tasks`），
  而不是直接往 MQ 灌消息，保持链路真实。

## 3. 执行步骤

1. 基线采集：无负载时记录各服务 CPU/内存/JVM GC 基线（10 分钟）。
2. S1：只读资产列表（pageSize=20），阶梯加压 10 → 50 → 100 并发，每级 5 分钟。
3. S2：一次性提交 100 个轻量扫描任务，观察 30 分钟内的消费曲线与队列回落。
4. S3：混合 API 压测 10 分钟（Locust ratio 见上文骨架）。
5. S4：200 并发循环拉取分页图谱接口 5 分钟，观察 backend 堆内存。
6. S5：混合长稳 2 小时，结束后比对内存曲线与连接池指标。
7. 每轮之间恢复快照（重建数据卷或 truncate 业务表），保证轮次独立。

## 4. 预期指标（8C16G 参考基线）

| 指标 | 目标 |
| --- | --- |
| 资产列表 P95 延迟（pageSize=20，1 万资产） | ≤ 300 ms |
| 仪表盘/漏洞列表 P95 | ≤ 500 ms |
| API 错误率（S3） | < 0.5% |
| 100 任务提交完成时间（S2） | ≤ 10 s（消息全部入队） |
| 队列积压回落时间（S2，MAX_WORKERS=10） | ≤ 30 min |
| backend JVM 老年代占用（S5 结束） | 无持续增长趋势 |
| MySQL 慢查询（>1s） | 新增 0 条 |
| 容器重启/OOM | 0 次 |

## 5. 结果记录模板

每轮压测记录：并发数、持续时间、RPS、P50/P95/P99、错误率、backend CPU/内存、
MySQL CPU/慢查询数、Redis 内存、MQ 峰值堆积、engine CPU/内存。压测报告归档至本文档同目录。
