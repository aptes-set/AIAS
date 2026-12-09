# AIAS 7.0 当前状态（Canonical）

- 版本：7.0-current-r4
- 日期：2026-12-09（P0 + P1 收口后）
- 状态：**可运行的原型 / 内部演示系统，不是生产级商业产品**
- 依据：当前代码、测试结果、部署编排、`docs/audit/` 审计证据
- 本文替代 README、开发总结、CP 报告、旧升级文档中的“完成度/测试数/路线图”表述

> **2026-12-09 P 系列收口（P12B/C/D + P7 + P8 + P9 + P13 + P10 部分）**：
> - 阶段验收：`P12B 5/5`、`P12C 6/6`、`P12D 7/7`、`P7 7/7`、`P8 5/5`、`P9 4/4 + 1 PENDING-HUMAN`、`P13 5/5`，`GLOBAL 8/8`（证据 `docs/evidence/acceptance/`）。
> - 新能力：构造类 3 工具（upload 绕过 / LFI·traversal / 反序列化：PHP POP + Java readObject + Node）、
>   验证类 4 工具（状态空间 / 竞态 / 金额数量篡改 / 幂等）、机制库 14 条 + 攻击链（confirmed-only）、
>   trivy / kube-bench 工具化（经 engine-tools，缺二进制时显式降级）、MCP stdio 接线（fail-closed 策略）、
>   auth_session（V29，AES-GCM 落库 + TTL + 仅本任务）+ pivot 通道 + 内网资产图 + 越界硬拒。
> - 当前基线：后端 **279** tests、AI **1777 passed / 0 failed / 36 skipped**、Frontend **65** tests + build、
>   空 volume **16/16**、主库 `task=0 / scan_task=0`、工具注册 **122** 个。
> - RAG 治理：trust/ttl/acl/conflict 四规则在检索路径强制执行 + 投毒文档只进 data 段（P8）。
> - 前端：21 条路由桌面+窄屏截图、旧路由统一 redirect（`router/legacy-redirects.js` 唯一例外）、
>   乱码门禁（`frontend/scripts/scan-mojibake.mjs`）、`/assets` 与静态目录撞名导致的 403 真 bug 已修。
> - P10 部分完成：4 个仍在用的模块迁出 `app/agents`（redis_factory/tool_lock/rate_limiter/ai_security）、
>   删除未挂载的 `app/routers/agent.py`、27 条旧控制面测试归档到 `ai-platform/tests/archive/`（known-red 归零）；
>   `app/agents/**` 其余 60 文件与旧表 RENAME 仍未做（见 00-PLAN P10 与报告 §遗留）。

