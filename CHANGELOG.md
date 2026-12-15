# Changelog

本项目遵循语义化版本。所有显著变更记录于此。

> 口径：每段只记该版本收口时能复现的结果，不复制阶段报告全文。
> P 系列能力的验收状态以 `docs/STATE-MASTER.md` 与 `docs/evidence/signoff/` 为准，
> 版本日期取对应 tag 的提交日期（`git log -1 --date=short <tag>`）。

## 9.0.0 (2026-12-15)

ARTEX 对等升级完成：26 行能力矩阵加权覆盖 **64 970 / 64 970 = 100%**（26/26 满分），门禁 127 键、`--final --with-slow` exit 0。

### 新增

- **server 层补齐（A1–A9）**：引擎控制面（暂停/删除屏障/心跳/错误分类）、manager 级任务编排、prompt 版本、运行设置、agent 注册表、LLM 池控制、任务视图与覆盖图、图 registry + rerun、LLM 链 validate/update、runtime LLM 配置、MCP 工具发现/缓存；会话线程、批量控制、任务 LLM 链故障转移；ScopeSentry 同步、任务级 broadcaster + SSE、日志 ring、操作约束、用量/记录视图；chat 提及与附件、旁路会话历史。
- **独立模块补齐（B1–B17）**：db 全套（sqlite 九表 + MySQL V38/V39 + 状态机 CAS + append-only 触发器）、公司归并、finding 复测、auth session vault（AES-256-GCM）；意图级并行 fan-out + 拓扑扩展 + 步数成本墙；traffic 回放 API + HTTP/2 ALPN 桥；notify 外部队列/优先级/防饿死 + 模板预览；intercept 审计/记忆；selfupdate Ed25519 发布签名链；llmrec 旧记录迁移；跨进程共享 provider 配额；skills 三包（api-recon / playwright-cli / scopesentry）与 CI。
- **验收体系**：门禁 127 键（新增 WIRING / SAFE_RMTREE / FLYWAY_BASELINE 等），`--final --with-slow` exit 0。

### 修复

- V1 baseline 迁移中 14 处写死 schema 名的幂等守卫改为 `DATABASE()`（修 MySQL 8.0.16+ 约束名唯一 / 跨库跳过 ADD COLUMN 两类迁移失败）。
- 安全删除：`app/common/fs.py::safe_rmtree` 统一守卫，全仓清理 14 处裸 `shutil.rmtree`（防 CWD 误删）。

### 变更

- 版本号统一 9.0.0：backend pom、ai-platform FastAPI、frontend package.json，README 标题。
- **已有部署升级须知**：V1 checksum 变更，启动新版本前需先执行 `flyway repair`（详见 `docs/DB-MIGRATION.md`）；空库部署不受影响。
- 验收：ai-platform `4062 passed / 39 skipped / 0 failed`；backend `331 tests`；G-MANUAL 4 项已人工签核（2026-12-15）。

## 8.0.0 (2026-12-11)

### 新增

- **报告面统一两个 tab**（`/reports`）：扫描报告 / AI 任务报告；新增 `GET /api/v1/task-reports` 分页列表（按当前用户过滤、跨用户返回空集不返 403），两个 tab 的载/错/空三态各自独立，AI 报告复用 `TaskReportPanel` 的同一套 markdown 渲染，不写第二套；
- **停止的扫描任务自动出未完成报告**：`stopTask` 保留 `result_json`，引擎迟到的终态回执走 `handleStoppedResult` 补结果与报告，状态保持 `STOPPED`、报告名带「（未完成）」；幂等以 `scan_report` 是否已存在为准，不再靠人手点"生成"补齐；
- **任务续跑与会话作废**：每步 observation 摘要落 `task_context.context.step_history`（上限 20 条 / 单条 ≤2KB），`aias-ai` 重启后 `{{stepN.x}}` 仍可解析（N-39）；`POST /login-handoff/screen/close` 新增 `revoke` 参数，`revoke=true` 即时作废该 label 的 `auth_session` 并落 `session_revoked` 事件（N-33）。

### 修复

- **身份可信**：`auth_session`、`task_event.payload.actor`、`operation_log` 的操作人一律由服务端 `SecurityContext` 决定，请求体里的 `actor` 不再被采信（已登录用户不能把自己写成 `admin`）；
- **AI 不可用时 PDF 不再 503**：`ReportPdfClient` 捕获 `PDF_UNAVAILABLE` 后由后端 `HtmlPdfRenderer` 出简版 PDF，并在响应/页面标注 `degraded`；`aias-ai` 恢复后自动走回原路径（N-14）；
- **错态与空态不再同时渲染**：任务页/报告下拉改成一条互斥链（载 → 错 → 空 → 列表），下拉失败出 inline-error + 重试，不再吞成空数组。

