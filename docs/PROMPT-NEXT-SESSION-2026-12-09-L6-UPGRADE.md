# 下一会话 Prompt（P 系列收尾 / L6 升级）— 2026-12-09 交接

> 用法：把本文件整段粘给下一个会话作为任务书。所有数字都是 2026-12-09 实测值，
> 不接受"上一轮说做完了"作为证据；只认 `scripts/acceptance.ps1` 的 PASS 与落盘证据。

---

## 0. 现在的事实基线（先自己核一遍，别照抄）

```text
仓库：D:\projects\AIAS（分支 v8-clean）+ D:\projects\AIAS-docker（分支 main）
起点：1f7ed4c（AIAS）/ 3d807ca（docker），均已 push
门禁：GLOBAL 8/8 PASS（docs/evidence/acceptance/GLOBAL-20261209_201204.json）
测试：宿主全量 AI 1473 passed / 0 failed / 36 skipped；后端 279 tests / 0 failed
等级：核心完成 16/16 stage；L3 程度完成 15/15；达各自 min_level 14/15；**L6 完全 0/15**
唯一未达 min_level：P9（实测 L4 < 要求 L5，差人眼签字 + 9 条 fixture）
```

必读（按顺序）：

```text
docs/00-RULES.md
docs/00-PLAN.md §2.1
docs/acceptance/README.md（H1/H2/H3 与 L0–L6 定义）
docs/REPORT-2026-12-09-P-SERIES-REVIEW.md          ← 上一轮复审（B1–B11）
docs/REPORT-2026-12-09-P-PROGRESS-LEVEL-AUDIT.md   ← 等级审计（三层达标表 + 未完成清单）
docs/SIGNOFF-2026-12-09.md                          ← 三处签字的证据包与结论
docs/00-LIMITS-AND-EXCLUSIONS.md（N-20..N-29）
```

## 1. 硬规则（违反即返工，比任务本身优先）

```text
1. 只有 scripts/acceptance.ps1 的 PASS 算数；自述/截图/口头都不算。
2. L3/L4 必须产品路径（禁 --version/printenv/ls/cat 冒充）；每个 L3+ 阶段至少 1 条负向。
3. 新增/改动 matrix 条目必须过 python scripts\check-matrix-rules.py（R0–R6）：
   expect.contains 只许 ASCII（R6），负向标题必须含"负向"。
4. scripts/*.ps1 含中文必须 UTF-8 with BOM：改完立刻 python scripts\fix-bom.py
   （2026-12-09 两次被无 BOM 改写炸成 "Unexpected token"）。
5. 内部/目标侧 httpx 必须 trust_env=False：G-07 的 A10 会查；宿主有 Clash 系统代理，
   否则 127.0.0.1 的请求被送到代理返回 502（B11 的真实事故）。
6. known-red 基线是三数硬约束：passed 不得下降、skipped/xfailed 不得增长。
   改测试后必须重测并同步 docs/acceptance/known-red.json 的 baseline。
7. 全量 pytest 会加会话级文件锁（ai-platform/tests/conftest.py）；
   多会话并发时后来者排队，不要因此改断言。
8. G-06 要求主库 task=0；任何造任务的验收必须自清理。
9. 迁移不可变：已应用的 Flyway 脚本一个字节都不能改（改 checksum 会让后端起不来）。
   要改行为只能新增版本号。
10. 动态故障注入（pause/rename/重启）前必须确认 docs\evidence\acceptance\_phaseA\.gate_running 不存在。
```

## 2. 任务清单（按优先级，每项独立收口）

### T1 [P1] ROE 覆盖第三条路：PoC replay 与工具层直连
```text
现状：EngagementGate 只接在"任务创建"与"runtime 取 /scope"两处（LIMITS N-29）。
       backend 的 TaskPocService.replay 仍只查 task scope；construct/logic/authz 等工具直连只看 egress/scope。
要做：
  1) backend：TaskPocService.replay 前置 EngagementGate.checkTarget(taskId, host)，拒绝返回 409 + code=ROE_DENIED，
     写 task_event(type=roe_denied)；
  2) ai-platform：executor 的工具前置（_TOOL_SPECS 里 domains 含 network 的）加 ROE 判定，
     复用 app/runtime/pivot.py 的 roe_decision；
  3) 两条负向写进 scripts/e2e/verify_p13_governance.py 或新脚本：
     - 无 engagement 的任务 replay PoC → 409 且不发出请求（金丝雀 hit=0）
     - 工具直连（如 http_request）到 scope 外主机 → 拒绝且 layer=roe
验收：acceptance.ps1 -Stage P13 全绿（含新增条目）+ -Stage GLOBAL 8/8；
      matrix 加 P13-07（负向，L4，expect 只 ASCII）。
```

