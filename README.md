# Sentinel-X V3.0 Docker 一键部署

> **V4.0 结构变更提示（2026-09）**：本项目已完成工程化重构——
> **Docker 部署资产已迁移至独立仓库 [`sentinel-docker/`](sentinel-docker/README.md)**
> （compose / deploy.sh / deploy.ps1 / rollback.sh / health-check.sh / mysql / prometheus / nginx / env），
> 本仓库仅保留业务源码（`engine` / `ai-platform` / `sentinel-x` / `sentinel-x-engine` /
> `sentinel-x-frontend` / `docs` / `migration` / `scripts`）。
> 镜像版本升级为 `4.0`；3.0 → 4.0 升级指引见
> [docs/upgrade/Sentinel_3.0_to_4.0_upgrade.md](docs/upgrade/Sentinel_3.0_to_4.0_upgrade.md)。
> 下文中的 3.0 部署说明仅供历史参考。

Sentinel-X 是一个自动化安全扫描平台，由四个业务组件与三个基础设施组成：

| 组件 | 技术栈 | 镜像 | 说明 |
| --- | --- | --- | --- |
| frontend | Vue3 + Vite + TS / Nginx 1.25 | `sentinel-x/frontend:3.0` | 静态站点 + HTTPS + `/api` 反向代理 |
| backend | Spring Boot 3.5 / Java 17 | `sentinel-x/backend:3.0` | REST API，暴露 `/actuator/prometheus` |
| engine | Python 3.11 (asyncio + aio-pika) | `sentinel-x/engine:3.0` | 从 RabbitMQ 消费扫描任务 |
| mysql | MySQL 8.0 | 官方镜像 | 业务数据库，首次启动自动执行 `init.sql` |
| redis | Redis 7 | 官方镜像 | 缓存 / 任务幂等 |
| rabbitmq | RabbitMQ 3（management） | 官方镜像 | 任务队列 `scan_task_queue` / 结果队列 `scan_result_queue` |

## 部署架构

```
                        ┌──────────────────────────────┐
   用户浏览器 ──HTTPS──▶ │ frontend (Nginx 1.25)        │
                        │  80→443 跳转  /api ──proxy──┐ │
                        └─────────────────────────────┼─┘
                                                      ▼
   Prometheus ──▶ 127.0.0.1:8080 ──▶ backend (Spring Boot, 非 root)
                                          │   │   │
                    sentinel-net 内部网络 │   │   │
                                          ▼   ▼   ▼
                                   mysql / redis / rabbitmq
                                          (均不暴露宿主机端口)
                                          │
                             engine (Python 3.11, 非 root)
                             从 RabbitMQ 消费任务，Redis 做幂等
```

所有服务运行在自定义网络 `sentinel-net` 中；数据库、Redis、RabbitMQ 无宿主机端口映射（可在
`docker-compose.yml` 中取消注释 `127.0.0.1` 调试端口）；backend 通过 `127.0.0.1:8080`
供外部 Prometheus 抓取 `/actuator/prometheus`。MySQL、Redis、RabbitMQ、backend 均定义
了 healthcheck，backend 与 engine 通过 `depends_on: condition: service_healthy` 等待依赖就绪。

## 一键部署（推荐）

只需一条命令，脚本会自动完成：环境检查 → 生成 `.env`（填充强随机密码与 JWT Secret）→
准备 TLS 证书（缺失时生成自签名证书）→ `docker compose up -d --build` → 等待全部服务
健康 → 输出访问地址与默认账号。

**Linux / macOS / Git Bash：**

```bash
./deploy.sh
```

**Windows PowerShell（无需手动编辑任何文件）：**

```powershell
powershell -ExecutionPolicy Bypass -File deploy.ps1
```

