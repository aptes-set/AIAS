# 决策记录（DECISIONS）

> 每条：决策 / 依据（实测数据） / 反例（什么情况下这条会错） / 影响范围。
> **压缩后不要重新拍脑袋**：先来这里找当初为什么这么定。
> 注意：中文内容一律用编辑器工具写盘，不要用 `pwsh` 命令串（控制台编码会把中文写坏，2026-12-10 踩过）。

## D-001 端口分配：IDOR 靶场用 18181/18182，不用 18081/18082

- 日期：2026-12-10
- 决策：`labs/idor` 的 safe 实例 = 18181，vuln 实例 = 18182。
- 依据（实测）：`docker ps` 显示 `aias-backend` 已占宿主 18082（`http://127.0.0.1:18082`），
  18083 留给 Phase 7 的 env-b1（`aias-backend-2`）。总控 prompt §1.3 写的
  "18081 safe / 18082 vuln" 与真实端口映射冲突，按实测修正。
- 反例：如果后端端口改成不占 18082，可回退到原编号；届时只需改
  `labs/idor/app.py` 的默认端口常量与 `docs/RUNBOOK.md`。
- 影响范围：`labs/idor/**`、`scripts/e2e/verify_authz.py`、matrix 的 LAB-IDOR 条目。

## D-002 靶场实现用 FastAPI + 进程内 thread 启动，不新增 flask 依赖

- 日期：2026-12-10
- 决策：新靶场（idor / placeholder / ratelimit / business / cmdi / source / phar / blind）
  统一 `FastAPI` app factory + `uvicorn.Server` 在测试进程内起真实 TCP 端口。
- 依据（实测）：`docker exec aias-ai python -c "import flask"` → `ModuleNotFoundError: flask`；
  `fastapi`/`uvicorn` 已在 `ai-platform/requirements.txt`。判定器要发**真实 HTTP**（带 cookie），
  TestClient 不走真实 socket，不能证明会话隔离。
- 反例：如果靶场需要在独立容器里给"外部 agent"打（不是 pytest 内部调用），
  要改成 `labs/docker-compose.labs.yml` 里的长驻服务；届时端口要固定，不能随机。
- 影响范围：所有新 labs 与其测试。

## D-003 新增 matrix stage 的命名与"不污染 GLOBAL"

- 日期：2026-12-10
- 决策：新能力各自占一个 stage：`AUTHZ`、`LAB-IDOR`、`LAB-PH`、`LAB-RL`、`PH`、`TREE`、
  `ROE`、`EXP`、`BIZ`、`FLAG`、`SRC`、`PHAR`、`CMDI`、`TRIVY`、`MCP`、`PIVOT`、`PROTO`。
  GLOBAL 保持 9 条不动（G-01..G-08），新 stage 不塞进 GLOBAL。
- 依据：总控 §8.0 要求"GLOBAL（9/9）+ 所有新增 stage"分开跑；把新条目塞进 GLOBAL
  会让"GLOBAL 9/9"这个跨会话口径失效（历史报告都按 9 条记）。
- 反例：如果以后要求"一条命令跑全绿"，应加 `-Stage all` 的聚合，而不是改 GLOBAL 条目数。
- 影响范围：`docs/acceptance/matrix.json`、`scripts/acceptance.ps1` 调用方式。

## D-004 matrix item 的 command 必须 ASCII-only 且不许串联

- 日期：2026-12-10
- 决策：新增 item 一律 `powershell -NoProfile -ExecutionPolicy Bypass -File <script>` 或
  `python <script>`，`expect.contains` 只用 ASCII 片段，命令里不出现 `; && ||`。
- 依据（实测）：`scripts/acceptance.ps1` L49 起对 `;|&&|||` 直接返回 exit=127；
  L167 对非 ASCII 的 `expect.contains` 直接判 FAIL（B9 编码事故）。
- 反例：无（这是脚本硬约束）。
- 影响范围：所有 matrix 新增项、`scripts/check-matrix-rules.py`。

## D-005 GLOBAL 的调用参数是 `-Stage`，不是 `-Only`

- 日期：2026-12-10
- 决策：所有文档/脚本示例统一写 `scripts\acceptance.ps1 -Stage GLOBAL`。
- 依据（实测）：`scripts/acceptance.ps1` L15 `param([string]$Stage = "P4.5", ...)`；
  `Select-String -Path scripts\*.ps1 -Pattern '\-Only'` 无命中。旧文档里的 `-Only`
  是历史写法，PowerShell 前缀匹配也不接受（Only 不是 Stage 的前缀）。
