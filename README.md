# AIAS 8.0

**让 LLM Agent 在长时间、多步骤的授权安全测试里跑得住、停得下、说得清。**

给它一个已授权的 Web/API 目标，它自己定计划、调工具、留证据，最后交出一份
**每个结论都能回溯到具体请求与截图**的报告——而不是让模型凭记忆编测试结论。

[![License](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)
![Java](https://img.shields.io/badge/Java-17-orange)
![Spring Boot](https://img.shields.io/badge/Spring%20Boot-4.1.2-green)
![Python](https://img.shields.io/badge/Python-3.12-blue)
![Vue](https://img.shields.io/badge/Vue-3-42b883)
![Deploy](https://img.shields.io/badge/deploy-one%20command-brightgreen)

> **EN (5-line summary).** AIAS is a self-hosted LLM agent platform for *authorized* web/API security testing.
> An LLM plans and calls 97 tools through native function calling; every step is persisted so long tasks can resume after a restart.
> Agents run on an explicit state machine with idempotent event handling, and reports are generated from evidence rather than from memory.
> The project ships its own evaluation gates (5-sample median/σ criteria, 14-stage acceptance, matrix rules) so "it works" is always backed by a file.
> Stack: Java 17 / Spring Boot · Python 3.12 / FastAPI · Vue 3 · MySQL · Redis · RabbitMQ · Qdrant · Docker Compose.

> ## ⚠️ 授权范围 / Authorized use only
>
> 本项目**只允许**用于你已获得书面授权的目标，或你自己的实验环境。项目自带模拟靶场（`labs/`）与本地夹具，不需要真实目标也能完整跑通。
> 未授权访问他人系统在大多数司法辖区违法，责任由使用者承担。
> This project is for **authorized testing only** — targets you own or have written permission to test. Unauthorized access is illegal in most jurisdictions; you are responsible for your use.

## 30 秒：它解决的是哪三个问题

| 你会遇到的事 | AIAS 里对应的机制 |
|---|---|
| 任务跑到一半进程挂了、或用户点了停止，之前的活全丢 | **长任务状态机**：`CREATED → RUNNING → WAITING_* → FINALIZING → DONE/STOPPED/FAILED`，迁移统一校验并写事件表，终态不可逆；停止时先用已有证据出一份「未完成」报告再落 `STOPPED`；迟到消息幂等丢弃 |
| 报告说"存在越权"，但你没法证明它是真的 | **证据链**：工具调用 / HTTP 交换 / 截图按任务隔离落库，审计事件哈希链留痕，每条结论可回溯到命令与时间戳 |
| 改了 agent 之后，不知道它变好还是变差 | **评测门禁**：同配置独立采样 5 次取 median/σ（判据在跑之前固定），14 阶段验收 + 9 条矩阵规则，全绿才允许合并 |

## 一次真实运行长什么样

![任务详情：假设树、待验证队列与人工门禁](docs/assets/ui-task-tree.png)

<p align="center"><sub>
截图来自一次真实任务，目标为本地夹具 <code>p9-fixture.local</code>（非真实站点）。<br>
看三处：右上角 <b>等待输入</b>——高危动作被门禁挂起，人不点它就不往下走；
中间 <b>frontier 待验证队列</b>——假设按 confidence / impact / cost 排序，取队首；
下方 <b>树</b>——同一棵树上「已确认」与「验证中」并存，每次迁移写事件表。
</sub></p>

## 为什么不是"把现有扫描器接进 Claude 就够了"

- **可控**：状态迁移统一校验并写事件表，模型不能自己宣布"任务完成"。
- **可恢复**：断点续跑不依赖模型记忆，重启后从事件表重建上下文，而不是重跑一遍。
- **可验证**：结论来自 evidence，不来自模型复述；能力变化有门禁可测，红了不许合。

## 规模与验证（给想深挖的人）

| | |
|---|---|
| 代码规模 | 约 **19.3 万行**（后端 / AI 中台 / 前端 / 引擎 / 脚本），5,500+ 文件 |
| 工具与知识 | 97 个工具 schema · 40 万+ 结构化知识实体（CVE / CPE / KEV / EPSS） |
| 测试 | AI 侧 1,777 条 · 前端 96 条 · 矩阵规则 9 条 · 14 阶段验收 |
| 断言 | 约 6,782 条（pytest 5,650 / JUnit 697 / vitest 435） |
| 部署 | 一条命令，10 个容器；实测运行内存约 1.66 GB，首次 10–20 分钟 |
| 证据 | 3,500+ 份验收 / signoff / 截图，每条结论可回溯到命令与时间戳；口径见 [docs/EVIDENCE-SUMMARY.md](docs/EVIDENCE-SUMMARY.md) |
| 许可 | Apache-2.0，商用与二次分发均可 |

---

## 这是什么

AIAS（原 Sentinel-X）把"一次安全测试"建模成**可回溯的 Agent 任务**：

- 任务有明确状态（running / waiting_* / finalizing / done·stopped·failed），中断可续跑，停止也能出报告
- 每一步推理、工具调用与响应都落库，形成可审计的证据链，报告从证据生成而不是从记忆生成
- 模型通过原生 Function Calling 调度 97 个工具，首轮只加载核心工具集，其余按需检索，控制上下文预算
- 平台自己带评测门禁：14 阶段验收 + 矩阵规则 + 1,700+ 自动化测试，任何改动全绿才允许合并

部署形态固定：**单机内网、单租户、不对公网开放**。一台内网机器跑整套 Compose，同内网其它机器用浏览器登录。

## 核心能力

| 能力 | 做法 |
|---|---|
| **工具编排** | 原生 Function Calling；首轮注入核心工具集，其余经 `tool_search` 按需加载，压缩上下文但保留全量工具 |
| **长任务状态机** | `created → planning → running → waiting_* → finalizing → done/stopped/failed`，迁移统一校验并写 `task_event`；迟到消息幂等丢弃 |
| **证据链** | HTTP exchange / HAR / JS / 截图按任务隔离；verified hypothesis 自动落 Finding；报告分 `final` 与 `incomplete` |
| **RAG 知识** | 本地结构化知识库（CVE / CPE / KEV / EPSS）+ Qdrant 向量检索，先检索再生成 |
| **多模型接入** | provider 抽象 + BYOK；凭据错误（401）转人工而不是静默回落；支持 OpenAI 兼容端点与 DeepSeek |
| **评测体系** | 5 次独立采样 + 中位数/标准差判据、14 阶段门禁、矩阵规则、45 条已知限制显式登记 |

## 架构

```mermaid
flowchart TD
    UI["Vue 3 控制台<br/>任务 / 证据 / 报告 / 会话"]
    FE["aias-frontend<br/>Nginx 80/443 + 反向代理"]
    BE["aias-backend<br/>Spring Boot 4.1.2 · Java 17<br/>JWT · RBAC · 任务状态机 · 报告"]
    AI["aias-ai<br/>FastAPI · Python 3.12<br/>LLM-Core · Function Calling · 假设树"]
    ENG["aias-engine<br/>Python 扫描引擎"]
    BR["Playwright 浏览器<br/>HAR / JS / 截图"]
    DB[("MySQL 8.0")]
    RD[("Redis 7")]
    MQ[("RabbitMQ 3")]
    QD[("Qdrant 1.12")]

    UI -->|HTTP / SSE| FE
    FE -->|/api| BE
    BE --> DB
    BE --> RD
    BE -->|任务下发| MQ
    MQ --> ENG
    BE -->|X-Internal-Token| AI
    AI --> QD
    AI -->|采集证据| BR
    AI -->|写入 task_event / evidence| BE
    ENG -->|结果回投| MQ
```

**一次任务的路径**：用户建任务 → backend 落 `task` 并派发 → ai 中台按状态机推进，逐步调用工具、采集请求与截图 → 每步写 `task_event` 与证据 → 进入 `finalizing` 时由报告定稿服务从证据生成九段报告 → 前端只读展示。

数据与中间件：MySQL 8.0、Redis 7、RabbitMQ 3、Qdrant v1.12.4；另有 sandbox、engine-tools 与按需拉起的靶场容器。

![任务详情：假设树与待验证队列](docs/assets/ui-task-tree.png)

> 任务详情页：左边是 frontier（待验证队列，带 confidence / impact / cost 打分），下面是假设树（待验证 → 验证中 → 已确认）。右侧固定展示任务状态、树版本、报告类型与范围。

## 快速开始

前置：Docker Desktop（含 Compose v2）、Git、磁盘剩余 ≥ 20 GB。

```powershell
# 1) 取两个仓库（部署仓要和源码仓放在同级目录）
git clone https://github.com/aptes-set/AIAS.git
git clone https://github.com/aptes-set/AIAS-docker.git

# 2) 一条命令起栈（Windows）
cd AIAS-docker
.\deploy.ps1
```

```bash
# Linux / macOS
cd AIAS-docker
./deploy.sh
```

脚本走完九步：环境检测 → Docker 检测 → 生成随机凭据 → 取源码 → 构建镜像 → 初始化数据库 → 启动服务 → 健康检查 → 输出访问地址。**首次构建要 10–20 分钟**（拉镜像 + 下依赖），之后会快很多。

访问 `http://<本机或内网IP>/`，用户名 `admin`，密码由脚本随机生成并打印在最后一步（首次登录强制改密）。

完整的部署、配置、排错见 **[QUICKSTART.md](QUICKSTART.md)**。

## 配置（常用项）

配置集中在 `AIAS-docker/.env`，由部署脚本自动生成；手动部署时参考 `env/.env.example`。

| 变量 | 作用 | 说明 |
|---|---|---|
| `MYSQL_ROOT_PASSWORD` / `MYSQL_PASSWORD` | 数据库口令 | 脚本用 `RandomNumberGenerator` 生成，不写死 |
| `JWT_SECRET` | 后端 JWT 签名 | 至少 32 字节随机值 |
| `ADMIN_PASSWORD` | 初始管理员密码 | 脚本生成，首次登录强制改 |
| `OPENAI_API_KEY` / `OPENAI_BASE_URL` / `LLM_MODEL` | 模型接入（BYOK） | 留空则进入确定性离线模式；也可在页面里按用户配置 |
| `CORS_ALLOWED_ORIGINS` | 允许的前端来源 | **开放内网访问时必须加内网地址** |
| `TZ` | 时区 | 默认 `Asia/Shanghai` |
| `MYSQL_DATABASE` / `MYSQL_USER` | 库名 / 应用用户 | 默认 `aias`（8.0 起统一；旧部署可用 `-MigrateLegacyDb` 迁移） |

## 仓库结构

```text
AIAS/
├─ backend/        Spring Boot（任务 / 证据 / 报告 / 权限，Flyway 管库结构 V1–V36）
├─ ai-platform/    FastAPI AI 中台（LLM-Core、工具、树、证据、finalize）
├─ engine/         Python 扫描引擎（独立通道，RabbitMQ 解耦）
├─ frontend/       Vue 3 + Vite + TypeScript
├─ labs/           模拟靶场（L1–L4，本地起，端口固定）
├─ scripts/        门禁与 e2e（check-matrix-rules.py、e2e/l5_gate.py、acceptance.ps1）
└─ docs/           计划 / 状态 / 规则 / 限制 / 契约 / 证据（234 篇 Markdown）
```

部署仓独立存放：[AIAS-docker](https://github.com/aptes-set/AIAS-docker)。

## 怎么验证它真的能跑

```powershell
# 矩阵闸门（改动后必跑）
python scripts/check-matrix-rules.py          # 期望末行 PASS=7 FAIL=0

# L5 四关（干净环境 / 两连跑 / 负向 / 门禁）
python scripts/e2e/l5_gate.py --stages P5,P6,P7

# 单测
cd backend;     .\mvnw.cmd -B test
cd ai-platform; python -m pytest -q
cd frontend;    npm test
```

Windows 控制台把 `[PASS]` 打成乱码属已知现象，**只认 summary 行与退出码**。

## 已知边界

| 边界 | 说明 |
|---|---|
| 真实内网隧道 | pivot 只做"入口代理参数"式 HTTP 转发，不做 TCP 隧道 / SOCKS |
| 真实靶机 | phar / cmdi 用模拟靶场，判据一致但不构成真实 RCE 证据 |
| 多租户 | 单租户设计，不做行级隔离 |
| 真机移动端 | APK 静态分析可以，真机运行不做 |
| 模型依赖 | 无模型 Key 时进入确定性模式，能力显著下降 |

完整清单见 [docs/00-LIMITS-AND-EXCLUSIONS.md](docs/00-LIMITS-AND-EXCLUSIONS.md)。

## 安全设计

- 认证 JWT（Access/Refresh），授权 RBAC 四层，接口级 + 数据级隔离
- 内部接口 `/api/internal/**` 走 `X-Internal-Token` 常量时间比较，不接受 JWT
- 敏感字段（`api_key_enc`、`ai_session.encrypted_data`）用 AES-256-GCM 加密
- 执行边界：scope / egress / sandbox / read-only；本地读路径按白名单逐路径放行
- 启动自检：默认 JWT、弱数据库口令、CORS `*` 会告警，严格模式可直接拒绝启动

漏洞上报见 [SECURITY.md](SECURITY.md)。

## 文档

工程过程是公开的：每一条"已完成"都能翻到对应的命令、证据文件和时间戳。

| 文档 | 内容 |
|---|---|
| [docs/STATE-MASTER.md](docs/STATE-MASTER.md) | 状态主线（实测数字） |
| [docs/00-PLAN.md](docs/00-PLAN.md) | 现行计划 |
| [docs/00-RULES.md](docs/00-RULES.md) | 项目硬规则 |
| [docs/RUNBOOK.md](docs/RUNBOOK.md) | 可复用命令 |
| [docs/DECISIONS.md](docs/DECISIONS.md) | 技术决议（D-001..D-012） |
| [docs/evidence/](docs/evidence/) | 真栈证据：验收、signoff、各批次 |

## 参与贡献

欢迎任何形式的贡献：文档、测试、bug 修复、功能建议。

- 先读 [CONTRIBUTING.md](CONTRIBUTING.md)：怎么跑测试、PR 规范、提交信息格式
- 想练手的话看 [good first issues](docs/good-first-issues.md)，5 个任务从"补英文 README"到"前端 e2e 冒烟"都有
- 功能类改动请先开 issue 对齐，尤其是涉及**数据库结构**或**验收判据**的

**反馈与讨论**

- 长期反馈帖（bug / 建议 / 路线图）：[#6 长期反馈与路线图](https://github.com/aptes-set/AIAS/issues/6) ← 有问题直接回这里
- 所有 issue 列表：[Issues](https://github.com/aptes-set/AIAS/issues)
- 使用问题与开放讨论：[Discussions](https://github.com/aptes-set/AIAS/discussions)

响应时间：一般 48 小时内。

## License

Apache License 2.0 — 见 [LICENSE](LICENSE)。商用、修改、再分发均可，保留声明即可。
