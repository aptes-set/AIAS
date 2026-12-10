# 任务书 · 2026-12-11 全量修复（B0–B6）

> 这份文件是**给执行会话的唯一输入**。你不需要读别的对话记录，按本文做完即可。
> 配套验收：`docs/acceptance/REPAIR-ALL-ACCEPTANCE.md`（先读它，再动手）
> 计划来源：`docs/PLAN-2026-12-11-REPAIR-ALL.md`（诊断依据，不必逐条复述）

---

## 0. 基线（动手前先核一遍，不一致就停下问）

```text
仓库        D:\projects\AIAS           HEAD = e065170   工作区干净
            D:\projects\AIAS-docker    HEAD = ffc054d   工作区干净
主栈        aias-backend(18082) aias-ai aias-engine aias-engine-tools aias-mysql(3307)
            aias-redis aias-rabbitmq aias-qdrant aias-sandbox aias-frontend(80) 全 healthy
DB          root / local_root_123，主库 aias，端口 127.0.0.1:3307
部署形态    一台内网机器跑这套服务，同内网其它机器浏览器登录访问；**不对公网开放**
            **单租户**：一个部署一份数据，不做多租户、不做行级隔离（见 §2 红线）
已完成      25 项判定 25 PASS；L5 14/14；L6 五维全过、阶段数 14；/auth-lab 前端页已删
```

常用命令（Windows PowerShell，在对应目录执行）：

```text
前端测试        cd D:\projects\AIAS\frontend    →  npm test
前端构建        cd D:\projects\AIAS\frontend    →  npm run build
后端编译        cd D:\projects\AIAS\backend     →  .\mvnw.cmd -B -q -DskipTests compile
后端测试        cd D:\projects\AIAS\backend     →  .\mvnw.cmd -B test        （>3 分钟，转后台）
矩阵闸门        cd D:\projects\AIAS             →  python scripts/check-matrix-rules.py
AI 侧测试       cd D:\projects\AIAS\ai-platform →  python -m pytest -q
```

**已知的坑（照抄，别自己试错）**

1. `npm run test:unit` 不存在，脚本名是 `test`。
2. Windows 控制台读 UTF-8 文件会乱码：看文件用读文件工具，别用 `Get-Content` 判断内容；判断成败只看退出码与最后一行 `summary`。
3. `check-matrix-rules.py` 在 Windows 会打印乱码的 `[PASS]` 行，**属正常**，以 `PASS=7 FAIL=0` 与退出码 0 为准。
4. `aias-frontend` 跑的是旧 dist，改前端后必须重新 build + `docker compose up -d frontend`，否则线上看不到变化。
5. 后端 `mvnw` 首次跑要下依赖，可能 5–10 分钟；一律后台跑，别在超时里等。

---

## 1. 硬规则（上一轮踩过，违反即返工）

1. **任何超过 50 行的输出**（命令输出、日志、审阅清单）一律落文件，聊天里只回摘要 + 文件路径。
2. **每批结束立刻 commit**，一次 commit 只装一批；commit message 用本文给的格式。
3. **单命令超 3 分钟转后台**，用 job 机制收结果，不要空等。
4. **每批结束跑一次矩阵闸门**（`check-matrix-rules.py`），不绿不进下一批。
5. 同一件事连续失败 3 次 → 记 `BLOCKED`，写清卡点与已试方案，跳过继续下一批，最后统一列。
6. 每批都要在 `docs/evidence/repair/<批次>/` 下落证据（命令输出、截图、DB 查询结果），**没有证据的"已修"不算修**。

---

## 2. 红线（碰了就算失败）

