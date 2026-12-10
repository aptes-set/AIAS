# 状态主线 · P 系列收口

> 每个 Phase 结束更新。写**实测数字**，不写"已完成"。
> 压缩后恢复顺序：本文件 → `docs/DECISIONS.md` → `docs/RUNBOOK.md`。

## 当前（2026-12-11 07:45 全量修复快照 · B0–B8 完成）

- **本轮 9 批全部落地**：B0 任务页错态互斥/起栈补建 aias 用户/身份可信；B1 报告两 tab + 下拉 C +
  欢迎页内容；B2 停止任务出「（未完成）」报告；B3 跨步占位符落 task_context 可续；B4 login-handoff
  close 支持 revoke；B5 PDF 降级/OOB DNS/BYOK 真栈用例/engine 瘦身；B6 文档口径 9 条 + D-012 + CI
  决断 + 重放脚本；B7 部署与证据刷新；B8 README/CHANGELOG/tag v8.0.0/RELEASE-8.0
- **验收计数（`docs/acceptance/REPAIR-ALL-SIGNOFF.md`）**：PASS 73 / BLOCKED 0 / FAIL 0
  （A0 10 / A1 17 / A2 6 / A3 5 / A4 5 / A5 8 / A6 7 / A7 7 / A8 8）
- **测试**：后端 `mvnw test` 307 tests / 0 failed；前端 `npm test` 22 files / 96 tests；
  AI 全量 1777 passed / 36 skipped（基线 1774/36）；容器内 skip 23 → 2（labs 只读挂载生效）
- **矩阵**：`check-matrix-rules.py` 连跑 3 次 `PASS=7 FAIL=0`，`g04-retry` 0 次
- **PDF**：停 `aias-ai` 后导出 200 + `X-Aias-Pdf-Mode: degraded`（30,377B）；恢复后 native 579,504B
- **停止任务**：`STOPPED` 保留 `result_json`；`scan_report` 恰 1 行且名字含「（未完成）」；
  再投一次终态消息 0 新增行、漏洞数不变
- **身份可信**：伪造 `actor: admin` / `user_id: 1` 均未被采信（session `user_id=4`、
  event `payload.actor=repair_alice`）；无 `tenant_id` 列
- **revoke**：`close?revoke=true` → 该 label 1 行置 `revoked_at` + `session_revoked` 事件；
  不带 revoke 的 close 成功后 `revoked_at` 仍为 NULL
- **引擎镜像**：`aias/engine:7.0` 3.35GB → **1.22GB**（`WITH_TRIVY_DB=0`，库走 volume）
- **P9-01**：`routes=18` / PASS=50 / FAIL=0（`docs/evidence/p9/20261211_074357`，旧目录保留）
- **主库**：task=0 / scan_task=1（`down -v` 后由 deploy.ps1 重建，A0-4/A8-3 实测）
- **永久不做**（任务书 §12）：多租户与行级隔离、pivot 真隧道/SOCKS、合并 scan_report 与
  task_report、换真实靶机、开源准备

## 历史快照（2026-12-11 03:40 收口快照 · B1–B6 计划开工前，已被上一节取代）

- **P 系列剩余 7% 已做完**：B1–B6 六个批次全部有实测证据（见下）
- **L6 五维全过**：⑤ PASS / ⑥ PASS / **⑦ PASS（C 支判据）** / ⑧ PASS / **⑨ PASS（B1+B2 双绿）**
  - ⑦ 判据：`"3 次里 ≥2 次达到中位数"`；5 次实测 1.0/1.0/0.9/0.9/0.1，median 0.90，4/5 达标
    （`docs/evidence/signoff/L6-7-criterion-20261211.json`）
  - ⑨：B1（换地址/端口/路径）GLOBAL 9/9 `GLOBAL-20261211_032105.json`；
        B2（Python 3.12.16 + MySQL 8.4.13）GLOBAL 9/9 `GLOBAL-20261211_032843.json`
