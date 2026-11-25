# AIAS 7.0

AIAS（原 Sentinel-X）是一个面向**授权范围内** Web/API 安全测试的一体化平台：Java 后端负责任务、权限、证据、Finding 与报告；Python AI 中台负责规划、工具调用、假设验证与收尾；Vue 3 控制台负责交互与展示。

> 当前定位：**可运行的原型 / 内部演示系统**，不是生产级商业产品。
> 当前状态以 [`docs/audit/CANONICAL.md`](docs/audit/CANONICAL.md)、[`docs/audit/FULL-SYSTEM-AUDIT-2026-11-01.md`](docs/audit/FULL-SYSTEM-AUDIT-2026-11-01.md) 和 [`docs/audit/AIAS-7.0-REMEDIATION-PLAN.md`](docs/audit/AIAS-7.0-REMEDIATION-PLAN.md) 为准，不以旧交接文档里的“完成”声明作为验收依据。

---

## 一、当前版本与技术栈

| 层 | 技术 | 说明 |
|---|---|---|
| 后端 | **Java 17 + Spring Boot 4.1.2 + Spring Framework 7.0.9** | REST、JWT、RBAC、事务、任务/证据/报告接口 |
| 后端组件 | Spring Security、MyBatis-Plus 3.5.18、Jackson 2.21.8、Log4j2 2.26.1 | 业务仍用 Jackson 2；Web 层由 Boot 4 使用 Jackson 3 |
| AI 中台 | Python 3.11 + FastAPI + uvicorn + Pydantic | LLM-Core、工具调用、假设树、证据/报告 |
| 扫描引擎 | Python 3.13 + asyncio + aiohttp + aio-pika + scapy | 独立扫描通道，通过 RabbitMQ 解耦 |
| 前端 | Vue 3 + Vite + TypeScript + Element Plus + Pinia | 任务、树、证据、报告、Session 管理 |
| 数据/中间件 | MySQL 8.0、Redis 7、RabbitMQ 3、Qdrant v1.12.4 | 任务、缓存、队列、向量知识库 |
| 浏览器 | Playwright（Chromium） | 按需拉起，采集 HAR/JS/XHR/WS/截图 |
| 部署 | Docker Compose，project `aias`，容器 `aias-*`，镜像 `aias/*:7.0` | 网络名保留 `sentinel-net` 兼容旧部署 |
| 反向代理 | Nginx | 与 frontend 同容器，80/443 |

---

## 二、仓库结构

```text
AIAS/
├─ backend/              Spring Boot 4.1.2 后端
├─ ai-platform/          FastAPI AI 中台
├─ engine/               Python 扫描引擎
├─ frontend/             Vue 3 控制台
├─ migration/            数据库迁移
├─ docs/
│  ├─ audit/             审计、PITFALLS、FIX-LOG、能力台账
│  ├─ upgrade/           版本升级文档
│  ├─ adr/               架构决策记录
│  ├─ p0/                P0 基准/契约/守卫
│  └─ plan/              7.0 任务计划
└─ README.md
```

部署仓库独立存放：

```text
../AIAS-docker/
```

如果当前仓库在 `D:\projects\AIAS`，部署仓库就是 `D:\projects\AIAS-docker`。

---

## 三、架构

```text
Vue 3 控制台
   │ HTTPS / SSE
   ▼
aias-frontend (Nginx)
   │ /api
   ▼
aias-backend (Spring Boot 4.1.2 / Java 17)
   ├─ JWT + RBAC + 任务 / 证据 / Finding / 报告
   ├─ MySQL / Redis / RabbitMQ
   └─ 内部 Token 调 AI 服务
          │
          ▼
   aias-ai (FastAPI / Python 3.11)
   ├─ LLM-Core：原生 Function Calling
   ├─ TargetModel / Hypothesis / Attempt
   ├─ 请求引擎 / 会话 / 浏览器
   └─ 证据 / Finding / finalizing 报告
          │
          ▼
   aias-engine (Python 3.13)
   └─ 传统扫描插件 + 漏洞引擎（独立通道）

aias-mysql / aias-redis / aias-rabbitmq / aias-qdrant / aias-sandbox
```

关键原则：