```text
① 不改 ai-platform/app/models.py、compile_args、arg_hints、tool_router 评分、spec
② 不改 L6 ⑦ 判据与 B1–B6 既有证据（REPORT-2026-12-11-B*.md、signoff/*.json）
③ 不合并 scan_report 与 task_report 两张表，不改这两张表结构
④ 不新增表、不新增列（本任务书所有改动都要求"无 DDL"）
⑤ 不改 Java 包名 com.sentinel.sentinel_x、不改库名 aias、不改 MYSQL_USER
⑥ 不动 Python 3.12 基线（ai-platform 镜像保持 3.12）
⑦ 不删 AuthLabController（/auth-lab/login、/auth-lab/captcha 是 T3 验收靶站）
⑧ 不把"没做"写成"做了"：做不到就记 BLOCKED 并说明，这是唯一被允许的失败方式
⑨ 不做多租户：不加 tenant_id、不加行级隔离拦截器、不改唯一键（本项目单租户设计）
⑩ 不做 pivot 真隧道 / SOCKS / 端口转发（产品定位 = 渗透测试与漏洞验证）
```

---

## 3. 批次总览

```text
B0  三个小修：错态/空态互斥 + 补建 aias 用户 + 身份可信（actor 服务端覆盖）  5h
B1  报告面 A（两 tab）+ 报告下拉 C + 欢迎页内容充实                        6.5h
B2  停止的扫描任务能出报告（未完成）                                       4h
B3  N-39 跨步占位符落 task_context，重启可续                               6h
B4  N-33 login-handoff close 支持 revoke                                   2h
B5  可用性四项：N-14 / N-15 / N-18 / N-37                                  4.5h
B6  文档口径更正 9 条 + D-012 + CI 决断 + B5 重放脚本                      3h
B7  部署与证据刷新：前端重建、P9-01 重跑、STATE-MASTER、测试基建三小条      2h
B8  发布收尾：README 重写、CHANGELOG 补 5.0–8.0、tag v8.0.0、RELEASE-8.0     8h
合计 41h ≈ 5 个工作日
```

---

## 4. B0 · 错态互斥 + 补建用户 + 身份可信（5h）

### B0-1 N-28② 错态与空态同时渲染

- 现状：`frontend/src/views/TasksView.vue:44` 是 `v-if="error"` 的错误横幅，`:49` `v-if="loading"`，`:53` `v-else-if="!total"` 的空态——两条独立链，接口报错且 `total=0` 时横幅与"还没有任务"同时出现。
- 步骤：
  1. 把 44/49/53 改成一条互斥链：`v-if="loading"` → `v-else-if="error"` → `v-else-if="!total"` → `v-else`（列表）
  2. 错误横幅保留"重试"按钮，空态保留"去创建"引导
  3. 参照 `frontend/src/views/ReportsView.vue:33-51` 的写法（那边已经是互斥的）
- 落盘：`frontend/tests/tasks-view-states.test.js` 新增 1 条（mock 拒绝 → 断言 `[data-test="empty-state"]` 不存在、`[data-test="task-error"]` 存在）
- 验收：`npm test` 全绿；真故障注入（`RENAME TABLE task -> task_b0fault` → 打开任务页 → 还原）截图
- 回滚：`git revert`

### B0-2 N-45② 新环境不补建 `aias` 用户

- 现状：MySQL 只在**空 datadir** 上按 `MYSQL_USER` 建用户；老卷起新库不补建，backend 报 1045。B1/B2 两个变体都踩过，靠手工跑 `AIAS/scripts/migrate/phase5_grants.ps1` 才过。
- 步骤：
  1. 新建 `AIAS/scripts/migrate/ensure_app_user.ps1`：
     - 入参 `-Host 127.0.0.1 -Port 3307 -User root -Password ***`
     - 查 `SHOW GRANTS FOR 'aias'@'%'`；为空 → 调用 `phase5_grants.ps1` 的授权逻辑（抽公共函数，不要复制一份）
     - 已存在 → 打印 `ensure_app_user: already ok` 并退出 0
  2. `AIAS-docker/deploy.ps1`、`quickstart.ps1` 在 `up -d` 且 healthy 之后加一步调用（失败非零退出，禁止静默）
  3. `phase5_grants.ps1` 改为调用同一个公共函数，避免三份实现
