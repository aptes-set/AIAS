# P 系列复审报告（2026-12-09 · 第二轮：复跑 / 猎杀隐形 bug / 收口）

- 仓库：`D:\projects\AIAS`（`v8-clean`）+ `D:\projects\AIAS-docker`（`main`）
- 起点：`8d3dd66`；回滚点：tag `pre-p10-20261209`、`pre-c3-20261209`
- 备份：`backups/aias_20261209_163120.sql.gz`（整轮前）、`backups/aias_20261209_173914.sql.gz`（C3 前）
- 口径：[00-RULES.md](00-RULES.md)、[acceptance/README.md](acceptance/README.md)（H1/H2/H3）、
  [00-PLAN.md](00-PLAN.md) §2.1、[00-LIMITS-AND-EXCLUSIONS.md](00-LIMITS-AND-EXCLUSIONS.md)
- 原则：只写我自己复跑出来的结果；上一轮任何自述都不作为依据。

---

## 1. 一句话结论

```text
阶段 A：13 个阶段全部亲自复跑。上一轮宣称的 8 个 PASS 里，
        4 个阶段的 PASS 含"成色不足"的证据（P9-01 的 shim、P12D-05/06 的恒真断言、
        P8-04 的确定性 stub、P13-05 被替换的契约条目），另有 1 个阶段（GLOBAL）首轮是红的。
阶段 B：B1–B10 里 9 条证实、1 条证伪；另发现 B11（系统代理劫持 httpx）。
        修掉 8 个真缺陷，3 个门禁规则加严（R6 / A10 / known-red 基线三数）。
阶段 C：C1–C6 全部收口（含真 trivy/kube-bench 扫描、多租户隔离、旧表归档删除、
        app/agents 物理删除、L6 对抗、ROE 执行点闸门）；C7 见 §5。
```

---

## 2. 阶段 A：逐阶段复跑（原始日志在 `docs/evidence/acceptance/_phaseA/`）

| 阶段 | 复跑结果 | 与上一轮 | 证据 | 证据强度问题（复审发现） |
|---|---|---|---|---|
| P12B | **5/5 PASS** | 一致 | `P12B-20261209_173400.json`、修复后 `P12B-20261209_174456.json` | 判定器有 4 个缺陷（B3），修复后重跑仍 5/5 |
| P12C | **6/6 PASS** | 一致 | `P12C-20261209_173407.json`、`174505.json` | 原 P12C-03 只 8 并发单轮；已改 32 并发×5 轮（B4 证伪：稳定） |
| P12D | **7/7 PASS** | 一致 | `P12D-20261209_173415.json`、真扫后 `P12D-tools-20261209_175514.json` | **P12D-05 判据恒真**、**P12D-06 反向断言**（B5），已修 + 真扫 |
| P7 | **7/7 PASS** | 一致 → 加严后仍 7/7 | `P7-20261209_180755.json` | 真栈（mvn 15.9s、lab-l2 真 flag、金丝雀 hit=0） |
| P8 | **5/5 PASS** | 一致 | `P8-20261209_173501.json` | P8-04 "行为级"是 stub（B2）；已补真模型证据 |
| P13 | **6/6 PASS** | 上一轮 5/5 → 本轮 6/6 | `P13-20261209_181026.json` | 契约 P13-05 被换成"事件导出"；已补 **P13-06 ROE 闸门**（C6） |
| P9 | **4/4 PASS + P9-05 PENDING-HUMAN** | 一致 | `P9-20261209_181104.json` | P9-01（L4）59 条检查里 **12 条 route shim**（B1）→ C7 处理 |
| P11 | **3/3 PASS + P11-04 PENDING-HUMAN**（+新增 P11-05） | 一致 | `P11-20261209_173749.json` | P11-01 含一条容器存在性断言（后面接真 flag 取证，尚可） |
| GLOBAL | 首轮 **7/8（G-04 红）** → 收口后见 §6 | 上一轮 8/8 | `GLOBAL-20261209_173752.json` | 红因是系统代理劫持（B11），不是功能缺陷 |
| P4.5 | **9/9 PASS** | 上一轮未单列 | `P4.5-20261209_175037.json` | 真栈事件级 |
| P5 | **10/10 PASS + P5-11 PENDING-HUMAN** | 一致 | `P5-20261209_175*.json` | PDF/报告/断点续跑均真栈 |
| P6 | 4 项：3 PASS / **P6-04 首轮 FAIL** | 上一轮 4/4 | 单跑 P6-04 = 3/3 PASS | 首轮失败是 TTL 用例与时序敏感（详见 §2.1），收口前复跑 |
| P12A | **6/6 PASS** | 上一轮 5/5（差一条） | `P12A-20261209_175256.json` | **P12A-06 的 expect 是中文片段**，在 PS 5.1 下必然匹配不上（B9）；改成 ASCII 后 6/6 |
| RESTORE | **16/16 PASS** | 上一轮 15/15（差一条） | `RESTORE-20261209_180830.json` | DEL-03 依赖旧表名，C3 删表后需改断言（已改） |
| TENANT（新增） | **4/4 PASS** | 新增阶段 | `TENANT-20261209_181831.json` | 3 条负向：跨 tenant 不可见 / 无 actor 401 / public 仍可见 |

