# 验收文档 · 2026-12-11 全量修复（B0–B8 / A0–A8）

> 配套任务书：`docs/PROMPT-2026-12-11-REPAIR-ALL.md`
> 用法：每批做完，按本表逐条跑命令、贴证据；**表里没有的"我觉得修好了"一律不算**
> 判定只有三种：`PASS` / `BLOCKED`（附卡点与已试方案） / `FAIL`（不许出现，出现即返工）
> 部署形态：单机内网、单租户、不对公网开放。多租户/行级隔离**不在本表**，属明确不做。

---

## 0. 判定规则

```text
PASS     命令退出码 0 + 实际输出包含"期望输出"里的关键串 + 证据文件存在且非空
BLOCKED  同一检查连续失败 3 次，已写清卡点/已试方案/需要什么才能继续；不阻塞其它批次
FAIL     以上都不是；或证据与结论对不上；或改了口径让检查变简单
```

**三条铁律**

1. 每条检查必须能**被别人用同一命令复现**，不接受"我本地跑过了"。
2. 证据文件里必须有**时间戳 + 命令原文 + 原始输出**，不能只贴结论。
3. 结论只减不增：修复过程中不允许把已有断言改宽松、不允许把 known-red 扩大。

---

## 1. 全局前置（每批开始前跑一次）

| ID | 检查 | 命令 | 期望 |
|---|---|---|---|
| G-00 | 两仓干净且基线正确 | `git -C D:\projects\AIAS status --short` / `git -C D:\projects\AIAS-docker status --short` | 两条都为空 |
| G-01 | 基线提交 | `git -C D:\projects\AIAS log --oneline -1` | 含 `e065170`（或本任务书之后的新提交） |
| G-02 | 主栈健康 | `docker ps --filter health=healthy --format "{{.Names}}"` | 含 `aias-backend` `aias-ai` `aias-mysql` |
| G-03 | 矩阵闸门 | `cd D:\projects\AIAS; python scripts/check-matrix-rules.py` | 末行 `PASS=7 FAIL=0`，退出码 0 |

---

## 2. A0 · 错态互斥 + 补建用户

| ID | 检查 | 命令 / 操作 | 期望 |
|---|---|---|---|
| A0-1 | 前端全绿 | `cd D:\projects\AIAS\frontend; npm test` | `Test Files` 全部 passed，`Tests` 无 failed |
| A0-2 | 错态不再配空态 | 新增用例 `tasks-view-states.test.js` 存在且 pass | 该文件出现在 vitest 输出里 |
| A0-3 | 真故障注入 | `RENAME TABLE task TO task_b0fault` → 打开 `/tasks` → 还原 | 页面只有错误横幅 + 重试；`[data-test=empty-state]` 不存在（截图） |
| A0-4 | 空卷起栈自动补用户 | `cd D:\projects\AIAS-docker; docker compose down -v; .\deploy.ps1` | 输出含 `ensure_app_user` 成功行；`aias-backend` 变 healthy |
| A0-5 | 老卷幂等 | 再次 `.\deploy.ps1` | 输出 `ensure_app_user: already ok`，且未重复授权 |
| A0-6 | 补建后仍全绿 | `check-matrix-rules.py` | `PASS=7 FAIL=0` |
| A0-7 | 伪造 actor 被覆盖（会话） | 普通账号请求体带 `actor: "admin"` → `SELECT actor FROM auth_session WHERE id=<id>` | 值为**该账号用户名**，不是 admin |
| A0-8 | 伪造 actor 被覆盖（事件） | 同上任务 → `SELECT payload FROM task_event ORDER BY seq DESC LIMIT 1` | `payload.actor` 为真身份 |
| A0-9 | 身份可信单测 | `.mvnw.cmd -B test -Dtest=*Identity*Test` | 3 条通过（覆盖/未登录拒绝/正常通过） |
| A0-10 | 未引入租户 | `SHOW COLUMNS FROM auth_session LIKE 'tenant_id'`；`grep -r "tenant_id" backend/src/main/java` | 前者空结果；后者仅在 N-23 相关注释出现，无拦截器/无 DDL |

证据：`docs/evidence/repair/b0/`（两段 deploy 输出、故障注入截图、`SHOW GRANTS` 摘录、identity-trust.json）