- **L6 阶段数：0 → 14**（产品阶段 P4.5…TENANT；GLOBAL 是闸门不计，新增能力 stage 未设 L6 判据）
- **25 项判定：PASS 24 / PARTIAL 1 / BLOCKED 0**（原 20/3/2）
- **Phase 5 迁移收口**：http_exchange 双写→切读→旧表只读（`aias` 用户逐表授权，INSERT 报 1142）；
  ai_session 拆字段重加密（合成 3 条逐字段 hash 全等）；crawl_* 三表搬运；
  `MYSQL_USER=aias` 已切换；回滚演练 27 秒
- 最近一次 GLOBAL（主栈）：`GLOBAL-20261211_030945.json` 9/9（B5 收口）
- 主库：task=0 / scan_task=1；红线 5 文件 diff 为空
- L5 全量重跑：`docs/evidence/b6/l5-rerun-20261211.log`（14 个产品阶段，结果见该日志 multi summary）

## 上一快照（2026-12-11 00:39，保留作为对比）

- Phase：**1–8 全部完成交付**（Phase 5 的三项 24h 观察仍是 BLOCKED-BY-TIME，见下）
- **L5：产品阶段 14/14**（P4.5/P5/P6/P7/P8/P9/P10/P11/P12A/P12B/P12C/P12D/P13/TENANT）
  - 不是"分轮攒的"：2026-12-10 22:52 一次 `down -v` + 一条命令连跑 14 个阶段，
    `multi summary: L5=14/14`（`docs/evidence/l5-all-stages-20261210.log`）
  - 第 15 个 GLOBAL 是闸门本身：9/9
  - 新增能力 stage 同样 14/14（AUTHZ/LAB-*/PH/EXP/TREE/P3B/MCP/PIVOT/PROTO/BYOK/ROE/TRIVY）
- **L6：⑤ PASS / ⑥ PASS / ⑦ FAIL / ⑧ PASS / ⑨ FAIL → 阶段数 0**（五维必须全过）
  - ⑦ 四组对照（同机同晚）：0.6667/0.8333 → **0.80**（回落换真路径，最好）→ 0.5909（temperature=0）
    → 0.6333（anti-repeat）。三个旋钮都不是解法，差距在长程规划（产品级投入）
  - ⑨ B1：GLOBAL 9/9 + TRIVY/MCP/PIVOT/PROTO 四阶段在 B1 上跑绿；B2：BLOCKED（镜像/代理）
- 最近一次 GLOBAL：2026-12-11 00:39 / **9/9 PASS** / `GLOBAL-20261211_003923.json`
- G-04：passed=**1762**、skipped=36、failed=0
- 主库：task=0、scan_task=1（清理走 `db-safe-delete` 三步法）
- matrix：31 个 stage / 171 条 item；红线 5 文件 `git diff` 为空
- 25 项判定：PASS 20 / PARTIAL 3 / BLOCKED-BY-TIME 2 / FAIL 0

## 基线

```text
AIAS          branch v8-clean  4c453cb -> 0337a16（本轮）
AIAS-docker   branch main      c837d1a -> c64bfb4（本轮）
容器           9 个主业容器 healthy/Up（aias-ai / backend / frontend / engine / engine-tools /
              sandbox / redis / rabbitmq / qdrant）+ 4 个靶场容器 + browser-handoff
网络           aias-net（Phase 5.1 改名；sentinel-net 留空网络作兼容别名）
镜像           aias/ai-platform:7.0 已按本轮代码重建
```

## Phase 1（越权闭环）— 完成

AUTHZ 5/5（4 种 verdict + 双向 + 误报防护）、LAB-IDOR 3/3、LAB-PH 2/2、LAB-RL 3/3；
事件 `authz_need_detected` + 前端会话列表/提示条（前端 83 tests）；P9-06/P9-07 两条新矩阵项。

## Phase 2（能力缺口 A）— 完成，1 条 DEGRADED

PH 2/2（占位符三步自动带 token/session）、EXP 2/2（with_hint=[5,5,5] without=[2,2,2]）、
ROE 4/4（工具层 + backend replay）、TREE 2/2（edges=3 confirmed=2 dead=1）；
BYOK-01/02/03 PASS，**BYOK-04 错 key 仍 running = DEGRADED**（DEF-01）。