- AI 负责决策与工具选择，不直接持有明文凭证；
- 每个结论绑定证据，报告只引用已验证证据；
- 高风险动作走人工审批；
- CAPTCHA/WAF/2FA 只做**暂停 → 人工接管 → 恢复**，不做自动绕过；
- 任务、证据、Finding、报告统一按 `task_id/user_id` 隔离。

---

## 四、7.0 核心变化

- **LLM-Core 原生工具调用**：使用模型原生 `tool_calls`；首轮加载核心工具，其余通过 `tool_search` 渐进发现。
- **树突控制面**：TargetModel / Hypothesis / Attempt；记录 action fingerprint，重复动作拒绝，失败累计 DEAD，自动 pivot。
- **任务状态机**：`planning → running → paused / finalizing → done / stopped / failed`；stop/cancel/error 都走收尾。
- **证据与报告闭环**：HTTP exchange、HAR、JS、截图按任务隔离；Finding/Evidence/Checkpoint/AttackState 统一 UUID 契约。
- **知识库**：本地 CVE、CPE、KEV、EPSS，支持离线刷新与国内社区检索。
- **意图分类**：LLM 主导；本地规则只保留显式约束与故障兜底，避免“靶场/题目”误判为 CTF。
- **前端**：任务队列、树突、证据抽屉、报告、Finding、artifact 展示。

当前规模口径：

```text
核心代码约 143,000 行
Java 305 文件 / 22,059 行
Python 651 文件 / 106,321 行
Vue 32 文件 / 12,045 行
数据库表 38
工具 schema 97
```

---

## 五、快速启动

### 1. 准备

- Docker Desktop（Windows）或 Docker Engine + Compose
- 至少 2 核 / 3.5GB 内存；2 核环境建议串行、浏览器单实例
- 首次部署从 `.env.example` 生成 `.env`，不要提交真实密钥

### 2. 启动

```powershell
cd D:\projects\AIAS-docker
copy .env.example .env    # 首次
.\quickstart.ps1
```

Linux/macOS：

```bash
cd ../AIAS-docker
cp .env.example .env
./quickstart.sh
```

### 3. 检查

```powershell
docker compose ps
docker compose logs -f aias-backend
docker compose logs -f aias-ai
```

前端默认：

```text
http://localhost/
https://localhost/
```

### 4. 停止

```powershell
docker compose down
```

不要删除卷；删除 `mysql_data` 会丢数据库。

---

## 六、测试基线

当前文档口径（以最新全量回归为准）：

```text
AI：1455 passed（7.0 开发总结；简历/旧文档有 1452 口径，需统一）
Java：152 passed
前端：15 passed
preflight：ALL GREEN
```

常用命令：

```powershell
# Java
cd backend
.\mvnw.cmd test

# AI（容器内）
docker exec aias-ai python -m pytest /app/tests/ -m "not slow"

# 前端
cd frontend
npm run test
```

注意：LLM-first 意图分类仍可能只跑了相关 31 项测试，**全量回归未完成前不要宣称“全部通过”**。

---

## 七、当前已知问题

| 优先级 | 问题 | 影响 |
|---|---|---|
| P0 | 两套控制面（LLM-Core 与旧 Orchestrator）并存 | 状态/报告可能不一致 |
| P0 | 报告 `finalizing` 与树突展示仍有断点 | 停止/异常时报告质量不稳定 |
| P1 | 验证码/WAF/2FA 只完成“暂停/恢复”，未完成 OAuth2/OIDC、Refresh Token、TOTP | 复杂后台资产无法全链路 |
| P1 | AI-Core 没有统一 OOB 工具 | 盲 SSRF/盲 RCE/Log4j 无法 Agent 级验证 |
| P1 | 没有目标级 QPS、通用工具并发隔离、完整背压 | 高并发下可能串证据/资源竞争 |
| P1 | 7.0 全量回归未完成 | 不能按“生产可发布”宣传 |
| P2 | DeepSeek 402/401 会中断任务 | 需要暂停并提示切换 BYOK/Provider |
| P2 | Docker 依赖 Hyper-V/VBS | 关闭 VBS 后 Docker/WSL 可能无法启动 |