---

## 3. A1 · 报告面 A + 下拉 C

| ID | 检查 | 命令 / 操作 | 期望 |
|---|---|---|---|
| A1-1 | 新接口存在且分页 | `curl -s "http://127.0.0.1:18082/api/v1/task-reports?page=1&size=5" -H "Authorization: Bearer <token>"` | `code=200`，`data.items` 为数组，`data.total` 为数字 |
| A1-2 | 跨用户隔离 | 用另一个账号 token 调同一接口 | `items=[]`（不返回 403、不泄露他人报告） |
| A1-3 | 后端单测 | `cd D:\projects\AIAS\backend; .\mvnw.cmd -B test -Dtest=TaskReportListControllerTest` | `BUILD SUCCESS`，2 tests passed |
| A1-4 | 前端单测 | `cd D:\projects\AIAS\frontend; npm test` | 新增 4 条 pass，总数不减 |
| A1-5 | 两 tab 三态 | 手工：切 tab、断网/改错接口 | 两个 tab 各自出载/错/空，互不串（4 张截图） |
| A1-6 | 扫描报告可预览 | 扫描 tab 打开一份报告 | iframe 出纸，`[data-test=report-frame]` 存在 |
| A1-7 | AI 报告可预览 | AI tab 打开一份报告 | markdown 正文渲染，`[data-test=report-body]` 存在 |
| A1-8 | PDF 两条路都通 | 各点一次 PDF | 两个 PDF 均非空（>10KB） |
| A1-9 | 下拉出错有提示 | 断开 `/api/scan-tasks`（改错 token）后打开生成对话框 | 出现 inline-error + 重试；**不再**是空下拉 |
| A1-10 | 下拉分页 | 任务 >20 条时滚动 | 能加载第 2 页；选项带中文状态 |
| A1-11 | 生成按钮只在扫描 tab | 切到 AI tab | 「生成报告」按钮不可见 |
| A1-12 | 线上已是新包 | 浏览器强刷后打开 `/reports` | 两个 tab 都在；菜单无「登录适配」（截图） |
| A1-13 | 欢迎页有流程段 | 打开 `/welcome` | 存在流程 4 步（授权→任务→证据→报告），每步一句话 |
| A1-14 | 欢迎页有能力清单 | 同上 | ≥6 项真实能力名，每项带一句边界说明 |
| A1-15 | 欢迎页有边界与部署说明 | 同上 | 含"仅授权目标""不对公网开放""模型 key 本地配置"三项 |
| A1-16 | 欢迎页无占位文本 | `grep -nE "TODO\|lorem\|示例文案" frontend/src/views/WelcomeView.vue` | 无匹配 |
| A1-17 | 欢迎页响应式 | 1440×900 与 390×844 各截一张 | 两张都无横向溢出；版式与现有风格一致（无新配色/新字体） |

证据：`docs/evidence/repair/b1/`（接口 JSON、4 张 tab 截图、2 份 PDF、欢迎页两张截图、vitest 输出尾部）

---

## 4. A2 · 停止的扫描任务出报告

| ID | 检查 | 命令 / 操作 | 期望 |
|---|---|---|---|
| A2-1 | 单测 | `.mvnw.cmd -B test -Dtest=ScanTaskConsumerTest` | 含"停止后补结果"与"连投两次只入库一次"两条，全 pass |
| A2-2 | 停止保留结果 | 起一次扫描 → 中途 stop → `SELECT status,result_json IS NULL FROM scan_task WHERE id=<id>` | `status=STOPPED`，`result_json IS NULL = 0` |
| A2-3 | 自动出未完成报告 | 同上任务 `SELECT report_name FROM scan_report WHERE task_id=<id>` | 恰好 1 行，名字含「（未完成）」 |
| A2-4 | 幂等 | 再让引擎投一次终态消息 | `scan_report` 仍 1 行，`vulnerability` 计数不变 |
| A2-5 | 状态不被改回 | `SELECT status FROM scan_task WHERE id=<id>` | 仍为 `STOPPED`（不是 FINISHED） |
| A2-6 | 负向文案 | 0 结果停止的任务点生成 | 返回/展示「任务已停止且没有产生任何结果，无法生成报告」 |