> **2026-12-09 下午 RESTORE（扫描/漏洞/报告 + 监控日志 + AI BYOK）**：
> - `acceptance.ps1 -Stage RESTORE` **15/15 PASS**（含 S1-02/S5-03 两条负向），`-Stage GLOBAL` **8/8 PASS**。
> - 旧 finding 链路已删（`FindingController`/`InternalFindingController`/`FindingService`/`FindingMapper`/`Finding` + 3 个 DTO），
>   V28 把表改名为 `legacy_finding_20261209`（47 行留档）；`ScanReportServiceImpl` 改读 `vulnerability`，报告"发现"段 → "漏洞"段。
> - 扫描主链恢复：18 类扫描类型 UI（新建/列表/详情含爬虫 tab）、信息类结果入库（http_header→low、sensitive_file→medium）、
>   `POST /api/vulns/import-from-scan/{id}`（幂等：imported=14 → 0）；扫描报告生成/下载/**PDF**（19,233 bytes，`%PDF`）全通。
> - 运维页恢复：`/api/monitor/{overview,engines,queue}`（引擎心跳在线）+ `/api/admin/logs`（154 条，详情可取）。
> - AI 打通：`GET /api/internal/v1/tasks/{id}/ai-config`（BYOK 解密）→ runtime `providers.context` 注入；
>   worker 真跑 1 步、**tokens_spent=1272**（此前恒为 0，已补 P4.5 欠账）；无 key → `waiting_user` + `llm_credentials_missing`。
> - 引擎沙箱修复：`can't start new thread` 根因是 worker `RLIMIT_AS=512MB` + 线程虚拟开销（按需加载插件 + 1MB 栈 + `MALLOC_ARENA_MAX=2` + 显式线程池），
>   重建镜像后 alive_detect/sensitive_file 均不回退；engine 全量 **298 passed**。
> - 运行口径变更：`RUNTIME_WORKER_ENABLED` 默认 **1**（真实消费任务），验收期用 `/tmp/runtime.pause` 暂停；`.env` 与 compose 已同步。
> - 更正夜间结论：当时"无 LLM key"是误判（只查了 `OPENAI_API_KEY`）；实际 `DEEPSEEK_API_KEY` 一直存在且可用。
> - 当前基线：后端 **270** tests、AI **1687 passed / 27 known-red / 36 skipped**、Engine **298**、Frontend **53** tests + build、空 volume **16/16**。

> 2026-12-09 更新：P1 级缺陷（除旧控制面相关）已全部修复，见
> [archive/2026-12/P1-FIX-REPORT-2026-12-09.md](archive/2026-12/P1-FIX-REPORT-2026-12-09.md)（历史证据）。Backend **243** tests、
> AI **1554 passed / 27 failed（旧路由）**、Engine **293**、Frontend 31、真实栈 E2E **54/54**、
> 空 volume 部署 **16/16**。
>
> 2026-12-08 更新：P2/P3/P4 与 P2-07 AUTH-CAPTCHA 已按验收文档收口（Backend 233 tests、
> 真实栈 E2E 54/54、空 volume 部署 16/16、AI 本轮相关 141 tests、Frontend 31 tests）。逐项证据见
> [archive/2026-12/P2-P3-P4-ACCEPTANCE-REPORT-2026-12-08.md](archive/2026-12/P2-P3-P4-ACCEPTANCE-REPORT-2026-12-08.md)
> 与 [archive/2026-12/P0-DEPLOY-CONTRACT-2026-12-08.md](archive/2026-12/P0-DEPLOY-CONTRACT-2026-12-08.md)（历史证据）；
> 下一步计划见 [00-PLAN.md](00-PLAN.md)。
>
> **强制规则**：[00-RULES.md](00-RULES.md)。P 系列是唯一主线；CP 已封存
> （CP 已拆解进 [00-PLAN.md](00-PLAN.md)，不再单独维护）；禁止两套控制面与旧版本残留。

> 2026-12-09 夜跑（P4.5 收尾 + P6 + P12-A，证据 `docs/evidence/acceptance/`）：
> - **P4.5 9/9 PASS**：沙箱装 Temurin JDK17 / PHP 8.4 / Node 20 并新增 `/v1/capabilities` 实测端点；
>   停滞检测（事件+提示，不终止）、critic（仅 confirmed 前审证据）、上下文投影（有界 4000 字符）上线；
>   另修真栈缺陷 `worker.enabled` 缺失（此前 `RUNTIME_WORKER_ENABLED=1` 根本不启动 worker）。
> - **P6 4/4 PASS**：OOB 服务（Redis token/callback + TTL + 跨任务 403；DNS 监听 5353；HTTP 回调）
>   + `oob_probe`/`oob_poll` 工具；L1 盲 SSRF 靶场真实回连 → `task_evidence(oob_callback)`。
> - **P12-A 5/5 PASS**：`graphql_schema_dump` / `jwt_inspect` / `jwt_forge` / `oauth_flow_map` /
>   `js_api_extract` 五个感知工具 + L1 变体靶场（`labs/L1`，variant a/b）首杀率 **4/4**。
> - 工具目录 97 → **106**（+OOB 2、+P12-A 5、+报告 2）；AI 全量 **1687 passed / 27 known-red**（无新增红）。
> - 实现契约：[docs/contracts/v8/P5-P6-P12A-CONTRACT.md](contracts/v8/P5-P6-P12A-CONTRACT.md)；
>   P5 明细与未完成项见 `docs/NIGHT-REPORT-2026-12-09.md`。

---

## 1. 一句话结论

AIAS 已经具备“Java 业务后端 + Python AI 中台 + 扫描引擎 + Vue 控制台 + Docker Compose”的完整可运行闭环，也具备 LLM 工具调用、任务树、证据、Finding、报告收尾和本地漏洞知识库；但**仍有两套 Agent 控制面、状态机不完整、回归未全绿、文档口径分裂**，不能按生产可发布宣传。

---

## 2. 系统组成

### 2.1 六个业务服务

```text
frontend       Vue 3 + Vite + Element Plus + Pinia，Nginx 同容器
backend        Java 17 + Spring Boot 4.1.2（Flyway 建库 + admin 自举）
ai             Python 3.11 + FastAPI，LLM-Core / 工具 / 证据 / 报告
engine         Python 3.13 + asyncio，独立扫描通道
engine-tools   nuclei / sqlmap / nikto / protocol_probe / trivy / kube-bench 侧车（8081）
sandbox        sandbox-runner，隔离执行环境
```

### 2.2 四个基础设施

```text
MySQL 8.0
Redis 7
RabbitMQ 3
Qdrant v1.12.4
```

`migration/` 是历史迁移目录（schema 已由 backend Flyway 接管），不是业务服务。
Docker Compose 当前共 10 个服务（6 业务 + 4 基础设施），Nginx 在 frontend 容器内。

---

## 3. 技术栈与代码规模

| 层 | 当前实现 | 说明 |
|---|---|---|
| 后端 | Spring Boot 4.1.2 / Spring Framework 7.0.9 / Java 17 | 46 个 Controller，265 个 Mapping 注解 |
| 后端组件 | MyBatis-Plus 3.5.18、Jackson 2.21.8、Log4j2 2.26.1 | Web 层 Boot 4 使用 Jackson 3，业务保留 Jackson 2 |
| AI 中台 | FastAPI + uvicorn + Pydantic + Python 3.11 | 原生 Function Calling、树突、证据、报告 |
| 扫描引擎 | Python 3.13 + asyncio + aiohttp/aio-pika + scapy | 通过 RabbitMQ 解耦 |
| 前端 | Vue 3.5 + Vite 8 + TypeScript + Element Plus + Pinia | 5 个前端测试文件，17 个测试 |
| 数据/中间件 | MySQL 8、Redis 7、RabbitMQ 3、Qdrant 1.12.4 | 任务、缓存、队列、向量知识库 |

当前代码统计（排除 `node_modules`、`.git`、`target`、缓存、`artifacts` 二进制）：

```text
Java       305 个文件 / 22,059 行
Python     649 个文件 / 105,815 行（AI 中台 app+tests、engine、scripts）
Vue         32 个文件 / 12,045 行
SQL         19 个文件 / 1,539 行
工具 schema 106 个，首轮核心工具 40 个
```

说明：旧 README 的“143,000 行 / 651 Python 文件 / 1455 测试”是历史口径；本文件以当前代码统计为准。

---

## 4. 实际运行链路

### 4.1 控制台请求

```text
Vue 3
  → Nginx（frontend 容器，/api）
  → backend:8080（JWT + RBAC）
  → ai-platform:8100（内部 Token）
```

### 4.2 默认 Agent 主链路（8.0 TaskRuntime + ReasoningRuntime）

```text
POST /api/v1/tasks
  → TaskRuntimeService（task / task_transition / task_event）
  → ai-platform RuntimeWorker（app/runtime/worker.py）
  → ReasoningRuntime.step
      Reasoner → DecisionFrame → ToolRouter → Executor
  → task_tree / task_attempt / task_evidence / task_finding
  → finalizing
  → report_kind = final | incomplete
```

旧 7.0 的 `POST /api/ai/pentest/start → AgentProxyService → /api/v1/agent/users/{id}/start`
链路**已下线**，不再对外暴露。

默认任务状态：

```text
created → planning → running → waiting_* → running
                       ↘ paused（旧兼容） / finalizing → done / stopped / failed
```

等待态（P2-06/P2-07 已落地，均写事件并可 resume）：

```text
waiting_user | waiting_captcha | waiting_credential | waiting_approval | waiting_login | blocked_biometric
```

说明：`paused` + `pause_reason` 是 7.0 旧兼容路径；新链路使用独立 waiting 状态。

### 4.3 旧 Orchestrator 链路（已下线，仅代码残留）

```text
旧入口 POST /api/ai/orchestrator/start、/api/ai/pentest/start   已删除/不可达
旧 AI 路由 /api/v1/agent/users/{uid}/pentest/**                 未挂载（openapi 0 条）
旧后端代理 AgentProxyService                                     无调用方
旧前端 orchestrator.js / AiPentest / BranchDag                   已删除
```

结论：**旧控制面已下线，8.0 只有一套控制面**。旧 `app/agents/**` 代码保留待 P10 清理，
任何阶段都不得重新挂载或调用（见 [00-RULES.md](00-RULES.md) R2/R3）。

历史背景与审计证据见 [archive/2026-12/CP-AUDIT-2026-12-08.md](archive/2026-12/CP-AUDIT-2026-12-08.md)（归档，仅作追溯）。

### 4.4 扫描链路

```text
backend → RabbitMQ scan_task_queue → engine
```

扫描结果与 Agent 链路分开；`scan_report` 由 `ScanReportServiceImpl` 基于 `scan_task + Finding` 生成，不能与 `AgentTask.report` 混为一谈。

`engine-tools`（8081）是扫描工具侧车，AI 的 `nuclei/sqlmap/nikto/protocol_probe/trivy/kube-bench`
通过 `ENGINE_TOOLS_URL=http://engine-tools:8081` 调用；该服务已并入默认 compose（P0-3）。

### 4.5 建库与账号（P0-1 后）

```text
空 volume → MySQL 容器只建库（charset/collation 由 compose server 参数保证）
         → backend 启动，Flyway 应用 classpath:db/migration V1..V23（建表 + 索引）
         → AdminAccountInitializer 自举 admin（ADMIN_PASSWORD_HASH 优先 → ADMIN_PASSWORD → 随机兜底）
         → must_change_password=1，首登强制改密

存量实例 → Flyway 校验/补齐，不重跑已应用版本（"Schema is up to date"）
```

`AIAS-docker/mysql/init.sql` 与 `90-admin-user.sh` **已删除**：它们先建 21 张旧表再插 admin，
逼得 Flyway 只能 baseline 到 V21，随后 V22 报 `Table 'task_event' doesn't exist`；
且 `init.sql` 含 `USE aias` + 全量 `DROP TABLE`，是误操作风险源（P0-4）。
现在 schema 只有一条来源，验收脚本为 `scripts/verify-fresh-deploy.ps1`。

---

## 5. 已落地能力

| 能力 | 当前状态 | 代码/数据依据 |
|---|---|---|
| JWT + RBAC + 用户隔离 | 已实现 | backend Security、Controller、`user_id` 校验 |
| 内部接口 Token | 已实现 | `/api/internal/**` + `X-Internal-Token`，常量时间比较 |
| LLM 原生 Function Calling | 已实现 | `agent/planner.py`、`executor.py` |
| 工具目录 | 97 个 schema | `app/agent/tools.py` + 注册表 |
| 首轮核心工具裁剪 | 35 个 | `CORE_TOOL_NAMES`，其余 `tool_search` |
| 任务事件/断线补齐 | 已实现 | TaskRegistry + `/events?since=` + SSE |
| 报告 finalizing | 已实现 | `mark_finalizing`、`finalize_from_task`、`report_kind` |
| 已验证假设自动落 Finding | 已实现 | `_persist_verified_findings` + `finding_create` |
| 树突/假设/尝试/fingerprint/DEAD/pivot | 部分实现并接入主循环 | `agent/tree.py`、`planner.py`；旧 DAG 仍独立 |
| 证据链 | HTTP exchange、HAR、JS、截图、artifact | executor + Evidence API |
| 本地 CVE/CPE/KEV/EPSS | 已落地 | CVE 416,408；CPE 2,717,764；KEV 1,762；EPSS 397,508 |
| 浏览器采集 | Playwright/HAR/JS/截图 | engine/ai 工具 |
| 任务级沙箱 | bwrap + profile | `app/sandbox/` |
| 前端任务/树/证据/报告/Finding | 已接入 | Vue views + API |
| Docker Compose | 10 服务（含 engine-tools） | `AIAS-docker/docker-compose.yml` |

---

> 2026-12-09 03:5x：P4.5 落地——去掉 6 步硬上限，预算是“询问用户”而非替用户停：
> 超线转 waiting_user + 事件，resume 时按 chunk 追加额度（400 步/7200s/4M token 起）；
> 预算与上下文落 `task_context`（V26），支持断点续跑；`execute_code` 在任务有目标时默认允许沙箱出网（白名单=任务目标+镜像源）。
> 证据：`test_runtime_p45_budget.py` 5/5、`TaskContextServiceIntegrationTest` 4/4、
> 真栈 GET/PUT `/api/internal/v1/tasks/{id}/context` 读写正常、E2E 54/54。

## 6. 质量基线（2026-12-08 P0 收口复跑）

| 项目 | 结果 | 说明 |
|---|---|---|
| 前端 | **31 passed / 7 files** | `npm test`；`npm run build` 通过；含任务流、AUTH 面板、决策板/攻击链 |
| AI（本轮相关） | **141 passed** | runtime 契约 63 + auth 78；另有真实 DeepSeek 8/8 探针 |
| AI（全量） | **1687 passed / 27 failed / 36 skipped** | 27 failed 全部是 known-red（cp4/cp5/cp6/pentest/ai_strategy/cve_planner 旧路由测试），归 P10；skipped 是需要 compose 内网/真实 Redis/playwright 浏览器的集成用例 |
| Java | **270 passed / 0 failed** | 独立测试库 `aias_test`（Flyway 自动建表）；P5 新增 ReportFinalizer/TaskPoc/FindingPocGate/PDF 契约（+21） |
| Engine | **293 passed / 0 failed** | `engine/pytest.ini` 固定 importlib 模式；SMB/指纹/数据流用例对齐现状 |
| 真实栈 E2E | **54/54** | `scripts/e2e/verify_stack.py`：P2-03/04/06/08/09/10/11、P2-07 全流程、P4-12 |
| 空 volume 部署 | **16/16** | `scripts/verify-fresh-deploy.ps1`：空库 → Flyway V1..V25 + admin 自举 + 404 契约 |
| Docker/端到端 | **健康** | 10 个服务（含 engine-tools）healthy；AUTH 模式 B noVNC 实机可用 |

规则：

```text
单元测试通过 ≠ 产品闭环完成
历史靶场成功 ≠ 当前版本可发布
Docker 未运行 ≠ 部署可用
```

详细命令与输出见 [archive/2026-12/P2-P3-P4-ACCEPTANCE-REPORT-2026-12-08.md](archive/2026-12/P2-P3-P4-ACCEPTANCE-REPORT-2026-12-08.md)（归档）。

---

## 7. 当前已知问题

### P0（2026-12-08 全部收口）

> 部署/契约类 P0 已修完并实测：空 volume 部署可用、已删 API 返回 404、默认栈含 engine-tools、
> `init.sql` 破坏性脚本已删除。证据见 [archive/2026-12/P0-DEPLOY-CONTRACT-2026-12-08.md](archive/2026-12/P0-DEPLOY-CONTRACT-2026-12-08.md)。

1. **旧控制面已下线**：旧 Orchestrator/Agent 路由、AgentProxyService、前端 orchestrator API 均不可达/已删除；只剩 `app/agents/**` 代码残留，归 P10 清理。**禁止重新挂载两套控制面**（见 [00-RULES.md](00-RULES.md)）。
2. **状态机已补齐**：`waiting_user / waiting_captcha / waiting_credential / waiting_approval / waiting_login / blocked_biometric` 已实现并有事件与 resume；旧 `paused` 仅作兼容保留。
3. **UUID/Long 契约仍有兼容层**：`TaskIdAlias` 存在，但 Approval/Checkpoint/AttackState 等仍有 Long 假设，旧数据和新任务未完全统一。
4. **回归口径**：Java 233/233 全绿；空 volume 部署 16/16；真实栈 E2E 54/54；AI 本轮相关 141/141 全绿，但全量仍有 56 项历史失败（P5/P6 旧 API、engine 集成、Redis 锁配置），不能按“AI 全量全绿”宣传。

### P1

5. **审批能力仍存在**：`ApprovalPolicy` 由 `KERNEL_APPROVAL_ENABLED` 控制，默认关闭；前端没有完整审批中心。旧文档“审批已彻底删除”不准确。
6. **树突与旧 DAG 双轨**：LLM-Core 的 tree 已接入 planner，但旧 `agents/dag.py`/attack tree 仍有一套状态，未完全合并。
7. **OOB 能力缺口**：没有统一 OOB/Interactsh 工具，盲 SSRF/盲 RCE/Log4j 类验证仍受限。
8. **目标级 QPS/背压不足**：有基础预算/限流，但缺少目标级并发隔离和完整背压。
9. **前端告警（2026-12-09 复核：已消除，无需改造）**：7.0 的 `views/AssetManagement.vue` 已在 8.0 重构中删除，替代页 `views/AssetsView.vue` 不调用 `router.push`（行点击走 `openDetail` + `ElMessage` 占位，无跳转意图）；全量 `src` 中凡出现 `router.*` 的视图（`TasksView/TaskDetailView/OverviewView/AiScanView/SettingsView/LoginView/AppShell`）均已 `const router = useRouter()` 或引用 router 单例。`el-radio`/`el-radio-button` 共 3 处 9 个选项全部为 `value=` 写法（Element Plus 2.14.5，`label act as value` 已弃用；告警触发条件 `isGroup && isPropAbsent(props.value)` 不再成立）。证据：`npm test` 7 files / 31 tests 全绿，`npm run build` 成功。
10. **文档漂移**：旧 README、`ai-platform/README.md`、`AIAS-docker/README.md`、CP 报告、升级文档存在旧品牌/旧路径/旧测试数。

### P2

11. 旧品牌残留：Java 包名 `com.sentinel.sentinel_x`、默认数据库名 `sentinel_x`、网络名 `sentinel-net` 仍保留。
12. 本机 Docker/VBS 依赖导致端到端验证不稳定。

---

## 8. 文档权威顺序

```text
1. 本文（当前状态：是什么、跑到什么程度）
2. 00-PLAN.md（唯一现行计划：P5–P13，含 CP 拆解）
3. 00-RULES.md（硬规则：唯一控制面、禁止旧残留、收口四项）
4. 00-DEFECTS.md（缺陷台账）
5. contracts/v8/（契约）与 adr/（架构决策）
6. design/、NETWORK-DEPENDENCIES.md（设计与环境）
7. archive/（历史痕迹：只回答“当时是什么状态”，不作为现状依据）
```

CP 计划类文档、P0–P11 各阶段实施/验收文档、旧路线图已全部移入
[archive/2026-12/](archive/2026-12/README.md)。**不要再从归档里引用“已完成/全绿”作为验收依据。**

## 9. 快速启动

```powershell
cd D:\projects\AIAS-docker
Copy-Item .env.example .env   # 首次
.\quickstart.ps1
```

验证：

```powershell
docker compose ps               # 期望 10 个服务，含 aias-engine-tools
docker compose config --services
docker compose logs -f aias-backend
docker compose logs -f aias-ai

# 空 volume 部署（Flyway + admin 自举 + 404 契约）单独验收
cd D:\projects\AIAS
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\verify-fresh-deploy.ps1
python scripts\e2e\verify_stack.py
```

访问：

```text
http://localhost/
https://localhost/
```

注意：不要删除 `mysql_data` 等数据卷；生产/真实目标必须先确认授权与范围。


