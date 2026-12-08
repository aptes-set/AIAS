# AIAS（当前代码 7.0，目标 8.0）

AIAS（原 Sentinel-X）是面向**授权范围内** Web/API 安全测试的一体化平台：Java 后端负责任务、权限、证据、Finding 与报告；Python AI 中台负责规划、工具调用、假设验证与收尾；Vue 3 控制台负责交互与展示。

> **当前定位：可运行的原型 / 内部演示系统，不是生产级商业产品。**
>
> 当前状态、测试基线、已知问题和升级方案只以以下两份文档为准：
>
> - [docs/00-CURRENT-STATE.md](docs/00-CURRENT-STATE.md)
> - [docs/00-IMPLEMENTATION-PLAN.md](docs/00-IMPLEMENTATION-PLAN.md)
>
> 旧 CP 报告、旧开发总结、旧路线图已移至外部归档目录（`D:\projects\_AIAS-archive-20261207\docs-superseded`），不再作为当前状态依据。

---

## 一、技术栈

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
│  ├─ 00-CURRENT-STATE.md     当前状态（唯一现状口径）
│  ├─ 00-IMPLEMENTATION-PLAN.md  AIAS 8.0 最终任务计划
│  ├─ 00-UPGRADE-PLAN.md        旧链接跳转点
│  ├─ adr/                    架构决策记录
│  ├─ audit/                  审计、PITFALLS、FIX-LOG
│  ├─ p0/                     规格/契约/能力台账
│  ├─ upgrade/                历史升级资料（保留）
│  └─ archive/                历史归档（只作追溯）
└─ README.md
```

部署仓库独立存放：

```text
../AIAS-docker/
```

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

当前是 **5 个业务服务 + 4 个基础设施 = 9 个 Compose 服务**：

```text
frontend / backend / ai / engine / sandbox
MySQL / Redis / RabbitMQ / Qdrant
```

`migration` 是迁移目录，不是业务服务；Nginx 在 frontend 容器内，不是独立服务。

---

## 四、7.0 已落地

- **LLM-Core 原生工具调用**：模型原生 `tool_calls`；首轮 35 个核心工具，其余通过 `tool_search` 渐进发现；共 97 个工具 schema。
- **树突控制面**：TargetModel / Hypothesis / Attempt；action fingerprint、重复动作拒绝、DEAD、pivot。
- **任务状态机**：`created → planning → running → paused → finalizing → done/stopped/failed`；停止/异常都进 finalizing。
- **证据与报告闭环**：HTTP exchange、HAR、JS、截图按任务隔离；verified hypothesis 自动落 Finding；报告区分 `final` 与 `incomplete`。
- **知识库**：CVE 416,408、CPE 2,717,764、KEV 1,762、EPSS 397,508；本地 CVE/CPE/KEV/EPSS 工具。
- **国内社区检索**：百度/搜狗、先知、安全客、FreeBuf、看雪、CSDN、Gitee。
- **前端**：任务队列、树突、证据抽屉、报告、Finding、artifact 展示。

当前代码规模（排除缓存/依赖/二进制）：

```text
Java   305 文件 / 22,059 行
Python 649 文件 / 105,815 行
Vue     32 文件 / 12,045 行
SQL     19 文件 / 1,539 行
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
Copy-Item .env.example .env    # 首次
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

不要删除数据卷；删除 `mysql_data` 会丢数据库。

---

## 六、测试

```powershell
# Java
cd backend
.\mvnw.cmd test

# AI（本机 Python 环境）
cd ai-platform
python -m pytest -q

# 前端
cd frontend
npm run test
```

最近一次复跑：

```text
前端：17 passed / 5 files
AI：未通过（1458 项已收集；-x 复跑 1 failed / 277 passed，首个失败 test_p5_endpoint_real_file_lab）
Java：159 passed / 0 failed（MySQL 3307 + aias + V18）
Docker/preflight：本次未复跑
```

全量测试未全绿前，不能按“测试全部通过 / 可发布”宣传。

---

## 七、当前已知问题（摘要）