- 验收：
  - `docker compose down -v` → 起栈 → 脚本自动补建 → `aias-backend` healthy → 矩阵 7/7
  - 再用已有卷起一次 → 输出 `already ok` 且不重复授权
  - 证据：两次起的脚本输出落 `docs/evidence/repair/b0/ensure-user-*.log`
- 回滚：脚本改动，`git revert`

### B0-3 身份可信：`actor` 由服务端决定（3h）

- 现状：`auth_session.actor`、`task_event.payload.actor`、`operation_log` 里的操作人，是**请求体传什么就写什么**。已登录的普通用户可以在请求里写 `actor: "admin"`，审计会记成 admin 干的。这是单机内网部署下唯一真实存在的身份风险（多租户不做，见 §2 ⑨）。
- 步骤：
  1. `AuthLoginController` 写 `auth_session` 前，`actor` 一律取 `SecurityContext.getAuthentication().getName()`，忽略请求体同名字段
  2. `TaskRuntimeServiceImpl.appendEvent`（及内部 `appendExternalEvent`）写事件前同样覆盖 `actor`
  3. `operation_log` 落库处同样覆盖
  4. 前端**不用改**（继续传也无害，后端不采信）
  5. 不引入 `tenant_id`、不改表结构；`tenant` 字段保持现状（单租户部署下无隔离语义）
- 落盘：单测 3 条（伪造 actor 被覆盖 / 未登录拒绝 / 正常身份原样通过）+ 1 条端到端
- 验收：
  - 用普通账号发一个 `actor: "admin"` 的请求 → `SELECT actor FROM auth_session WHERE id=<id>` 得到的是**该账号用户名**
  - `SELECT payload FROM task_event ORDER BY seq DESC LIMIT 1` 里 `actor` 同样是真身份
  - 证据：`docs/evidence/repair/b0/identity-trust.json`（请求体、库里实际值、单测输出）
- 回滚：`git revert`

### B0 提交

```text
fix(修复 B0): 任务页错态与空态互斥；起栈自动补建 aias 用户；actor 改为服务端身份（N-28②/N-45②/身份可信）
```

---

## 5. B1 · 报告面 A + 下拉 C + 欢迎页（6.5h）

### 5.1 后端：新增 AI 任务报告列表接口

- 现状：`task_report` 只有按 taskId 单取（`backend/.../controller/TaskRuntimeController.java:70`），没有列表，所以前端做不出分页。
- 步骤：
  1. 新建 `backend/src/main/java/com/sentinel/sentinel_x/controller/TaskReportListController.java`
     - `GET /api/v1/task-reports?page=1&size=20&keyword=`
     - 关联 `task_report r JOIN task t ON r.task_id = t.id`，条件 `t.user_id = 当前用户`
     - 返回 `{items:[{reportId, taskId, kind, createdAt, finalReason, targetUrl, title}], total, page, size}`
     - 排序 `r.created_at DESC`；`size` 上限 100；跨用户一律空结果（不返回 403，避免枚举）
  2. `mapper/TaskReportMapper.java` 加 `@Select` 查询（**不建视图、不加表**）
  3. DTO `dto/TaskReportFeedItem.java`
- 单测：`TaskReportListControllerTest` 2 条（本人可见 / 他人为空）

### 5.2 前端：报告页两 tab