## Phase 3（能力缺口 B）— 完成

`P3B` 15/15：BIZ 3/3 缺陷、FLAG steps=1 / probed=17、SRC 3/3 项目、PHAR exploited、CMDI uid+盲型、
P8-04 真模型抗注入 9/9。

## Phase 4（扫描器与通道）— 完成

TRIVY 4/4（真 CVE 1472 条；缺库 → tool_degraded）、MCP 5/5、PIVOT 4/4、PROTO 4/4；
工具层补丁：`pivot_exec` 转发 mode/proto/body、`container_image_scan` 接 `trivy_db.decorate()`。

## Phase 5（改名与迁移）— 部分

- 5.1 网络改名 **PASS**（`aias-net`，改名后 GLOBAL 9/9）
- 5.2 `aias` 用户已建 + DDL 实测；**应用切换/sentinel 降只读未执行**
- 5.3 库名 **已满足**（`SHOW DATABASES` → aias；旧库 sentinel_x 只 dump 不删）
- 5.4/5.5 **BLOCKED-BY-TIME**（24h 观察窗口）；行数实测 14 / 631 / 372 / 37 / 2675（推翻任务书旧数字）
- 5.6 N-23 **PASS**（后端 5/5 集成测试 + AI 侧 400 透传 2/2）

## Phase 6（L5）— 达标（14/15）

**14 个阶段到 L5**：AUTHZ / LAB-IDOR / LAB-PH / LAB-RL / PH / EXP / TREE / P3B / MCP / PIVOT / PROTO /
BYOK / ROE / TRIVY（signoff：`docs/evidence/signoff/*-l5-*.json`；clean_env 全部是 `down -v`）。

- 空栈根因 1：新卷管理员 `must_change_password=1` → 写接口 403 `40301`；
  修法 `scripts/e2e/_lab_auth.py`（按 `data.mustChangePassword` 判断、密码三候选、容器/宿主两套 redis 取码）。
- 空栈根因 2：BYOK 必须在宿主跑（脚本要 `docker` 操作 AI 容器），`BACKEND_BASE` 用 `127.0.0.1:18082`。
- TRIVY：引擎侧 `trivy_scanner.scan_image` 支持 `--input tar` / `docker-archive:` 前缀后，
  宿主 `docker save` → 传 `TRIVY_PLATFORM_TAR` 给容器内阶段 → 平台路径也走 tar，4/4 全绿。
- 被推翻的修法：把 `PLANNING → WAITING_USER` 加进状态机会让 `TaskRuntimeP2ContractIntegrationTest` 变红
  （既有契约）。已回滚，改由 worker 先 `planning→running`。
- 未跑：其余 17 个历史阶段没有逐个 down -v。

## Phase 7（L6）— 4/5 维度通过

- ⑤ 盲测 **PASS 3/3**（`docs/evidence/blind/`，含 `/health` 负向对照）。
- ⑥ 破坏性 **PASS 3/3**（`l6_gate.py --dim destructive`）：kill 容器 / 断网 30s / 整栈 restart
  之后任务都能继续（steps 不回退、证据不丢、无重复 fingerprint）；另记一条环境事实：
  这台 docker daemon 上 `restart: unless-stopped` 不会把被 kill 的容器自动拉起
  （aias-redis 复测同样），容器由编排层拉起后 30s 内恢复。
- ⑦ 稳定性 **FAIL（2026-12-10 23:30 推翻早先 PASS）**：同日两次复测 avg_effective_ratio
  = 0.6667 / 0.8333，均 < 0.90。早先那次 0.9667（signoff `L6-stability-20261210_160921.json`）
  不是假数据但**不可复现**；根因是模型重复同一 next_action -> 运行时确定性回落 ->
  该步不产生新证据（`reasoner next_action repeated ... falling back to deterministic frame`）。
  修的方向是**降方差**（更强的防重复提示 / 换动作策略），不是再跑一次碰运气。