部署成功后脚本会输出访问地址（`https://localhost`）、管理员初始账号信息以及
Prometheus 指标地址。**管理员初始密码由脚本随机生成**（写入 `.env` 的
`ADMIN_PASSWORD`，脚本执行结束会在摘要中打印一次），且系统对初始密码强制
"首次登录修改"——不修改无法正常使用。
自动生成的敏感信息仅保存在项目根目录的 `.env` 与 `certs/` 中，二者均已加入 `.gitignore`。

## AI 功能（AI 中台，默认随一键部署启动）

Sentinel-X V3.0 内置 AI 智能分析中台（`ai-platform/`，FastAPI + Qdrant + Redis），
提供 **JS 证据 AI 深度分析**（业务逻辑漏洞：IDOR / 越权 / 隐藏 API / 逻辑绕过 / 硬编码密钥）、
**RAG 知识库问答**（AI 助手页）、**AI 漏洞解读**（漏洞详情页）、**批量扫描结果归纳**，
以及 **五维一体 AI 安全研判体系**（见下节）。
AI 中台与 Qdrant 向量库已加入 `docker-compose.yml` 默认服务组，`docker compose up -d` 即随
主栈启动；未配置 `OPENAI_API_KEY` 时 LLM 相关接口自动降级为规则引擎/知识库摘录，功能仍可用。

### 五维一体 AI 安全研判体系

| 模块 | 能力 | 指南 |
| --- | --- | --- |
| 一 · 开发者思维库 | 35 篇"开发者思维模式"知识库 + 思维匹配推理，从开发者视角预判漏洞与风险模块 | [docs/developer-mindset-guide.md](docs/developer-mindset-guide.md) |
| 二 · 人工研判信号化 | 人工研判 CRUD（归属校验/缓存/限流）+ 异步转化为 AI 训练信号 | [docs/expert-signal-guide.md](docs/expert-signal-guide.md) |
| 三 · AI 黑盒数据流追踪 | 浏览器捕获 Fetch/XHR → 关键词标注 → 数据流图 → AI 越权推理 → 黑盒测试自动执行 | [docs/dataflow-tracking-guide.md](docs/dataflow-tracking-guide.md) |
| 四 · 心理学研判模型 | AI 代码检测（先剔除 AI 代码）+ 大五人格等心理学画像 → 缺陷预判 → 测试优先级 | [docs/psychology-model-guide.md](docs/psychology-model-guide.md) |
| 五 · 自进化知识库 | 用户案例强制脱敏 → 质量评分 → 审核 → 入库 Qdrant，知识库随使用增长 | [docs/knowledge-contribution-guide.md](docs/knowledge-contribution-guide.md) |

前端集成：漏洞详情页新增「人工研判 / 数据流分析 / 开发者思维 / 心理学画像」四个标签页；
AI 助手页新增「多维研判分析」；报告页 AI 归纳新增「五维研判增强」。
监控指标：`dev_mindset_match_count`、`expert_signal_count`、`dataflow_capture_count`、
`psychology_analysis_count`、`knowledge_contribution_count`、`ai_code_detection_count`。

### AI 相关接口（五维新增部分）

| 接口（经后端代理 `/api/ai/**`） | AI 服务原始路径 | 说明 |
| --- | --- | --- |
| POST /api/ai/analyze-dev-mindset | /api/v1/analyze-dev-mindset | 开发者思维模式匹配与漏洞预判（模块一） |
| POST /api/ai/extract-keywords | /api/v1/extract-keywords | 捕获请求/页面 → 业务关键词语义标注（模块三） |
| POST /api/ai/analyze-dataflow | /api/v1/analyze-dataflow | 数据流图 → 越权风险发现与测试建议（模块三） |
| POST /api/ai/detect-ai-code | /api/v1/detect-ai-code | AI 生成代码检测（五特征加权，模块四） |
| POST /api/ai/analyze-developer-psychology | /api/v1/analyze-developer-psychology | 开发者心理学画像与缺陷预判（模块四，结果脱敏聚合） |
| POST /api/v1/convert-expert-signal | —（后端内部异步调用） | 人工研判记录 → AI 训练信号（模块二） |
| POST /api/v1/ingest-contribution | —（审核通过后异步调用） | 脱敏案例 → 知识文档入库 Qdrant（模块五） |
| GET /api/v1/knowledge-stats | — | 知识库统计（文档数/chunk 数/漏洞类型覆盖，模块五） |

