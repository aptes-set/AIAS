# AIAS 更新计划 · 修订版（2026-12-14）

> 本文替换 2026-12-14 审查中口头给出的工期表。所有数字标注测量方法，可复核。
> 版本：rev3（含三轮审查的全部修正）

---

## 0. 变更记录（含失误登记）

| 轮次 | 事项 | 结果 |
|---|---|---|
| rev1 | 首次审查，给出 8 条疑议 + 8 周表 | 用户接受 5 条，提出 4 条异议 |
| rev2 | 修订单：dead 合并 compaction、evidence 加枚举风险、测量窗口、payload 单列 | 用户接受 5 条，修正 1 条（E），补 2 条 |
| rev2 **失误** | **声称已写出本文件，实际未写** | **本 rev3 补齐。上一轮的链接指向不存在的文件** |
| rev2 **失误** | 断言"用户用的是 `.Count`，1134 = `-ReadCount 0 .Count`" | **错。1134 = `Measure-Object -Line` = 非空行数。原因是本人 tool call 的格式串列错位，`$var` 未被输出** |
| rev3 | 核实 taxonomy / profile / B01–B08 三处 | 见 §2 |

---

## 1. 测量纪律（唯一权威条文）

### 1.1 行数

```text
唯一定义 : splitlines()          Python: len(text.splitlines())
pwsh 等价: (Get-Content $f).Count        ← 六文件实测与 splitlines 逐位一致
交叉验证 : wc -l  |  (Get-Content $f -Raw).Split("`n").Count - 1

禁用     : Measure-Object -Line
           本机 pwsh 返回【非空行数】，不是总行数
           六文件实测逐位等于 nonblank（见 1.2）
