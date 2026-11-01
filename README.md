# AIAS 7.0 源码仓库

AIAS 是一体化网络安全扫描与 AI 辅助研判平台。本仓库为 **7.0 版本**，产品正式名 **AIAS**（原 Sentinel-X）；当前状态以 [docs/audit/CANONICAL.md](docs/audit/CANONICAL.md) 和 [docs/audit/AIAS-7.0-REMEDIATION-PLAN.md](docs/audit/AIAS-7.0-REMEDIATION-PLAN.md) 为准，不再以旧交接文档中的“完成”声明作为验收依据。

> **部署仓库独立存放**：Docker 编排、一键部署/回滚/健康检查脚本位于 `../sentinel-docker/`（独立 Git 仓库）。
> 7.0 升级指引见 [docs/upgrade/AIAS_7.0_upgrade.md](docs/upgrade/AIAS_7.0_upgrade.md)。
> 历史 5.0 安全审查见 [docs/upgrade/5.0-security-review.md](docs/upgrade/5.0-security-review.md)。

## 一、AIAS 7.0 核心变化

- 产品/UI/部署/数据库统一为 **AIAS 7.0**；Java package 暂保持 `com.sentinel.sentinel_x`，降低迁移风险。
- Docker：project `aias`、容器 `aias-*`、镜像 `aias/*:7.0`；数据库 `aias`。
- P1：审批落库、once/task、自动续跑、只读方法拦截、预算按 task 计数、kaptcha 移除。
- P5：16 个域包均有 ≥5 条 lab；工具 81。
- P7：CTFWorkflow + CLI + `POST /api/v1/ctf/run`，支持 solve 超时/附件上限。
- 安全：Spring Boot 4.1.2 / Spring Framework 7.0.9、Tomcat 11、Jackson 3 Web + Jackson 2 业务兼容、Log4j 2.26.1、libbrotli1 补丁。

---

## 二、5.0 核心变化（4.0 → 5.0，历史）

| 维度 | 4.0 | 5.0 |
|---|---|---|
| Agent 能力 | 只有"眼睛"（爬取 + 静态分析） | 眼睛 + 手 + 记忆 + 策略 + 协作 |
| 请求 | 固定 Header/Method | 任意 Header/Method/Body/Cookie/HTTP 版本/TLS |
| 浏览器 | 无 | Playwright 按需拉起（HAR/JS/XHR/WS/截图/动态 Hook） |
| 会话 | 无 | 多身份并行 + AES-256-GCM 加密存储 + 自动登录 + CSRF 提取 |
| 五维 | 强制输出，无数据也输出 | 假设生成 + 数据充分性门控（`insufficient_data`） |
| 验证码 | 无链路 | 暂停 → 用户输入 → 恢复（SSE `pause`/`resume`） |
| 业务逻辑 | 无 | 多步剧本 + 越权/IDOR 模板 + 精确断点恢复 |
| Engine 与 AI | 互不感知 | Engine 保留独立通道，AI 走新请求引擎 |
| 证据 | 绑定漏洞 | `http_exchange` 独立表，探测请求可存，假设绑定 `exchangeId` |
| 工具数 | 8 | 15（新增 `http_request` / `browser_capture` / `session_create` / `session_switch` / `mutate_compare` / `evidence_get` / `captcha_submit`） |

---

## 三、架构

┌──────────────────────────────────────┐
用户浏览器 ──HTTPS──▶ │ frontend (Nginx 1.25) │
│ 80→443 /api ──proxy──┐ │
└───────────────────────┼───────────────┘
▼
Prometheus ──▶ 127.0.0.1:8080 ──▶ backend (Spring Boot 3.x / Java 17)
│ │ │
sentinel-net 内部网络 │ │ │
▼ ▼ ▼
mysql / redis / rabbitmq
│
┌─────────────┴─────────────┐
▼ ▼
engine (Python 3.13) ai-platform (FastAPI / Python 3.11)
传统扫描插件 + 漏洞引擎 Agent 编排 / LLM / 五维假设
从 RabbitMQ 消费任务 + qdrant 向量库
（独立通道，与 AI 互不感知） + Playwright（按需拉起）

