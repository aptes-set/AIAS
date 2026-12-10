# 计划 · 报告面统一（A）+ 停止任务出报告 + 报告下拉修复

> 日期：2026-12-11　状态：**待批准，未开工**
> 依据：本轮排查结论（`ReportsView.vue` / `ScanReportServiceImpl` / `ScanTaskConsumer` / `ReportsView` 下拉）
> 原则：不改 25 项判定口径、不动 B1–B6 已有证据、每批落文件 + 跑 GLOBAL + 单独 commit

---

## 0. 现状与判据

| 事实 | 位置 |
|---|---|
| 报告页只查 `scan_report`（bigint id + HTML） | `frontend/src/views/ReportsView.vue:196` |
| AI 任务报告在 `task_report`（uuid + markdown + 九段） | `TaskRuntimeController:70`、`ReportFinalizerService` |
| `task_report` **没有列表接口**，只能按 taskId 单取 | 后端仅 `GET /v1/tasks/{taskId}/report` |
| 扫描任务停止时引擎回执被终态保护丢弃 | `ScanTaskConsumer:165-169` |
| 非 FINISHED 状态写库会把 `result_json` 置 null | `ScanTaskServiceImpl:204-209` |
| 生成报告要求 `result_json` 非空或有漏洞 | `ScanReportServiceImpl:152-160` |
| 下拉异常被吞成空数组、只拉 50 条 | `ReportsView.vue:236-245` |

---

## 批次 1 · A（报告面两 tab）+ C（下拉修复）

A 和 C 都改 `ReportsView.vue`，合成一批做完，避免同文件两次改。

### 1.1 后端：新增 AI 任务报告列表接口

- 新增 `GET /api/v1/task-reports?page=&size=&keyword=`
  - 返回 `{items:[{reportId, taskId, kind, createdAt, finalReason, targetUrl, title}], total, page, size}`
  - 过滤：`task.user_id = 当前用户`；`task_report` 与 `task` 按 `task_id = task.id` 关联
  - 排序：`task_report.created_at DESC`
  - 权限：沿用登录态；跨用户一律空结果（不返回 403，避免枚举）
- 落点：`backend/src/main/java/com/sentinel/sentinel_x/controller/TaskReportListController.java`（新）
  - `mapper/TaskReportMapper.java` 加 `@Select` 分页查询（不建视图、不加表）
  - DTO：`TaskReportFeedItem`（只读投影）
- 单测：`TaskReportListControllerTest`（2 条：本人可见、跨用户为空）

### 1.2 前端：报告页两 tab

- `ReportsView.vue` 顶部加 segmented：**扫描报告 / AI 任务报告**
  - 扫描 tab：现有逻辑不动（列表 + 生成 + iframe HTML 预览 + 下载 + PDF）
  - AI tab：`el-table`（报告类型 kind / 任务 / 生成时间 / 操作），操作 = 预览 / 下载 md / PDF
  - 预览复用 `TaskReportPanel`（markdown + DOMPurify 已就绪），**不再写第二套渲染**
  - 「生成报告」按钮只在扫描 tab 显示（AI 报告由 finalize 自动出，不手工补）
  - 三态（载/错/空）两个 tab 各自独立，互不串
- 新增 `frontend/src/api/taskReports.js`（list / content / download / pdf）

### 1.3 C：下拉修复（同批）

- `openGenerate` 的 `catch` 改为写 `taskError`，下拉下方出 inline-error + 重试，**不再静默空数组**
- 下拉改远程搜索 + 分页：`el-select` 加 `remote`/`filterable`，`pageSize=20`，滚动加载
- 选项文案带状态中文（`FINISHED→已完成 / STOPPED→已停止 / FAILED→失败`），停过的任务不再是"看不到"
- 生成前前端拦截：`STOPPED` 且无结果的任务给出明确说明（"已停止且无结果，需等引擎回执"），不再让用户点了才知道

### 1.4 验收

```text
后端：mvnw -B test（新增 2 条）通过
前端：npm test（新增 4 条：两 tab 三态、下拉错误态、状态文案）
手工：一篇扫描报告 iframe 出纸；一篇 AI 报告 markdown 出正文；两者 PDF 都能下
GLOBAL：python scripts/check-matrix-rules.py → 7/7
证据：docs/evidence/report-unify/*.png + *.json
提交：1 个 commit（feat(report): 报告面 A + 下拉修复）
```

