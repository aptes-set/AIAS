# 总修复计划 · 2026-12-11（N 系列复查 + 报告面 + 停止任务）

> 状态：**待批准，未开工**
> 输入：`docs/00-LIMITS-AND-EXCLUSIONS.md` 全 45 条 N + 00-DEFECTS 5 条 + 本轮报告面排查
> 原则：先修真缺陷 → 再修产品体验 → 最后更正过期条目；每批单独 commit + 跑矩阵 7/7

---

## 0. 结论先行

45 条 N 里，**真正影响功能且仍未修的只有 4 条**；另有 **9 条是"已修但条目没更新"的过期描述**——这一类比缺陷更危险：审计按旧条目读，会得出"这些能力没做"的结论。

```text
真缺陷（要改代码）        4 条   N-45② / N-39 / N-28② / N-33
可加固（可用性）          3 条   N-14 / N-15 / N-18
交付成本（非功能）        1 条   N-37
过期条目（要改文档）      9 条   N-20 / N-22 / N-26 / N-29 / N-40 / N-1..N-7 / N-12 / N-13
口径与边界（不改）       20 条   N-21/23/25/27/30/31/32/34/35/38/41/42/44 等
已关闭                    8 条   N-16/17/19/24/28①/36/43 + H-1..H-5（人工签核已完）
```

过期条目逐条（已核代码/实测）：

| 条目 | 旧描述 | 现在的事实 | 证据 |
|---|---|---|---|
| N-40 | BYOK 错 key 仍停 running，真栈 DEGRADED | **DEF-01 已关闭 2026-12-10**：reasoner 不再吞 401，改后 `[PASS] got=state=stopped` | `00-DEFECTS.md` DEF-01 + `BYOK-l5-20261210_221722.json` |
| N-29 | backend PoC replay 未做 ROE 复核 | **已实现**：replay 前置 `task_scope` + ROE 窗口判定，越界 409 `ROE_DENIED`，落 `roe_denied` 事件 | `TaskPocService.java:54-59` |
| N-20 | 镜像不内置 trivy 漏洞库 → image scan 降级 | **已内置**：`/app/.trivy-cache` 实测 1.9G、`trivy --version` 正常 | `docker exec aias-engine du -sh /app/.trivy-cache` |
| N-22 | 旧 agents 删除后"8 条能力确实没有新实现" | 与 25 项冲突：第 5/8/9/10/11/12/13/14 项全部 PASS（越权、业务、占位符、flag、源码、phar、cmdi、结论回注） | `REPORT-2026-12-10-FINAL.md` 25 项表 |
| N-26 | 网络"计划改名 aias-net" | 已改名并 GLOBAL 9/9（25 项第 21 项 PASS） | 同上 |
| N-1..N-7、N-12、N-13 | 多数标"未开始" | P5/P6/P7/P8/P9/P10/P11/P12 各阶段均已收口 | 各 PHASE 报告 |

> N-22 那条最要命：它写"8 条能力没新实现"，而验收表说这 8 条全 PASS。两边必须有一边改口径，否则谁读谁糊涂。

---

## 1. P0 · 真缺陷（4 条，约 1.5 天）

### P0-1 N-45② 新环境 aias 用户不补建 → 部署即挂

- **现象**：MySQL 只在**空 datadir** 上按 `MYSQL_USER` 建用户；老卷起新库时不补建，backend 直接连不上。B1/B2 两个变体都踩过，靠手工跑 `scripts/migrate/phase5_grants.ps1` 才过。
- **方案**：
  1. `AIAS-docker/scripts/deploy.ps1` / `quickstart.ps1` 起栈后加一步 `ensure-db-user`（检测 `SHOW GRANTS FOR 'aias'@'%'` 为空 → 跑 grants 脚本 → 打印一行摘要）
  2. 同一逻辑抽成 `scripts/migrate/ensure_app_user.ps1`，被上面两个脚本和 `phase5_grants.ps1` 共用，避免三份实现
  3. 失败时**不静默**：起栈脚本以非零退出并提示"用户未建，backend 会 1045"
- **验收**：`down -v` 后一条命令起栈，`docker exec aias-backend` 健康、GLOBAL 7/7；再用老卷起一次，脚本识别"已存在"并跳过
- **估时**：1h　**回滚**：脚本改动，revert 即可

### P0-2 N-39 跨步占位符重启即失效

- **现象**：`{{stepN.x}}` 的 observation 历史只在进程内最近 20 步；`aias-ai` 重启后解析报 `placeholder_undefined`（好在不返回错值），任务等于断在半路。
- **方案（不新增表）**：把最近 20 步的 observation **摘要**（URL/method/status/关键字段，不含响应体全文）随步进写入 `task_context.context.step_history`，上限 20 条、单条 ≤2KB；`service._step_history` 作为内存缓存，miss 时回读 context
- **不做**：不落响应体全文（体积与脱敏风险），不做跨任务共享
- **验收**：单测 3 条（写/读/裁剪）；真跑：任务跑到第 5 步 → 重启 `aias-ai` → 第 6 步仍能解析 `{{step4.url}}`，证据留 `docs/evidence/n39-restart/`
- **估时**：6h　**回滚**：`git revert`，context 多出的字段旧代码忽略

### P0-3 N-28② 错态与空态同时渲染

- **现象**：`TasksView.vue:44` 是 `v-if="error"` 的错误横幅，`:53` 是 `v-else-if="!total"` 的空态——两条独立链，接口报错且 total=0 时横幅和"还没有任务"一起出现，用户以为真的没数据。
- **方案**：把 `v-if="loading" / v-else-if="error" / v-else-if="!total"` 串成互斥链（ReportsView 已经是这个写法，照抄）；错误横幅保留重试按钮
- **验收**：vitest 加 1 条（mock 拒绝 → 断言 `[data-test=empty-state]` 不存在）；真故障注入（`RENAME TABLE task`）截图对照
- **估时**：1h　**回滚**：revert