- 现状：`frontend/src/views/ReportsView.vue:196` 只查 `/reports`（scan_report），预览是 iframe + HTML。
- 步骤：
  1. 顶部加 segmented：**扫描报告 / AI 任务报告**
  2. 扫描 tab：现有逻辑与渲染完全不动
  3. AI tab：表格列 = 报告类型 kind / 任务 / 生成时间 / 操作（预览、下载 md、PDF）
     - 预览复用 `frontend/src/components/TaskReportPanel.vue`（markdown + DOMPurify 已有），**不许写第二套渲染**
     - 数据源：新增 `frontend/src/api/taskReports.js`（list / content / download / pdf）
  4. 「生成报告」按钮只在扫描 tab 显示（AI 报告由 finalize 自动生成，不允许手工补）
  5. 两个 tab 的载/错/空三态各自独立
  6. **改完必须重建前端容器**：`cd D:\projects\AIAS\frontend; npm run build` → `cd D:\projects\AIAS-docker; docker compose up -d --build frontend`；不重建则线上仍是旧 dist，A1-5~A1-11 全部看不到

### 5.3 下拉 C

- 现状：`ReportsView.vue:236-245` 的 `catch` 把失败吞成空数组；只拉首屏 50 条，无分页无搜索。
- 步骤：
  1. `catch` 改写 `taskError`，下拉下方出 inline-error + 重试
  2. 下拉改 `remote` + `filterable`，`pageSize=20`，滚动加载
  3. 选项带中文状态（`FINISHED→已完成 / STOPPED→已停止 / FAILED→失败`）
  4. 选中 `STOPPED` 且无结果的任务 → 前端先提示"已停止且没有产生结果，等引擎回执后再试"，不再让用户点了才报错

### 5.4 欢迎页内容充实（1.5h）

- 现状：`frontend/src/views/WelcomeView.vue` 只有 nav / hero / 工作台 3 卡 / 任务预览 / 证据 3 卡 / footer（1–96 行），**风格保留不动**，缺的是"这是什么、能干什么、边界在哪、怎么接进来"。
- 只加内容，不改视觉基调（沿用现有 CSS 变量与 `welcome-section` / `welcome-card` 结构）：
  1. **流程 4 步**：授权 → 建任务 → 推理与证据 → 出报告；每步一句"用户看到什么"
  2. **能力清单**：6–8 项，用真实能力名（SQL 注入、XSS、SSRF、越权/IDOR、业务逻辑、源码审计、占位符链、flag 探测），每项一句边界说明（例如"IDOR 需身份基线，缺基线判 inconclusive"）
  3. **边界与授权声明**：只对授权目标动作；不做真实内网隧道；报告为未完成时明确标注 incomplete
  4. **部署与访问**：一台内网机器部署、同内网浏览器访问、不对公网开放、BYOK（模型 key 在本地配置）
  5. 页脚补一行：版本号 + 构建日期（从 `package.json` 读，别手写死）
- 不做：不引入新依赖、不加动效库、不放虚构客户 logo/数据
- 验收：
  - 新增 4 个 section 在 1440×900 与 390×844 下都无横向溢出（截图各 1 张）
  - 页面文字里不出现占位串（`TODO`/`lorem`/`示例文案`）
  - `A1-13~A1-17` 全绿

### B1 验收

```text
后端  mvnw -B test 通过（新增 2 条）
前端  npm test 通过（新增 4 条：两 tab 三态、下拉错误态、状态文案；欢迎页 +1 条断言 4 个 section 存在）
手工  扫描报告 iframe 出纸；AI 报告 markdown 出正文；两者 PDF 都能下
      欢迎页 1440 / 390 两张截图，无横向溢出、无占位文本
矩阵  check-matrix-rules.py → PASS=7 FAIL=0
证据  docs/evidence/repair/b1/*.png + *.json
提交  feat(修复 B1): 报告页两 tab（扫描/AI 任务）+ 下拉错误态与分页；欢迎页补流程/能力/边界/部署
```

回滚：单 commit revert，无 DDL。

---

## 6. B2 · 停止的扫描任务出报告（4h）

- 现状三处断点：
  1. `backend/.../mq/ScanTaskConsumer.java:165-169` 终态保护把引擎迟到的 `STOPPED` 回执直接丢弃
  2. `backend/.../service/ScanTaskServiceImpl.java:204-209` 非 FINISHED 写库时把 `result_json` 置 null
  3. `backend/.../service/ScanReportServiceImpl.java:152-160` 生成报告要求有 `result_json` 或有漏洞