| 优先级 | 问题 | 影响 |
|---|---|---|
| P0 | LLM-Core 与旧 Orchestrator 两套控制面并存 | 状态/报告可能不一致 |
| P0 | 状态机没有独立 `waiting_*`，只用 paused + reason | 恢复语义不够清晰 |
| P0 | UUID/Long 兼容层未完全收口 | 部分旧接口仍可能不一致 |
| P0 | 全量回归未全绿 | 不能按生产可发布宣传 |
| P1 | 审批能力仍存在（默认关闭），前端无完整入口 | 文档“已删除”口径不准确 |
| P1 | 无统一 OOB 工具 | 盲 SSRF/RCE 验证受限 |
| P1 | 目标级 QPS/背压不足 | 高并发可能资源竞争 |
| P2 | 前端 Router/Element Plus 警告 | 暂不影响测试通过 |

完整清单见 [docs/00-CURRENT-STATE.md](docs/00-CURRENT-STATE.md)。

---

## 八、安全设计

- **认证**：JWT Access/Refresh；前端接口走 JWT。
- **授权**：RBAC 四层（User / Role / Permission / Resource），接口级 + 数据级隔离。
- **内部接口**：`/api/internal/**` 走 `X-Internal-Token`，常量时间比较，不走 JWT。
- **加密**：`user_ai_config.api_key_enc`、`ai_session.encrypted_data` 使用 AES-256-GCM；主密钥 `AI_CONFIG_ENCRYPT_KEY` 必须 backend/ai-platform 一致。
- **执行边界**：scope / egress / sandbox / read-only 策略；审批默认关闭但可配置启用。
- **启动自检**：默认 JWT、弱数据库口令、CORS `*` 检查；`security.enforce-strict-config=true` 可拒绝启动。

只做授权测试；真实目标必须先确认授权与范围。

---

## 九、文档索引

只看 4 个文件就能掌握项目：**规则 → 计划 → 状态 → 缺陷**。

| 文档 | 内容 |
|---|---|
| [docs/00-RULES.md](docs/00-RULES.md) | **项目硬规则**：P 系列唯一主线、禁止双控制面、禁止旧残留、收口四项检查 |
| [docs/00-PLAN.md](docs/00-PLAN.md) | **唯一现行计划**：P5–P13（已融合 CP 能力拆解），阶段目标/业务价值/验收/工作量 |
| [docs/00-CURRENT-STATE.md](docs/00-CURRENT-STATE.md) | **当前唯一状态口径**：已落地什么、质量基线、还缺什么 |
| [docs/00-DEFECTS.md](docs/00-DEFECTS.md) | **当前缺陷台账**（P0/P1/P2 分级与处置状态） |

配套：

| 文档/目录 | 内容 |
|---|---|
| [docs/contracts/v8/](docs/contracts/v8/) | 8.0 契约：推理/路由、API、DB、状态机、树、报告/PoC、OOB、测试基线 |
| [docs/adr/](docs/adr/) | 架构决策记录 |
| [docs/FRONTEND-APPLE-REDESIGN.md](docs/FRONTEND-APPLE-REDESIGN.md) | 前端 Apple Design 基线（P9 设计依据） |
| [docs/NETWORK-DEPENDENCIES.md](docs/NETWORK-DEPENDENCIES.md) | 代理/镜像连通性与推荐配置 |
| [docs/archive/](docs/archive/) | **历史归档（只作工作痕迹，不作为现状依据）** |
| [docs/evidence/](docs/evidence/) | 真实栈 E2E / 截图证据 |
| [../AIAS-docker/README.md](../AIAS-docker/README.md) | 部署、回滚、健康检查 |
| [SECURITY.md](SECURITY.md) | 漏洞披露与安全配置 |

> 口径约定：任何“已完成 / 全绿 / 可用”的说法，如果出自 `docs/archive/`，一律按历史陈述处理，
> 不作为验收依据（见 docs/00-RULES.md R1）。

---

## 十、License

Apache License 2.0，见 [LICENSE](LICENSE)。