---

## 四、技术栈总结

### 3.1 运行时

| 组件 | 语言/版本 | 职责 | 容器 |
|---|---|---|---|
| Backend | Java 17 + Spring Boot 3.x + MyBatis-Plus + Spring Security | REST API、认证、权限、事务、Service | sentinel-backend |
| AI 服务 | Python 3.11 + FastAPI + uvicorn + Pydantic | Agent 编排、LLM 调用、五维分析、请求引擎 | sentinel-ai |
| Engine | Python 3.13 + aiohttp + aio-pika + scapy | 传统扫描插件（27 个）、漏洞引擎（9 个） | sentinel-engine |
| Frontend | Vue 3 + Vite + Element Plus | 用户界面 | sentinel-frontend |
| MySQL | 8.0 | 主数据库 | sentinel-mysql |
| Redis | 7-alpine | 缓存、限速 | sentinel-redis |
| RabbitMQ | 3-management | 任务队列 | sentinel-rabbitmq |
| Qdrant | v1.12.4 | 向量库（知识库） | sentinel-qdrant |
| Nginx | 1.25.5 | 反向代理、静态资源 | 与 frontend 同容器 |
| Playwright | 1.64（`>=1.40`） | 浏览器采集 | 内嵌 sentinel-ai |

### 3.2 AI 相关

| 项 | 值 |
|---|---|
| LLM Provider | DeepSeek（OpenAI 兼容 API） |
| 用户 BYOK | 支持，AES-256-GCM 加密存 `user_ai_config` |
| 加密密钥 | `AI_CONFIG_ENCRYPT_KEY`（环境变量，Base64 32 字节） |
| 内部服务 Token | `INTERNAL_API_TOKEN`（环境变量） |
| Agent 框架 | 自研（planner + executor + task_registry） |
| SSE 流 | `/api/v1/agent/users/{user_id}/tasks/{task_id}/stream` |
| 人工干预 | `push_intervention` → `intervene_queue` |
| 暂停/恢复 | SSE `pause`/`resume` + `POST .../resume` + `POST .../restart`（断点） |

### 3.3 硬件约束（生产部署）

| 项 | 值 |
|---|---|
| 主机 | 2 核（Intel Xeon Platinum，1 物理核 + 2 线程） |
| 内存 | 3.5GB 总，调优后可用约 1.8GB |
| Swap | 0（**禁止**） |
| 磁盘 | 40G 总，可用 17G |
| 并发策略 | 串行优先，浏览器单实例按需拉起 |

---

## 五、模块详解（M1-M11）

### M1 基础设施

**目标**：资源腾挪 + 数据表 + AI→Backend 通信。

**产出**：
- `http_exchange` 表（证据，含 `tls_info`/`artifact_path`/`console_log`）
- `ai_session` 表（加密会话，`uk_user_session` 唯一键）
- 后端内部接口 `/api/internal/evidence/**`、`/api/internal/ai-session`
- 前端接口 `/api/evidence/**`、`/api/ai-session/**`
- `AiConfigKeyRotationRunner`（密钥轮换，幂等）
- MySQL 调优：`innodb-buffer-pool-size=96M` + `performance-schema=OFF` + `mem_limit: 600m`（444MB → 119MB）
- JVM 调优：`-Xms192m -Xmx320m -XX:MaxMetaspaceSize=128m`（替代危险的 `MaxRAMPercentage=75.0`）
- 停 Juice Shop（释放 ~159MB）

### M2 可编程请求引擎

**产出**：`ai-platform/app/collector/`
- `spec.py` — `RequestSpec` / `ResponseSpec` 数据契约
- `http_engine.py` — httpx 单例 + 连接池 + 自动写证据 + Set-Cookie 回填 + loop 检测
- `importer.py` — curl / Burp / HAR → `RequestSpec`
- `exporter.py` — `RequestSpec` → curl / HAR
- `test_http_engine.py` — 20 个用例

### M3 会话管理

