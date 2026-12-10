# AIAS 8.0 · 授权范围内的 Web/API 安全测试平台

AIAS（原 Sentinel-X）是面向**授权范围内** Web/API 安全测试的一体化平台，8.0 已收口：
**Java 后端**（任务、权限、证据、Finding、报告）+ **Python AI 中台**（规划、工具调用、假设验证、收尾）
+ **Vue 3 控制台**（交互与展示）三条主线，连同扫描引擎、靶场与证据链停在同一个版本上。

部署形态是固定的：**单机内网** —— 一台内网机器跑整套 Compose 服务，同内网其它机器用浏览器登录；
**单租户**（一个部署一份数据，不做多租户、不做行级隔离）；**不对公网开放**。

> 定位：可运行的内网原型系统，用于授权范围内的渗透测试与漏洞验证，不是对外可售的生产级商业产品。
>
> 现状、计划、命令只认这三份；其它文档不作为当前状态的依据：
>
> - [docs/STATE-MASTER.md](docs/STATE-MASTER.md) —— 状态主线，写实测数字（每个 Phase 收口更新）
> - [docs/00-PLAN.md](docs/00-PLAN.md) —— 唯一现行计划（P5–P13）
> - [docs/RUNBOOK.md](docs/RUNBOOK.md) —— 可复用命令（起栈、门禁、测试、清库）
>
> 8.0 能做什么 / 不能做什么：[docs/RELEASE-8.0.md](docs/RELEASE-8.0.md) ｜
> 限制与不做清单：[docs/00-LIMITS-AND-EXCLUSIONS.md](docs/00-LIMITS-AND-EXCLUSIONS.md)

---

## 一、三分钟起栈

前提：Docker Desktop（含 Compose v2）、Git；磁盘剩余 ≥ 20GB（`deploy.ps1` 会自己检查）。

Windows（PowerShell）：

```powershell
cd D:\projects\AIAS-docker
.\deploy.ps1
```

Linux / macOS：

```bash
cd ../AIAS-docker
./deploy.sh
```

一条命令走完九步：环境检测 → Docker 检测 → 生成凭据 → 取源码 → 构建镜像 → 初始化数据库 →
启动服务 → 健康检查 → 输出访问地址。源码目录默认取相邻的 `..\AIAS`，放在别处就显式给：
`.\deploy.ps1 -SourceDir D:\projects\AIAS`。

**访问地址**（frontend 容器里的 Nginx 占 80/443）：

```text
http://127.0.0.1/          本机
http://<内网IP>/           同内网其它机器的浏览器
https://<内网IP>/          自签名证书，浏览器会提示风险，点"继续"即可
```

**账号**：

```text
用户名  admin
密码    由部署脚本用加密随机数生成（Get-RandomB64），写入 AIAS-docker\.env 的 ADMIN_PASSWORD，
        脚本最后一步直接打印；首次登录会强制改密。
        忘了密码：cd D:\projects\AIAS-docker; .\reset-admin-password.ps1
```

密码不要写进任何文档、脚本或聊天记录；`.env` 里同时有数据库/Redis/MQ 口令与 JWT Secret，一样不入 Git。

停栈 / 重来：

```powershell
cd D:\projects\AIAS-docker
docker compose down          # 停服务，保留数据卷
.\quickstart.ps1 -Down       # 同上（等价入口）
.\quickstart.ps1 -Reset      # 停并删数据卷（会丢库，慎用）
```

日常只重建 AI 中台（改过 AI 代码后必须重建，否则容器里跑的还是旧代码）：

```powershell
docker compose build ai-platform; docker compose up -d ai-platform
```

---

## 二、技术栈

