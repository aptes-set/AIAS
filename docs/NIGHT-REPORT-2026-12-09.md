# AIAS 夜间跑批报告（2026-12-09）

- 执行者：夜间执行代理（lead）+ 5 个并行写者（writer-backend / ai-runtime / ai-report / p12a-tools / lab-builder）
- 分支：`AIAS` → `v8-clean`；`AIAS-docker` → `main`
- 时间窗：2026-12-09 04:26 起（≤ 9.5h 预算内完成本夜范围）
- 口径：**完成只由 `scripts/acceptance.ps1` 的 PASS + GLOBAL 门禁决定**；本文所有数字都来自 `docs/evidence/acceptance/*.json` 的原始输出

---

## 0. 一句话结论

**今晚范围内的 4 个阶段全部收口且证据齐全**：P4.5（9/9）、P5（10/10 + 1 PENDING-HUMAN）、P6（4/4）、P12-A（5/5），
**GLOBAL 门禁 6/6 PASS**（后端 270、AI 1672 passed / 27 known-red、前端 31、空 volume 16/16、真栈 E2E 54/54、主库 task=0）。
零 BLOCKED；`P5-11 报告可读性` 按设计留 PENDING-HUMAN。

| 阶段 | matrix 结果 | 等级 | 证据文件 |
|---|---|---|---|
| P4.5 循环与预算（收尾） | **PASS 9 / FAIL 0 / TODO 0** | L3 + 2 条 L4 | `P4.5-20261209_044421.json` |
| P5 报告 / PoC / PDF | **PASS 10 / FAIL 0 / PENDING-HUMAN 1** | L3 + 4 条 L4 | `P5-20261209_045911.json` |
| P6 OOB | **PASS 4 / FAIL 0 / TODO 0** | L3 + 2 条 L4 | `P6-20261209_044339.json` |
| P12-A 感知 | **PASS 5 / FAIL 0 / TODO 0** | L1 + 4 条 L4 | `P12A-20261209_044339.json` |
| GLOBAL 门禁 | **PASS 6 / FAIL 0** | L0–L3 | `GLOBAL-20261209_050523.json` |
| **全阶段快照（同一次运行）** | **PASS 34 / FAIL 0 / TODO 4（范围外阶段）/ PENDING-HUMAN 3** | — | `all-20261209_052130.json` |

> 最后一行是收尾时用 `-Stage all -AllowManual -AllowTodo` 跑的一次**单进程连续快照**：34 项 PASS、0 FAIL；
> 4 条 TODO 全部来自 P7/P8/P10/P13（本夜明确不做），3 条 PENDING-HUMAN 是 P5-11 / P9-00 / P11-00（需人眼/签字）。
> 逐阶段：P4.5 9/0、P5 10/0（+1 human）、P6 4/0、P12A 5/0、GLOBAL 6/0。
> 它不是新的判定口径，只是证明"同一时刻、同一环境下所有在范围内的阶段同时是绿的"。

---

## 1. 做了什么（按阶段）

### 1.1 P4.5 收尾（4 项待完成 → 全部落地）

| 项 | 实现 | 关键文件 |
|---|---|---|
| 沙箱多语言 | runner 镜像装 **Temurin JDK 17.0.21.1 + PHP 8.4.27 + Node v20.19.2**；新增 `/v1/capabilities` **进程内实测**版本（不是"构建时装过"的口头保证） | `ai-platform/docker/Dockerfile.runner`、`app/sandbox/runner_api.py` |
| 停滞检测 | 连续 N 步（默认 3，`RUNTIME_STAGNATION_STEPS`）无新证据 → 写 `stagnation` 事件 + 把"换假设/换机制"注入下一步提示；**不 finalize、不 waiting_user**；计数落 `task_context.context.stagnation`（重启续算） | `app/runtime/stagnation.py`、`service.py`、`reasoner.py` |
| critic 最小版 | 只在"准备 confirmed/verified"时审证据：缺 evidence → 降级 candidate/verifying + `critic_rejected` 事件；证据齐全静默放行；不选工具、不改路线 | `app/runtime/critic.py` |
| 上下文投影 | 六段固定（target/tree/mechanism/open_experiments/recent_evidence/budget），默认 4000 字符有界，超限按优先级裁剪，详情只放 id 懒加载；`RUNTIME_PROJECTION_ENABLED` 可关 | `app/runtime/projection.py` |