- 反例：如果以后加了 `-Only` 别名参数，本条作废。
- 影响范围：`docs/RUNBOOK.md`、所有 REPORT 里的命令。

## D-006 靶场端口对测试固定还是随机

- 日期：2026-12-10
- 决策：pytest 内部起靶场用**固定端口**（IDOR 18181/18182，placeholder 18191，ratelimit 18192），
  并在启动前做"端口是否被占"的显式检查（占则报错，不静默换端口）。
- 依据：判定器与证据里要写 URL（`http://127.0.0.1:18181/api/users/bob/orders`），
  随机端口会让 evidence hash 每次不同，"可复现"判据（acceptance 1.4）无法比对。
- 反例：并行跑多个 pytest 会话时固定端口会冲突 —— conftest 已有全局文件锁串行化
  （`/tmp/aias_pytest.lock`），所以这条成立；若去掉锁，要改随机端口 + 证据里脱敏端口。
- 影响范围：labs 测试、verify 脚本。

## D-007 判定器 `confirmed` 需要"身份基线"，`inconclusive` 不等于"安全"

- 日期：2026-12-10
- 决策：`compare()` 在没有任何身份基线（`identity_url` 或显式 `markers_b`）时**不判 confirmed**：
  字节相同且无基线 → `inconclusive`（reason=identity_baseline_missing）；有长度差但无基线 → `partial`。
- 依据（实测）：同一 URL 用 alice/bob 两个会话请求时，"A 读到自己资源"与"A 读到 B 的资源"
  在 vuln 靶场上**返回完全相同的字节**（AUTHZ-02 实测 `len_delta=0`）。只靠长度差/字节差无法区分，
  必须靠"B 的身份标识出现在 A 的响应里"（实测 `b_markers=['bob@example.com']`）才能判 confirmed。
  这条是把判据**收紧**（少了它会出现"alice 读自己的订单被判越权"的假阳性）。
- 反例：如果目标端点不含任何身份字段（例如纯二进制下载），此判据会一直给 inconclusive；
  那时调用方应传 `markers_b`（已知的 B 独有串）而不是放宽规则。
- 影响范围：`app/runtime/authz_compare.py`、`scripts/e2e/verify_authz.py`、AUTHZ-* 条目。

## D-008 `down -v` 之前必须 dump `scan_task` 并在起栈后回灌

- 日期：2026-12-10
- 决策：`scripts/e2e/l5_gate.py` 的 clean_env 关一律"先 mysqldump scan_task → down -v → up -d → 等 healthy → 回灌 scan_task"。
- 依据：`down -v` 会删 MySQL 卷；`scan_task=1` 是 RESTORE 阶段的演示数据（任务书 §1.2 ⑤"永远不要删"）。
  不 dump 就等于每跑一次 L5 就毁掉 RESTORE 的证据。
- 反例：如果 MySQL 换成外部实例（B3 形态），`down -v` 不再删数据，这条可以退化成"只记录不 dump"。
- 影响范围：L5 闸门、Phase 6/7 的所有 down -v 流程。

## D-009 Phase 5.3「库名 sentinel_x → aias」已经成立（实测），不需要再改名

- 日期：2026-12-10
- 决策：把 5.3 记为"已满足"，只做**取证**：主库名 = `aias`（`SHOW DATABASES` 实测），
  应用连接串 `SPRING_DATASOURCE_URL` 用的 `${MYSQL_DATABASE:-aias}` 也是 `aias`。
  遗留的 `sentinel_x` 库（39 张旧表）按"只 dump 不删"处理，下线时间由用户决定。
- 依据（实测）：`SHOW DATABASES` → aias / aias_test / sentinel_x；
  `information_schema.tables` → aias 53 张、sentinel_x 39 张；`.env` 里 `MYSQL_DATABASE=aias`。
- 反例：如果某条业务路径仍写 `sentinel_x`（例如旧 jar 或脚本），这条就错；验证方法是
  跑一轮扫描后看 `sentinel_x` 里的业务表行数是否增长（本次未观察到增长）。
- 影响范围：Phase 5.3、`docs/00-RULES.md` 的库名约定。