| 层 | 技术 | 说明 |
|---|---|---|
| 后端 | **Java 17 + Spring Boot 4.1.2** | REST、JWT、RBAC、事务、任务/证据/报告接口 |
| 后端组件 | Spring Security、MyBatis-Plus、Jackson、Log4j2 | Flyway 管库结构（V1..V23） |
| AI 中台 | **Python 3 + FastAPI + uvicorn + Pydantic** | LLM-Core、工具调用、假设树、证据/报告；`ARG PYTHON_VERSION` 可覆盖基础镜像 |
| 扫描引擎 | **Python 3.13 + asyncio + aiohttp + aio-pika** | 独立扫描通道，经 RabbitMQ 与主栈解耦 |
| 前端 | **Vue 3 + Vite + TypeScript + Element Plus + Pinia** | 任务、树、证据、报告、会话管理 |
| 数据/中间件 | MySQL 8.0、Redis 7、RabbitMQ 3、Qdrant v1.12.4 | 任务/缓存/队列/向量知识库 |
| 浏览器 | Playwright（Chromium） | 按需拉起，采集 HAR / JS / XHR / WS / 截图 |
| 部署 | Docker Compose，project `aias`，容器 `aias-*`，镜像 `aias/*:7.0` | 镜像标签沿用 `7.0`，8.0 代码复用同名镜像重建 |
| 反向代理 | Nginx | 与 frontend 同容器，80/443 |

---

## 三、架构与仓库结构

```text
Vue 3 控制台
   │ HTTP(S) / SSE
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
   aias-ai (FastAPI)
   ├─ LLM-Core：原生 Function Calling（首轮 35 个核心工具 + tool_search 渐进发现，共 97 个 schema）
   ├─ TargetModel / Hypothesis / Attempt 树突控制面
   ├─ 请求引擎 / 会话 / 浏览器
   └─ 证据 / Finding / finalizing 报告
          │
          ▼
   aias-engine (Python 3.13)
   └─ 传统扫描插件 + 漏洞引擎（独立通道）

aias-mysql / aias-redis / aias-rabbitmq / aias-qdrant / aias-sandbox
（另有 engine-tools 工具容器、按需拉起的靶场容器、browser-handoff 浏览器侧容器）
```

`migration` 是迁移目录，不是业务服务；Nginx 在 frontend 容器内，不是独立服务。

```text
AIAS/
├─ backend/              Spring Boot 后端
├─ ai-platform/          FastAPI AI 中台
├─ engine/               Python 扫描引擎
├─ frontend/             Vue 3 控制台
├─ migration/            数据库迁移
├─ labs/                 靶场（L1–L4，进程内起、端口固定）
├─ scripts/              门禁与 e2e：acceptance.ps1 / check-matrix-rules.py / e2e/l5_gate.py
└─ docs/
   ├─ STATE-MASTER.md              状态主线（实测数字）
   ├─ 00-PLAN.md                   唯一现行计划
   ├─ RUNBOOK.md                   可复用命令
   ├─ 00-RULES.md                  项目硬规则
   ├─ 00-LIMITS-AND-EXCLUSIONS.md  限制与不做清单
   ├─ DECISIONS.md                 口径与架构决议
   ├─ 00-DEFECTS.md                缺陷台账
   ├─ RELEASE-8.0.md               8.0 能力与边界
   ├─ contracts/v8/                8.0 契约（推理/路由、API、DB、状态机、树、报告/PoC、OOB）
   ├─ adr/                         架构决策记录
   ├─ evidence/                    真栈证据（acceptance / signoff / 各批次）
   └─ archive/                     历史归档，只作工作痕迹，不作现状依据
```

部署仓库独立存放：[../AIAS-docker/README.md](../AIAS-docker/README.md)。

---

## 四、8.0 已落地

- **控制面收口（P10）**：旧 `app/agents/**` 57 个文件物理删除、54 个旧栈测试模块处置完毕，
  `scan_legacy_imports = 0 行`；唯一控制面 = backend `/api/v1/tasks/**` + ai `/api/v1/runtime/**`。
- **验收层级**：产品阶段 **L5 = 14/14**（一次 `down -v` 后一条命令连跑 14 个阶段），
  **L6 五维全过**（⑤ 盲测 / ⑥ 破坏性 / ⑦ 稳定性 / ⑧ 成本 / ⑨ 跨环境 B1+B2）；
  25 项判定 **PASS 25 / PARTIAL 0 / BLOCKED 0**（[docs/REPORT-2026-12-10-FINAL.md](docs/REPORT-2026-12-10-FINAL.md) §二）。
- **报告面**：`/reports` 统一两个 tab（扫描报告 / AI 任务报告），两个 tab 的载/错/空三态互斥；
  AI 报告复用同一套 markdown 渲染，不写第二套。