---

## 批次 2 · B：停止的扫描任务能出报告

改的是 ingest 路径，风险最高，单独一批。

### 2.1 停止时保留结果

- `ScanTaskServiceImpl.stopTask`：置 STOPPED 时**不动** `result_json`（现状已满足，补一条单测锁住）
- `updateTaskStatusAndResult`：`STOPPED` 分支不再无条件 `setResultJson(null)`；改为「仅当显式传入 null 且无既有结果时才清」

### 2.2 引擎回执不再被丢

- `ScanTaskConsumer.handleResult` 终态保护改成分支：
  - 任务已是 `STOPPED` 且来的是 `SUCCESS/PARTIAL/STOPPED` → 走新方法 `handleStoppedResult(taskId, resultJson)`
    - 合并 `result_json`（复用 `mergeProgressPayload`）
    - 漏洞/资产入库（复用 `handleScanSuccess` 的入库段，**不**置 FINISHED）
    - 生成报告：`generateReport` + 报告名后缀「（未完成）」
    - 状态**保持 STOPPED**
  - 已是 `FINISHED` 的迟到消息仍丢弃（不变）
- 幂等：以 `scan_report.task_id` 是否已存在为准（已有报告就只补结果、不重复入库），不新增表/列

### 2.3 生成接口口径

- `ScanReportServiceImpl.generateReport`：
  - 保留「有 `result_json` 或有漏洞才生成」
  - 新增：任务 `STOPPED` 且两者皆无 → 报错文案改为「任务已停止且没有产生任何结果，无法生成报告」（与"任务无结果"区分）
  - 报告名：`扫描报告-{taskId}-{ts}` + `（未完成）` 后缀（STOPPED 时）

### 2.4 验收

```text
单测：handleStoppedResult 幂等（连投两次只入库一次）、STOPPED 保留 result_json
真跑：起一次扫描 → 中途 stop → 断言 scan_report 有 1 条、报告名带（未完成）、漏洞数不重复
负向：停止且全程 0 结果 → 生成接口返回可读错误，前端展示该文案
GLOBAL：7/7
提交：1 个 commit（fix(scan): 停止任务保留结果并出未完成报告）
```

---

## 批次 3 · 收尾（不碰业务逻辑）

| 项 | 内容 | 估时 |
|---|---|---|
| D-012 | `DECISIONS.md` 补一条「主动流量法取代 24h 窗口」，D-010 顶部标"部分被 D-012 取代"；消除 25 项 24/25 与 D-010 的矛盾 | 0.5h |
| 前端重建 | `aias-frontend` 重新 build + `up -d`，让删掉的 `/auth-lab` 在运行环境消失 | 0.3h |
| B5 重放 | `scripts/migrate/phase5_replay.ps1`：写 N 行 → 3 次采样 delta=0 → 清理，给第 24 项一个现场复查入口 | 1h |
| CI 决断 | 二选一：① 修 `ci.yml` 路径改 `backend/frontend/engine` 并接 Gitee Go；② 删掉 `ci.yml`，在 `00-RULES` 写明"验证 = `scripts/e2e/l5_gate.py`" | 0.5h |

---

## 顺序、估时、回滚

```text
批次 1（A+C）  4–6h   ReportsView.vue / 新增 list 接口        回滚：单 commit revert，无 DDL
批次 2（B）    3–4h   ScanTaskConsumer / ScanTaskServiceImpl   回滚：单 commit revert，无 DDL
批次 3         2–3h   纯文档 + 重建 + 一个 ps1
合计           9–13h
```

- 三批都**不加表、不加列**，回滚 = `git revert`，不需要数据修复
- 每批结束：`check-matrix-rules` 7/7 → commit → 下一批
- 任一批失败 3 次：记 BLOCKED 跳过，继续下一批，最后统一列（沿用 P 系列规则）

## 明确不做

- 不合并两张报告表（C 方案，1–2d，本轮不做）
- 不改 `scan_report` 表结构、不改 25 项判定口径
- 不动 L6 ⑦ 判据与 B1–B6 既有证据