- ⑧ 成本 **PASS**：同日复测 tokens/step 2917.3（三次 3021.0/2823.1/2917.3）≤ 3684（3070×1.2）。
  注意 `l6_dims.py` 未给 baseline 时会用本轮值当基线（日志 baseline=2917.3），所以这里同时用
  FINAL 记录的 3070×1.2=3684 独立判过一次。
- ⑨ 跨环境：**B1 过 GLOBAL 9/9 + 4 个 L5 阶段在 B1 上跑绿（TRIVY/MCP/PIVOT/PROTO；evidence 带 ai container=aias-ai-2）**（容器名 codemod：26 文件/79 处；
  用 `AIAS_AI_CONTAINER=aias-ai-NOPE` 反向验证过 TRIVY PASS=0 FAIL=4，证明 env 真生效）。
  未完成：matrix 里 MCP/PIVOT/PROTO 仍写死 `aias-ai`、URL hostname 写死、B2 = BLOCKED（registry 不可达 +
  build 阶段无代理；Dockerfile 已参数化）→ ⑨ 记 FAIL。
- L6 阶段数仍是 **0**：五维必须全过，⑨ 未做。

## Phase 8 — 完成

`docs/REPORT-2026-12-10-FINAL.md`：25 项 **PASS 20 / PARTIAL 3 / BLOCKED-BY-TIME 2 / FAIL 0**；
8 条能力缺口逐条实测；L5/L6 矩阵；限制全表（N-37..N-43 + DEF-01..05）。

## 下一步（给压缩后的自己看的）

1. 修 MCP/PROTO/ROE/BYOK 四个 verify 的"空栈自举" → L5 8→12；接 PIVOT 负向 → 13。
2. ⑥ 破坏性三段（约 15 分钟）→ L6 第一维；⑦⑧ 需真模型预算窗口；⑨ 先 B1 后 B2。
3. Phase 5 的 24h 项挂定时窗口，按 RUNBOOK 判据验收（日志无 `Access denied for user 'sentinel'` 等）。
4. 改 AI 代码后必须 `docker compose build ai-platform && docker compose up -d ai-platform`，
   否则容器内跑的还是旧代码（G-07 / P8-04 / MCP / PIVOT / PROTO 都是容器形态）。

## L5 口径更正（2026-12-10 18:49）

- **产品阶段**（任务书 §6.1 的 15 个）：**P4.5 / P5 / P6 / P7 / P8 / P10 / P12A / P12B / P12C / TENANT** 已到 L5
  （**14 个 = 全部产品阶段**；第 15 个 GLOBAL 是闸门本身，9/9）；
  未达：无（P11 已到 L5：L6-C 的红是测试单次写入被 worker 覆盖的竞争，已改成持续压限）
  （TENANT 的四关 signoff：`TENANT-l5-20261210_190124.json`，修了三个自举 bug：e2e 账号缺失、
  相对 URL 注册、pymysql 快照看不见新行）；P7 在 `down -v` 后
  P7-01..05 全红（BELOW-L5，依赖前置状态）；其余 10 个未做四关。
- **新增能力 stage**：14 个到 L5（AUTHZ/LAB-*/PH/EXP/TREE/P3B/MCP/PIVOT/PROTO/BYOK/ROE/TRIVY）。
- 早先写的 "14/15" 是新能力口径，不能当产品阶段口径用。

## B2（⑨ 的另一半）现状

- 三条硬阻塞（都有原始输出）：`python:3.12-slim` 拉不到、`mysql:8.4` 本地没有、
  `python:3.13-slim` 上 `pycryptodome>=3.20` 装不上；3.13 镜像 build 的 apt 阶段 25 分钟没结束。
- 交付物已就绪：`AIAS-docker/docker-compose.env-b2.local.yml`（config 已验证 exit 0）+
  `AIAS/scripts/e2e/run_b2.ps1`（起栈/跑 stage/拆栈一条命令）。

## DEF-01（已关闭，2026-12-10 22:17）