- **停止任务也会出报告**：中途 stop 的任务保留 `result_json`，由 ingest 路径自动补结果并生成报告，
  报告名带「（未完成）」；幂等以 `scan_report` 是否已存在为准。
- **树突控制面**：TargetModel / Hypothesis / Attempt，action fingerprint、重复动作拒绝、DEAD、pivot；
  状态机 `created → planning → running → paused → finalizing → done/stopped/failed`，停止/异常都进 finalizing。
- **证据与报告闭环**：HTTP exchange、HAR、JS、截图按任务隔离；verified hypothesis 自动落 Finding；
  报告区分 `final` 与 `incomplete`；PDF 走 WeasyPrint + 中文字体，`aias-ai` 不可用时后端降级出简版并标注 `degraded`。
- **跨步占位符可续**：每步 observation 摘要落 `task_context.context.step_history`（上限 20 条 / 单条 ≤2KB），
  `aias-ai` 重启后 `{{stepN.x}}` 仍可解析，越界引用显式报错而不是给错值。
- **身份可信**：`auth_session` / `task_event` / `operation_log` 的操作人由服务端 `SecurityContext` 决定，
  请求体里的 `actor` 不再被采信。
- **知识库**：CVE 416,408、CPE 2,717,764、KEV 1,762、EPSS 397,508；本地 CVE/CPE/KEV/EPSS 工具；
  国内社区检索（先知、安全客、FreeBuf、看雪、CSDN、Gitee）。
- **改名收口**：网络 `aias-net`、库名 `aias`、应用用户 `aias`；Java 包名 `com.sentinel.sentinel_x`
  与前端包名不动（改动收益为零、风险不为零）。

能力清单与逐条边界见 [docs/RELEASE-8.0.md](docs/RELEASE-8.0.md)。

---

## 五、怎么验

矩阵闸门（改过 `matrix.json` 或收口前必跑）：

```powershell
cd D:\projects\AIAS
python scripts/check-matrix-rules.py
```

期望末行 `PASS=7 FAIL=0`、退出码 0。Windows 控制台常把 `[PASS]` 行打成乱码，属已知现象，
**只认 summary 行与退出码**。

L5 四关（干净环境 / 两连跑 / 负向 / 门禁，signoff 落 `docs/evidence/signoff/`）：

```powershell
# 单阶段或几个阶段
python scripts/e2e/l5_gate.py --stages P5,P6,P7

# 产品阶段全量（会先 down -v；期望 multi summary: L5=14/14）
python scripts/e2e/l5_gate.py --stages P4.5,P5,P6,P7,P8,P9,P10,P11,P12A,P12B,P12C,P12D,P13,TENANT
```

脚本不接受空参数：不带 `--stages` 会直接报 `pass --stage X or --stages A,B,C`。

前后端与 AI 中台测试：

```powershell
cd D:\projects\AIAS\backend;     .\mvnw.cmd -B test          # 首次会下依赖，5–10 分钟
cd D:\projects\AIAS\ai-platform; python -m pytest -q         # 容器内跑会有 skip（缺 labs/ 靶场树）
cd D:\projects\AIAS\frontend;    npm test
cd D:\projects\AIAS\frontend;    npm run build               # 改前端后必须 build 再重建容器
```

改过前端只 build 不重建容器，线上还是旧 dist：

```powershell
cd D:\projects\AIAS-docker; docker compose up -d --build frontend
```

门禁与阶段清单的权威入口仍是 [docs/RUNBOOK.md](docs/RUNBOOK.md) 与
[docs/STATE-MASTER.md](docs/STATE-MASTER.md)；L5 全量结果留档在
`docs/evidence/l5-all-stages-20261210.log`。

---

## 六、已知边界（不做 / 没做 / 需人工）

| 边界 | 一句话 | 登记 |
|---|---|---|
| 真实内网隧道 | pivot 通道是"入口代理参数"式 **HTTP 转发**，不做 TCP 隧道 / SOCKS / 端口转发 | N-25 |
| 真机移动端 | APK 静态分析可以做，真机运行与真实 App 分发链路不做 | X-5 |
| 多租户 | 一个部署一份数据，不加 `tenant_id`、不做行级隔离、不改唯一键 | 任务书 §2 ⑨ |
| 真实靶机 | 环境不含 PHP 运行时、也不调真 `/bin/sh`；phar / cmdi 用模拟靶场，判据一致但不构成真实 RCE 证据 | N-38 |
| 人工签字项 | 前端视觉、报告可读性、发布签字、ROE 合规评审、真实内网效果 | H-1..H-5 |