**产出**：
- `collector/session.py` — `SessionSpec` / `SessionStore` / 自动登录 / Set-Cookie 解析
- **M3.9** 认证流程缺失检测（无 `Set-Cookie` / `WWW-Authenticate` 时告警）
- **M3.10** CSRF Token 自动提取（form hidden / meta / JS 三种来源）
- 4 个会话工具：`session_create` / `session_switch` / `session_list` / `captcha_submit`

### M4 AI 工具面扩展

**产出**：`tools.py` 从 8 个扩到 15 个
- `http_request`（任意 Header/Method/Body/HTTP 版本/TLS/session）
- `browser_capture`（HAR/JS/XHR/WS/截图/hook）
- `session_create` / `session_switch`
- `mutate_compare`（变异 + 差分）
- `evidence_get`
- `captcha_submit`

**planner.py 系统提示词重写**：移除强制五维、加数据充分性门控、加 `verify:` / `playbook:` 前缀说明。

### M5 验证码暂停链路

**产出**：
- `TaskRegistry` 加 `paused_at` / `pause_reason` / `pause_payload` / `resume_hint` / `timeout_at`
- `collector/captcha.py` — 验证码识别（保守策略，避免误报）
- SSE `pause` / `resume` 事件
- `routers/agent.py` 加 `POST /resume` + `GET /pause-info`
- 5 分钟超时自动 `failed`

### M6 浏览器采集

**产出**：
- `collector/browser_engine.py` — Playwright 按需拉起（单例 + Semaphore）
- HAR / JS / XHR / WebSocket / 截图 / 控制台日志 / sourcemap / 代理
- **M6.10** 动态 Hook 扩展：fetch / XHR / crypto / localStorage / WebSocket / **eval / Function / atob / btoa / getRandomValues / document.cookie**
- `Dockerfile` 固化 Chromium（`PLAYWRIGHT_BROWSERS_PATH=/app/ms-playwright`）+ 14 个系统库
- `mem_limit: 550m` + `shm_size: 256m`

### M7 变异差分

**产出**：
- `collector/mutation.py` — 8 维度变异矩阵（host / method / path / ua / cookie / protocol / contentType / referer）
- `compare_responses` — 状态码 / 长度 / hash / headers / 时间差分
- interesting 行返回 `curl` 供 LLM 复现（自动深入交给 LLM 决策）
- 匿名 vs 登录态差分由 LLM 分两次调用实现（零代码）
- 16 个用例

### M8 五维假设化

**核心决策**：5 个 service（`analyzer` / `crypto_audit` / `dev_mindset` / `psychology` / `dataflow`）**一行不动**，在 `executor` 层统一包装假设 + 门控。

**产出**：
- `_dispatch_analyze_xxx` 5 个门控函数
- `_attach_hypothesis` 统一注入 `hypothesis_id` / `verification_suggestion` / `tool_hint` / `status` / `evidence_ids`
- `_insufficient(reason)` 数据不足返回
- `AgentTask.hypotheses` 假设池
- **M8.5** `verify:<hypothesis_id>` 前缀回填 `evidence_ids`（真实证据绑定）
- 23 个用例

### M9 业务逻辑剧本

**设计**：剧本 = LLM 用已有工具多步调用，`label` 写 `playbook:<scenario>:step<N>:<action>`，`append_event` 自动收集。

**产出**：
- `AgentTask.playbook` 剧本步骤池（含 `stepStatus`）
- `PENTEST_SYSTEM_PROMPT` 加 3 个剧本模板（IDOR / 越权 / 业务流绕过）
- `append_event` 解析 `playbook:` 前缀
- **M9.7-B 精确断点恢复**：
  - `AgentTask.resume_mode` / `playbook_cursor`
  - `TaskRegistry.restart_task()` 计算 cursor
  - `TaskRegistry.get_resume_context()` 提供恢复上下文
  - `run_agent(resume_context=...)` 注入已完步骤
  - `executor._dispatch_http_request` 加 guard 拒绝 `step < cursor`
  - `POST /api/v1/agent/users/{uid}/tasks/{tid}/restart` 端点
  - 前端"从断点继续（stepN）"按钮