### 变更

- **P10 控制面收口**：旧 `ai-platform/app/agents/**` 57 个文件物理删除、54 个旧栈测试模块处置完毕（46 归档 + 4 迁移 + 4 原有），`scan_legacy_imports --root ai-platform/app` = 0 行；唯一控制面 = backend `/api/v1/tasks/**` + ai `/api/v1/runtime/**`，网络改名 `aias-net`、库名 `aias`、应用用户 `aias`；
- **验收口径与部署形态定稿**：产品阶段 **L5 14/14**（一次 `down -v`、一条命令连跑 14 个阶段，`multi summary: L5=14/14`）、**L6 五维全过**（⑤⑥⑦⑧⑨，⑨ 的 B1 换地址/端口/路径与 B2 换 Python 3.12.16 + MySQL 8.4.13 各 GLOBAL 9/9）、25 项判定 PASS 25 / PARTIAL 0 / BLOCKED 0；部署固定为**单机内网、单租户、不对公网开放**，`deploy.ps1` / `deploy.sh` 起栈后幂等补建应用账号 `aias`（失败非零退出，N-45②），不做多租户、不加 `tenant_id`、不做行级隔离。

## 7.0.0 (2026-11-01)

### 新增

- **分析优先全工具 Agent**（P7）：先分析再动手、工具穷尽、用户停止前不限步数；深度预算 + DAG 再规划，`flag_hunter` 接入真实浏览器渲染与 HAR；
- **pivot 通道与资产图**：`pivot_open` / `pivot_exec` / `pivot_close`，`auth_session` 以 AES-GCM 落库并带 TTL，`task_tree.asset_graph` 出资产图；越界目标 `out_of_scope` 硬拒（金丝雀 `hit=0`）；
- **AI 多 Provider 中心**：OpenAI / DeepSeek / Qwen / Claude / Local(Ollama) 统一 `chat / embedding / analyze` 接口，凭据只走环境变量，支持按请求覆盖 provider/model；
- **P12 检测深度 A**：5/5（机制库 14 条、攻击链 confirmed-only、trivy / kube-bench 接线时显式降级）。

### 修复

- 目标返回 502 时立即停止盲探，不再空转消耗预算；JS 分析链路过滤 base64 图像噪声，只保留可解析的接口/密钥线索；
- 任务树驱动假设切换，报告对未收口的任务明确标注 `incomplete`，不再混成 `final`。

### 变更

- 控制面收敛：旧 `/api/ai/orchestrator|pentest/**`、`/api/v1/agent/**` 与四 Agent / branches / verification 一律不许恢复，能力重写成 runtime 工具；
- 版本线由 CP 阶段计划转为 P 系列（对应 tag `v7.0.0` / `v7.0.1-llm-core` / `v7.0.2-llm-core-autoapprove`）。

## 6.0.0 (2026-10-30)

### 新增

- **P6 OOB 服务**：Redis 存 token + callback 收口，DNS 监听走容器内 5353，盲 SSRF / 盲命令注入的回连直接落 `task_evidence`（L4），不再只靠回显；
- **P8 RAG 经验库可信化**：trust / ttl / acl / conflict 四条规则，投毒文档只进 data 段、system 段恒为常量，冲突条目显式标记；
- **业务分支入口**：backend 补 `business/analyze` 代理，前端加业务分支入口（CP-6 能力重写为 runtime 工具，不 import 旧 `app/agents/**`）。

### 修复

- CP-4 / CP-5 / CP-6 非靶机缺口清零，全量 718 项通过（对应 tag `v6.0-harden`）。

### 变更

- 验收脚本与能力矩阵补齐（cp4 95 / cp5 62 / cp6 64 项），阶段推进改成"脚本 + 矩阵条目"先行的口径。

## 5.0.0 (2026-10-19)

### 新增

- **P5 报告闭环**：`ReportFinalizer` 九段 + `five_lens`，Claim / Experiment / PoC 三张表（V27）串起"发现 → 验证 → 复现"；
- **PoC 真回放**：按 PoC 真发请求并匹配 `expected_result`，越界目标 replay 直接 409 `SCOPE_DENIED` 且不落证据；
- **PDF 导出**：WeasyPrint + 中文字体（fonts-noto-cjk）渲染，并对提取文本做抽检，中文不再乱码；
- **断点续跑**：任务中途停止或异常后从最后一步续跑，重跑不重复入库（P5-10）；
- **会话与证据前端**：会话管理视图、验证码暂停卡、证据抽屉、恢复按钮（M10）。

### 修复

- 补 `http_exchange` / `ai_session` 两张表与内部 API，主密钥轮换走独立 runner（M1）。

### 变更

- 5.0 正式版：M1–M11 全部完成，123 项测试通过（对应 tag `v5.0-release`）。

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