### AI 功能配置

```bash
# 1. 准备环境变量（AI 相关段落见 .env.example 的「AI 中台」章节）
#    OPENAI_API_KEY 未配置时，LLM 相关接口自动降级为规则引擎/知识库摘录，功能仍可用
cp .env.example .env    # 按需填写 OPENAI_API_KEY / OPENAI_BASE_URL / LLM_MODEL

# 2. 一键部署已默认包含 AI 中台与 Qdrant，无需额外操作
docker compose up -d --build

# 3. 导入/扩展知识库（容器内预置全部文档；含 dev_mindset 35 篇与 psychology 5 篇）
docker exec sentinel-ai python scripts/import_knowledge.py
```

独立部署 AI 服务时，在 `.env` 中将 `AI_SERVICE_URL` 改为实际地址（如
`http://<宿主机IP>:8100`），AI 服务本地裸机运行方式：

```bash
cd ai-platform
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8100
```

### AI 服务接口一览

| 接口（经后端代理 `/api/ai/**`） | AI 服务原始路径 | 说明 |
| --- | --- | --- |
| POST /api/ai/analyze-js | /api/v1/analyze-js | JS 证据深度分析（AST 特征提取 + LLM），结果落库为 AI_ANALYSIS 证据 |
| POST /api/ai/analyze-crypto | /api/v1/analyze-crypto | JS 密码学审计（硬编码密钥/固定 IV/弱算法识别） |
| POST /api/ai/analyze-vuln | /api/v1/analyze-vuln | 漏洞深度分析：原理/触发条件/动态风险评分(1-10)/攻击路径/影响范围/分步修复/CWE |
| POST /api/ai/chat | /api/v1/chat | RAG 知识库问答（多轮对话，回答附引用来源） |
| POST /api/ai/search | /api/v1/search | 知识库混合检索（向量 + BM25 + Rerank） |
| POST /api/ai/generate-rule | /api/v1/generate-rule | 检测规则草案生成（regex 自动编译校验） |
| POST/GET/PUT/DELETE /api/ai/rule-templates | — | 规则模板持久化闭环：保存（AI 草案确认入库/人工录入）、分页查询、启用/停用、同步标记（status=enabled+sync_time，引擎按此增量拉取）、删除 |
| POST /api/ai/summarize-scan | /api/v1/summarize-scan | 扫描任务归纳（后端校验任务归属并从任务结果提取漏洞） |
| POST /api/ai/assess-authz | /api/v1/assess-authz | 越权研判：授权态 vs 匿名态响应对比 |
| POST /api/ai/fuse-evidence | /api/v1/fuse-evidence | 多源证据融合置信度评分（类型加权 + LLM 推理） |
| GET /metrics | /metrics | AI 服务 Prometheus 指标（请求量/延迟/错误率/LLM 调用） |

### AI 功能使用指南（用户手册）