另外修了两个**真栈缺陷**（都不是本夜新引入）：
1. `worker.enabled` 不存在 → `main.py` 的 import 一直抛 ImportError 被 `except` 吞掉，**`RUNTIME_WORKER_ENABLED=1` 时 worker 根本没启动**；
2. worker tick 开头读的旧 context 副本会覆盖 service 当步写入的停滞计数（"重启即失效"）。两者都已修 + 单测钉住。

### 1.2 P5 报告 / PoC / Claim / PDF

- **V27 迁移**：`task_claim` / `task_experiment` / `task_poc`，`task_report` 扩展 `five_lens/sections/report_version/final_reason/updated_at`，`task_finding.poc_id`；事件溯源为真相源（`report_finalized` / `poc_created` / `claim_updated` / `experiment_recorded`）。
- **ReportFinalizer（后端，确定性、离线可用）**：九段固定中文标题 + `five_lens` 五视角；`uk_report_task` 保证同一任务只有一份报告（重复 finalize 同一 `report_id`，`regenerate` 只重写内容）；报告失败独立事务 + 3 次重试，**绝不回滚任务终态**；正文只读 `task_*` 持久化数据，**不读 thinking 事件**。
- **手动出报告**：`POST /api/v1/tasks/{id}/report`（任何状态可用，`{reason, regenerate}`）；`stop` 后 ≤10s 出 `incomplete` 报告（实测 0.0s）。
- **PocStore + 回放**：`POST /pocs` 支持 `request_raw` 的三种形态（原始 HTTP 报文 / curl / JSON）；`POST /pocs/{id}/replay` 真发请求并比对 `expected_result`；目标 host 不在 `task_scope` 允许列表 → **409 `SCOPE_DENIED`**。
- **P5-05 门禁（负向）**：`status=confirmed` 的 finding 必须挂 `verified=1` 的 `poc_id`，否则 **409 `POC_REQUIRED`**（AI 的 internal 路径同样拦）。
- **PDF**：AI 侧 WeasyPrint（A4、Noto Sans CJK、页眉页脚页码、表格/代码块样式，自写最小 md→html、不新增依赖）；后端 `GET /api/v1/tasks/{id}/report/pdf` 做鉴权+归属后透传字节；**无 token 401 / 他人任务 404**；AI 不可用 → 503 `PDF_UNAVAILABLE`（不返回空文件）。实测 450KB、2 页、pypdf 抽到「执行摘要/发现详情/结论与后续动作」。
- **前端**：任务报告页新增「导出 PDF」（blob 下载，失败有明确提示）。
- **断点续跑**：杀 worker（`os._exit(137)`）→ 新进程 `task_context.steps` 从 2 继续到 4；同一动作重复 4 次只执行 1 次，其余 3 次记 `duplicate_of`（证据行仍为 1）。

### 1.3 P6 OOB

- `app/oob/`：token/callback 存储（**Redis 优先 + TTL 原生**，进程内降级）、**DNS 监听 5353**（自写最小 DNS 解析/应答，无第三方库）、HTTP 回调入口 `/oob/http/{token}[/子路径]`、内部 API `/api/internal/v1/oob/{tokens,callbacks,health}`。
- 安全：token 32 hex 不可猜；**跨任务读 callback = 403**；token 不存在/过期 = 404（入口与查询一致）；回连正文只落库、当数据不当指令。
- 工具 `oob_probe`（分配 token + 注入模板：SSRF URL / DNS / Log4j JNDI / XXE / blind-RCE curl）与 `oob_poll`（长轮询 → 命中后用 internal API 写 `task_evidence(oob_callback)` → 返回 evidence id）。
- **L4 证据**：`labs/L1` 盲 SSRF 靶场（服务端真 fetch、**只回 `{"ok":true}` 不回显**）→ OOB 收到来自 lab 容器（172.19.0.11）的真实回连 → 证据行落库 → 靶场侧探针确认服务端真发过请求。

### 1.4 P12-A 检测深度（感知）