### P0-4 N-33 `close` 不删 DB 会话

- **现象**：`POST /login-handoff/screen/close` 只释放浏览器 context + 删 storage_state，DB 里 `auth_session` 还在（按 28800s TTL 回收）。越权判定器若用"删 label 即失效"的语义，会拿到已作废会话。
- **方案（先定语义再改）**：加 `revoke=true` 参数分支 —— 传了就同时把该 label 的 `auth_session` 置 `revoked_at`，默认行为不变（保持兼容）
- **验收**：单测 2 条（默认不删 / revoke 置失效）；AUTHZ 用例复用 revoke 后断言 401
- **估时**：2h　**回滚**：revert（默认行为未变，风险低）

---

## 2. P1 · 报告面 A + 下拉 C（约 5h）

> 详细步骤见 `docs/PLAN-2026-12-11-REPORT-UNIFY.md` 批次 1，此处只列增量决策。

- 新增 `GET /api/v1/task-reports`（`task_report` 目前没有列表接口，这是 A 的真实工作量）
- 报告页两 tab：扫描报告（HTML/iframe）/ AI 任务报告（markdown，复用 `TaskReportPanel`）
- 「生成报告」按钮只在扫描 tab 出现
- 下拉 C：出错态不再吞空数组、远程搜索 + 分页、状态中文、停止且无结果的任务前端先拦
- 验收：后端 +2 单测、前端 +4 单测、两 tab 三态截图、GLOBAL 7/7

---

## 3. P2 · 停止的扫描任务出报告（约 4h）

> 同上，见 REPORT-UNIFY 批次 2。

- `stopTask` 保留 `result_json`；终态保护改为"STOPPED 时走 `handleStoppedResult`"（补结果 + 入库 + 出报告，状态仍 STOPPED）
- 报告名加「（未完成）」；幂等靠 `scan_report` 是否已存在，**不加表不加列**
- 负向：停止且 0 结果 → 可读文案
- 验收：真跑"中途 stop"一次 + 连投两次只入库一次

---

## 4. P3 · 可用性与交付（约 4.5h）

| 条目 | 做什么 | 估时 |
|---|---|---|
| N-14 | PDF 不再硬依赖 AI 在线：AI 不可用时 backend 用内置模板出「精简版 PDF」并在报告页标注，而不是 503 | 2h |
| N-15 | OOB DNS 5353 写进 `AIAS-docker/docs/DEPLOY.md`：生产需前置 DNAT 53→5353 或解析到该端口；附一条 `dig @host -p 5353` 自检命令 | 0.5h |
| N-18 | BYOK"无 key → waiting_user"补一条真栈用例（临时清 env → tick → 断言 waiting_user → 还原），进 L1 门禁 | 1h |
| N-37 | engine 镜像瘦身：`trivy-db` stage 改挂宿主 volume（缺库走显式 degraded），镜像 3.35GB → 约 1.1GB；保留"有库才扫 image"的判据 | 1h |

> N-37 与 N-20 是同一个东西的两面：现在库是**烘焙进镜像**的（1.9G）。瘦身等于把"内置"换成"外挂"，要同步改 N-20 的措辞，避免又造一条相互矛盾的条目。

---

## 5. P4 · 文档口径更正（约 3h，不改代码）

1. **N 系列更正**：N-40 / N-29 / N-20 / N-22 / N-26 / N-1..N-7 / N-12 / N-13 逐条改成现状，日期戳 `2026-12-11 复核`
2. **D-012**：`DECISIONS.md` 补「主动流量法取代 24h 窗口」，`D-010` 顶部标"部分被 D-012 取代"——消掉 25 项 24/25 与 D-010 的矛盾
3. **CI 决断**：`ci.yml` 路径改 `backend/frontend/engine` 并接 Gitee Go；或删掉该文件，在 `00-RULES` 写明"验证入口 = `scripts/e2e/l5_gate.py`"
4. **B5 重放**：`scripts/migrate/phase5_replay.ps1`（写 N 行 → 3 次采样 delta=0 → 清理），给第 24 项一个现场复查入口
5. **N-35 补一句**：`/auth-lab` 前端页已删（2026-12-11），靶站与 `AUTH_LAB_DEBUG` 保留，T3 验收链不受影响

---

## 6. 排期

```text
批次  内容                        估时    依赖      验收
B0    P0-3 + P0-1（两个小修）      2h      —        矩阵 7/7 + 起栈自检
B1    P1 报告面 A + 下拉 C         5h      —        后端/前端单测 + 两 tab 截图
B2    P2 停止任务出报告            4h      B1（同文件）  真跑 stop + 幂等
B3    P0-2 N-39 占位符落 context   6h      —        重启续跑证据
B4    P0-4 N-33 revoke 分支        2h      —        AUTHZ 用例
B5    P3 可用性四项                4.5h    —        PDF 降级实拍 + 镜像体积
B6    P4 文档口径 + CI + 重放      3h      —        N 条目录 diff + 矩阵 7/7
合计                              26.5h ≈ 3.5 个工作日
```

每批：落证据文件 → 跑矩阵 7/7 → 单独 commit → 下一批。任一条失败 3 次记 BLOCKED 跳过，最后统一列。

## 7. 明确不做

- 合并 `scan_report` 与 `task_report` 两张表（C 方案，1–2 天，本轮不做）
- 多租户 tenant 来源（N-23，产品决策）
- pivot 真隧道 / SOCKS（N-25，能力边界）
- 模拟靶场换真靶（N-38，口径已定）
- L6 ⑦ 判据与 B1–B6 既有证据