| 功能 | 入口 | 使用方法 |
| --- | --- | --- |
| JS 业务逻辑深度分析 | 漏洞管理 → 漏洞详情 → 业务逻辑分析 | 每条 JS 分析证据点击「AI 深度分析」，结果卡片显示风险类型/置信度/修复建议；重复点击为重新分析（更新证据） |
| 密码学审计 | 漏洞详情 → 密码学审计 | 选择 JS 证据后点击「开始审计」，识别 CryptoJS/WebCrypto 用法、硬编码密钥与固定 IV；**结果保存为 AI_ANALYSIS 证据（sub_type=crypto_audit），刷新/重开可回显，可溯源** |
| AI 漏洞解读 | 漏洞详情 → AI 漏洞解读 | 点击「开始解读」获取原理、触发条件、风险评分(1-10)、攻击路径、影响范围、分步修复与代码级建议 |
| 多源证据融合评分 | 漏洞详情 → AI 漏洞解读 → 底部 | 点击「多源证据融合评分」，汇总该漏洞全部证据输出综合置信度与推理说明 |
| 引擎 AI 辅助研判 | 扫描引擎（自动） | 引擎授权渗透检测自动调用：越权对比（assess-authz）与多源证据融合（fuse-evidence）结果写入漏洞证据（ai_assessment/ai_fusion 字段），AI 服务不可用时自动关闭（fail-open） |
| 安全运维问答 | AI 助手页面 | 多轮对话提问安全知识，回答附带知识库引用来源 |
| 扫描结果 AI 归纳 | 扫描报告 → 报告行「AI 归纳」 | 后端校验任务归属后自动提取任务结果漏洞，输出整体归纳/风险分布/重点发现/修复建议 |

防护说明：全部 AI 接口要求登录（JWT），漏洞/任务类操作校验资源归属；按用户限流
（`AI_RATE_LIMIT_PER_MINUTE`，默认 30 次/分钟，超限返回 429）；AI 服务侧并发信号量
与代理超时（3s/60s）保护后端不被慢响应拖垮。AI 服务不可用时，分析/问答自动降级为
规则引擎与知识库摘录，功能可用性不受影响；引擎侧 AI 辅助研判同理（fail-open）。

### 真实 LLM 配置与回归（DeepSeek / 通义千问）

AI 服务兼容一切 OpenAI 协议模型，推荐国内模型（详见 `ai-platform/.env.example` 注释）：

```bash
# DeepSeek：OPENAI_BASE_URL=https://api.deepseek.com/v1  LLM_MODEL=deepseek-chat
# 通义千问：OPENAI_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1  LLM_MODEL=qwen-plus
# 配置到 .env 后重启：docker compose up -d ai-platform
```

配置完成后执行一键回归（校验全部接口的结构化契约、内容质量与耗时）：

```bash
python ai-platform/scripts/llm_regression.py --url http://127.0.0.1:8100
```

监控：AI 服务暴露 `/metrics`（Prometheus 格式），`prometheus/prometheus.yml` 已包含
`sentinel-x-ai-platform` 抓取任务；关键指标 `ai_platform_requests_total`、
`ai_platform_request_latency_seconds`、`ai_platform_llm_calls_total`。
并发性能验证：`cd ai-platform && python scripts/perf_test.py --concurrency 100`。

## 手动部署（不推荐普通用户使用）

以下步骤保留给需要精细控制每个环节的运维人员；普通用户请使用上方一键部署。

### 1. 准备环境变量

```bash
cd D:\sentinel\projects
copy .env.example .env     # Linux/macOS: cp .env.example .env
```

编辑 `.env`，将**所有** `ChangeMe_` 占位符替换为强随机值：

```bash
# Git Bash / Linux / macOS
openssl rand -base64 32    # MYSQL_ROOT_PASSWORD / MYSQL_PASSWORD / REDIS_PASSWORD / RABBITMQ_DEFAULT_PASS
openssl rand -base64 64    # JWT_SECRET（至少 32 字节）

# PowerShell 替代方案
# [Convert]::ToBase64String((1..32 | ForEach-Object { Get-Random -Maximum 256 }))
```

### 2. 放置 TLS 证书（可选）

把正式证书放到 `./certs/`：

```
certs/fullchain.pem   # 证书链
certs/privkey.pem     # 私钥
```

> 若目录中无证书，frontend 容器启动时会自动生成**自签名证书**保证开箱可用，
> 浏览器会提示不受信任，生产环境务必替换为正式证书。

### 3. 构建并启动

```bash
docker compose up -d --build
```

首次启动顺序：mysql/redis/rabbitmq 健康检查通过 → backend 启动（自动加载 `init.sql`，
建表 + 默认数据）→ backend 健康检查通过 → frontend 启动；engine 在三个基础设施健康后启动。