完整清单（含每条的技术原因与后续条件）见
[docs/00-LIMITS-AND-EXCLUSIONS.md](docs/00-LIMITS-AND-EXCLUSIONS.md)；缺陷台账见
[docs/00-DEFECTS.md](docs/00-DEFECTS.md)。

---

## 七、安全设计

- **认证**：JWT Access/Refresh；前端接口一律走 JWT。
- **授权**：RBAC 四层（User / Role / Permission / Resource），接口级 + 数据级隔离。
- **内部接口**：`/api/internal/**` 走 `X-Internal-Token`，常量时间比较，不走 JWT。
- **加密**：`user_ai_config.api_key_enc`、`ai_session.encrypted_data` 用 AES-256-GCM；
  主密钥 `AI_CONFIG_ENCRYPT_KEY` 必须 backend 与 ai-platform 一致。
- **BYOK**：模型 Key 只在本地配置（`AIAS-docker/.env` 的 `DEEPSEEK_API_KEY` / `OPENAI_API_KEY`，
  或用户级 `user_ai_config`），不入仓库、不进日志。
- **执行边界**：scope / egress / sandbox / read-only 策略；ROE 闸门在任务创建与 runtime 两处判定；
  本地读路径按白名单逐路径放行（N-30）。
- **启动自检**：默认 JWT、弱数据库口令、CORS `*` 检查；`security.enforce-strict-config=true` 可拒绝启动。

只做授权测试；真实目标必须先确认授权与范围。

---

## 八、文档索引

只看 4 个文件就能接手：**规则 → 计划 → 状态 → 边界**。

| 文档 | 内容 |
|---|---|
| [docs/00-RULES.md](docs/00-RULES.md) | 项目硬规则：P 系列唯一主线、禁止双控制面、禁止旧残留、收口四项检查 |
| [docs/00-PLAN.md](docs/00-PLAN.md) | 唯一现行计划：P5–P13 阶段目标/价值/验收/工作量 |
| [docs/STATE-MASTER.md](docs/STATE-MASTER.md) | 状态主线：已落地什么、实测数字、还缺什么 |
| [docs/00-LIMITS-AND-EXCLUSIONS.md](docs/00-LIMITS-AND-EXCLUSIONS.md) | 限制与不做清单（N 系列 / X 系列 / H 人工项） |

配套：

| 文档/目录 | 内容 |
|---|---|
| [docs/RUNBOOK.md](docs/RUNBOOK.md) | 可复用命令（起栈、门禁、测试、清库三步法） |
| [docs/DECISIONS.md](docs/DECISIONS.md) | 口径与架构决议（D-001..D-012） |
| [docs/00-DEFECTS.md](docs/00-DEFECTS.md) | 缺陷台账（DEF-01..DEF-05 及处置状态） |
| [docs/RELEASE-8.0.md](docs/RELEASE-8.0.md) | 8.0 发布说明：能做什么 / 不能做什么 / 怎么起 / 怎么验 |
| [docs/contracts/v8/](docs/contracts/v8/) | 8.0 契约：推理/路由、API、DB、状态机、树、报告/PoC、OOB |
| [docs/adr/](docs/adr/) | 架构决策记录 |
| [docs/evidence/](docs/evidence/) | 真栈 E2E / 截图 / signoff 证据 |
| [docs/archive/](docs/archive/) | 历史归档，只作工作痕迹，不作为现状依据 |
| [../AIAS-docker/README.md](../AIAS-docker/README.md) | 部署、回滚、健康检查 |
| [SECURITY.md](SECURITY.md) | 漏洞披露与安全配置 |
| [CHANGELOG.md](CHANGELOG.md) | 版本变更记录（5.0.0–8.0.0） |

> 口径约定：任何"已完成 / 全绿 / 可用"的说法，如果出自 `docs/archive/`，一律按历史陈述处理，
> 不作为验收依据（见 [docs/00-RULES.md](docs/00-RULES.md) R1）。

---

## 九、License

Apache License 2.0，见 [LICENSE](LICENSE)。