完整清单见 [`docs/audit/PITFALLS.md`](docs/audit/PITFALLS.md)、[`docs/audit/FIX-LOG-20261030.md`](docs/audit/FIX-LOG-20261030.md) 和 [`docs/p0/07-CAPABILITY-LEDGER.md`](docs/p0/07-CAPABILITY-LEDGER.md)。

---

## 八、安全设计

- **认证**：JWT Access/Refresh；前端接口走 JWT。
- **授权**：RBAC 四层（User / Role / Permission / Resource），接口级 + 数据级隔离。
- **内部接口**：`/api/internal/**` 走 `X-Internal-Token`，常量时间比较，不走 JWT。
- **加密**：`user_ai_config.api_key_enc`、`ai_session.encrypted_data` 使用 AES-256-GCM；主密钥 `AI_CONFIG_ENCRYPT_KEY` 必须 backend/ai-platform 一致。
- **人工门禁**：高风险工具审批；CAPTCHA/WAF/2FA 暂停，人工完成后恢复。
- **启动自检**：默认 JWT、弱数据库口令、CORS `*` 检查；`security.enforce-strict-config=true` 可拒绝启动。

安全边界：**只做授权测试**；不提供 WAF/CAPTCHA 绕过、不提供未授权攻击能力。详见 [`SECURITY.md`](SECURITY.md)。

---

## 九、版本演进

| 版本 | 重点 | 结果 |
|---|---|---|
| 3.0 | 早期 Spring Boot 后端 + Python 引擎 + Vue 3；8 工具、27 插件、9 漏洞引擎 | 打通最小闭环 |
| 4.0 | 并行重写 ai-platform | 30 项契约/配置/证据破坏；117 测试 36 过/33 败/48 错 |
| 5.0 | LLM 主循环、请求引擎、多身份会话、浏览器、验证码暂停、证据 | 123 fast + 2 slow |
| 6.0 | 四 Agent、Fact-Intent DAG、树突、前端产品化 | 仅 CP-1 41/260 人日，未完整交付 |
| 7.0 | LLM-Core、树突、finalizing、UUID、知识库、97 工具 schema | 可运行原型，仍有两套控制面等遗留 |

4.0 的 30 项问题、5.0 的踩坑、6.0 的规划复盘，分别在：

```text
docs/audit/AIAS-7.0-REMEDIATION-PLAN.md
docs/audit/PITFALLS.md
docs/audit/FIX-LOG-20261030.md
docs/upgrade/AIAS_7.0_upgrade.md
```

---

## 十、文档索引

| 文档 | 内容 |
|---|---|
| [`docs/audit/CANONICAL.md`](docs/audit/CANONICAL.md) | 当前状态权威口径 |
| [`docs/audit/FULL-SYSTEM-AUDIT-2026-11-01.md`](docs/audit/FULL-SYSTEM-AUDIT-2026-11-01.md) | 全量审计 |
| [`docs/audit/AIAS-7.0-REMEDIATION-PLAN.md`](docs/audit/AIAS-7.0-REMEDIATION-PLAN.md) | 7.0 修复计划 |
| [`docs/p0/07-CAPABILITY-LEDGER.md`](docs/p0/07-CAPABILITY-LEDGER.md) | 能力台账（完成/未完成） |
| [`docs/audit/PITFALLS.md`](docs/audit/PITFALLS.md) | 踩坑记录 |
| [`docs/audit/FIX-LOG-20261030.md`](docs/audit/FIX-LOG-20261030.md) | 修复日志 |
| [`docs/upgrade/AIAS_7.0_upgrade.md`](docs/upgrade/AIAS_7.0_upgrade.md) | 7.0 升级指引 |
| [`docs/upgrade/5.0-security-review.md`](docs/upgrade/5.0-security-review.md) | 5.0 安全审查（历史） |
| [`docs/adr/`](docs/adr/) | 架构决策记录 |
| [`../AIAS-docker/README.md`](../AIAS-docker/README.md) | 部署、回滚、健康检查 |
| [`SECURITY.md`](SECURITY.md) | 漏洞披露与安全配置 |

---

## 十一、License

Apache License 2.0，见 [`LICENSE`](LICENSE)。