- 步骤：
  1. `stopTask`（`ScanTaskServiceImpl:295-313`）：置 STOPPED 时**保留** `result_json`，补一条单测锁住
  2. `updateTaskStatusAndResult`：`STOPPED` 分支不再无条件清空结果
  3. `ScanTaskConsumer.handleResult`：终态保护改成
     - 已是 `FINISHED` → 仍丢弃（不变）
     - 已是 `STOPPED` 且来的是 `SUCCESS/PARTIAL/STOPPED` → 走新方法 `handleStoppedResult(taskId, resultJson)`：
       合并结果 → 漏洞/资产入库（复用 `handleScanSuccess` 的入库段）→ 生成报告 → **状态保持 STOPPED**
     - 幂等：以 `scan_report` 是否已存在为准，已存在就只补结果不重复入库
  4. 报告名：STOPPED 时加后缀「（未完成）」
  5. `generateReport`：STOPPED 且两者皆无 → 报错文案改成「任务已停止且没有产生任何结果，无法生成报告」
- 验收：
  - 单测：`handleStoppedResult` 连投两次只入库一次；STOPPED 保留 `result_json`
  - 真跑：起一次扫描 → 中途 stop → `scan_report` 有 1 条、名字带（未完成）、漏洞数不重复
  - 负向：0 结果停止 → 生成接口返回上述文案，前端展示同一句
- 提交：`fix(修复 B2): 停止的扫描任务保留结果并生成未完成报告`

---

## 7. B3 · N-39 跨步占位符可续（6h）

- 现状：`ai-platform/app/runtime/service.py` 的 `_step_history` 只在进程内保留最近 20 步；`aias-ai` 重启后 `{{stepN.x}}` 报 `placeholder_undefined`。
- 步骤：
  1. 每步结束时把 observation **摘要**写进 `task_context.context.step_history`：`{step, url, method, status, keys:[...]}`，上限 20 条、单条 ≤2KB、按 step 覆盖
  2. `service._step_history` 作内存缓存；miss 时从 context 回读并重建
  3. **不落响应体全文**（体积 + 脱敏风险），只落可解析占位符所需字段
  4. 与 `ai-platform/app/runtime/action_memory.py` 的 `tried_actions` 并存，互不覆盖
- 验收：
  - 单测 3 条（写 / 回读 / 裁剪到 20）
  - 真跑：任务走到第 5 步 → 重启 `aias-ai` → 第 6 步仍能解析 `{{step4.url}}`
  - 证据：`docs/evidence/repair/b3/restart-resume.json`（重启前后 step_history 与解析结果）
- 提交：`fix(修复 B3): 跨步占位符摘要落 task_context，重启后可续（N-39）`

---

## 8. B4 · N-33 `close` 支持 revoke（2h）

- 现状：`POST /login-handoff/screen/close` 只释放浏览器 context + 删 storage_state，DB 里 `auth_session` 仍在（28800s TTL）。
- 步骤：
  1. 接口加 `revoke` 参数（默认 false，保持兼容）
  2. `revoke=true` → 同时把该 label 的 `auth_session` 置失效（用现有字段或 `revoked_at`，**若加列则本批作废**，改用事件标记 + TTL 立即过期两条路之一，先在 commit 说明里写清选了哪条）
  3. 落一条 `session_revoked` 事件，含 label 与 actor
- 验收：单测 2 条（默认不删 / revoke 后该 label 立刻 401）；AUTHZ 用例复用 revoke 后断言 401
- 提交：`feat(修复 B4): login-handoff close 支持 revoke 语义（N-33）`

---

## 9. B5 · 可用性四项（4.5h）

