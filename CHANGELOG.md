# Changelog

本项目遵循语义化版本。所有显著变更记录于此。

## 4.0.0 (2026-09-09)

### 新增

- **双仓库架构**：源码仓库（`projects/`）与 Docker 部署仓库（`sentinel-docker/`）彻底分离，独立版本管理；
- **一键部署体系**：`deploy.sh`（Ubuntu / Debian / CentOS / Rocky）与 `deploy.ps1`（Windows）九步自动部署——系统检测 → Docker 检测与自动安装 → 强随机凭据生成 → 源码获取 → 镜像构建 → 数据库初始化 → 服务启动 → 健康检查 → 输出访问地址；
- **一键回滚与健康检查**：`rollback.sh`（镜像/数据库/配置/源码版本整体回退，回滚前自动快照）、`health-check.sh`（容器状态 + 服务接口 + 数据服务逐项 PASS/FAIL）；
- **AI 多模型 Provider 中心**（`ai-platform/app/providers/`）：OpenAI / DeepSeek / Qwen / Claude / Local(Ollama) 五 Provider 统一 `chat/embedding/analyze` 接口；凭据仅环境变量注入；`/api/v1/models` 目录接口；chat 支持按请求 provider/model 覆盖；
- **Qdrant 业务向量库**（`ai-platform/app/vector/`）：`sentinel_vulnerability / sentinel_cve / sentinel_scan_history / sentinel_code_pattern` 四业务集合；保存/查询/更新/删除幂等协议；`scripts/init_vector_db.py` 幂等初始化；
- **AI 商业化体系（代码层就绪，支付渠道待商户资质）**：
  - 数据库 V6：`ai_models`（模型目录与单价）/ `token_usage`（真实 token 计量流水）/ `user_wallet` / `wallet_transaction` / `orders`；
  - 计费链路：全部 `/api/ai/**` 调用前置余额校验、事后按真实 token 计量扣费（原子 SQL 防并发超扣，差额扣减保证钱包永不为负），响应附加 billing 摘要；
  - 钱包 API：余额/流水/充值下单/模拟支付（`PAYMENT_MOCK_ENABLED`，生产关闭）；
  - 支付回调：`/api/payment/callback/{channel}` HMAC-SHA256 验签 + 幂等落账；微信/支付宝商户审核通过后仅需配置 `PAYMENT_CALLBACK_KEY` 并接入渠道下单 SDK（`CHANNEL_NOT_READY` 标注点）；
  - 前端：AI 助手模型选择器与"本次消耗 X 积分"展示、用户中心积分钱包（余额/充值/流水）、扫描任务 AI 模型选择与积分预估；
- **发布检查体系**：`scripts/check_environment.py`（CPU/内存/磁盘/依赖/端口环境预检，`--json` 输出）、`scripts/check_structure.py`（仓库结构自检）、`scripts/load_test.py`（100/500/1000 任务压测 + 容器资源采样）、`release/` 发布文档与检查报告；
- **CI/CD**：`.github/workflows/ci.yml`——后端 mvn test / 前端 vitest+build / AI 中台 pytest + bandit / 引擎 compileall+bandit / tag 触发四镜像构建；
- **监控告警**：Prometheus 新增 `ai_platform_provider_calls_total` / `ai_platform_llm_tokens_total` / `ai_platform_llm_latency_seconds`（按 provider 细分，真实 token 计量）；
- **数据库版本化迁移**：`migration/V1–V6` SQL 脚本体系，管理员账号 BCrypt 哈希优先、占位密码兜底初始化；
- **监控告警（基础设施）**：Prometheus 抓取配置与告警规则（引擎离线、队列积压、服务宕机）+ Grafana 面板（可选启用）。

### 修复

- **安全（R10 处置）**：删除遗留危险脚本 `test.py`（对外部真实站点 SQLi 测试、verify=False）与 `fix.py`（无防护路径写入）；引擎 3 处 `CERT_NONE` 硬编码收敛为统一 SSL 安全策略（`ALLOW_INSECURE_SSL`，默认安全模式，开启告警）；`passive_collector` 出站 OSINT 请求接入 SSRF 防护（协议/主机白名单/解析 IP 边界校验，CWE-918）并迁移 aiohttp；封印复扫 0 高危；
- **目录引用错位**：3.0 末期 `sentinel-x` 目录被物理改名但未同步版本控制导致的构建/IDE 引用断裂；4.0 恢复标准命名并纳入 Git；
- **嵌套仓库污染**：`sentinel-x-engine` 内嵌 `.git` 导致源码以 gitlink 方式引用、无法正常追踪；已移除嵌套仓库（历史导出为 bundle 备份）；
- **仓库卫生缺陷**：约 1.3 万个工具缓存文件（`.mimosa/`）及构建产物混入仓库，已全部清除并固化 `.gitignore`；
- **部署脚本凭据安全**：BCrypt 哈希含 `$` 字符写入 `.env` 会被 shell source 与 compose 插值破坏（实测哈希被解析为错误值），已改为单引号安全写入并经两端实测；
- **构建上下文路径**：compose 默认源码路径与实际仓库目录名不一致，deploy 脚本与编排文件已统一为 `../projects`；
- **AI 用量计量缺失**：LLM 响应中的 usage 字段此前被丢弃，计费只能估算；现于两条请求路径捕获真实 usage 并注入 API 响应（计费与监控口径一致）。

### 优化

- **性能**：Maven `dependency:go-offline`、npm `npm ci`、pip 依赖安装层均前置于代码复制层，依赖不变时重复构建仅重建代码层；镜像回滚经 `docker tag` 秒级完成；
- **稳定性**：MySQL / Redis / RabbitMQ / backend 全量 healthcheck，服务按 `depends_on: service_healthy` 顺序启动；引擎 AI 增强故障时 fail-open 不阻断扫描主流程；
- **并发**：引擎多 worker 并发消费（Redis 幂等去重）、插件沙箱并发隔离（独立超时与内存上限）、AI 中台 LLM 信号量限流（分析/对话独立并发控制），并发回归无已知瓶颈；
- **安全暴露面收敛**：数据库/Redis/RabbitMQ/Qdrant 无宿主机端口映射，backend 仅本机回环，对外仅 80/443。