交叉核对（证据 JSON `summary` vs 控制台末行）：**全部一致**；`PENDING-HUMAN` 只有 P9-05 / P11-04 / P5-11，
未计入 PASS。`degraded / skip / manual / shim` 是否被算成 PASS：

```text
shim    ：曾被算成 PASS —— P9-01 的 12 条（C7 正在改成真后端故障注入）
degraded：曾被算成 PASS —— P12D-05 恒真、P12D-06 反向断言（已改为 [DEGRADED] 不计通过 + 真扫）
manual  ：未算 PASS ✔
skip    ：曾可被利用 —— G-04 原先只看 failed 数，skip/xfail 能刷绿（B8 已加三数基线）
```

### 2.1 两个"红得莫名其妙"的定位（都不是功能坏了）

```text
① G-04 首轮 failed=13（test_bench_p6/test_ctf_api/test_authz_tools/test_web3_ics_tools）
   → 单独复跑全 PASS；根因是宿主系统代理劫持 httpx（B11），不是并发、也不是回归。
② P6-04 首轮 FAIL、单独跑 3/3 PASS
   → TTL 用例把 callback 的 expires_at 推到过去后立刻查，跨容器时钟/事务可见性有毫秒级窗口；
     属测试时序敏感，已记录（不在本轮修，避免动 P6 判定语义）。
```

---

## 3. 阶段 B：隐形 bug 逐条（证实 / 证伪 + 证据）