证据：`docs/evidence/repair/b2/`（SQL 结果、两次投递前后计数、负向截图）

---

## 5. A3 · N-39 占位符可续

| ID | 检查 | 操作 | 期望 |
|---|---|---|---|
| A3-1 | 单测 | `cd D:\projects\AIAS\ai-platform; python -m pytest -q tests/test_step_history.py` | 3 passed |
| A3-2 | 落盘可见 | 任务跑 5 步后 `SELECT context FROM task_context WHERE task_id=<id>` | `context.step_history` 存在，条数 ≤20，每条 ≤2KB |
| A3-3 | 重启续跑 | 重启 `aias-ai` → 触发第 6 步 | 该步 payload 里 `{{step4.url}}` 被解析成真实 URL；无 `placeholder_undefined` |
| A3-4 | 越界负向 | 引用 `{{step18.x}}`（超出 20 窗口） | 显式报错而不是给错值 |
| A3-5 | AI 全量不回归 | `python -m pytest -q` | failed=0（skip 数不比基线多） |

证据：`docs/evidence/repair/b3/restart-resume.json`（重启前后 context 与解析结果对照）

---

## 6. A4 · N-33 revoke

| ID | 检查 | 命令 / 操作 | 期望 |
|---|---|---|---|
| A4-1 | 默认行为不变 | `close` 不带 `revoke` | 返回成功；该 label 的 `auth_session` 仍有效（原 TTL） |
| A4-2 | revoke 生效 | `close?revoke=true` | 该 label 后续查询返回 **404 `SESSION_NOT_FOUND`**（不泄漏存在性；语义等价于"立刻不可用"。旧表写 401，按现契约记 PASS，口径见 `07-OOB-AUTH-SCOPE.md` §2） |
| A4-3 | 有事件 | `SELECT type FROM task_event ORDER BY seq DESC LIMIT 1` | `session_revoked`，payload 含 label 与 actor |
| A4-4 | 无新增列 | `SHOW COLUMNS FROM auth_session` | 与基线一致（列数不变） |
| A4-5 | AUTHZ 不回归 | `python scripts/e2e/verify_authz.py --case 3` | `[PASS]` |

证据：`docs/evidence/repair/b4/`（两次 close 的响应、401 实测、列结构 dump）

---

## 7. A5 · 可用性四项

| ID | 检查 | 操作 | 期望 |
|---|---|---|---|
| A5-1 | PDF 降级可用 | `docker stop aias-ai` → 导出任务报告 PDF | HTTP 200，PDF >10KB，响应头/页面标注 `degraded` |
| A5-2 | 恢复走原路径 | `docker start aias-ai` → 再导出 | 无 degraded 标注 |
| A5-3 | OOB 文档 | 读 `AIAS-docker/docs/DEPLOY.md` | 有 DNAT 53→5353 一节 + 可复制 `dig` 自检命令 |
| A5-4 | BYOK 真栈用例 | 跑新增用例（清 env → tick → 断言 → 还原） | `state=waiting_user`；还原后 `verify_byok.py --all` 仍 `failed=0` |
| A5-5 | 镜像瘦身 | `docker images --format "{{.Repository}}:{{.Tag}} {{.Size}}" | findstr engine` | ≤1.5GB（基线 3.35GB） |
| A5-6 | 有库能扫 / 无库降级 | 分别带库与不带库跑一次 image scan | 有库 `[PASS]`；无库 `[DEGRADED]` 且 `ok=false`、不计通过 |
| A5-7 | 措辞同步 | 读 `00-LIMITS` N-20/N-37 | 两条不互相矛盾 |
| A5-8 | 降级 PDF 字体前提 | `docker exec aias-backend sh -c "fc-list \| grep -ci noto"` | ≥1（当前实测 30）；为 0 则 N-14 降级会中文乱码，必须先装字体再判 PASS |

证据：`docs/evidence/repair/b5/`（PDF 文件 + 请求头、镜像体积、两次 scan 结果 JSON）

---

## 8. A6 · 文档口径 + 收尾