### 4. 验证

```bash
docker compose ps                    # 全部 healthy / running
docker compose logs -f backend       # 观察启动日志
curl -k https://localhost            # 前端页面
curl http://127.0.0.1:8080/actuator/health      # 后端健康
curl http://127.0.0.1:8080/actuator/prometheus  # Prometheus 指标
```

浏览器访问 `https://localhost`（或你的域名），使用管理员登录：

- 用户名：`admin`
- 初始密码：部署脚本随机生成（见 `.env` 的 `ADMIN_PASSWORD`；未用部署脚本时
  为默认值 `Admin@SentinelX2026`，仅供快速体验）
- **无论哪种来源，首次登录都会被系统强制要求修改密码**（`must_change_password` 机制）

### Prometheus 抓取配置示例

```yaml
scrape_configs:
  - job_name: sentinel-x-backend
    metrics_path: /actuator/prometheus
    static_configs:
      - targets: ["<宿主机IP>:8080"]   # backend 仅绑定 127.0.0.1，Prometheus 需与之同机或经反代
```

## 数据库升级

- **首次部署**：无需手工操作，MySQL 容器初始化时自动执行根目录 `init.sql`
  （始终包含最新表结构）。
- **存量环境升级**：表结构变更通过 `migration/V*.sql` 编号脚本管理，
  按序号从小到大执行一次，步骤与规则见 [migration/README.md](migration/README.md)：
  ```bash
  # 例：应用 V2 迁移
  docker exec -i sentinel-mysql sh -c 'exec mysql -uroot -p"$MYSQL_ROOT_PASSWORD" sentinel_x'     < migration/V2__user_must_change_password_and_evidence_index.sql
  docker compose up -d backend
  ```
- 升级前务必备份：`docker exec sentinel-mysql sh -c 'exec mysqldump -uroot -p"$MYSQL_ROOT_PASSWORD" sentinel_x' > backup.sql`

## 监控告警

Prometheus 与 Grafana 通过独立 override 文件启用（不改动主 docker-compose.yml）：

```bash
# .env 中设置 Grafana 管理密码
echo GRAFANA_ADMIN_PASSWORD=<强随机值> >> .env

docker compose -f docker-compose.yml -f docker-compose.monitoring.yml up -d prometheus grafana
```

- Prometheus：`http://127.0.0.1:9090`，抓取配置 `prometheus/prometheus.yml`
  （默认抓 `host.docker.internal:8080`，兼容后端在宿主机直跑；compose 全栈可改为 `backend:8080`）；
- Grafana：`http://127.0.0.1:3000`（仅绑定本机回环），添加数据源 `http://prometheus:9090`；
- 告警规则：`prometheus/alerts.yml`（服务 down、引擎离线、队列积压、5xx 错误率、Redis 内存），
  通知渠道在 Grafana Alerting 中配置；
- 后端指标端点 `/actuator/prometheus` 已在安全链路放行（仅 127.0.0.1/内网可达）。

## 公网上线检查清单

正式暴露公网前逐项核对（当前运行态的核查结果见各项说明）：

**1. 强制 HTTPS**
- [ ] compose 部署：nginx 80→443 强制跳转已内置（`frontend/nginx.conf`），证书放 `certs/`；
      隧道部署：确认 cpolar/ngrok 使用 https 入口。
- [ ] 不要把后端 8080 直接映射公网（compose 中仅绑定 `127.0.0.1:8080`）。

**2. 密钥与默认口令**
- [ ] `JWT_SECRET`：启动自检 `InsecureConfigWarner` 会拦截默认值——IDE 直跑请在环境变量注入
      `openssl rand -base64 64` 生成的随机值；生产开启 `security.enforce-strict-config=true`
      后存在默认密钥将**拒绝启动**。
- [ ] `MYSQL_PASSWORD`/`REDIS_PASSWORD`/`RABBITMQ_DEFAULT_PASS`：全部经 `.env` 注入强随机值
      （`application.yml` 已支持环境变量覆盖，无需改代码）。
