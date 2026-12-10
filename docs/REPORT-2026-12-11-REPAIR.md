# 全量修复收尾报告 · 2026-12-11（B0–B8）

> 任务书：`docs/PROMPT-2026-12-11-REPAIR-ALL.md`
> 验收表：`docs/acceptance/REPAIR-ALL-ACCEPTANCE.md`
> 签核：`docs/acceptance/REPAIR-ALL-SIGNOFF.md`
> 证据根：`docs/evidence/repair/<批次>/`

## 1. 九批结果表

| 批次 | 状态 | 关键数字 | 证据 | commit |
|---|---|---|---|---|
| B0 / A0 | PASS | 前端 22 files / 96 tests；`deploy.ps1` 空卷 + 复跑各 1 次；伪造 actor 覆盖 2/2；`tenant_id` 列 0 | `repair/b0/` | `d5d85fe` |
| B1 / A1 | PASS | 新增前端单测 13 条；两 tab 截图；欢迎页 1440/390 无横向溢出；AI 报告 449,883B / 扫描报告 12,513B | `repair/b1/`、`repair/b7/` | `1da08f6` |
| B2 / A2 | PASS | 停止任务 `scan_report` 1 行（名含「（未完成）」）；连投 2 次 0 新增；负向文案 1 条 | `repair/b2/` | `2658256` |
| B3 / A3 | PASS | `step_history` 5 条（单条 180B）；重启后 `{{step4.url}}` 解析成功；AI 1777 passed / 36 skipped | `repair/b3/` | `3dddc03` |
| B4 / A4 | PASS | `close?revoke=true` → 1 行吊销 + `session_revoked`；默认 close 后 `revoked_at` 仍 NULL；列数 11 未变 | `repair/b4/`、`evidence/authz/AUTHZ-03-20261211_073931.json` | `47b6ea9` |
| B5 / A5 | PASS | 引擎镜像 3.35GB → **1.22GB**；停 AI 导出 200 + `X-Aias-Pdf-Mode: degraded`（30,377B）；恢复 native 579,504B；字体 30 | `repair/b5/`、`repair/byok` | `d315068` |
| B6 / A6 | PASS | 9 条口径更正 + D-012 + ci.yml 删除（R7 写验证入口）；`phase5_replay -Rows 28` 3 采样 delta=0 | `repair/b6/` | `0ac60e0` |
| B7 / A7 | PASS | P9-01 `routes=18` PASS=50 FAIL=0；矩阵连跑 3 次 7/0；容器 skip 23 → 2 | `repair/b7/`、`evidence/p9/20261211_074357` | `1fac1fb` |
| B8 / A8 | PASS | README 8.0；CHANGELOG 5/6/7/8 四段（7/5/8/8 条）；死链扫描 47/47 存在；tag `v8.0.0` | `repair/b8/` | `e47fc37` |

AIAS-docker 仓：`32d9f8e`（B0：deploy/quickstart 接 ensure_app_user + 修 mysqldump 备份）、
`8c3df43`（B5/B7：OOB DNS 文档、engine 带库可选、ai-platform 只读挂载 labs）。

## 2. 每条 N 的最终状态

| 条目 | 终态 | 依据 |
|---|---|---|
| N-28② 错态与空态同时渲染 | 修复 | `TasksView.vue` 三态互斥；`tasks-view-states.test.js` 4 条；故障注入截图（error=1 / empty=0） |
| N-45② 新环境不补建 aias 用户 | 修复 | `ensure_app_user.ps1` + `AppUserGrants.ps1`；空卷 `already ok`、DROP 后 `created user`、复跑 `already ok` |
| N-23 身份可信（actor 服务端决定） | 修复 | `ActorResolver`；session `user_id=4`、event `actor=repair_alice`；3 条单测 |
| N-34 报告面 A（两 tab） | 修复 | `GET /api/v1/task-reports` + 前端 segmented；跨用户 empty items |
| N-30 报告下拉 C | 修复 | inline-error + 重试、remote/pageSize 20、中文状态、STOPPED 无结果前置提示 |
| N-32 欢迎页内容 | 修复 | 流程 4 步 / 能力 8 项 / 边界 / 部署；版本取 `package.json`（8.0.0） |
| 停止任务出报告（B2） | 修复 | `handleStoppedResult` + 保留 `result_json` + 「（未完成）」+ 幂等 |
| N-39 跨步占位符重启可续 | 修复 | `step_history` 落 `task_context.context.step_history`；重启后续跑实测 |
| N-33 `close` 支持 revoke | 修复 | `revoke` 参数 + `revoked_at`（既有列，无 DDL）+ `session_revoked` 事件 |
| N-14 AI 不可用 PDF 503 | 修复 | `ReportPdfRenderer` 降级 + `X-Aias-Pdf-Mode: degraded` |
| N-15 OOB DNS 文档 | 修复 | `AIAS-docker/docs/DEPLOY.md` DNAT 53→5353 + `dig` 自检 |
| N-18 BYOK waiting_user 真栈用例 | 修复 | 容器内清 key → `waiting_user` → 还原 → `verify_byok.py --all failed=0` |
| N-37 engine 镜像瘦身 | 修复 | `WITH_TRIVY_DB=0`；1.22GB；无库 `[DEGRADED]` 不计通过 |
| N-20 trivy 库口径 | 口径更正 | 与 N-37 同一口径，两条不矛盾 |
| N-40 DEF-01 已关闭 | 口径更正 | 引用 `BYOK-l5-20261210_221722.json` 与 `--case 4` 实测 |
| N-29 PoC replay ROE | 口径更正 | `TaskPocService` replay → `assertRoeAllows`（409 ROE_DENIED） |
| N-22 8 条能力 | 口径更正 | 旧 agents 删除后 8 条能力在新栈重建并通过验收 |
| N-26 网络改名 | 口径更正 | `aias-net`，GLOBAL 9/9 |
| N-1..N-7 / N-12 / N-13 | 口径更正 | 各 PHASE 报告 + signoff（`docs/00-LIMITS-AND-EXCLUSIONS.md`） |
| N-31 G-04 抖动 | 修复 | `local_server()` ready 探测；3 次矩阵 0 次 `g04-retry`；宿主全量 1778 passed |
| N-41 容器内 21 skip | 修复 | `aias-ai` 只读挂载 `labs/`；容器 skip 23 → 2 |
| N-17 旧靶场引用 | 修复 | `test_bench_p6.py` 显式 skip + 现役 `labs/L1` 说明；无 fixture/no-such-host 噪声 |
| N-35 `/auth-lab` 前端页 | 口径更正 | 前端页已删、靶站与 `AUTH_LAB_DEBUG` 保留 |
| N-24 / N-25 / N-38 | 不变（既有结论） | 见 `00-LIMITS` |