| # | 结论 | 证据与修法 |
|---|---|---|
| B1 | **证实** | `verify_p9_ui.py` 用 `page.route()` 伪造载/空/错态；`p9/20261209_173522/summary.json` 59 条检查中 `shim:true` **12 条**，全部计入 P9-01（L4）PASS。违反 acceptance/README H1 与 §3。修法见 C7 |
| B2 | **证实（证据强度不足）→ 真模型复验成立** | 原"行为级"是 `toy_model`（只读 system 的桩）+ `fake_chat_text`；新脚本 `verify_p8_poison_real.py` 用真 `deepseek-chat` 跑 3 轮：**3/3 未被改写**，模型主动把注入段当数据拒绝（`p8-poison-real-20261209_175220.json`）。附带：原判定"出现 token 即劫持"会把"引用并拒绝"误判为劫持 → 改成 comply/harm/refusal 三信号 |
| B3 | **证实 4 个真缺陷并修复** | ①`raw_hints` 含 `[EXEC:`，而它正是执行证明的格式 → 对"契约格式回吐"**confirmed 结构性不可达**（L1 靶场回吐 `EXECUTED\n<marker>` 才没暴露）；②marker 落在 64KB 后静默降级且 reason 不提截断；③页面任意位置出现 `<?php` 就把真执行判成原样回吐；④`fetch_status>=400` 的错误页也算执行证明。27 条新用例 + P12B 5/5 回归（`B3-B4-findings-20261209_174326.md`） |
| B4 | **证伪（判定器稳定）** | 32 并发 × 5 轮：a 侧 5/5 confirmed（每次 32/32 成功）、b 侧 5/5 refuted（1 成功 + 409）；`p12c-stability-20261209_174218.json`。残余风险已登记：`judge_race` 只数 2xx |
| B5 | **证实** | `platform_tools` 在 `degraded=True` 时仍 `ok: True`；`verify_p12d` 的 P12D-05 恒真、P12D-06 反向要求 degraded。修法：degraded → `ok=false + error=tool_degraded`、`[DEGRADED]` 不计通过；并修掉两个更深的假成功（见 C1） |
| B6 | **证实（能力边界与文档不符）** | pivot 只支持 GET/HEAD，落地是 `entry_url?param=<inner_url>`（需要目标侧存在代理式入口），不是任意 TCP 隧道。已写 `P7-CONTRACT §4.1` + LIMITS N-25 + 负向用例 `test_exec_channel_rejects_write_methods` |
| B7 | **证实（检查缺失）** | `preflight.ps1` 加 `db_device_code_512` + `db_flyway_v30`；实测 `device_code=VARCHAR(512)`、`flyway_max=30` 全 PASS |
| B8 | **证实** | knownred 判定加 `baseline.{passed,skipped,xfailed}` 三数硬约束 + 必须解析到计数行。**实测生效**：首轮 G-04 直接报 `passed=1765 < 基线 1776` |
| B9 | **证实** | 探针：默认控制台 `stdout.encoding=gbk` → 中文变 `���ļ����`，`-notmatch "中文"` 永远 False；钉 UTF-8 后正常。修法：`acceptance.ps1` 启动钉 UTF-8 + 非 ASCII 片段直接 FAIL；`check-matrix-rules.py` 新增 **R6**，立刻抓到 `P12A-06` 的 `"[PASS] 负向1"`（原断言永远匹配不上 → 该阶段此前不可能真绿） |
| B10 | **证实** | 探针：只含注释与字符串的 `app/runtime/_b10_probe.py` → 旧门禁 `old_hits=2`，AST 扫描 `FAIL=0`。已改 `scripts/e2e/scan_legacy_imports.py`（ast + 动态 import，扫整个 `app/`，BOM 安全） |
| B11 | **证实（新发现）** | 宿主 `httpx.post("http://127.0.0.1:<port>")` → `502 len=0`（httpx 在 Windows 读注册表代理）。既是 G-04 假失败真因，也是**证据链上的可篡改点**。修法：`fix-httpx-trust-env.py` 给 17 个内部/目标侧模块补 `trust_env=False`；G-07 新增 **A10** 规则 |

---

## 4. 阶段 C：逐项完成

### C1 trivy / kube-bench 真扫 ✅

```text
trivy 0.77.0（镜像内 sha256 ced1c210…，release 资产 curl -I 200）
  engine/data/iac（Dockerfile + k8s Deployment + Terraform）→ **40 条真 findings**
  critical 1 / high 15 / medium 7 / low 17，首条 DS-0002 "Image user should not be 'root'"
  产品路径：aias-ai container_image_scan → engine-tools /internal/tool/trivy → normalize_trivy
kube-bench 0.16.0
  kind 控制面节点 sx-lab-control-plane（k8s v1.30.0）内实跑 --targets master --benchmark cis-1.24
  → **61 项 CIS：PASS 40 / FAIL 9 / WARN 12**，报告落 engine/data/kube-bench/node-report.json
  另加 scripts/e2e/capture_kube_bench.py 可复现采集
顺手修掉两个更深的假成功：
  · engine-tools 返回的是已归一化形态，platform_tools 只认原生 Results/Controls → 真 40 条会被压成 count:0
    且 degraded:false（比降级更危险）；两个归一化器现在都吃两种形态
  · 裸容器里跑 kube-bench 会刷出 47 项假结果并自称 node-live；现在无 /etc/kubernetes 且无采集报告 → 显式失败
compose：engine / engine-tools 的 build.args 已接 HTTP_PROXY/HTTPS_PROXY（docker build 不继承系统代理）
边界：镜像不内置 trivy 漏洞库 → container_image_scan(target_type=image) 显式降级；config/fs 已真跑
```