- 5 个工具：`graphql_schema_dump` / `jwt_inspect` / `jwt_forge` / `oauth_flow_map` / `js_api_extract`，全部**带 `reason` 的判定器**（不只给布尔），已进 `CORE_TOOL_NAMES`（首轮可见）。
- `labs/L1` 变体靶场（`variant=a|b` 同容器两套缺陷）：GraphQL introspection 开/关（关时仍可 `__type` 半盲枚举）、JWT kid 目录遍历 / alg=none、OAuth 前缀绕过 / 完全开放、JS 隐藏 API + 硬编码 token（真 token + 诱饵并存）。
- **首杀率 4/4**（graphql / jwt / oauth / js 四类 flag 全部被工具判定链路拿到），lab 自身首杀 10/10（a=5/5、b=5/5）。

---

## 2. FAIL / BLOCKED 明细

**最终 BLOCKED：0。** 本夜出现过、但都已修掉并复跑通过的问题：

| # | 现象 | 根因 | 处置 | 复跑结果 |
|---|---|---|---|---|
| 1 | P45-05 FAIL（沙箱无 java/php/node） | runner 镜像只有 python | 装 Temurin17/PHP/Node + `/v1/capabilities` | PASS |
| 2 | P45-09 / P6 / P12A 首批 FAIL（"缺少期望输出"） | matrix 命令被 `powershell -Command` 二次解析吃掉引号；中文 check 名在 GBK 控制台变 mojibake 后匹配不到 | 命令改走 `.ps1` 脚本文件；expect 只用 ASCII 前缀 + `FAIL=0` | PASS |
| 3 | P5-08 503 `PDF_UNAVAILABLE`，AI 侧 `Invalid HTTP request received` | **JDK HttpClient 默认 HTTP/2 对明文端口发 h2c upgrade**，uvicorn/h11 直接 400 | `ReportPdfClient`/`TaskPocService` 显式 `.version(HTTP_1_1)` + 重建镜像 | PASS（450KB `%PDF-1.7`） |
| 4 | `RUNTIME_WORKER_ENABLED=1` 但 worker 从不启动 | `app.runtime.worker.enabled` 不存在（ImportError 被吞） | 补 `enabled()` + 单测 + 真栈验证 | PASS |
| 5 | P5-10 第一版失败（attempt 未落库 / 续跑不前进） | fixture 的 hypothesis 不在树里（后端拒"假设不存在"）；killed worker 的 Redis 租约未过期 | 先 seed 真假设；等租约 TTL（测试里 5s）后新进程接管 | PASS（steps 2→4、duplicate=3、evidence=1） |
| 6 | G-06 FAIL | matrix 命令内联 SQL 的引号被二次解析 | 新增 `scripts/e2e/check_main_db_clean.ps1` | PASS（`task_rows=0`） |
| 7 | 沙箱镜像构建 `FROM sentinel-x/ai-platform:4.0` 不存在 | P10 品牌清理后旧 tag 已消失 | 改 `FROM aias/ai-platform:7.0`（同源同依赖） | 构建成功 |
| 8 | 收尾时证据 JSON 突然变 0 字节（`P12A-*.json` 4 个空文件） | `acceptance.ps1` 里有中文注释但**无 UTF-8 BOM**：Windows PowerShell 5.1 按 GBK 解码，多字节字符吞掉了下一行（`$jsonText = ...` 被并进注释），于是序列化结果为空；`WriteAllText` 静默写出 0 字节 | ① 脚本存成 **UTF-8 BOM**（PS 5.1 才会正确按 UTF-8 读）；② 证据 JSON 用 `WriteAllBytes` 写**无 BOM** UTF-8；③ 内容为空时**显式抛错**而不是写空文件；④ 顺手给 `scripts/preflight.ps1`（同样问题）补 BOM | 复跑 P12A 写出 9500 字节可解析 JSON；全阶段快照 34/0 一致 |

---

## 3. 未做清单（明确没碰）

```text
P7  内网 / pivot / 资产图          未开始（需授权内网靶场，PENDING-HUMAN）
P8  RAG / 经验库可信              未开始
P9  前端正式收口                  未做（仅加了 PDF 导出按钮；视觉/交互仍需人眼）
P10 清债与品牌                    未做（27 条旧路由测试仍 known-red，见 G-04）
P11 全量 L6 验收                  未做（需人签字）
P13 治理 / 合规 / 实战准备         未做
P12-B/C/D（构造 / 验证 / 机制库）   未做（本夜只做 A 感知）
P5-11 报告可读性                   PENDING-HUMAN（章节顺序/措辞/业务影响需人看）
```