| ID | 检查 | 命令 | 期望 |
|---|---|---|---|
| A6-1 | 9 条过期条目已更正 | 读 `docs/00-LIMITS-AND-EXCLUSIONS.md` | N-40/N-29/N-20/N-22/N-26/N-1..7/N-12/N-13 均标注 `2026-12-11 复核` 与新事实 |
| A6-2 | D-012 存在 | 读 `docs/DECISIONS.md` | 有 D-012；D-010 顶部有"部分被 D-012 取代" |
| A6-3 | 矛盾消除 | 对照 `REPORT-2026-12-10-FINAL.md` 25 项第 24/25 行 | 不再与任何决议冲突 |
| A6-4 | CI 已决断 | 读 `.github/workflows/ci.yml` 或 `docs/00-RULES.md` | 要么路径已修对，要么文件已删且写明验证入口（不允许两边都还在） |
| A6-5 | B5 可重放 | `powershell -File scripts/migrate/phase5_replay.ps1 -Rows 28` | 输出 3 次采样 `delta=0` 后清理干净；`B5` 报告 §2 有该命令 |
| A6-6 | 矩阵仍绿 | `python scripts/check-matrix-rules.py` | `PASS=7 FAIL=0` |
| A6-7 | 收尾报告存在 | 读 `docs/REPORT-2026-12-11-REPAIR.md` | §1 七批结果表、§2 每条 N 终态、§3 修复前后对比、§4 剩余风险 |

证据：`docs/evidence/repair/b6/`（文档 diff、重放输出）

---

## 8.5 A7 · 部署与证据刷新

| ID | 检查 | 命令 / 操作 | 期望 |
|---|---|---|---|
| A7-1 | 前端镜像含新代码 | `cd D:\projects\AIAS-docker; docker compose up -d --build frontend` 后强刷 | 菜单无「登录适配」、报告页两 tab（截图） |
| A7-2 | 走查路由数已更新 | `python scripts/e2e/verify_p9_ui.py --only P9-01` | 输出 `routes=18`，`FAIL=0`，新证据目录生成 |
| A7-3 | 旧证据保留 | `ls docs/evidence/p9` | 旧时间戳目录仍在（不删历史） |
| A7-4 | STATE-MASTER 已更新 | 读 `docs/STATE-MASTER.md` 顶部 | 日期 ≥ 2026-12-11、含 PASS/BLOCKED 计数，不写"已全部修复" |
| A7-5 | G-04 抖动处置 | 连跑 3 次 `python scripts/check-matrix-rules.py` | 三次都 `PASS=7 FAIL=0`；若仍出现 `g04-retry` 则记 BLOCKED 并保留补丁说明 |
| A7-6 | 容器内 skip 口径 | `docker exec aias-ai python -m pytest -q` | skip 数比基线（21）下降，或文档明确写死"容器内不跑这 4 个文件" |
| A7-7 | 旧靶场引用清理 | `python -m pytest -q tests/test_bench_p6.py` | 无 "fixture not found"/"no such host" 噪声 |

证据：`docs/evidence/repair/b7/`（菜单+报告页截图、P9-01 输出尾部、三次矩阵输出）

---

## 8.8 A8 · 发布收尾

| ID | 检查 | 命令 / 操作 | 期望 |
|---|---|---|---|
| A8-1 | README 版本已对齐 | 读 `README.md` 前 10 行 | 出现 `8.0`，且**不再**出现「当前代码 7.0 / 目标 8.0」 |
| A8-2 | README 无死链 | 抽出 README 里所有 `docs/**.md` 路径逐个 `Test-Path` | 全部存在（重点：不再引用 `00-IMPLEMENTATION-PLAN.md`） |
| A8-3 | 三分钟起栈可照做 | 干净卷上按 README 命令起一次 | `aias-backend` healthy，能打开登录页 |
| A8-4 | CHANGELOG 四段齐 | 读 `CHANGELOG.md` | 含 `5.0.0` / `6.0.0` / `7.0.0` / `8.0.0`，每段 5–8 条 |
| A8-5 | tag 存在且指向 HEAD | `git tag --list "v8*"`；`git rev-list -n1 v8.0.0` 与 `git rev-parse HEAD` | 非空且两个 sha 相同（或 tag 提交为当前 HEAD 的后继提交） |
| A8-6 | RELEASE 四节齐 | 读 `docs/RELEASE-8.0.md` | 含 能做什么 / 不能做什么 / 怎么起 / 怎么验 四节，且指向 `00-LIMITS` |
| A8-7 | CI 生效或有等效门禁 | Gitee Go 运行记录，或 `docs/00-RULES.md` 的验证入口 | 二选一成立；选了文档方案要实测入口 `PASS=7 FAIL=0` |
| A8-8 | 仓库内文档链接无死链 | 扫 `README.md`、`docs/RELEASE-8.0.md`、`docs/STATE-MASTER.md` 里的相对路径 | 全部存在（脚本扫，输出死链清单为空） |