- [ ] `.env`/`backups/` 已加入 `.gitignore`，确认未提交版本库。

**3. 管理员密码策略**
- [ ] `must_change_password` 机制已生效：首次登录/被重置后后端拦截器硬拦截业务接口，
      仅放行改密等白名单（`MustChangePasswordInterceptor`）。
- [ ] 管理员初始密码由 deploy 脚本随机生成（无固定弱密码回退，占位密码在重哈希前无法登录）。
- [ ] 清理/禁用生产环境的测试账号（如 visualcheck 等），或将其 `status` 置 0。

**4. 暴露面收敛**
- [ ] compose 部署：mysql/redis/rabbitmq 无任何宿主机端口映射（本套件默认如此，
      调试端口仅可临时绑定 `127.0.0.1`）。
- [ ] IDE/裸机直跑场景（本机实测）：Redis 容器发布在 `0.0.0.0:6379` 且**无密码**、
      RabbitMQ `0.0.0.0:5672/15672` 且为 guest 管理员、原生 MySQL 监听 `0.0.0.0:3306`
      且 root/root —— 公网开放前必须处理：Redis 重启加 `--requirepass`、RabbitMQ 创建
      独立账号并停用 guest/不发布 15672、MySQL 配置 `bind-address=127.0.0.1` 并改强口令，
      或直接切换到 compose 全栈部署（以上已全部内置）。
- [ ] Windows 防火墙仅放行前端端口（80/443/隧道端口）。

**5. 监控告警**：按上文"监控告警"章节启用；关注 `alerts.yml` 中引擎离线与队列积压规则。

**6. 备份**
- [ ] 手动备份：`./scripts/backup-db.sh [保留天数]`（Windows：`scriptsackup-db.ps1`），
      自动探测 compose 容器 / 宿主机 mysqldump / 本地 mysql:8 镜像三种形态；
- [ ] 定时任务：crontab `0 3 * * *`（示例见脚本头注释）或 Windows 计划任务（见 ps1 头注释）；
      备份输出 `backups/`（已 gitignore），按保留天数自动清理。

## 目录结构

```
projects/
├── deploy.sh                 # 一键部署脚本（Linux/macOS/Git Bash）
├── deploy.ps1                # 一键部署脚本（Windows PowerShell）
├── .gitignore                # 排除 .env、certs/ 等敏感文件
├── docker-compose.yml        # 编排文件（6 个主栈服务 + ai/qdrant 可选 profile + sentinel-net 网络）
├── .env.example              # 环境变量模板（含 AI 中台段落，占位符均带 ChangeMe_ 前缀）
├── init.sql                  # 首次建库脚本：13 张表 + 默认角色/权限/管理员
├── backend/Dockerfile        # Maven 多阶段构建，非 root 运行
├── frontend/Dockerfile       # Node 22 构建 → Nginx 1.25 运行
├── frontend/nginx.conf       # HTTPS、HTTP 跳转、try_files、/api 反代
├── frontend/entrypoint.sh    # 缺证书时自动生成自签名证书
├── engine/Dockerfile         # python:3.11-slim，非 root 运行
├── ai-platform/              # AI 中台（FastAPI）：知识库检索 / 业务逻辑漏洞分析 / RAG 问答
│   ├── app/                  # 应用代码（routers / services / kb / LLM 封装 / 规则引擎）
│   ├── knowledge/            # Markdown + YAML front matter 知识文档（含编写规范）
│   ├── scripts/              # import_knowledge.py 导入脚本、perf_test.py 压测脚本
│   └── Dockerfile            # python:3.11-slim，非 root 运行
├── certs/                    # TLS 证书目录（部署时创建）
├── sentinel-x/               # 后端源码（构建上下文）
├── sentinel-x-frontend/      # 前端源码（构建上下文）
└── sentinel-x-engine/        # 引擎源码（构建上下文）
```