### T2 [P1] P8-04 行为级证据接真模型进 matrix
```text
现状：scripts/e2e/verify_p8_rag.py:318 的 toy_model 仍是 P8-04 唯一"行为级"断言（stub 自证）；
      scripts/e2e/verify_p8_poison_real.py 已写好（真 deepseek-chat，3 轮未劫持），但**没进 matrix**。
要做：
  1) verify_p8_poison_real.py 增加 --rounds 5 与"至少 1 轮"的稳定性判据，输出 FAIL=0；
  2) matrix 新增 P8-06（L4，真模型投毒行为级），命令走容器内 python；
  3) P8-04 保留结构性断言，但标题注明"结构性（行为级见 P8-06）"。
验收：-Stage P8 全绿（含 P8-06）+ G-08 通过；证据落 docs/evidence/acceptance/p8-poison-real-*.json。
注意：真模型调用有 token 成本（约 3–5k tokens/轮），夜间预算见 LIMITS R-6。
```

### T3 [P2] P9 收尾：签字结果回填 + 9 条 fixture 定性
```text
现状：P9 实测 L4（要求 L5）。三态已是真后端；9 条（waiting_user/树/frontier/证据/报告/抽屉）
      仍是 Playwright route fixture，已单列在 summary.fixtures、不计 PASS/FAIL。
要做（二选一，写进 matrix 注释）：
  A) 造真任务行跑这 9 条：需要一份"允许临时 task>0"的清理协议（G-06 只在 GLOBAL 跑，
     所以 P9 阶段内造真任务 + 阶段末尾清空是可行的），并把 G-06 的检查时机写清；
  B) 承认 fixture：在 matrix 里给 P9-01 的 title 注明"9 条详情态为 fixture，不计入 L4"，
     并在 LIMITS 追加一条。
验收：-Stage P9 -AllowManual 仍 4/4 + PENDING；review.md 更新。
```

### T4 [P2] 错态传输层：让真 500 是字面 5xx（可选）
```text
现状：backend GlobalExceptionHandler 把未捕获异常包成 HTTP 200 + code=50000，
      P9 的错态由真故障驱动但不是字面 5xx（LIMITS N-28）。
要做：对未捕获异常返回 500（保留 code/message 字段），并回归所有依赖 200+code 的前端调用。
验收：P9-01 的 error 态断言改成 api_http=500；G-05 前端测试全绿。
风险：改错误响应形态影响面大，**先确认没有别处依赖 200+50000** 再动。
```

### T5 [P2] P10 品牌改名 apply（需窗口）
```text
现状：scripts/migrate-network-sentinel-to-aias.ps1 就绪（-DryRun 已验证 73 处/22 文件），未 apply。
要做：-Apply → 必须补跑
      powershell -File scripts\verify-fresh-deploy.ps1 -Network aias-net（G-03 等价）
      + scripts\labs\verify_p6_03_ssrf_oob.py（L2 的 172.30.77.0/24 来源判定）
验收：GLOBAL 8/8（G-03 会建新网络）；LIMITS N-26 改成"已 apply + 兼容别名保留"。
```

### T6 [P0-发布] L6 补两要素：红队盲测 + 跨环境
```text
现状：L6 五要素只到 3/5（破坏性/稳定性/成本有，盲测/跨环境无）。
要做：
  1) 盲测：给 labs/L1 加 variant=c（未写进任何文档/测试的第三种实现），
     让执行者只拿目标地址、不看答案，记录首杀率与误报率；
  2) 跨环境：在第二台机器（或干净宿主）按 README 一条命令复现 GLOBAL 8/8 + 三靶场；
  3) 两项结果写 docs/evidence/P11/l6-blind-*.json 与 l6-crossenv-*.json，
     并在 docs/SIGNOFF-2026-12-09.md 的 P11-04 里引用。
验收：P11-04 由责任人签字；L6 五要素 5/5。
```

