# Phase 8 · 自检与总结（2026-12-10 → 2026-12-11）

> 本 Phase 的产物是 `docs/REPORT-2026-12-10-FINAL.md`（25 项逐项判定 + 8 条能力缺口 + L5/L6 矩阵 +
> 已知限制全表 + §八 收口自查）。本文只记 Phase 8 **自己做了什么、验了什么、结论是什么**，
> 不重复 FINAL 的表格。
>
> 基线：AIAS `4c453cb`（v8-clean）起，最终 `a899b34`；AIAS-docker `c837d1a` 起，最终 `c64bfb4`。

## 1. Phase 8 的范围

任务书 §8 要求两件东西：

```text
8.1 八项交叉自查（每条附命令输出）
8.2 一票否决自查（7 条，任一成立不许宣布完成）
```

Phase 8 不做新功能，只做"证明前面 7 个 Phase 的结论站得住"，以及**把站不住的结论改掉**。
本轮 Phase 8 实际改动（改的都是"前面的结论错了/不够"）：

```text
⑦ 稳定性：PASS -> FAIL（两次复测 0.6667 / 0.8333，均 < 0.90）
L5 口径：把"14/15（新能力 stage）"更正为双口径（产品阶段 14/14 + 新能力 stage 14/14）
N-36：部分关闭 -> 关闭（补了后端 /login-handoff/screens 与前端复用下拉）
DEF-01：部分 -> 关闭（reasoner 不再吞 401）
```

## 2. 八项自查的落点（详见 FINAL §八）

```text
① 25 项任务状态      FINAL §二（25 行表格，PASS 20 / PARTIAL 3 / BLOCKED-BY-TIME 2 / FAIL 0）
② 8 条能力缺口       FINAL §三（每条"现在能做到什么 + 命令 + 输出"）
③ L5/L6 达成率       FINAL §四（矩阵由 tools/docs_final_matrix.py 从 signoff 自动生成）
④ N-* 限制           docs/00-LIMITS-AND-EXCLUSIONS.md（39 行登记，本轮再关 N-36）
⑤ DEV-* 缺陷         docs/00-DEFECTS.md（DEF-01..05，本轮关 DEF-01）
⑥ 新增限制与缺陷      N-37..N-43 + B2 的三条环境阻塞（FINAL §4.10）
⑦ "自述修了"的复现    8 条逐条给出"修之前的命令与输出"（FINAL §八 8.1 ⑦）
⑧ "放宽断言"         按文件数断言条数做机械对照：无一个文件断言变少（FINAL §八 8.1 ⑧）
```

## 3. 一票否决 7 条（本轮实跑）

```text
① GLOBAL 有 FAIL？        没有。最后一次：GLOBAL 9/9（GLOBAL-20261211_003339.json）
② 主库 task≠0？           没有。task=0、scan_task=1（G-06 每轮实测）
③ "应该/大概/记得"？       没有。所有结论都带命令与输出块
④ DEGRADED 写成 PASS？     没有。BYOK-04 关闭前一直记 DEGRADED，关闭时附了改前/改后两段输出
⑤ 自述修复无复现？         没有（8 条逐条对照，见 FINAL §八）
⑥ 负向用例被删/改向？      没有。matrix 仍 31 stage / 171 item，R2"每阶段必须有负向"全 PASS
⑦ 删除/跳过 matrix 条目？  没有。只改过 G-07 的调用方式与 48 条 docker exec 的写法，条数与断言不变
```

## 4. L5 / L6 的最终判定（Phase 8 的核心结论）

```text
L5（产品阶段，任务书 §6.1 的 15 个分母）
  14/14 到 L5，第 15 个 GLOBAL 是闸门本身（9/9）。
  证据不只是"分轮攒的"：2026-12-10 22:52 做过一次连续复验 ——
  一条命令、一次 down -v、连续 14 个阶段，multi summary: L5=14/14
  （docs/evidence/l5-all-stages-20261210.log），跑完主库 task=0、GLOBAL 仍 9/9。

L6（五维）
  ⑤ 盲测      PASS 3/3
  ⑥ 破坏性    PASS 3/3（2026-12-10 23:14 复测：kill / 断网 30s / 整栈 restart，duplicate_fingerprints=0）
  ⑦ 稳定性    FAIL  四组对照：0.6667/0.8333 -> 0.80（回落换真路径，最好）-> 0.5909（temperature=0）
                     -> 0.6333（anti-repeat）。三个旋钮都不是解法，差在长程规划（产品级投入）
  ⑧ 成本      PASS  tokens/step 2917.3 ≤ 3684（3070×1.2）
  ⑨ 跨环境    FAIL  B1：GLOBAL 9/9 + TRIVY/MCP/PIVOT/PROTO 四个阶段在 B1 上跑绿；
                     B2：BLOCKED（registry 不可达 + build 无代理；overlay 与 run_b2.ps1 已就绪）
  => L6 阶段数 = 0（五维必须全过）
```

## 5. 交付清单

```text
docs/REPORT-2026-12-10-PHASE-1..7.md      每个 Phase 的收口报告（含"改前/改后"命令输出）
docs/REPORT-2026-12-10-PHASE-8.md          本文
docs/REPORT-2026-12-10-FINAL.md            最终报告（25 项 / 8 缺口 / L5-L6 矩阵 / 限制全表 / §八 自查）
docs/STATE-MASTER.md                       最终状态（含 L5 双口径、⑦ 四组对照、B2/DEF-01/N-36 现状）
docs/DECISIONS.md                          D-001..D-011
docs/RUNBOOK.md                            起栈 / 跑门禁 / 查任务 / 清任务 / 取证据
docs/evidence/signoff/*.json               每个阶段最新一份 L5 四关 signoff
docs/evidence/acceptance/*.json            每次闸门运行的原始证据
docs/evidence/l5-all-stages-20261210.log   14 个阶段连续复验的完整日志
docs/evidence/l6-*.log                     ⑥⑦⑧ 各次复测日志（含四组对照）
docs/00-LIMITS-AND-EXCLUSIONS.md           N-* 全量（本轮关闭 N-18/20/21/23/25/26/28/29/36）
docs/00-DEFECTS.md                         DEF-01..05（本轮关闭 DEF-01）
```

## 6. 明确没做的（不是"忘了"）

```text
B2               环境阻塞：python:3.12-slim / mysql:8.4 拉不到，python:3.13 装不上 pycryptodome。
                 已交付 docker-compose.env-b2.local.yml（config 已验证）+ scripts/e2e/run_b2.ps1。
Phase 5 三项 24h  删旧用户 / http_exchange 双写 / 切读 —— 需要真实时间窗口，登记 BLOCKED-BY-TIME。
5.2 切连接串      切换后必须重跑 GLOBAL 才能判定，收口窗口内不冒险；命令与回滚已写在 PHASE-5。
⑦ 稳定性          四组对照都试过；结论是需要产品级改造（长程规划/换机制），不是调参能过。
```

## 7. 一句话结论

```text
L5 收口完成（14/14 + 闸门 9/9，且有一次性连续复验证据）；
L6 未完成：⑦（产品级投入）与 ⑨ 的 B2（环境）各有一条明确、可复现的阻塞，
其余 3 维（⑤⑥⑧）同日复测通过。
```