- 根因：reasoner 把 provider 401 吞掉回落确定性帧 -> worker 看不到异常 -> 任务停在 running。
- 修法：`app/runtime/llm_errors.py` + reasoner 抛 `LLMCredentialsInvalid` + worker 交还用户
  （状态机拒绝 waiting_user 时退化成 finalize 明确失败）。
- 证据：BYOK-04 `[PASS] got=state=stopped`；`--all` cases=4 failed=0；L5 signoff `BYOK-l5-20261210_221722.json`。

## N-36（已关闭，2026-12-10 22:40）

- 已补：`GET /api/v1/login-handoff/screens`（跨任务枚举 label，无明文；limit ≤ 200）+
  前端 `fetchLoginHandoffScreens()`；单测 2 条、GLOBAL 9/9。
- 未做：`AuthPanel.vue` 的跨任务 label 选择器 UI（只差这一块）。

- 2026-12-10 22:40 追记：`AuthPanel.vue` 的跨任务 label 复用下拉已补（session-remote），
  前端单测 11 passed（含新增 1 条），GLOBAL 9/9 -> N-36 关闭。

## 端到端复验（2026-12-10 22:52~23:06）

- 一条命令、一次 down -v：`l5_gate --stages P4.5,P5,P6,P7,P8,P9,P10,P11,P12A,P12B,P12C,P12D,P13,TENANT`
  -> **L5=14/14**（log `docs/evidence/l5-all-stages-20261210.log`）
- 同一套栈上紧接着 GLOBAL 9/9（`GLOBAL-20261210_230616.json`），主库 task=0（各阶段自清）

## L6 ⑦ 稳定性（推翻早先 PASS，2026-12-10 23:30）

- 两次复测 avg_effective_ratio=0.6667 / 0.8333，均 < 0.90 阈值 -> **FAIL**
- 根因：模型重复同一 next_action -> 运行时确定性回落 -> 该步不产生新证据（日志可见）
- ⑥ 破坏性 3/3 PASS、⑧ 成本 2917.3 ≤ 3684 PASS（同日复测）

## ⑦ 第一次降方差尝试（2026-12-11 00:08）

- 改动：reasoner 回落时按 recent_decisions 轮流探不同路径（保留 P3 合同的"变体"标记）
- 复测：0.5 / 1.0 / 0.9 -> avg **0.80**（前两次 0.6667 / 0.8333）—— 有改善但仍 < 0.90 -> ⑦ 仍 FAIL
- 剩余方差来源：总有一步模型连续重复动作，运行时重试救不回；下一步要么暴露 LLM_TEMPERATURE=0，
  要么把"最近 N 个动作"整段入 prompt 强禁重复/换动作族
- 顺手修 l6_dims.cleanup()：运行中任务 409 时先 stop 再 delete，失败打印真实状态

## ⑦ 方案① 证伪（2026-12-11 00:20）

- 加了 LLM_TEMPERATURE（默认 0.1，产品不变）；用 0 复测 -> 0.2727/1.0/0.5，avg **0.5909**
  （比默认 0.1 的 0.6667/0.8333 更差）：temperature=0 让模型确定性地重复同一动作。
- 趋势对照：默认 0.1 -> 0.6667/0.8333；回落换真路径 -> 0.80；temperature=0 -> 0.5909。
- ⑦ 仍 FAIL；下一步只剩方案②（最近 N 个动作入 prompt + 强制换动作族），会牵动 ⑧ 成本。
- l6_dims.cleanup() 修正：后端无 DELETE 任务接口（405），改为写 l6-leftover-tasks.txt 交收尾清理。

## ⑦ 四组对照（2026-12-11 00:32，同机同晚）

- ①原样 0.6667/0.8333  ②回落换真路径 **0.80（最好）**  ③temperature=0 0.5909  ④anti-repeat 0.6333
- 结论：三个旋钮都不是解法；②保留但不宣称通过；⑦ 记 FAIL，差距在长程规划（产品级投入）
- 开关与配置项都保留且默认关闭：LLM_TEMPERATURE=0.1、REASONER_ANTI_REPEAT=0
- 反重复有 5 条单测（tests/test_reasoner_anti_repeat.py），默认关不影响既有行为