证据：`docs/evidence/repair/b8/`（README/CHANGELOG/RELEASE diff、`git tag -l` 输出、起栈截图、死链扫描结果）

---

## 9. 一票否决（出现任一，整批不通过）

```text
① 新增表 / 新增列（本任务书全部要求无 DDL）
② 改了 models.py / compile_args / arg_hints / tool_router 评分 / spec
③ 改了 L6 ⑦ 判据、25 项口径、B1–B6 既有证据
④ 把 FAIL 改写成 PASS、把断言改宽松、把 known-red 扩大
⑤ 证据与命令对不上（贴了结论但命令跑不出该结论）
⑥ 删了 AuthLabController（T3 靶站）
⑦ 报告面写第二套 markdown 渲染（应复用 TaskReportPanel）
⑧ 停止任务靠"人点两下"才出报告（必须由 ingest 路径自动完成）
⑨ 请求体里的 actor 仍被采信（身份可信回退）
⑩ 引入 tenant_id / 行级隔离拦截器 / 多租户改造（本项目单租户，见任务书 §2 ⑨）
⑪ 欢迎页引入新配色/新字体/动效库（只加内容，不改视觉基调）
⑫ README 仍写「当前代码 7.0 / 目标 8.0」，或引用了不存在的文档路径
⑬ tag 与文档对不上（打了 tag 但 CHANGELOG/RELEASE 没有对应版本）
```

---

## 10. 允许的 known-red（只有这些）

```text
- ai-platform 容器内 21 条 skip（需 labs/ 靶场树，N-41）
- G-04 的传输层抖动重试一次（N-31，必须留痕 g04_retries_total）
- Windows 控制台 check-matrix-rules 的乱码输出（只看 summary 行与退出码）
```

超出以上范围的失败，一律记 `BLOCKED` 并写清原因，**不许塞进 known-red**。

---

## 11. 最终判定表（照抄成 `docs/acceptance/REPAIR-ALL-SIGNOFF.md` 并填）

| 批次 | 结论 | 关键数字 | 证据目录 | commit |
|---|---|---|---|---|
| A0 | | 前端 tests=__, deploy 两次, 伪造 actor 覆盖 __/__ | `repair/b0/` | |
| A1 | | 新增单测 __ 条, 两 tab 截图 __ 张, 欢迎页 __ 屏 | `repair/b1/` | |
| A2 | | 停止任务报告 __ 份, 幂等投递 __ 次 | `repair/b2/` | |
| A3 | | step_history __ 条, 重启后续跑 | `repair/b3/` | |
| A4 | | revoke 401 实测, 列数 __ | `repair/b4/` | |
| A5 | | 镜像 __GB, PDF degraded 实测 | `repair/b5/` | |
| A6 | | 更正 __ 条, 重放 delta=__ | `repair/b6/` | |
| A7 | | 走查 routes=__, 镜像新包已生效 | `repair/b7/` | |
| A8 | | README 版本 __, CHANGELOG 段数 __, tag=__ | `repair/b8/` | |

统计口径：`PASS __ / BLOCKED __ / FAIL 0`，并写一句"剩余风险"。

---

## 12. 反例（这样写就是造假，直接返工）

```text
✗ "接口返回正常" —— 没有 JSON、没有状态码、没有时间戳
✗ "前端已修复" —— 没有截图、没有失败用例
✗ "停止任务可出报告" —— 靠人工点"生成"按钮补齐，而不是 ingest 自动完成
✗ "镜像瘦身完成" —— 没有 docker images 的体积输出
✗ "N 条已更正" —— 没有 diff
✗ "BLOCKED：环境问题" —— 没写具体报错、已试方案、需要什么
```