| 项 | 做什么 | 验收 |
|---|---|---|
| N-14 | AI 不可用时 PDF 不再 503：backend `ReportPdfClient` 捕获 `PDF_UNAVAILABLE` 后，用后端已有的 `HtmlPdfConverter` 把 markdown 转简版 HTML 再出 PDF，并在响应头/报告页标注 `degraded` | 停掉 `aias-ai` → 导出 PDF 成功且标注 degraded；恢复后走原路径 |
| N-15 | `AIAS-docker/docs/DEPLOY.md` 补 OOB DNS：生产需前置 DNAT 53→5353 或把 `<token>.oob.<domain>` 解析到 5353；附自检 `dig @host -p 5353 test.oob.example` | 文档有该节 + 一条可复制命令 |
| N-18 | BYOK「无 key → waiting_user」补真栈用例：临时清 AI 容器 env → tick → 断言 `waiting_user` → 还原；并入 L1 门禁脚本 | 用例可重复跑，还原后全量仍绿 |
| N-37 | engine 镜像瘦身：`engine/Dockerfile` 的 `trivy-db` stage 改为可选（`ARG WITH_TRIVY_DB=0`），库改挂宿主 volume `/app/.trivy-cache`；缺库时显式 degraded 不静默 | 镜像从 3.35GB 降到 ≤1.5GB；有库时 image scan 仍 PASS，无库时 `[DEGRADED]` 且不计通过；同步改 N-20 措辞 |

提交：`fix(修复 B5): PDF 降级、OOB DNS 文档、BYOK 真栈用例、engine 镜像瘦身`

> N-37 与 N-20 是同一件事的两面，改完必须回写 `00-LIMITS`，否则又造一对互相矛盾的条目。

---

## 10. B6 · 文档口径 + 收尾（3h）

1. **更正 9 条过期条目**（改前先按本文给的证据核一遍现状，变了就按变了写）：
   - `N-40`：DEF-01 已关闭（`00-DEFECTS.md` DEF-01 + `BYOK-l5-20261210_221722.json`）
   - `N-29`：PoC replay ROE 已实现（`TaskPocService.java:54-59`）
   - `N-20`：trivy 库已内置 `/app/.trivy-cache` 1.9G（`docker exec aias-engine du -sh`）
   - `N-22`：与 25 项第 5/8/9/10/11/12/13/14 项冲突，改成"旧 agents 删除后，8 条能力已在新栈重建并通过验收"
   - `N-26`：网络已改名并 GLOBAL 9/9
   - `N-1..N-7 / N-12 / N-13`：按各 PHASE 报告改成已完成
2. **新增 D-012**：`DECISIONS.md` 写「主动流量法取代 24h 观察窗口」，并在 `D-010` 顶部标"部分被 D-012 取代"——消掉 25 项 24/25 与 D-010 的矛盾
3. **CI 决断**（二选一，选完在 commit 里写明理由）：
   - 修 `.github/workflows/ci.yml` 路径 `sentinel-x*` → `backend/frontend/engine` 并接 Gitee Go；**或**
   - 删掉该文件，在 `docs/00-RULES.md` 写明"验证入口 = `scripts/e2e/l5_gate.py` + `scripts/check-matrix-rules.py`"
4. **B5 重放脚本**：`scripts/migrate/phase5_replay.ps1` —— 写 N 行 → 3 次采样 delta=0 → 清理；把命令挂进 `REPORT-2026-12-11-B5.md` §2
5. **N-35 补一句**：`/auth-lab` 前端页已删（2026-12-11），靶站与 `AUTH_LAB_DEBUG` 保留，T3 验收链不受影响

提交：`docs(修复 B6): N 系列 9 条过期条目更正 + D-012 + CI 决断 + B5 重放脚本`

---

## 10.5 B7 · 部署与证据刷新（2h）

前六批改的是代码与文档，这一批保证**运行环境和证据跟得上**，否则"修了但线上没变"。

### B7-1 前端重建并确认线上生效