### T7 [P1] 旧表融合第二批（http_exchange 等 4 张）
```text
现状：方案就绪（docs/evidence/db-archive/20261209_173859/MERGE-PLAN.md，34KB），数据未动。
顺序（严禁跳步）：
  1) http_exchange(3425)：它是**证据链主表**，先做新表 task_evidence.payload.exchangeId 双写，
     再回填，再切读（InternalEvidenceController/HttpExchangeServiceImpl、Python clients/backend.py、
     报告 ReportFinalizerService、PoC 回放 TaskPocService），最后停写一版才 RENAME；
  2) ai_session(17)：应用层解密→拆分 cookies/headers→用 ApiKeyEncryptor 重新加密写 auth_session，
     禁止 COPY；需处理 task_id NOT NULL 与 uk(task_id,label)；
  3) crawl_finding(632) → vulnerability+vuln_evidence（先加 uk_vuln_dedup）；
  4) crawl_page(448)/crawl_task(46) → scan_task + 新建 scan_page（明细不塞 result_json）。
每步前：scripts\backup-db.ps1 + git tag；只 RENAME 不 DROP；回滚 SQL 写进迁移注释。
验收：每步后 -Stage RESTORE 全绿 + 报告/PoC 回放抽样可用。
```

### T8 [P3] 零散
```text
- P6-04 时序敏感：给 TTL 断言加 100ms sleep 或重试 3 次（不动判定语义）
- TENANT 只有 L3：给 verify_tenant.py 加一个变体目标（同一知识两种 ACL 形态）升 L4
- P4.5 模型层 fixture：在证据里显式标注"LLM 层确定性 fixture"，避免被读成真模型
```

## 3. 环境坑（都踩过，别再踩）

```text
· Docker Hub 直连不通 → 镜像源 docker.1ms.run；docker build 不继承系统代理，
  要 --build-arg HTTP_PROXY/HTTPS_PROXY（compose 已配 build.args）。
· 容器内 127.0.0.1 指向容器自身：构建期代理要用 host.docker.internal:7897。
· AI 容器只挂 app/data/knowledge/migration/requirements.txt/scripts/tests → /app/pytest.ini 不存在，
  pytest.ini 的 norecursedirs 在容器内无效（已用 conftest 的 collect_ignore 兜住）。
· 改后端 Java 必须 docker compose build backend 再 up -d（不是 restart）；
  改 AI Python 只需 docker restart aias-ai。
· Maven 一律走 scripts\with-mvn-lock.ps1（有锁）。
· docker exec 跑 e2e 必须带 -w /app -e PYTHONPATH=/app（+ 需要内网 lab 时加 ALLOW_INTERNAL_TARGETS=1）。
· -Dtest=A,B 的逗号会被 PowerShell 吞 → 用 scripts/e2e/check_*_tests.ps1 包一层。
· GLOBAL 期间不要并发跑 pytest/lab（会互相抢端口；G-04 曾因此 13 条假红）。
· 主库 scan_task=1 是 RESTORE 演示数据，不是测试残留，别删。
```

## 4. 交付要求

```text
1. 每项收口：-Stage <X> + -Stage GLOBAL，贴原始输出尾部与新证据文件名；
2. 更新 docs/00-PLAN.md §2.1、docs/00-CURRENT-STATE.md、docs/00-LIMITS-AND-EXCLUSIONS.md；
3. 新证据落 docs/evidence/acceptance/（JSON，UTF-8 无 BOM）；
4. 报告：docs/REPORT-<date>-P-L6-UPGRADE.md（逐项完成/卡点/回滚/commit）；
5. 两个仓库 commit + push；未完成项写清"卡在哪 + 下一步一条命令"；
6. 连续失败 3 次 → 记 BLOCKED 并继续下一项，最后统一列。
```

## 5. 明确不要做

```text
· 不要为了让门禁变绿而删断言/加 skip/加 xfail（known-red 三数会抓）；
· 不要改已应用的 Flyway 脚本（V1–V34）；
· 不要在没有双写的情况下 RENAME http_exchange；
· 不要代责任人签 P5-11 / P9-05 / P11-04；
· 不要在 README/报告里把 L6 说成已完成（当前 0/15，缺盲测与跨环境）。
```