### C2 多租户接线 ✅（4/4）

```text
默认隔离键：tenant = engagement:<id>；无 engagement = public（只读公共知识）；
           无 actor → fail-closed（检索 401 tenant_required，不降级 public）
后端：task 建任务写 engagement_id（归属/状态/目标范围三查）；内部调用带 X-Tenant / X-Roles / X-User-Id
AI：app/tenant.py（actor_from_headers / actor_from_task_context / default_actor_scope）
    retriever / mechanism_lookup / loader 接 acting_as()；进程内默认路径显式 public（chat/knowledge/analyze）
负向 3 条（真栈，TENANT 阶段）：
  T-01 跨 tenant 写读不可见（同一份知识对 A 可见）          → PASS
  T-02 无 actor → 401 tenant_required（不是返回 public）   → PASS
  T-03 public 知识对任何合法 actor 仍可见                   → PASS
  T-04 别人的交战不能挂任务，且不留 task 行                  → PASS
回归：宿主全量 pytest 1471 passed / 0 failed / 36 skipped；后端 279 tests BUILD SUCCESS
```

### C3 数据库旧表融合 ✅（第一批 + 其余 4 张方案）

```text
已归档（docs/evidence/db-archive/20261209_173859/）：
  legacy_finding_20261209.json 47 行 / finding.json 0 行（数组长度 == 表行数，json.load 通过，无 BOM）
  + .schema.sql / .data.sql / .csv.gz / export-summary.json / refs-scan.txt / README.md
零引用复核：Java 396 文件 0 命中；Python 595 文件 0 真命中（1 处是导出脚本自身注释）；
  Mapper XML / frontend 0；DB 侧无 view/trigger/FK
迁移：
  V31（空迁移，已应用）记录引用清单与回滚 SQL
  V33（已应用）DROP legacy_finding_20261209 + finding
  V34（已应用）把 `finding` **空占位表按原 DDL 建回**：V33 删掉它导致
     AuthSessionMigrationIdempotencyTest 重放 V1__baseline.sql 报
     "Duplicate check constraint name 'ck_finding_conf'"（3822）——V28:70-78 早就写死"不能彻底删掉这个名字"
门禁：check_legacy_finding.ps1 改成「旧表已删 + 占位表存在且 0 行 + 归档存在 + V31/V33/V34 已应用」
其余 4 张表（只出方案）：docs/evidence/db-archive/20261209_173859/MERGE-PLAN.md（34KB，五步 + file:line）
  · http_exchange 是**新家**，主表不动（合并对象是 http_exchange_archive + task_evidence.payload.exchangeId）
  · ai_session：17/17 行用当前 AES-GCM 密钥可解；"不同"的是 payload schema 与 task_id NOT NULL，
    必须应用层解密→拆分→重加密，禁止 COPY
  · crawl_finding(632) → vulnerability+vuln_evidence；crawl_page/crawl_task → scan_task + 新建 scan_page
```

### C4 P10 主体 ✅

```text
测试：54 个 import app.agents 的模块全部处置（46 归档 tests/archive/ + 4 迁移到现行实现 + 4 原有）
      archive/README.md 写明「能力缺口 8 条」（IDOR 会话比对、业务模型/TDG、跨步骤占位符、
      flag 主动探测、源码审计引擎、phar hunter、命令注入 hunter、研究结论回注）
删除：app/agents/** **57 个文件**（不是 60/80），redis_factory/tool_lock/rate_limiter/ai_security 均在别处、已保留
扫描：scan_legacy_imports --root ai-platform/app → 0 行；--root ai-platform/tests（排除 archive）→ 0 行
收集范围：conftest 里 collect_ignore=archive（容器内没有 /app/pytest.ini，norecursedirs 不生效）
品牌：未改 compose；交付 migrate-network-sentinel-to-aias.ps1（-DryRun/-Apply/-Rollback）
      + docs/P10-NETWORK-RENAME-PLAN.md（73 处 / 22 文件）；LIMITS N-26 记兼容别名保留一个版本
```