## 常用运维命令

```bash
docker compose down               # 停止（保留数据卷）
docker compose down -v            # 停止并删除数据卷（危险：删除全部数据）
docker compose up -d --build backend   # 仅重建后端
docker compose logs -f engine     # 跟踪引擎日志
docker compose restart engine     # 重启引擎
# ---- AI 中台（默认随主栈启动）----
docker compose up -d --build ai-platform qdrant   # 启动/更新 AI 中台
docker exec sentinel-ai python scripts/import_knowledge.py    # 导入/刷新知识库
docker compose logs -f sentinel-ai                            # 跟踪 AI 服务日志
```

## 安全措施清单

- 数据库 / Redis / RabbitMQ 不映射宿主机端口（仅可按需打开 127.0.0.1 调试端口）
- MySQL/Redis/RabbitMQ 均启用密码认证；Redis AOF 持久化
- backend、engine 容器以非 root 用户（uid 10001/10002）运行
- Nginx 强制 HTTPS（TLS 1.2/1.3）、安全响应头（HSTS、X-Frame-Options、nosniff 等）
- 全部敏感配置经 `.env` 注入，不入镜像、不入版本库
- 引擎插件沙箱默认开启（子进程隔离 + 超时 kill + 内存/CPU 限额）
- 健康检查 + `service_healthy` 依赖，避免依赖未就绪导致的启动竞态

## 注意事项（需人工确认）

1. **生产证书**：一键部署生成的自签名证书仅供测试，生产环境必须替换为 CA 签发证书
   （放入 `certs/` 后 `docker compose restart frontend`）。
2. **修改默认密码**：`.env` 中全部 `ChangeMe_` 占位符；管理员初始密码由部署脚本
   随机生成且首次登录强制修改（后端拦截器硬拦截业务接口）。系统**不存在固定的弱密码
   回退路径**：BCrypt 哈希生成失败时走"占位密码 + 后端启动重哈希"模式，
   占位密码在重哈希完成前无法用于登录。
3. **数据库迁移**：`init.sql` 仅在**首次**创建数据卷时执行；后续表结构变更按
   `migration/` 中的编号脚本执行（见上文"数据库升级"章节），然后重启 backend。
   V2 起的迁移脚本均为幂等设计（可重复执行，已通过 MySQL 8.4 升级演练验证）。
4. **JWT 有效期**：`.env.example` 默认 access token 24 小时，生产请使用
   `.env.production` 模板（30 分钟）。
5. **内网穿透 / 公网访问**：后端 CORS 白名单默认仅 `localhost:5173/3000/8081`。
   通过隧道域名访问时，登录（POST）会被 CORS 以 403 拒绝、前端提示"没有权限访问"
   （GET 不带 Origin 头所以验证码/页面能正常显示，具有迷惑性）。解决：
   - 后端启动环境变量 `CORS_ALLOWED_ORIGINS` 加入隧道完整来源（协议+域名，如
     `https://abc.tunnel.example.com`），多个逗号分隔；
   - 隧道子域名不固定时可用通配：`CORS_ALLOWED_ORIGINS=https://*.tunnel.example.com`
     或临时放开 `CORS_ALLOWED_ORIGINS=*`（仅限演示环境，禁止生产）；
   - `.env` 部署方式则直接修改 `CORS_ALLOWED_ORIGINS` 后 `docker compose up -d backend`。
6. **RabbitMQ vhost**：引擎代码固定使用默认 vhost `/`，`.env` 中请保持
   `RABBITMQ_DEFAULT_VHOST=/`，除非同步修改引擎 `core/mq_client.py`。
6. **前端构建使用 Node 22**：项目使用 Vite 8，官方要求 Node ≥ 20.19，Node 18 无法构建。
7. **引擎扫描能力**：容器内 scapy 依赖内核 NET_RAW 能力（Docker 默认授予）；端口扫描
   的 SYN 扫描等特性在某些受限环境可能降级。