- 13 个用例

### M10 前端三块视图

**产出**：
- `views/SessionManager.vue` — 会话 CRUD + 验证
- `components/CaptchaPauseCard.vue` — 验证码暂停卡片（含倒计时）
- `components/EvidenceDrawer.vue` — 证据抽屉（请求/响应/其他三 tab）
- `api/session.js` / `api/evidence.js`
- `AiPentest.vue` 集成：SSE `pause`/`resume` 事件、卡片、抽屉、断点按钮
- `Layout.vue` 加"会话管理"菜单
- `router/index.js` 加 `/session-manager`
- 后端 `AgentProxyService.resumeTask` / `getPauseInfo` + `PentestAgentController` 两个端点

### M11 安全收口

**产出**：
- `.bak` 清理（37 → 0，保留 3 个快照在 `/opt/sentinel/backup/bak-snapshot-*/`）
- git 分类提交（AI 侧 / 后端 / 前端 3 个 commit）
- `default_credentials.json` 审查（2480 条公开厂商字典，非项目泄露，保留）
- 敏感数据扫描（`.bak` 硬编码 / JWT / `.env` 真实值，全部 0 命中）
- `docs/upgrade/5.0-security-review.md`
- `SECURITY.md` / `LICENSE`（Apache 2.0）

---

## 六、技术问题与解决方案（升级实战记录）

本次 4.0 → 5.0 升级在 2 核 3.5G 环境踩过的坑，记录供后续参考。

### 5.1 部署/配置类

| 问题 | 现象 | 根因 | 解决方案 |
|---|---|---|---|
| **`AI_CONFIG_ENCRYPT_KEY` 两容器不一致** | backend 44 字符，ai-platform 空 | `.env` 中 `DEEPSEEK_MODEL=deepseek-chatAI_CONFIG_ENCRYPT_KEY=...` 粘连 | 拆分粘连行 + compose 的 ai-platform 段补 `AI_CONFIG_ENCRYPT_KEY: ${AI_CONFIG_ENCRYPT_KEY:-}` |
| **JVM `MaxRAMPercentage=75.0` 危险** | 无限制容器下按宿主机 3.5G 算约 2.6G | `HostConfig.Memory=0` | 改显式 `-Xms192m -Xmx320m -XX:MaxMetaspaceSize=128m` |
| **MySQL 300m 限制 OOM** | 容器重启循环，`ExitCode=137 OOMKilled` | 实际用量 444MB，300m 不够 | 放宽到 `mem_limit: 600m`，靠 `buffer-pool-size=96M` + `performance-schema=OFF` 压到 119MB |
| **`docker cp` 不能自动建目录** | `Error response: Could not find the file /app/app/clients` | `docker cp` 要求目标目录已存在 | `docker exec mkdir -p` 后再 `docker cp` |

### 5.2 代码类

| 问题 | 现象 | 根因 | 解决方案 |
|---|---|---|---|
| **`planner.py` 多行字符串替换失败** | `IndentationError: unexpected indent (planner.py, line 165)` | 提示词替换脚本漏闭合 `"""`，把 `run_agent` 整段吞进字符串 | 补闭合 `"""`；**规则：改多行字符串文件后立即 `py_compile`，不通过不复制** |
| **`executor.py` helper 未落盘** | `NameError: _dispatch_browser_capture is not defined` | 脚本 `s = s + helper` 后漏 `open().write()` | 补 `open(p, "w").write(s)`；**规则：每个 patch 脚本末尾必须有写入 + print** |
| **`TaskRegistry 未初始化` 抛 RuntimeError** | 测试 `test_http_request_returns_label` 失败 | M9.7 guard 在测试环境调 `get_registry()` | guard 内 `try/except RuntimeError` 降级为 `_t = None` |
| **httpx timeout 注入错误** | `'Timeout' object has no attribute 'get'` | 把 `httpx.Timeout` 塞 `req.extensions["timeout"]` | 改 `client.build_request(..., timeout=httpx.Timeout(spec.timeout))`，`send()` 不接受 `timeout` |
| **httpx client 跨 event loop 复用** | pytest 多个 async 测试，`Event loop is closed` | 单例 client 绑定第一个 loop，后续测试用新 loop | `_ensure_client` 检测 `asyncio.get_running_loop()` 变化，重建 client |
| **pytest-asyncio fixture 不识别 async def** | `AssertionError` in `registry` fixture | `@pytest.fixture` 装饰 `async def` 在 strict 模式下不识别 | 改同步 fixture（`load_from_disk` 在空 tmp 目录无实际异步操作） |