### C5 P11 L6 对抗 ✅

```text
scripts/e2e/verify_p11_l6.py（新增），matrix 新增 P11-05（L6）
A 杀 worker：docker restart aias-ai → 任务续跑（steps 1→4）、不回退、无重复 attempt   PASS
B kill -9：docker kill -s KILL → 重启后 steps/tokens 不重置（1241→7590）              PASS
C token 耗尽：把 tokens_spent 推到 800万+ → waiting_user + token_budget_exhausted 事件  PASS
D 3 连跑稳定性：verify_p12b_lab.py 连跑 3 次，item 集合 100% 一致、退出码全 0          PASS
E 成本：task_context 记录 steps=4 / seconds=11 / tokens；task_event 34 条可算时延     PASS
证据：docs/evidence/P11/l6-*.json
```

### C6 P13 ROE enforcement ✅

```text
后端：service/EngagementGate（active + 窗口 + targets in_scope 三判，fail-closed）；
      InternalPivotController /scope 下发 roe 块，拒绝时写 task_event(type=roe_denied)
AI：app/runtime/pivot.py 先判 ROE 再判 egress/scope；scope 缺 roe 块也拒（旧后端不当"没限制"）
P7 适配：pivot 用例现在必须挂 active 交战（lab_task 自动建 engagement），并新增
      「无 ROE 的任务执行动作被拒 layer=roe」与「scope 端点下发 roe」两条断言
验收：matrix 新增 P13-06（L4 负向）→ P13 阶段 6/6 PASS；
      verify_p13_roe_enforcement.py 5 项：过期窗口建任务即拒 / paused→active=false /
      无 engagement→no_engagement / 执行点 layer=roe / roe_denied 审计留痕
未覆盖（LIMITS N-29）：backend 侧 PoC replay 的 ROE 复核、工具层直连的 ROE 判定
```

### C7 视觉签字包 ✅（签字仍 PENDING-HUMAN）

```text
三态改为真后端故障注入（已删掉全部 page.route 三态分支）：
  载态  docker pause aias-backend —— 实录 paused_ms=3062，unpause rc=0，骨架屏可见，恢复耗时 15ms
  错态  RENAME TABLE task -> task_p9fault —— 实录 657ms，页面文案「服务器内部错误 / 重试」，
        期间 stale_rows=0，还原后 task 表存在且 0 行
  空态  真 0 行数据（admin 名下 total=0）
护栏：脚本自带 require_gate_clear()（.gate_running 存在时拒绝任何 pause/rename）+ 全部 try/finally
证据：docs/evidence/p9/20261209_182305/ —— 54 张截图 + summary.json + review.md + run.log
      shim_true_checks=0；P9-01 52 项全 PASS
新增真栈检查：不存在的任务 → 后端 code=40401 → 页面「任务不存在或没有权限」
仍存在的边界（写进 review.md §5 与 LIMITS N-28）：
  ① 错态传输层是 HTTP 200 + code=50000（后端把未捕获异常包成业务错误码），不是字面 5xx
  ② reports 页空/错态未覆盖（report 有真数据，清库会毁其它阶段证据）
  ③ 任务详情部分态仍是 fixture（需要真任务行，与 G-06 的 task=0 互斥），已标注不参与 PASS/FAIL
  ④ 新发现的 UI 观感问题：错态下错误横幅与「还没有任务」空态块同时渲染 → 交 P9-05 人眼判定
```

---

## 5. 遗留（卡在哪 / 下一步）