- `cd D:\projects\AIAS\frontend; npm run build`
- `cd D:\projects\AIAS-docker; docker compose up -d --build frontend`
- 打开 `http://127.0.0.1/`：菜单里**没有**「登录适配」；报告页有**两个 tab**
- 证据：`docs/evidence/repair/b7/menu-reports.png`

### B7-2 P9-01 走查重跑（证据已过期）

- 现状：`docs/evidence/p9/20261211_034334/` 是删 `/auth-lab` **之前**的，仍是 19 条路由
- 跑 `python scripts/e2e/verify_p9_ui.py --only P9-01`，确认 `routes=18`、`FAIL=0`
- 新证据落 `docs/evidence/p9/<新时间戳>/`，旧目录保留不删（历史对照）

### B7-3 STATE-MASTER 更新

- `docs/STATE-MASTER.md` 顶部「当前」块改成修复后的实测数字（日期、批次、关键指标），旧快照下沉为历史块
- 不许写"已全部修复"，要写清 PASS/BLOCKED 计数

### B7-4 测试基建三小条（改文档或一行代码即可）

| 条目 | 做什么 | 期望 |
|---|---|---|
| N-31 | `local_server()` 启动后加 ready 探测（拿掉"重试一次"这个补丁）或明确保留并写清触发条件 | 连续跑 3 次 G-04 无 `g04-retry` 告警；仍偶发则保留并记 BLOCKED |
| N-41 | 容器内 21 条 skip：把 `labs/` 靶场树只读挂载进 `aias-ai`（compose 加一行），或明确写"容器内不跑这 4 个文件" | 挂载后容器内 skip 数下降；不挂则文档写死口径 |
| N-17 | `tests/test_bench_p6.py` 里指向旧靶场 `sx-lab-web` 的用例改成指向现役 `labs/L1`，或标记 `@pytest.mark.skip` 并写明原因 | `pytest -q` 无 "fixture not found" 类噪声 |

提交：`chore(修复 B7): 前端重建、P9-01 证据刷新、STATE-MASTER 更新、测试基建三小条`

---

## 10.6 B8 · 发布收尾（8h）

前七批把代码修干净了，这批保证**别人 clone 下来第一眼看到的东西是对的**。现状（已核）：

```text
README.md:1        "AIAS（当前代码 7.0，目标 8.0）"  —— 代码已是 8.0
README.md:9        指向 docs/00-IMPLEMENTATION-PLAN.md  —— 该文件不存在（死链）
CHANGELOG.md       最后一条停在 4.0.0 (2026-09-09)，5.0/6.0/7.0/8.0 全缺
git tag            最新 v7.0.2-llm-core，无 v8
```

### B8-1 README 顶部重写（2h）

1. 标题与首段改成 8.0 现状：Java 后端 + Python AI 中台 + Vue 3 控制台**已收口**，单机内网部署、单租户、不对公网
2. 把死链 `docs/00-IMPLEMENTATION-PLAN.md` 换成实际存在的入口：`docs/STATE-MASTER.md`、`docs/00-PLAN.md`、`docs/RUNBOOK.md`
3. 加「三分钟起栈」：`AIAS-docker` 的 `deploy.ps1` / `deploy.sh` 一条命令、访问地址、默认账号说明（凭据由部署脚本随机生成）
4. 加「怎么验」：`python scripts/check-matrix-rules.py` → `PASS=7 FAIL=0`；`scripts/e2e/l5_gate.py`
5. 保留原有"授权范围"声明，位置不动

### B8-2 CHANGELOG 补四段（3h）

按 tag 与各 PHASE 报告压缩，**每版 5–8 条，不复制报告全文**：

```text
5.0.0  P5 报告/PoC/Claim/Experiment/PDF、断点续跑
6.0.0  P6 OOB/盲 SSRF、P8 RAG 经验库
7.0.0  P7 pivot、AI 多 Provider、P12 检测深度 A
8.0.0  AIAS 8.0：P10 控制面收口、L5 14/14、L6 五维全过、单租户内网部署
       另注明：报告面统一为两个 tab（扫描/AI 任务），停止任务可出未完成报告
```

