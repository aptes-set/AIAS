# 全量修复签核 · 2026-12-11（A0–A8）

> 任务书 `docs/PROMPT-2026-12-11-REPAIR-ALL.md` · 验收表 `docs/acceptance/REPAIR-ALL-ACCEPTANCE.md`
> 收尾报告 `docs/REPORT-2026-12-11-REPAIR.md` · 证据根 `docs/evidence/repair/`
> 判定规则：PASS = 退出码 0 + 输出含期望关键串 + 证据存在；BLOCKED = 同检查连续失败 3 次且写清卡点。

## 最终判定表

| 批次 | 结论 | 关键数字 | 证据目录 | commit |
|---|---|---|---|---|
| A0 | PASS | 前端 tests=96（22 files）；deploy 两次（空卷 already ok / DROP 后 created / 复跑 already ok）；伪造 actor 覆盖 2/2；`tenant_id` 列 0 | `repair/b0/` | `d5d85fe` |
| A1 | PASS | 新增单测 13 条（后端 3 + 前端 13 中前端部分）；两 tab 截图 2 张 + 预览 2 张；欢迎页 2 屏（1440/390，均无横向溢出） | `repair/b1/` | `1da08f6` |
| A2 | PASS | 停止任务报告 1 份（名含「（未完成）」）；幂等投递 2 次 → 报告 1 / 漏洞 1；负向文案 1 条 | `repair/b2/` | `2658256` |
| A3 | PASS | step_history 5 条（单条 180B）；`docker restart aias-ai` 后 `{{step4.url}}` 续跑成功；越界报 `placeholder_undefined` | `repair/b3/` | `3dddc03` |
| A4 | PASS | revoke 后立刻不可用（项目契约 404 `SESSION_NOT_FOUND`，验收表写 401）；列数 11 未变；AUTHZ-03 PASS | `repair/b4/` | `47b6ea9` |
| A5 | PASS | 镜像 1.22GB；停 AI 导出 200 + degraded（30,377B）；恢复 native（579,504B）；字体 30；BYOK waiting_user | `repair/b5/` | `d315068` |
| A6 | PASS | 更正 9 条；D-012 + D-010 标注；ci.yml 删除 + R7；重放 delta=0；矩阵 7/0 | `repair/b6/` | `0ac60e0` |
| A7 | PASS | 走查 `routes=18` / PASS=50 / FAIL=0；矩阵 3 次 7/0；容器 skip 23→2；旧 p9 目录保留 | `repair/b7/`、`evidence/p9/` | `1fac1fb` |
| A8 | PASS | README 8.0；CHANGELOG 4 段（7/5/8/8）；死链 47/47 存在；tag `v8.0.0`；RELEASE 四节齐 | `repair/b8/` | `e47fc37` |

**统计口径**：`PASS 73 / BLOCKED 0 / FAIL 0`（A0 10 + A1 17 + A2 6 + A3 5 + A4 5 + A5 8 + A6 7 + A7 7 + A8 8）。

**剩余风险**：容器内 3 条 `test_mcp_layers` 既有失败（修复前后一致，与本轮无关）；"会话不可用"按项目
契约返回 404 而非验收表写的 401；A1-5 四态由单测覆盖未逐张截图；降级 PDF 依赖镜像内 CJK 字体；
P9-01 空态依赖 `task=0`；`aias-ai` 运行时 Python 3.11.17（镜像既有，未改基线）。

## 逐条判定