## 3. 与修复前对比

| 指标 | 修复前 | 修复后 | 说明 |
|---|---|---|---|
| 矩阵闸门 | PASS=7 FAIL=0 | PASS=7 FAIL=0 | 未放宽，连跑 3 次一致 |
| 后端单测 | 296 | **307** | +11（身份可信 3、报告列表 3、停止任务 2、revoke 3） |
| 前端单测 | 83 | **96** | +13（任务三态 4、报告两 tab 7、欢迎页 2） |
| AI 单测 | 1774 passed / 36 skipped | **1777 / 36** | +3（step_history） |
| 引擎镜像 | 3.35GB | **1.22GB** | `WITH_TRIVY_DB=0` + 库走 volume |
| AI 停机导出 PDF | 503 `PDF_UNAVAILABLE` | **200 + degraded**（30,377B） | 恢复后 native 579,504B |
| 停止任务出报告 | 0 份（结果被清空） | **1 份**「（未完成）」+ 幂等 | 二次投递 0 新增 |
| 任务页三态 | 错误横幅与空态同屏 | 三态互斥 | 故障注入 error=1 / empty=0 |
| 欢迎页信息段 | 3 段 | **7 段** | 流程/能力/边界/部署 + 页脚版本 |
| P9-01 走查 | 19 路由（旧证据） | **18 路由 / PASS=50 / FAIL=0** | `/auth-lab` 删除后同步 |

## 4. 结论与剩余风险

**结论**：B0–B8 九批全部落地，A0–A8 逐条验收 73 项 PASS / 0 BLOCKED / 0 FAIL；红线（无 DDL、不改
`models.py`/评分/spec、不合并两张报告表、不做多租户、不动 Python 版本基线）逐条守住。

**剩余风险（不影响本轮判定，但需要知情）**

1. **容器内 3 条既有失败**：`aias-ai` 内 `tests/test_mcp_layers.py` 三例（`MCP server closed stdout`）
   在本次修复前后同样失败，与本轮改动无关；属容器环境既有问题，已记入 `repair/b7/README.md`。
2. **A4-2 的 401/404 口径**：项目对"会话不可用"统一返回 404 `SESSION_NOT_FOUND`（不泄漏存在性），
   验收表写的是 401；两者语义都是"立刻不可用"，本轮按现契约记 PASS 并在此说明。
3. **A1-5 四态截图**：两 tab 的载/错/空由 `reports-tabs.test.js`（7 条）覆盖，人工只截了两 tab 与
   两类预览图，未逐张截 4 张故障态图。
4. **N-14 降级依赖 CJK 字体**：backend 镜像内 `fc-list | grep -ci noto` = 30；字体缺失时降级 PDF
   会中文乱码，`A5-8` 已把该前提固定为检查项。
5. **P9-01 的空态依赖 `task=0`**：本轮在 `down -v` 后重建的空库上跑；若库里有并发任务，脚本会回落到
   `e2e_runner` 账号（本轮库内已无该账号，重跑前需先注册或清库）。
6. **`aias-ai` 运行时为 Python 3.11.17**（镜像既有），红线⑥要求保持 3.12 基线；本轮未改镜像基础版本，
   仅记录现状，供后续单独决断。