生态留口（仍未接线，位置已留）：
```text
E-1 MCP 客户端：app/mcp/ 目录在，零接线（P12-A 之后接）
E-2 多语言沙箱：已按语言装进 runner（python/java/php/node），后续可加 ruby/go
E-3 靶场扩展：labs/L1 单容器多端点 + variant 机制，新增只需加路由 + 变体
E-4 机制库：P12-D/P8 共用 trust/ttl/acl，表结构预留
E-5 多租户/计费：仍只在数据模型留 tenant_id 可空字段
```

---

## 4. DECISIONS（设计分歧按 00-PLAN 默认执行，逐条记录）

1. **沙箱基础镜像**：`sentinel-x/ai-platform:4.0` 已不存在 → 改 `aias/ai-platform:7.0`（同源 python:3.11-slim + 同依赖）。JDK 版本：Debian 13 只提供 openjdk-21/25，先试 Adoptium **temurin-17**（成功），源不可达才退 openjdk-21。
2. **OOB 存储 = Redis（不是 MySQL 表）**：TTL 是原生能力、跨任务隔离简单、无 schema 变更成本；"落库"由 Redis + `task_evidence`（证据链）两段承担。DNS 监听 5353（非 root 绑不了 53），生产需前置 DNAT 53→5353。
3. **PDF 渲染在 AI（WeasyPrint）而不是 backend**：AI 镜像已带 `fonts-noto-cjk` + pango；backend 只做鉴权/归属/透传，并**也装 CJK 字体兜底**。这样避免两套渲染/模板实现漂移。PDF 失败一律 503，不返回空文件。
4. **`RUNTIME_WORKER_ENABLED=0`（.env）**：夜间验收要确定性（自己的 driver 进程驱动 worker），避免容器内 worker 与验收进程抢同一任务。`enabled()` 语义与"真栈能启动 worker"已用单测 + 手动验证证明；上线按业务需要置 1。
5. **P5-10 的模型层是 fixture**：夜间无 LLM key，用 deterministic reasoner 驱动**真实** Router/Executor/持久化/记账。证据文件里写明了这一口径，不当"真模型端到端"宣称（见 `00-LIMITS` N-16）。
   > **更正（2026-12-09 下午）**：当时"夜间无 LLM key"是误判——只查了 `OPENAI_API_KEY`（空），而 `DEEPSEEK_API_KEY` 一直在且可用。用 fixture 是**为了验收确定性主动选择**，不是环境缺 key。下午已用真模型跑通 1 步（`tokens_spent=1272`），并补上 P4.5 漏掉的 token 记账（此前恒为 0）。
6. **POST /report 返回 snake_case，GET /report 返回 camelCase**：POST 是新端点（按契约字段），GET 沿用 P2 的 `TaskReportView`。验收脚本两者都兼容；不改老契约。
7. **工具总数断言 97 → `>= 97`**：契约是"每个注册工具都有可校验 schema"，不是那个数字；P6 +2、P12-A +5、P5 +2 之后总数 **106**。
8. **`/oob` 免内部 token**：OOB 回调必须由目标侧直接可达，鉴权靠 URL 里的不可猜 token + TTL；入口只记录、不返回任何数据。
9. **critic 只审"确认态"**：不做决策、不选工具；隐式 confirmed（`finding_create` 带 evidenceIds 但没给 status）也纳入审查——否则 AI 可以绕过门禁。
10. **report_finalize 从 evidence/attempt 取数，禁止编造**：取不到就写 `insufficient_data：<原因>`，不补"看起来合理"的内容。

---

## 5. 遗留风险与已知限制