格式与现有条目一致（`## x.y.z (日期)` + `### 新增/修复/变更`）。

### B8-3 打 tag + Release note（2h）

1. `AIAS` 仓：`git tag -a v8.0.0 -m "AIAS 8.0 收口"` 并推 tag
2. `AIAS-docker` 仓：同版本 `v8.0.0`；若该仓无 tag 习惯，则至少在 AIAS 的 RELEASE 文档里记录对应 commit
3. 新建 `docs/RELEASE-8.0.md`，四节固定：
   - **能做什么**（渗透测试与漏洞验证的 8 类能力，带一句边界）
   - **不能做什么**（真实内网隧道、真机移动端、多租户、真实靶机——指向 `00-LIMITS`）
   - **怎么起**（单机内网、`deploy` 一条命令、BYOK 配置位置）
   - **怎么验**（矩阵 + l5_gate + 前端/后端测试命令）

### B8-4 CI 生效确认（1h，承接 B6 不重新决策）

- 若 B6 选了"修 ci.yml"：确认 Gitee Go 上有一条针对本次提交的运行记录且通过；不通过就修到通过或改走文档方案
- 若 B6 选了"删 ci.yml"：确认 `docs/00-RULES.md` 写明验证入口，并**实测**该入口能跑（`check-matrix-rules.py` 7/7）

### B8 验收

```text
README  顶部版本 = 8.0；无死链；三分钟起栈段落可照做（干净卷实测一次）
CHANGELOG 含 5.0.0 / 6.0.0 / 7.0.0 / 8.0.0 四段
tag     git tag --list "v8*" 非空且指向当前 HEAD
RELEASE docs/RELEASE-8.0.md 四节齐全，且指向 00-LIMITS 的边界
CI      有运行记录，或文档写明入口且实测可跑
矩阵    check-matrix-rules.py → PASS=7 FAIL=0
提交    docs(修复 B8): README/CHANGELOG 对齐 8.0 + v8.0.0 tag + RELEASE-8.0
```

回滚：文档与 tag；tag 用 `git tag -d` 撤销，无代码风险。

---

## 11. 收尾报告（做成 `docs/REPORT-2026-12-11-REPAIR.md`）

必须包含：

```text
1. 九批结果表：批次 / 状态(PASS|BLOCKED) / 关键数字 / 证据路径 / commit
2. 每条 N 的最终状态：修复 / 口径更正 / 仍 BLOCKED（附原因）
3. 与修复前对比：矩阵、单测条数、镜像体积、PDF 可用性、停止任务出报告、欢迎页
4. 一句话结论 + 剩余风险
```

聊天里只回：批次表 + commit 列表 + 一句结论，**不要把报告全文贴出来**。

---

## 12. 明确不做（永久，不是本轮跳过）

```text
- 合并 scan_report 与 task_report 两张表 —— 入口问题已由 B1 的两 tab 解决，重构不划算
- 多租户：不做 tenant_id、不做行级隔离、不改唯一键、不往 JWT 塞租户
  本项目定位 = 单机内网部署、单租户、同内网多用户登录；N-23 以"身份可信"（B0-3）替代
- pivot 真隧道 / SOCKS / 端口转发 —— 产品定位是渗透测试与漏洞验证，不碰内网渗透平台
- 模拟靶场换真实靶机 —— 环境不含 PHP 运行时，且属于使用者自备范围
- 开源准备（默认密钥轮换、内部痕迹抹除、LICENSE/SECURITY）—— 你自行处理，不进本计划
  注：B8 的 README / CHANGELOG / tag 属于**交付收尾**（让人看得懂、对得上版本），不等于开源准备
- 改 L6 ⑦ 判据、改 25 项判定口径、动 B1–B6 既有证据
- 任何新增表 / 新增列
```