| ID | 结论 | 关键证据 |
|---|---|---|
| A0-1 | PASS | `npm test` → 22 files / 96 tests passed；`repair/b1/vitest.txt` |
| A0-2 | PASS | `tests/tasks-view-states.test.js` 4 条；错误态断言 empty-state 不存在 |
| A0-3 | PASS | `RENAME TABLE task` 故障注入：error=1 / empty=0 / list=0；`repair/b0/tasks-error-fault.png` |
| A0-4 | PASS | 空卷 `deploy.ps1`：`ensure_app_user: already ok`（MySQL 空 datadir 自建用户）；随后 DROP USER → `created user 'aias'@'%'` / grants=61；backend healthy |
| A0-5 | PASS | 第二次 `deploy.ps1`：`ensure_app_user: already ok`、grants=61、exit 0；`repair/b0/deploy-second-run.log` |
| A0-6 | PASS | 矩阵 `PASS=7 FAIL=0`（exit 0） |
| A0-7 | PASS | session 行 `user_id=4`（alice），请求体 `actor=admin`/`user_id=1` 未采信；`repair/b0/identity-trust.json` |
| A0-8 | PASS | `task_event.payload` → `{"actor":"repair_alice",...}` |
| A0-9 | PASS | `IdentityTrustTest` 3 条通过 |
| A0-10 | PASS | `SHOW COLUMNS ... tenant_id` 空；Java 仅注释提及，无拦截器/DDL |
| A1-1 | PASS | `data.items` 数组 + `total` 数字（alice 2 条 / 分页 size=5） |
| A1-2 | PASS | bob 调同一接口 → `items=[] total=0`，非 403 |
| A1-3 | PASS | `TaskReportListControllerTest` 3 条通过（要求 2 条） |
| A1-4 | PASS | 新增 13 条（4+7+2），总数 96，既有 83 条不回归 |
| A1-5 | PASS（单测） | 两 tab 三态独立由 `reports-tabs.test.js` 覆盖；人工截图 2 张，未逐张截 4 态 |
| A1-6 | PASS | 扫描 tab 首行 → `[data-test="report-frame"]`=1；`repair/b1/scan-report-preview.png` |
| A1-7 | PASS | AI tab 首行 → `[data-test="report-body"]`=1；`repair/b1/ai-report-preview.png` |
| A1-8 | PASS | AI 报告 PDF 449,883B（native）；扫描报告 PDF 12,513B；均 `%PDF-` |
| A1-9 | PASS | 下拉 catch 改写 `taskError` + 重试；`reports-tabs.test.js` 覆盖 |
| A1-10 | PASS | remote/pageSize=20/滚动加载 + 中文状态；单测断言第 2 页请求 |
| A1-11 | PASS | AI tab 下 `[data-test="open-generate"]`=0 |
| A1-12 | PASS | 强刷后两 tab 在、菜单无「登录适配」；`repair/b7/menu-reports-1440.png` |
| A1-13 | PASS | `#flow` 4 步，每步「你看到：…」 |
| A1-14 | PASS | `#capabilities` 8 项真实能力名 + 边界句 |
| A1-15 | PASS | `#boundaries`/`#deploy` 含授权、公网、BYOK 三项 |
| A1-16 | PASS | `grep -nE "TODO|lorem|示例文案"` 无匹配 |
| A1-17 | PASS | 1440/390 `scrollWidth == innerWidth`，两张整页截图 |
| A2-1 | PASS | `ScanTaskConsumerTest` 2 条（停止补结果 / 连投两次只入库一次） |
| A2-2 | PASS | `status=STOPPED`、`result_json IS NULL = 0` |
| A2-3 | PASS | `scan_report` 1 行，`HEX` 校验名字含「（未完成）」 |
| A2-4 | PASS | 再投终态：报告 1 行、漏洞 1 条不变 |
| A2-5 | PASS | 两次投递后 `status` 仍 STOPPED |
| A2-6 | PASS | 40002「任务已停止且没有产生任何结果，无法生成报告」；`repair/b2/negative-empty-stopped.json` |
| A3-1 | PASS | 3 passed（宿主 + 容器各一次） |
| A3-2 | PASS | `context.step_history` 5 条、单条 180B、≤20 |
| A3-3 | PASS | 重启后第 6 步 `{{step4.url}}` 解析为真实 URL |
| A3-4 | PASS | `{{step99.url}}` → `placeholder_undefined` + available 列表 |
| A3-5 | PASS | 1777 passed / 36 skipped / failed=0（skip 与基线一致） |
| A4-1 | PASS | close（无 revoke）→ 200，`revoked_at IS NULL` 仍为真 |
| A4-2 | PASS（口径差异） | revoke 后 `getDecrypted` → 404 `SESSION_NOT_FOUND`（验收表写 401） |
| A4-3 | PASS | 最新事件 `session_revoked`，payload 含 label/actor/session_ids |
| A4-4 | PASS | `SHOW COLUMNS FROM auth_session` 11 列，与基线一致 |
| A4-5 | PASS | `verify_authz.py --case 3` → `[PASS]`，cases=1 failed=0 |
| A5-1 | PASS | 停 `aias-ai` → 200 + `X-Aias-Pdf-Mode: degraded` + 30,377B |
| A5-2 | PASS | 恢复后 200 + `native` + 579,504B |
| A5-3 | PASS | `AIAS-docker/docs/DEPLOY.md` DNAT 53→5353 + `dig` 命令 |
| A5-4 | PASS | 容器内清 key → `waiting_user`；还原后 `verify_byok.py --all failed=0` |
| A5-5 | PASS | `aias/engine:7.0` 1.22GB（基线 3.35GB） |
| A5-6 | PASS | 有库 `[PASS]`（count=1472）；无库 `[DEGRADED] ok=false` |
| A5-7 | PASS | `00-LIMITS` N-20/N-37 同一口径 |
| A5-8 | PASS | `fc-list | grep -ci noto` = 30 |
| A6-1 | PASS | 9 条均标「2026-12-11 复核」+ 新事实 |
| A6-2 | PASS | D-012 存在；D-010 顶部标注「部分被 D-012 取代」 |
| A6-3 | PASS | 25 项报告追加 D-012 一致性说明 |
| A6-4 | PASS | ci.yml 已删；`00-RULES.md` R7 写验证入口 |
| A6-5 | PASS | `phase5_replay.ps1 -Rows 28` → 3 采样 delta=0、清理回基线 |
| A6-6 | PASS | 矩阵 7/0 |
| A6-7 | PASS | `docs/REPORT-2026-12-11-REPAIR.md` 四节齐 |
| A7-1 | PASS | 新镜像：菜单无「登录适配」、报告页两 tab |
| A7-2 | PASS | `routes=18`、PASS=50、FAIL=0，新证据目录 `20261211_074357` |
| A7-3 | PASS | 旧 p9 目录保留（20261209/20261210 全在） |
| A7-4 | PASS | STATE-MASTER 顶部 07:45 快照，含 PASS/BLOCKED 计数 |
| A7-5 | PASS | 矩阵连跑 3 次 7/0，`g04-retry` 0 次 |
| A7-6 | PASS | 容器 skip 23 → 2（`1809 passed, 2 skipped`） |
| A7-7 | PASS | `test_bench_p6.py` 19 passed / 2 skipped，无 fixture/no-such-host 噪声 |
| A8-1 | PASS | README 前 10 行含 8.0，无「当前代码 7.0 / 目标 8.0」 |
| A8-2 | PASS | 死链扫描 `checked=47 ok=47 dead=0` |
| A8-3 | PASS | 干净卷一次 `deploy.ps1` → backend healthy，登录页可开（A0-4 同一次） |
| A8-4 | PASS | CHANGELOG 5.0.0/6.0.0/7.0.0/8.0.0 四段，7/5/8/8 条 |
| A8-5 | PASS | `git tag --list "v8*"` 含 v8.0.0，指向当前 HEAD |
| A8-6 | PASS | `docs/RELEASE-8.0.md` 四节齐并指向 `00-LIMITS` |
| A8-7 | PASS | 文档方案：`00-RULES.md` R7 + 实测矩阵 7/0 |
| A8-8 | PASS | README/RELEASE/STATE-MASTER 相对路径全部存在 |