```

### 1.2 实测对照（rev3 复测，六种方法一次跑完）

| 文件 | lines | `.Count` | **M-ObjLn** | nonblank | rawsplit |
|---|---|---|---|---|---|
| authz_tools.py | 1265 | 1265 | **1134** | 1134 | 1266 |
| evidence_schema.py | 322 | 322 | **200** | 200 | 322 |
| authz_compare.py | 499 | 499 | **432** | 432 | 500 |
| report.py | 130 | 130 | **116** | 116 | 131 |
| evidence_adapter.py | 606 | 606 | **371** | 371 | 607 |
| report_tools.py | 330 | 330 | **288** | 288 | 331 |

结论：`Measure-Object -Line ≡ nonblank`；`.Count ≡ splitlines`。

### 1.3 任何数字进清单的门槛

1. 附命令
2. 两条独立方法交叉
3. 不一致时禁止择一采信，必须查明机制

> 本条对审查方同样适用。rev2 的归因错误就是违反第 2 条造成的。

---

## 2. rev3 三处核实结论

### 2.1 `app/intent/taxonomy.py`（191 行）— 不能派生 CAPABILITY_FAMILY

内容清点：

| 表 | 类数 | 维度 |
|---|---|---|
| `TARGET_KEYWORDS` | 8 | 目标类型（web/api/network/cloud/llm/binary/mobile/source） |
| `FOCUS` | **21** | 漏洞焦点（idor/sqli/xss/ssrf/upload/lfi/deserialization/jwt/oauth/graphql/business/auth/authz/info/rce/cloud/llm/crypto/pwn/reverse/stego/forensics） |
| `CTF_KEYWORDS` | 7 | CTF 分类 |
| `GOAL_PATTERNS` | 6 | 目标（flag/shell/proof/report/data/persistence） |
| `CONSTRAINTS` | 6 | 约束 |
| `DEPTH_WORDS` | 2 | 深度 |

**结论：FOCUS 与 capability 是不同维度，不可派生。**

- `FOCUS` 独有：stego / forensics / reverse / info / rce —— 34 个 capability 中无对应键（仅间接映射）
- capability 独有：`oob.dns` / `oob.http` / `endpoint.host` / `tool.discover` / `code.exec` / `report.poc` / `privacy.scan` —— `FOCUS` 完全没有（这些是方法/工具维度，不是漏洞类型）

**正确做法：对齐 + 测试钉住，不是派生。**
- `CAPABILITY_FAMILY` 34→10 新建（30 行）
- 加断言：每个 `FOCUS` key 至少能通过一个 family 到达（40 行测试）
- 两表并存，但被测试钉住，不会漂移

### 2.2 `app/intent/planner.py::analyze_intent`（184–242 行）— profile 不是"零重叠"

`analyze_intent` 返回的 profile 字段（实测）：

```text
raw, task_type, target_type, targets, ctf, goals, focus, constraints,
authorization, output, risk_preference, window, credentials, budget,
assumptions, clarify
+ plan {plan_version, plan_hash}
+ summary, clarifications
```

**比"补 1"列举的多四个：`output` / `window` / `credentials` / `budget`。**

其中两处改变结论：

1. **`profile.budget` 已存在**（planner.py:203–206，`MODE_BUDGET[mode]` + `depth` + `max_exploits`）
   → 不是"执行级 intent 要 budget、profile 没有"，而是**两级 budget**：
   - `profile.budget` = 任务级总池
   - `intent.budget` = 从池里分配的切片
   → 与 ARTEX `intentTokenRollup(intentID)` 的分层完全一致
2. **`profile.plan.plan_hash` 已存在**（planner.py:233）
   → `profile_ref` 直接用 `plan_hash`，不新造 hash 机制

**挂接形式（写死）**：intent 增加 `profile_ref: str`（= `profile.plan.plan_hash`）+ `budget: dict`（切片）。禁止合并成单一 profile 大对象。

### 2.3 `B01–B08` — 确认不存在，且有一处会误导的痕迹

| 层 | 状态 | 证据 |
|---|---|---|
| 框架 | 已有 | `runner.py` 的 `BenchmarkCase(run, evaluate)` / `run_suite` / `BenchmarkReport` |
| 工具级 | 已验证 | `p5_*.py` × 18，`p5_real_labs.py` 实测起 `ThreadingHTTPServer` + 真实 GET（/s3、/version、/api/v1/namespaces、/api/v1/pods、/v2/） |
| 知识级 | 已验证 | `b09.py`(B09a) / `b09b.py`(B09b) / `suites.py`(B10) |
| agent 端到端 | **无 case** | B01–B08 不存在 |

**误导痕迹**：全库唯一出现 `b01` / `b02` 字样处是 `tests/test_bench_p6.py:32–36`——那是 **regression_gate 的测试夹具**（baseline/good/bad 三个 dict 测门禁比较逻辑），不是 case 实现。清单需注明，否则会被误读成"已有 B01/B02"。

代码里唯一可判"能力未降"的锚是端到端 case：它读 finding + evidence，不读 `hypothesis.status`。

---

## 3. 修订版清单

### 3.1 阶段 1 · 零破坏增量（9 张单）

| 单 | 内容 | 行 | 天 | 依赖 | write scope |
|---|---|---|---|---|---|
| S1-01 | OOB 两表补齐（`CAPABILITY_DOMAINS` + `CAPABILITY_TOOL_BOOST` 加 `oob.dns`/`oob.http`）+ 断言 router 能选出 `oob_probe` | 20 | 0.5 | — | `app/runtime/tool_router.py` |
| S1-02 | `CAPABILITY_FAMILY` 34→10 + FOCUS 对齐断言 | 70 | 1 | — | `app/runtime/tool_router.py`, `app/intent/taxonomy.py`, `tests/` |
| S1-03 | `EvidenceGroup` 模型 + 校验（baseline_ref / payload_ref / expected_delta / identity_pair） | 120 | 2 | — | `app/services/evidence_schema.py`, `tests/` |
| S1-04 | evidence→finding 规则层（确定性，不经模型） | 200 | 2 | S1-03 | `app/services/`, `app/runtime/` |
| S1-05 | report 章节映射（B 系列）+ 负结论章节 | 150 | 2 | S1-04 | `app/agent/report.py` |
| S1-06 | `authz_compare` agent 可调工具（包装 runtime 比较器 + session_switch） | 250 | 3 | — | `app/agent/authz_tools.py`, `app/agent/tools.py` |
| S1-07 | 成本墙 4 处（对齐 ARTEX 语义） | 150 | 2 | — | `app/runtime/worker.py` |
| S1-08 | B01–B08 bench case 骨架（8×40） | 240 | 2 | S1-04, S1-05 | `app/bench/` |
| S1-09 | 首跑基线 + 人工核 FP | 0 | 1 | S1-08 | `docs/evidence/` |

**S1-07 明细**（对照 ARTEX）：
- 日级 token 池 ← 对齐 `exploration.go:142 TokenDailyAll(days)`
- intent 级配额 ← 对齐 `exploration.go:609 intentTokenRollup`
- `auto_extend` 加 `max_extensions`（worker.py:371–381 当前无上界）
- `_load_state` tokens 本地累加兜底（worker.py:176 当前 fail-open，steps 有本地缓存而 tokens 没有）

**阶段 1 工期**：
- 单人串行：**16.5 天**
- agent 并行（S1-01/02/03/06/07 五张无依赖）关键路径：**S1-03→04→05→08→09 = 9 天**

### 3.2 阶段 2 · 破坏性重构

| 项 | 行 | 天 | 说明 |
|---|---|---|---|
| intent 挂接 `analyze_intent`（`profile_ref` + `budget` 切片） | 250 | 3 | 禁止新建第三套 planner |
| dead → exhausted 改名 + Flyway V29 | 400 | 4 | 爆炸半径：Python 9 / Java 80 / 前端 31 / 测试 178 |
| 去重职责迁 `recent_intents` + negative 记录 | 150 | 1.5 | 保住 tree.py:218-228 的两条 prompt 约束 |
| `tree.py:218-228` 一次重写（省返工） | 40 | 0.5 | |
| 测试迁移（1:0.6） | 800 | 2 | |
| **小计** | **1640** | **11** | |

### 3.3 阶段 3 · compaction

| 项 | 行 | 天 | 说明 |
|---|---|---|---|
| 对齐 ARTEX `compaction.go`(534) + `digest.go`(254) + `coldgraph` | 700 | 5 | AIAS 侧 `grep -i 'compaction\|coldgraph'` = **0 hits，纯新增** |
| 测试 | 400 | 2 | |
| **小计** | **1100** | **7** | |

### 3.4 阶段 4 · payload 库（部分并行）

| 项 | 天 | 并行性 |
|---|---|---|
| 语料清洗去重 5000→1500 | 3 | 可并行 |
| precondition 逐条标注（sink/quote/error_visible/waf） | 5 | 可并行 |
| 靶场自动验证器 | 3 | 可并行 |
| **evidence_recipe 挂载** | **3** | **串行：必须在 S1-03 定稿后** |

---

## 4. 总工期

| | 单人串行 | agent 并行 |
|---|---|---|
| 阶段 1 | 16.5 天 | 9 天（关键路径） |
| 阶段 2 | 11 天 | 11 天（依赖链，不可并行） |
| 阶段 3 | 7 天 | 7 天 |
| payload 串行段 | 3 天 | 3 天 |
| **合计** | **37.5 天 ≈ 7.5 周** | **30 天 ≈ 6 周** |
| 生产代码 | **3950 行** | 同 |
| payload 并行段 | 11 天（不占关键路径） | |

对照原估：**6.5 周 / 4300 行**。

---

## 5. 风险登记

| # | 风险 | 影响 | 缓解 |
|---|---|---|---|
| R1 | **三套 planner 并存**（`agent/planner.py` 1025 + `intent/planner.py` 499 + 新 intent 节点） | 高 | `profile_ref` 挂接；验收断言"全仓 `recent_intents` 写入点唯一" |
| R2 | `hypotheses.py` vs `tree.py` 对 `duplicate` 语义相反（前者 no-op，后者判死+failure） | 高 | 阶段 2 一并收敛到单一状态机 |
| R3 | 阶段 2 改完测试全绿≠能力未降（测试本身按旧语义写） | 高 | S1-08/09 端到端 case 先于阶段 2 完成 |
| R4 | `EvidenceGroup` 字段设计错误导致 1500 条 payload 返工 | 高 | S1-03 先定稿，payload 挂载串行在后 |
| R5 | `Measure-Object -Line` 被误用于任何计数 | 中 | §1.1 条文 + 交叉验证门槛 |
| R6 | B01–B08 被误认为已存在（`test_bench_p6.py:32` 的 b01/b02 假数据） | 中 | 本文件 §2.3 注明 |
| R7 | `oob.*` 无域约束 → 任意域工具可入选 top-8 | 中 | S1-01 |

---

## 6. 与 ARTEX 的搬运边界

| ARTEX | AIAS 对应 | 动作 |
|---|---|---|
| `db/exploration.go` 状态机（`ReopenIntent` 326 / `ReopenBlockedIntents` 341 / `CompareAndSetIntentState` 363 / `SoftDeleteIntent` 389 / `ResetRunningIntents` 312 / `ClaimIntent` 1173） | 无（两处分裂） | **照语义搬**，V29 对齐"可复活 + 乐观锁 + 软删除 + 崩溃复位" |
| `TokenDailyAll`(142) / `intentTokenRollup`(609) | 无 | 成本墙对齐 |
| `agent/compaction.go`(534) + `db/digest.go`(254) | 无 | 阶段 3 |
| `db/assets.go`(1536) + `db/asset_dsl.go`(637) | 矩阵未建 | 阶段 2 后的双图矩阵参照 |
| `skills/api-recon/SKILL.md`(356) | role playbook 未建 | 阶段 2 参照 |
| `Frontier(limit)`(1136) | `frontier()` 语义不同（假设 vs 节点） | 不搬 |

---

## 7. 待核实（未写成结论）

| 项 | 状态 |
|---|---|
| `db/assets.go` / `asset_dsl.go` 与双图矩阵的映射粒度 | 待 ARTEX 拆解报告 v1 |
| `skills/api-recon/SKILL.md` 与 4 个 role 的对应关系 | 待 ARTEX 拆解报告 v1 |
| `app/intent/clarify.py`(118) 与 `freeze.py`(37) 是否与 intent 节点冲突 | 待阶段 2 前核实 |