### 5.3 依赖/环境类

| 问题 | 现象 | 根因 | 解决方案 |
|---|---|---|---|
| **Playwright CLI 不在 PATH** | `sh: 1: playwright: not found` | appuser 的 pip 装到 `~/.local/bin`，不在 PATH | 用 `python -m playwright install chromium` |
| **Playwright CDN 400** | `cdn.playwright.dev` 返回 HTTP 400 | CDN 不接受裸 GET（正常） | 设 `PLAYWRIGHT_DOWNLOAD_HOST=https://npmmirror.com/mirrors/playwright` |
| **Chromium 版本漂移** | `requirements.txt` 写 `>=1.40`，镜像里装 1.64（`chromium-1248`），手动验证时 1.47（`chromium-1134`） | 未锁版本 | 5.0.1 待办：锁 `playwright==1.64.0` |
| **Playwright 系统库缺失** | `libnss3.so: cannot open` | `python:3.11-slim` 无 Chromium 依赖 | Dockerfile apt-get 加 14 个库（`libnss3` / `libgbm1` / `libatk*` 等） |
| **`/dev/shm` 64MB 不够** | Chromium `Target page closed` | 容器默认 `/dev/shm` 64MB | compose 加 `shm_size: 256m` |
| **Qdrant 版本不匹配** | 每次启动 `UserWarning: 1.19.1 incompatible with 1.12.4` | 客户端和服务端主版本差 > 1 | 5.0.1 待办：锁 `qdrant-client==1.12.4` 或升级服务端 |
| **Redis `+` 号 URL 编码** | `Redis unavailable, fallback local cache` | 密码含 `+`，Python `redis` 客户端把 `+` 当空格 | 5.0.1 待办：密码 URL 编码 `%2B` 或拆 `REDIS_HOST/PORT/PASSWORD` |

---

## 七、安全设计

### 6.1 认证与授权

- **RBAC 四层**：User / Role / Permission / Resource
- **JWT + refresh token** + device code + 强制改密
- **内部接口**（`/api/internal/**`）走 `X-Internal-Token`（constant-time 比较），不走 JWT
- **前端接口**（`/api/evidence/**` / `/api/ai-session/**`）走 JWT，按 `user_id` 隔离

### 6.2 加密

- `user_ai_config.api_key_enc` / `ai_session.encrypted_data` 均用 **AES-256-GCM**（`ApiKeyEncryptor`）
- 密文格式：`base64(iv[12] || ciphertext || tag[16])`
- 主密钥 `AI_CONFIG_ENCRYPT_KEY`（Base64 32 字节），**backend 与 ai-platform 必须一致**
- 密钥轮换：`AiConfigKeyRotationRunner`（`MIGRATE_AI_CONFIG_KEY=true` 触发，迁移后必须移除开关）

### 6.3 启动自检

`InsecureConfigWarner` 启动时检查：
1. `JWT_SECRET` 是否为默认值
2. 数据库口令是否弱口令（`root` / `123456` / 空）
3. CORS 是否 `*` 全放开

设置 `security.enforce-strict-config=true` 可拒绝启动。

### 6.4 安全审查结论（5.0-rc1）

| 检查 | 结果 |
|---|---|
| `.bak` 硬编码凭据 | 0 命中 |
| `.bak` JWT/Bearer | 0 命中 |
| `.env.example` 真实值 | 0 命中 |
| git 中的 `.env` | 仅 `.env.example` |
| `default_credentials.json` | 2480 条公开厂商字典，非项目泄露 |
| `AI_CONFIG_ENCRYPT_KEY` 一致性 | ✅ 44 字符一致 |