```text
1) 27 条旧路由测试仍是 known-red（cp4/cp5/cp6/pentest/ai_strategy/cve_planner）→ 归 P10；
   G-04 只允许这 27 条，本夜无新增红。
2) 前端若干组件的中文是历史 mojibake（U+FFFD 以外的"错字"型损坏，如 TaskReportPanel 的按钮文案），
   属 P9/P10 文案清理；本夜新增文案是正确 UTF-8。
3) P5 PDF 依赖 AI 服务在线；OOB DNS 依赖 53→5353 的部署侧映射；两者都写进 00-LIMITS（N-14/N-15）。
4) 验收脚本会建/删任务（task 及其 12 张子表），运行期间 30 秒内别同时跑两个阶段，避免 G-06 看到残留。
5) 主库迁移前已 dump：backups/aias_20261209_044237.sql.gz（582,406 bytes），V27 已核对 flyway_schema_history=27/1。
```

---

## 6. 明早第一件事（照抄即可）

```powershell
# 1) 30 秒确认全绿（会重跑 5 个阶段 + GLOBAL，约 12-15 分钟）
cd D:\projects\AIAS
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\acceptance.ps1 -Stage all -AllowManual -AllowTodo

# 2) 看本夜证据（按阶段各一份）
Get-ChildItem docs\evidence\acceptance\*.json | Sort-Object LastWriteTime -Descending | Select-Object -First 8 Name
#   P4.5-20261209_044421.json / P5-20261209_045911.json / P6-20261209_044339.json
#   P12A-20261209_044339.json / GLOBAL-20261209_050523.json
#   P5 PDF: docs\evidence\acceptance\p5-report-20261209_045953.pdf（2 页，可用 pypdf 抽中文）

# 3) 人看一眼 P5-11（报告可读性）：随便建个任务 → POST /report → 读九段
#    http://localhost/  → 任务详情 → 报告 → 「导出 PDF」
```

**建议的下一步顺序**：`P12-B（构造：upload/LFI/deserialization + Java gadgets，沙箱已有 JDK17）` →
`P7（内网/pivot，需你给授权靶场）` → `P9（前端收口，顺手清 mojibake 文案）` → `P8` → `P13` → `P10`（破坏性，最后） → `P11`。

---

## 7. git log / push 状态

```text
AIAS (v8-clean)
  80db7db  fix(acceptance): evidence JSON must be BOM-free and never silently empty
  074b452  docs(night): NIGHT-REPORT-2026-12-09 + consolidated evidence + acceptance command rules
  2d8e276  feat(p5): report nine sections + PoC store + replay + PDF + resume; acceptance all green
  9906a62  feat(p4.5/p6/p12a): sandbox multilang + stagnation/critic/projection + OOB service + authz tools
  → pushed: b255f63..80db7db  v8-clean

AIAS-docker (main)
  f2e788f  docs(env): explain RUNTIME_WORKER_ENABLED acceptance override
  3103dd4  feat(compose): scripts mount + OOB env for P5/P6 acceptance
  → pushed: 41af674..f2e788f  main
```

工作区状态：两个仓库 `git status` 干净；主库 `task=0`；容器 `aias-ai / aias-backend / aias-sandbox / aias-lab-l1` 均 healthy。

---

## 8. 复跑单阶段速查

```powershell
cd D:\projects\AIAS
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\acceptance.ps1 -Stage P4.5      # 9 项，约 4 分钟（含真栈 E2E）
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\acceptance.ps1 -Stage P5 -AllowManual   # 10 项 + 1 human
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\acceptance.ps1 -Stage P6        # 4 项（含 31s TTL 验证）
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\acceptance.ps1 -Stage P12A      # 5 项（L1 变体靶场）
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\acceptance.ps1 -Stage GLOBAL    # 6 项（约 8-10 分钟）

# 单个 FAIL 想单独看：matrix 里每项的 command 都可直接跑
python scripts\e2e\verify_p5_report.py --only P5-08
python scripts\e2e\verify_p6_oob.py --only P6-04
docker exec -w /app -e PYTHONPATH=/app -e ALLOW_INTERNAL_TARGETS=1 aias-ai python scripts/e2e/verify_p12a_lab.py --only P12A-03
```

**靶场起停**（P6/P12-A 依赖，容器名 `aias-lab-l1`，端口 18100）：
```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File D:\projects\AIAS\scripts\labs\start_lab_l1.ps1
python D:\projects\AIAS\scripts\labs\verify_lab_l1.py     # lab 自身首杀 10/10
```