## D-010 需要 24 小时观察窗口的项，单会话内不可能完成，一律登记 BLOCKED-BY-TIME

> **部分被 D-012 取代（2026-12-11 B5 起）**：Phase 5.2 / 5.4 / 5.5 里"观察 24h"那部分判据作废，
> 改用**主动流量法**（D-012）判 PASS。本条其余部分仍然有效：不让时间前进就不许写成 PASS。

- 日期：2026-12-10
- 决策：Phase 5.2（sentinel 用户降只读观察 24h 后删）、5.4（http_exchange 双写观察 24h、
  读切 v2 再观察 24h）、5.5（同类）里"观察 24h"的部分**不判 PASS**，登记 BLOCKED-BY-TIME，
  并给出可复跑脚本与判据。单会话内只做"能立即验证"的部分：用户/权限矩阵、行数差 =0（连续 3 次采样）、
  读切与回滚的往返验证。
- 依据：任务书自己写"观察 24h"；本会话无法让时间前进，写成 PASS 就是造假（一票否决 ④/⑤）。
- 反例：如果以后有长时间窗口的跑批环境，按脚本跑满 24h 即可把状态改为 PASS。
- 影响范围：Phase 5 报告、最终报告"未做的事与原因"。

## D-011 实测数据与总指令里的旧数字不一致时，以实测为准并写明"推翻"

- 日期：2026-12-10
- 决策：Phase 5.5 的行数按实测记录：`ai_session=14`、`crawl_finding=631`、`crawl_page=372`、
  `crawl_task=37`、`http_exchange=2675`、`task_evidence=1`、`task=0`、`scan_task=1`。
  总指令写的 17 / 632 / 448 / 46 / 3425 是旧快照，报告里明确标注"推翻旧数字"。
- 依据（实测）：`information_schema.tables` 的 table_rows（InnoDB 估算）+ `SELECT COUNT(*)` 精确值。
- 反例：`table_rows` 是估算值；需要精确值时必须 `SELECT COUNT(*)`（报告里两者都给）。
- 影响范围：Phase 5 报告、最终报告 §五。

## D-012 主动流量法取代 24h 观察窗口（Phase 5.2 / 5.4 / 5.5）

- 日期：2026-12-11（B5）
- 决策：Phase 5 里"观察 24h 再判"的判据**作废**，改成**主动流量法**——用产品自己的写函数在几分钟内造出
  真实流量，在同一批次内完成"写 → 3 次采样 delta=0 → 切读后 GLOBAL 9/9 → 旧表只读 → 回滚演练"，
  用可复跑的脚本 + 带时间戳的证据代替"时间自然流逝"。D-010 对本条涉及的三项（5.2 / 5.4 / 5.5）**部分被取代**，
  其余判据（不许把没跑完的写成 PASS）不变。
- 依据（实测）：B5 在 8 分钟内用产品写函数造出 28 行 `http_exchange`（双写 8→17→22→27，每次 delta=0、
  抽样 10 行内容 hash 全等）；切读后 GLOBAL **9/9**（`docs/evidence/acceptance/GLOBAL-20261211_025109.json`），
  `MYSQL_USER=aias` 后 9/9（`GLOBAL-20261211_030225.json`）；旧表 `http_exchange` INSERT 报 **1142**；
  回滚演练 **27 秒**（`docs/REPORT-2026-12-11-B5.md` §2 / §4）。
  可复跑入口：`powershell -File scripts/migrate/phase5_replay.ps1 -Rows 28`（写 28 行 → 3 次采样 delta=0 → 清理，
  输出落 `docs/evidence/repair/b6/phase5_replay.log`）。
- 反例：如果流量是"手拼 POST 打内部端点"而不是产品写函数，会写出 `code=40002` 的假成功（B5 §2.2 ①），
  那不算主动流量，必须走 `app.clients.backend.write_http_exchange()` 或等价的真写路径。
  另外，若将来要求"真跑满 24h 业务流量"，可以再补一次长跑，但它不再是判 PASS 的前提。
- 影响范围：`docs/REPORT-2026-12-10-FINAL.md` 25 项第 24/25 行、`docs/REPORT-2026-12-11-B5.md`、
  `docs/REPORT-2026-12-10-PHASE-5.md` 的 BLOCKED-BY-TIME 口径、`00-LIMITS` N-43、D-010。