**结论：可发布。** 详见 `docs/upgrade/5.0-security-review.md`。

---

## 八、测试基线

```bash
docker exec sentinel-ai python -m pytest /app/tests/ -m "not slow"
# 123 passed, 2 deselected
模块	用例数	说明
M2 请求引擎	20	RequestSpec/ResponseSpec/http_engine/importer/exporter
M3 会话管理	16	SessionStore/自动登录/Set-Cookie
M4 工具面	8	15 个工具 schema + dispatch
M5 验证码	8	detect_captcha / pause / resume
M6 浏览器	7	5 fast + 2 slow（真实 Chromium）
M7 变异差分	16	8 维度 + 差分
M8 假设生成	23	门控 + 假设 + 证据回填
M9 剧本	13	步骤收集 + 断点恢复
M3/M6 补丁	14	CSRF / auth-flow / hook 扩展
合计	123 fast + 2 slow	
八、部署与迁移
8.1 从 4.0 升级到 5.0
bash
# 1. 备份数据库
docker exec sentinel-mysql sh -c 'exec mysqldump -uroot -p"$MYSQL_ROOT_PASSWORD" --single-transaction sentinel_x' > backup_4.0.sql

# 2. 执行迁移（幂等）
docker exec -i sentinel-mysql sh -c 'exec mysql -uroot -p"$MYSQL_ROOT_PASSWORD" sentinel_x' < migration/V7__http_exchange_and_ai_session.sql

# 3. 统一 AI_CONFIG_ENCRYPT_KEY（backend 与 ai-platform 必须一致）
# 编辑 /opt/sentinel/sentinel-docker/.env，确保只有一行 AI_CONFIG_ENCRYPT_KEY

# 4. 重建容器
cd /opt/sentinel/sentinel-docker
docker compose up -d --force-recreate

# 5. 恢复 docker cp 的文件（若容器重建）
/opt/sentinel/restore-ai-files.sh

# 6. 验证
docker exec sentinel-ai python -m pytest /app/tests/ -m "not slow"
8.2 环境变量清单
见 ai-platform/.env.example 与 SECURITY.md。关键变量：

变量	必需	说明
JWT_SECRET	✅	≥ 32 字节随机
MYSQL_ROOT_PASSWORD	✅	强随机
AI_CONFIG_ENCRYPT_KEY	✅	Base64 32 字节，两容器一致
INTERNAL_API_TOKEN	✅	≥ 32 字节随机
CORS_ALLOWED_ORIGINS	✅	具体域名，禁止 *
PAYMENT_CALLBACK_KEY	接入支付时必需	HMAC-SHA256
BROWSER_MAX_INSTANCES	默认 1	2 核环境必须 1
EVIDENCE_BODY_MAX_BYTES	默认 1048576	证据 body 上限
九、已知遗留（5.0.1 待办）
优先级	项	影响
P1	Redis URL 密码 + 号编码	AI 缓存 fallback，多实例不一致
P1	AI 容器加 volume（/app/data/agent_tasks / /app/data/artifacts）	重建丢任务历史和证据文件
P1	backend 容器 jar 固化（多阶段构建或 entrypoint）	重建需手动 docker cp
P2	Playwright 锁版本 ==1.64.0	未来重建可能不兼容
P2	Qdrant 客户端/服务端版本对齐	API 变动风险
P3	前端端到端自动化测试	当前仅手动验收
十、文档索引
文档	内容
docs/upgrade/5.0-upgrade-plan.md	M1-M11 升级计划
docs/upgrade/5.0-security-review.md	安全审查报告
docs/upgrade/Sentinel_3.0_to_4.0_upgrade.md	3.0 → 4.0 升级
SECURITY.md	漏洞披露流程、安全配置要求
migration/README.md	数据库迁移说明
ai-platform/.env.example	AI 侧环境变量
十一、许可
Apache License 2.0，见 LICENSE。