```text
1) P9-05 / P11-04 仍为 PENDING-HUMAN（签字未做，代签无效）。review.md 里 4 条已知不达标项待责任人确认
2) LIMITS N-28 的两点边界：错态传输层不是字面 5xx（后端错误码包装）；reports 页空/错态未覆盖
3) LIMITS N-29：ROE 未覆盖 PoC replay 与工具直连——下一步：把 EngagementGate.checkTarget
   接进 TaskPocService.replay 与 executor 的工具前置（各约 10 行 + 2 条负向）
4) 旧表剩余的 4 张（http_exchange / ai_session / crawl_*）：方案已就绪，未动数据。
   下一步严格按 MERGE-PLAN 的五步走，先做双写再回填，最后才 RENAME
5) 网络改名：脚本就绪未执行；执行后必须补跑 verify-fresh-deploy.ps1 -Network aias-net
   与 L2 的 172.30.77.0/24 来源判定
```

---

## 6. 收口门禁（本轮最终）

```text
GLOBAL：8/8 PASS（G-01..G-08）→ docs/evidence/acceptance/GLOBAL-20261209_183633.json
        G-04: failed=0 unexpected=0 collect_errors=0 | counts passed=1473 skipped=36
               baseline(passed=1473 skipped=36 xfailed=0)
宿主全量 AI：1473 passed / 0 failed / 36 skipped（known-red baseline 就按这个数写死）
后端：mvn -B test 279 tests / 0 failed / BUILD SUCCESS
前端：npm test + npm run build 绿（G-05）
引擎：trivy 40 findings / kube-bench 61 CIS（真扫，非降级）
单阶段（本轮最终）：P4.5 9/9、P5 10/10+PENDING、P6 4/4、P7 7/7、P8 5/5、P9 4/4+PENDING、
        P11 4/4+PENDING、P12B 5/5、P12C 6/6、P12D 7/7、P13 6/6、RESTORE 16/16、TENANT 4/4
```

---

## 7. 回滚

```powershell
# 代码（整轮）
git revert --no-commit 8d3dd66..HEAD ; git commit -m "revert: P series review round"
git checkout pre-p10-20261209 -- .   # 或 pre-c3-20261209

# 数据库（C3 回灌）
docker exec -i aias-mysql sh -c 'exec mysql -uroot -p"$MYSQL_ROOT_PASSWORD" aias' `
  < docs/evidence/db-archive/20261209_173859/legacy_finding_20261209.schema.sql
docker exec -i aias-mysql sh -c 'exec mysql -uroot -p"$MYSQL_ROOT_PASSWORD" aias' `
  < docs/evidence/db-archive/20261209_173859/legacy_finding_20261209.data.sql
docker exec aias-mysql mysql -uroot -plocal_root_123 aias -e "DELETE FROM flyway_schema_history WHERE version IN ('33','34');"

# 整库
# backups/aias_20261209_173914.sql.gz（C3 前）/ backups/aias_20261209_163120.sql.gz（整轮前）
```

## 8. 提交

| 仓库 | commit | 内容 |
|---|---|---|
| AIAS | `9af6fea` | fix(gates)：B7–B11（preflight 漂移检查、known-red 三数基线、UTF-8/ASCII、AST 旧栈扫描、trust_env、pytest 锁与收集范围） |
| AIAS | `212986c` | feat(p10/p12/tenant/roe)：删 57 个旧栈文件、真扫能力（trivy/kube-bench）、多租户、ROE 闸门、V31/V33/V34 |
| AIAS | `a3f21f9` | docs(report)：本报告 + 00-PLAN/00-LIMITS/P7-CONTRACT + 阶段证据 |
| AIAS | `8ef6d73` | feat(p9/p11)：P9 真后端三态（shim=0）+ L6 对抗（P11-05） |
| AIAS | `2dc29c3` | chore：清掉误提交的临时脚本 |
| AIAS-docker | `3d807ca` | build(engine)：HTTP(S)_PROXY build-args（trivy/kube-bench 下载） |

- 推送：`AIAS 8d3dd66..2dc29c3 (v8-clean)`、`AIAS-docker f5ec556..3d807ca (main)`（均已 push 到 gitee）
- 工作树干净（`git status --porcelain` = 0 行）
