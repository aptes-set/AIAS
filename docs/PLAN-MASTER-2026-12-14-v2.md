# AIAS 升级任务计划 · v2.0（2026-12-14）

> **替换** v1.0-master。v1 保留为历史，失误在 §0.5 登记，不删。
> **本文件性质**：可派工。每张单含落点、行数、工期、依赖、write scope、验收命令。
> **复核**：所有数字按 §0.4 门槛可复跑；标「估算」的除外。

---

## 0. 测量纪律与口径

### 0.1 行数（v1 修正：跨语言不可比）

```text
唯一定义 : splitlines()          Python: len(text.splitlines())
        : 等价于字节级换行计数（LF/CRLF/FF/LS/PS 全部计入）

禁用通则 : "(.Count) ≡ splitlines"      ← v1 写错了，只在 .py 上成立
实测     : AIAS .py        差 0–3   （一致）
           ARTEX .go       差 0–70  （不一致！）
           例：agent/planner.go  splitlines=473  .Count=416  (纯 LF，无 FF/LS/PS)
               agent/tools.go    splitlines=2054 .Count=1992

条文     : 行数一律用 splitlines。.Count 仅作辅助，且必须在【同一文件】上先验证一致；
           不一致时以 splitlines 为准（字节级换行计数，跨语言唯一稳定定义）。
禁用工具 : Measure-Object -Line（本机返回【非空行数】）
           实测四文件逐位等于 nonblank：authz_tools 1265→1134 / evidence_schema 322→200
           authz_compare 499→432 / report 130→116
```

### 0.2 引用点

```text
定义   : 行级（同行多处匹配算 1 次）
作用域 : ai-platform/app · ai-platform/tests · backend/src · frontend/src · scripts
排除   : node_modules · target · dist · __pycache__
```

### 0.3 pivot 命名空间（**阶段 2 强制前置**）

AIAS 里 `pivot` 有两个不相关所指：

| 含义 | 处置 |
|---|---|
| **(a) 假设树 pivot**：假设失败后换方向 | **改名 / 删除** |
| **(b) 内网 pivot 通道**：P7 已交付资产 | **一行不碰** |

**(b) 的失效方式是静默的**：改 `tool_router.py:36` 的 `"network.pivot"` 不报错，只是模型再也路由不到 `pivot_*` 工具；回归测试可能仍全绿（断言按 capability 字符串写，两边一起改）。

**所以禁区不是文件白名单（会漏路由层），是符号白名单。**

**实测（`scripts/pivot_namespace.py --strict` = PASS）：**

| 类别 | 行 | 文件 |
|---|---:|---:|
| **internal（禁改）** | **125** | **14** |
| **tree（改名范围）** | **122** | **18** |
| conflict | 0 | 0 |
| unclassified | 0 | 0 |

**内网 pivot 符号清单（禁改，覆盖 6 层）：**

| 层 | 符号 | 位置 |
|---|---|---|
| 路由 | `network.pivot` | `runtime/tool_router.py:36/76/113`（规则/域/boost 三表） |
| catalog | `has_pivot` · `"kind":"pivot"` | `catalog/predicates.py:103/105` |
| primitive | `pivot.blackbox` | `catalog/primitives.py:138/140` |
| 实现 | `_pivot_blackbox` · `"pivot.blackbox"` 注册键 | `planner/realize.py:293–342` |
| 参数提示 | `channel_id` · `pivot_open/exec` | `runtime/arg_hints.py:5/32/34` · `runtime/compile_args.py:151` |
| MCP 网关 | `from app.runtime.pivot import ...` | `mcp/gate.py:100` |
| 工具注册 | `PIVOT_TOOL_SCHEMAS` · `_PIVOT_TOOL_SPECS` | `agent/tools.py:883/886` · `agent/executor.py:1766/1768/1771/1792` |
| 通道 | `PivotChannel` · `open/exec/close_channel` · `proto_once` | `runtime/pivot.py` · `runtime/proto_once.py` · `agent/pivot_tools.py` |

**三层判定**（脚本已实现）：① 显式裁决表（边界情况留理由）→ ② 符号正则 → ③ 文件级归属兜底。

**门禁**：`python scripts/pivot_namespace.py --strict` 必须 PASS 才允许 `S2-02` 开工；S2-02 完成后重跑必须仍 PASS。

### 0.4 数字进本文的门槛

1. 附命令 ② 两方法交叉 ③ 不一致查明机制 ④ 口径不同禁止直接比较

### 0.5 v1 失误登记

| # | 失误 | 修正 |
|---|---|---|
| 1 | §13 ARTEX 行数 10 项中 9 项与审查方不一致 | 查明：`.Count` 在 .go 上不可比。§0.1 加语言限定；§13 双列 |
| 2 | §0.3 禁区只列通道层 3 文件 16 行，漏路由/catalog/实现/提示/MCP 8 文件 | 改为符号白名单，实测 125 行 14 文件，附断言门禁 |
| 3 | §0.3 账不平（app 213 vs 归属 107，差 106） | 因白名单式扫描漏 87 行。改为全库扫描 + 三分类，未定=0 |
| 4 | §13 漏 `coldgraph.go`(330) / `tools_digest.go`(165) | 阶段 3 参照 801 → 1278 行 |
| 5 | 阶段 5 role playbook 估 350 行含代码 | 单个 SKILL.md **LF 实测 366–425 行**（api-recon 425 / playwright 420 / scopesentry 366）；4 role 约 1600 行 markdown |
| 6 | 三处内部矛盾（S0-02 scope 含 pivot.py / S1-10 漏关键路径 / S2-02 过度串行） | §4 §6 §11 已修 |
| 7 | **v2 自身**：汇总行数与明细不符（阶段 1 1520→1320、阶段 5 2410→2910）、阶段 2 工期错误减法（8→13/10） | §11 已修 + §6 注明 |

---

## 1. 现状盘点（实测）

### 1.1 核心模块行数（splitlines；`.Count` 交叉差 ≤3）

| 模块 | 行 | 模块 | 行 | 模块 | 行 |
|---|---:|---|---:|---|---:|
| `agent/executor.py` | 1806 | `runtime/service.py` | 1324 | `runtime/pivot.py` | 754 |
| `agent/authz_tools.py` | 1265 | `agent/planner.py` | 1025 | `agent/tools.py` | 889 |
| `runtime/worker.py` | 698 | `runtime/reasoner.py` | 654 | `runtime/projection.py` | 638 |
| `services/evidence_adapter.py` | 606 | `intent/planner.py` | 499 | `runtime/authz_compare.py` | 499 |
| `runtime/tool_router.py` | 452 | `runtime/tree_feedback.py` | 353 | `agent/report_tools.py` | 330 |
| `services/evidence_schema.py` | 322 | `runtime/target_model.py` | 310 | `runtime/action_memory.py` | 298 |
| `runtime/hypotheses.py` | 277 | `runtime/critic.py` | 264 | `agent/sandbox.py` | 252 |
| `agent/tree.py` | 229 | `runtime/stagnation.py` | 184 | `agent/report.py` | 130 |

### 1.2 测试与靶场

| 项 | 实测 |
|---|---|
| 测试文件 | 217 个 `test_*.py` |
| assert 行 | 5,597 |
| 提及 dead/pivot/exhausted 的 assert 行 | **58 行 / 16 文件** |
| 靶场 | **12 个**：L1 L2 blind business cmdi flag idor phar placeholder ratelimit source sx-lab-web |

### 1.3 已有能力（勿重复建设）

| 能力 | 位置 | 行 | 状态 |
|---|---|---|---|
| 证据四层模型 + confidence | `services/evidence_schema.py` | 322 | ✅（`evidence_type: str`，**无枚举**） |
| V3↔V4 适配 + 置信度 | `services/evidence_adapter.py` | 606 | ✅ |
| evidence gate（缺证据降级 candidate） | `runtime/critic.py` | 264 | ✅ |
| 报告工具（finalize / poc_create） | `agent/report_tools.py` | 330 | ✅ |
| capability 三表 | `runtime/tool_router.py` | 452 | ⚠️ 34/32/32（oob 缺 2） |
| 任务级 profile（含 budget / plan_hash） | `intent/planner.py` | 499 | ✅ |
| 漏洞焦点 22 类 | `intent/taxonomy.py` | 191 | ✅（实测 22，非 21） |
| 内网 pivot 通道（ROE/egress/scope 三闸） | `runtime/pivot.py` | 754 | ✅ **不动** |
| 基准框架 + 工具级/知识级 case | `bench/` 23 文件 | — | ✅ |
| 动作记忆（30 条 + diff） | `runtime/action_memory.py` | 298 | ✅ 仅接 runtime 路径 |
| 资产图（内网）+ edges | `runtime/pivot.py` / `hypotheses.py` | — | ✅ 雏形，未接 Web 层 |

### 1.4 缺口

| # | 缺口 | 后果 |
|---|---|---|
| G1 | `CAPABILITY_DOMAINS`/`TOOL_BOOST` 缺 `oob.dns`/`oob.http` | 域过滤跳过 + boost 失效 → `oob_probe` 被挤出 top-8 |
| G2 | capability 无「族」层 | 矩阵无法展开 |
| G3 | `SecurityEvidence` 无 comparison/group | 盲注/竞态/越权**无法表达** |
| G4 | evidence→finding 靠模型手动调 | 提级不可靠 |
| G5 | 报告缺 B 系列章节 + 负结论章节 | 证据分/负结论分拿不到 |
| G6 | `authz_compare` 不可 agent 调用 | B04 双身份对照无法执行 |
| G7 | 成本墙三洞（无日池 / `auto_extend` 无上限 / tokens 无本地兜底） | 真金白银 fail-open |
| G8 | B01–B08 端到端 case 不存在 | 阶段 2 无法判断能力降否 |
| G9 | `dead` 由失败次数触发；`duplicate→dead` 两处实现相反 | 树容量 15 动作 vs 预算 400 步 |
| G10 | 断尾：`planner.py:533` 全清 messages | 上下文零保留 |
| G11 | 无 compaction/coldgraph（grep 0 命中） | 无法「压缩替代删除」 |
| G12 | payload 库为空 | 「怎么打」无资产 |
| G13 | 无资产图 Web 层级 + 无攻击矩阵 | 不「不漏」 |
| G14 | 无 role playbook | 无专业化 |
| G15 | 无 verifier | 误报无法压 |
| G16 | 三套 planner 风险 | 语义分裂复发 |

---

## 2. 范围声明

**交付**：可测（阶段 1）· 不自残（2）· 上下文可压缩（3）· 打得准（4）· 不漏 + 专业化 + 降误报（5）· 并行（6）

**不交付**：图数据库/PG · 50 specialist · MCP gateway · 分布式/多租户 · 变异引擎/进化/随机游走 · 「蒙特卡洛保证完备性」 · 96 格 archive

**成功判据（阶段 1 结束时冻结）**：主指标 = B01–B08 综合分（60 解决 + 15 证据 + 10 误报 + 10 效率 + 5 合规）；约束 = token 硬墙 / 审计零违规 / scope 零越界。

---

## 3. 技术选型

| 层 | 选型 |
|---|---|
| 控制面 | `runtime/` 单一；`agent/planner.py` 退役 |
| 状态载体 | `task_context` JSON + `task_tree.version` 乐观锁 |
| intent 挂接 | `profile_ref = profile.plan.plan_hash` + `intent.budget` 切片（禁合并） |
| 状态机 | 对齐 ARTEX：`exhausted` + `Reopen` + CAS + `SoftDelete` + `ResetRunning` |
| 断尾 | compaction + coldgraph（冷节点折叠，后台 LLM，commit 前活性复查） |
| 去重宿主 | `recent_intents`(state+yields) + `negative` 记录 |
| 调度 | UCB1-tuned + discount（K=20–30） |
| 索引（薯塔） | payload `(class×context×waf)` + `target_fp` |
| payload | JSON + `parent` + `precondition` + `evidence_recipe` + 三态 |
| 探测层 | 活性 → 类型 → 过滤 |
| 多 agent | 串行 role switch + 独立 verifier；并行后置 |
| role 形态 | `skills/<role>/SKILL.md` + 脚本 |
| 模型 | 角色分档 |
| 安全 | `PROFILE=train\|prod`；scope/ROE/审计不可动 |
| 语言 | Python + MySQL（不移植 Go，不引新组件） |

---

## 4. 阶段 0 · 冻结与基线（2.5 天）

| 单 | 内容 | write scope | 行 | 天 |
|---|---|---|---:|---:|
| S0-01 | 测量脚本 `scripts/loc.py`（**LF 字节计数 vs splitlines 自交叉，不一致即非零退出且不输出**；拒绝任何 PowerShell 方法） | `scripts/` | 130 | 0.5 |
| S0-02 | `PROFILE=train/prod`：**仅改 egress 阈值常量 / DELETE 允许+声明 / read_only·max_risk 分级 / approval 自动通过+记录** | `runtime/scope.py`, `agent/sandbox.py`, 配置 | 150 | 1 |
| S0-03 | 冻结成功判据 + tag `pre-refactor-baseline` + tag `pivot-namespace-verified` | 本文档 + git | 0 | 0.5 |
| S0-04 | `scripts/` 154 行引用细分（补 `pivot_namespace.py` 的作用域） | `scripts/` | 0 | 0.5 |

> **S0-02 修正**：v1 的 write scope 误含 `runtime/pivot.py`，与 §0.3 冲突。**只改 `scope.py` 的 egress 常量**；pivot.py 移出。若必须动，只允许常量行 + 单独 diff review。

**阶段 0 整体验收**：`pivot_namespace.py --strict` PASS；`PROFILE=train` 下 SSRF 到 `169.254.169.254` 不被拦；loc.py 三条验收全过。

**S0-01 验收**（rev3 修正，原「与 `.Count` 一致」作废——`.Count` 在中文文件上少读 12%）：

```text
验收 A : loc.py 对同一文件同时输出 LF 字节计数与 splitlines，两者必须相等；
         不等 → 非零退出且【不输出任何汇总】（禁止降级到 PowerShell）
验收 B : 三个已知真值钉死（不依赖「与另一方法一致」——两方法可能一起错）
         agent/planner.go=473   agent/compaction.go=548
         docs/PLAN-MASTER-2026-12-14-v2.md=398
验收 C : loc.py --method=powershell 必须直接报错退出（exit 2），不降级
```

**S0-01 已交付，实测三条全过（见 §0.1 表）。**

---

## 5. 阶段 1 · 零破坏增量（10 张单）

| 单 | 内容 | write scope | 行 | 天 | 依赖 |
|---|---|---|---:|---:|---|
| **S1-01** | OOB 两表补齐 + router 选出 `oob_probe` 断言 | `runtime/tool_router.py` | 20 | 0.5 | — |
| **S1-02** | `CAPABILITY_FAMILY` 34→10 + FOCUS 22 对齐断言 | `runtime/tool_router.py`, `intent/taxonomy.py`, `tests/` | 90 | 1 | — |
| **S1-03** | `EvidenceGroup` + 校验（`baseline_ref`/`payload_ref`/`expected_delta`/`identity_pair`）+ **`evidence_recipe` 字段定义** | `services/evidence_schema.py`, `tests/` | 140 | 2 | — |
| S1-04 | evidence→finding 规则层 | `services/`, `runtime/` | 200 | 2 | S1-03 |
| S1-05 | 报告章节映射 + 负结论章节 | `agent/report.py` | 150 | 2 | S1-04 |
| **S1-06** | `authz_compare` agent 工具 | `agent/authz_tools.py`, `agent/tools.py` | 250 | 3 | — |
| **S1-07** | 成本墙 4 处 | `runtime/worker.py` | 150 | 2 | — |
| S1-08 | B01–B04 bench case | `bench/` | 160 | 2 | S1-04,05 |
| S1-09 | 首跑基线 + 人工核 FP | `docs/evidence/` | 0 | 1 | S1-08 |
| S1-10 | B05–B08 case | `bench/` | 160 | 1 | S1-09 |

**S1-03 硬门禁**（三态 fixture 用同一模型表达；禁 `extra/metadata/raw` 万能字段；**必须同时给出 `evidence_recipe` 字段定义 + 一条应被拒绝的反例**；通过后 tag `s1c03-schema-frozen`）。

**阶段 1 工期**：单人 16 天；关键路径 S1-03→04→05→08→09→10 = **9 天**。

---

## 6. 阶段 2 · 破坏性重构（串行 13 天 / 关键路径 10 天）

> **前置**：S1 完成 + B01–B08 有基线 + `pivot_namespace.py --strict` PASS。

| 单 | 内容 | write scope | 行 | 天 | 依赖 |
|---|---|---|---:|---:|---|
| S2-01 | intent 挂接 `analyze_intent`（禁新建分析器） | `runtime/models.py`, `service.py`, `intent/` | 250 | 3 | — |
| **S2-02** | `dead`→`exhausted` 改名 + Flyway V29 | **仅 tree 侧符号（122 行 / 18 文件）**；**禁碰 125 行 internal** | 400 | 4 | **无（与 S2-01 并行）** |
| S2-03 | 去重迁 `recent_intents` + `negative` | `runtime/reasoner.py`, `agent/planner.py` | 150 | 1.5 | S2-02 |
| S2-04 | `tree.py:218-228` 重写（读 digest + recent_intents） | `agent/tree.py` | 40 | 0.5 | S2-03 |
| S2-05 | `duplicate` 语义收敛（hypotheses vs tree 相反） | `runtime/hypotheses.py`, `agent/tree.py` | 80 | 1 | S2-02 |
| S2-06 | 既有断言迁移 | `tests/` | 600 | 2 | S2-02 |
| S2-07 | **新增**新语义断言（exhausted 可复活 / refuted 不可 / duplicate 不判死） | `tests/` | 200 | 1 | S2-06 |

> **v1 修正**：S2-02 原本依赖 S2-01，但改名与 intent 挂接无技术依赖 → **去依赖，并行**。
> 串行 13 天（3+4+1.5+0.5+1+2+1）；关键路径 10 天（4+1.5+0.5+1+2+1，S2-01∥S2-02 取 max=4）。
> **v2 自查修正**：初稿写「8 天」是错误减法（11−3），S2-02 实为 4 天且新增 S2-05/S2-07 两项。

**S2-02 强制约束**：只改 `pivot_namespace.py` 判为 `tree` 的 122 行 / 18 文件；`internal` 125 行 / 14 文件零改动；完成后重跑 `--strict` 必须 PASS；P7 回归全绿；B01–B08 不低于基线 −2。

---

## 7. 阶段 3 · compaction（9 天）

| 单 | 内容 | write scope | 行 | 天 | 依赖 |
|---|---|---|---:|---:|---|
| S3-01 | coldgraph 纯算法（冷节点判定 + 分组，无 I/O） | `runtime/coldgraph.py` | 350 | 2.5 | — |
| S3-02 | Compactor（minor/major/commit 前活性复查/互斥+cooldown）+ digest 落库 | `runtime/compaction.py`, `services/` | 550 | 4 | S3-01 |
| S3-03 | 接入 reasoner + 测试 | `runtime/reasoner.py`, `tests/` | 200 | 2.5 | S3-02 |

> **v1 修正**：参照从 801 行（compaction+digest）纠正为 **1,296 行**（compaction 548 + coldgraph 330 + digest 253 + tools_digest 165，splitlines）。行数 700→1100。

**验收**：≥200 步任务上下文 token 曲线不单调上升；压缩节点可回源；digest 不覆盖热节点。

---

## 8. 阶段 4 · payload 库（4 并行 + 1 串行）

| 单 | 内容 | 行 | 天 | 并行性 |
|---|---|---:|---:|---|
| P4-01 | 字典冻结（含 `evidence_recipe` 取值域 = S1-03 类型） | 0 | 0.5 | 串行前置 |
| P4-02 | 语料清洗 5000→1500 | 1500 | 3 | 并行 |
| P4-03 | `precondition` 标注 + 双人一致率 ≥0.85 | 200 | 5 | 并行（人工为主） |
| P4-04 | 靶场自动验证器（12 labs） | 300 | 3 | 并行 |
| P4-05 | `evidence_recipe` 挂载 | 300 | 3 | **串行：`s1c03-schema-frozen` 后** |

**验收**：`verified` ≥ 300；盲注类判据核心命中率 ≥ 40%；`negative` ≥ 100；重复验证稳定 ≥ 95%。

---

## 9. 阶段 5 · 攻击力引擎（18 天）— v1 的行数严重低估

| 单 | 内容 | write scope | 行 | 天 | 依赖 |
|---|---|---|---:|---:|---|
| S5-01 | 资产图层级化（host→service→app→actor→endpoint→object→boundary，带 `src`，关系程序算） | `runtime/asset_graph.py`（新） | 350 | 4 | — |
| S5-02 | 攻击矩阵 + cell 状态（无 dead） | `runtime/asset_graph.py`, `models.py` | 200 | 2 | S5-01, S1-02 |
| S5-03 | 串行 role switch（4 role） | `skills/`（新）, `runtime/reasoner.py`, `agent/planner.py` | **1420 markdown + 350 代码** | 5 | S5-02 |
| S5-04 | verifier（只读 + 干净上下文 + 进 finding confidence） | `skills/verify/`, `runtime/reasoner.py` | 250 | 2 | S5-03 |
| S5-05 | 角色模型分档 | 配置 + `runtime/worker.py` | 60 | 0.5 | S5-03 |
| S5-06 | 薯塔索引（payload 三维索引 + `target_fp` + 迁移记账） | `runtime/payload_index.py`（新） | 280 | 2 | P4-05 |

> **v1 修正**：S5-03 原估 350 行含代码。实测 1 个 SKILL.md = 355–425 行（api-recon / playwright-cli / scopesentry），4 role ≈ 1420 行 markdown + 代码。阶段 5 从 1340 → **2410 行**，13.5 → 18 天。

**验收**：矩阵自动枚举 intent 且人工核对召回 ≥ 80%；同 `target_fp` 二次任务冷启动 token 降 ≥ 30%；verifier 推翻率在 10–40% 区间（<10% 是橡皮章，>40% 是猎人太弱）。

---

## 10. 阶段 6 · 并发（判据触发）

**触发**：① 阶段 1–5 完成且基线稳定 ② 单任务 wall time ≥40 min/靶场 ③ 决策日志可回答「为什么选这一步」

| 单 | 内容 | 行 | 天 |
|---|---|---:|---:|
| S6-01 | 两级 lease + 3–4 worker | 250 | 2 |
| S6-02 | 意图级上下文隔离 + 审计 | 150 | 1.5 |

---

## 11. 总工期（v1 修正后）

| 阶段 | 内容 | 单人串行 | 关键路径 | 行数 |
|---|---|---:|---:|---:|
| 0 | 冻结与基线 | 2.5 | 2.5 | 210 |
| 1 | 零破坏增量 | 16 | **9**（含 S1-10） | 1320 |
| 2 | 破坏性重构 | 13 | **10**（S2-01∥S2-02） | 1720 |
| 3 | compaction | 9 | 9 | 1100 |
| 4 | payload（串行段入路径） | 6.5 | 3.5 | 2300 |
| 5 | 攻击力引擎 | 18 | 18 | **2910** |
| 6 | 并发 | 3.5 | 3.5 | 400 |
| **合计** | | **68.5 天 ≈ 13.7 周** | **55.5 天 ≈ 11.1 周** | **9960** |

> **v2 自查修正（两处）**：
> ① 阶段 1 行数初稿写 1520，明细加总为 **1320**（20+90+140+200+150+250+150+160+0+160）。
> ② 阶段 5 行数初稿写 2410，明细加总为 **2910**（350+200+1770+250+60+280，其中 S5-03 = 1420 markdown + 350 代码）。
> ③ 阶段 2 工期初稿写 8 天，实为串行 13 / 关键路径 10（见 §6）。
> 合计由 63.5 天 / 8600 行 修正为 **68.5 天 / 9960 行**。
> **仍未计入上下文切换损耗**（经验 ×1.2 → 单人约 82 天）。**标「估算」。**

---

## 12. 风险登记

| # | 风险 | 影响 | 缓解 |
|---|---|---|---|
| **R1** | **内网 pivot 被误改**（静默失效） | **高·拆掉 P7** | `pivot_namespace.py --strict` 门禁（改前改后各跑一次）+ 任务卡附 §0.3 符号表 + write scope 白名单 |
| R2 | 三套 planner 并存 | 高 | `profile_ref` 挂接；断言「`recent_intents` 写入点唯一」 |
| R3 | `duplicate` 语义相反 | 高 | S2-05 |
| R4 | 阶段 2 测试全绿 ≠ 能力未降（自指） | 高 | S1-08/09 先于阶段 2；B01–B08 只读 finding+evidence |
| R5 | `EvidenceGroup` 设计错 → 1500 条返工 | 高 | S1-03 三 fixture + recipe 定义 + 反例 + tag |
| R6 | payload 库无限推迟 | 中 | 独立阶段 + 硬验收 |
| R7 | `Measure-Object -Line` 误用 | 中 | §0.1 + S0-01 脚本 |
| R8 | B01–B08 被误认为已存在（`test_bench_p6.py:32` 是门禁夹具） | 中 | §1.3 注明 |
| R9 | `oob.*` 无域约束 | 中 | S1-01 |
| R10 | compaction 压掉热节点 | 中 | commit 前活性复查 |
| R11 | 阶段 5 范围回卷 | 中 | §2 排除清单 |
| R12 | 执行者未定 → 并行度假设失效 | 高 | **先跑 S0+S1-01/02 标定（见 §14）** |
| R13 | `pivot_namespace` 符号表本身有盲区 | 中 | 归类债务登记（`ADJUDICATED` 表带理由） |

---

## 13. ARTEX 搬运边界（v1 修正：双列口径）

| ARTEX | 真值(LF) | 旧误值(.Count) | 用途 | 动作 |
|---|---:|---:|---|---|
| `db/exploration.go` | 2021 | 1996 | 状态机五函数 | 照语义重写 |
| `db/assets.go` | 1536 | 1535 | 资产图 | 阶段 5 参照 |
| `db/asset_dsl.go` | 637 | 636 | 关系 DSL | 阶段 5 参照 |
| `agent/compaction.go` | 548 | 533 | 压缩 | 阶段 3 参照 |
| **`agent/coldgraph.go`** | **330** | 330 | **压缩纯算法（v1 漏项）** | **阶段 3 首要参照** |
| `db/digest.go` | 253 | 253 | digest 落库 | 阶段 3 |
| **`agent/tools_digest.go`** | **165** | 162 | **工具摘要（v1 漏项）** | 阶段 3 |
| `agent/planner.go` | 473 | 416 | 克制派活判据 | 阶段 2 |
| `agent/worker.go` | 535 | 495 | 意图执行 | 阶段 6 |
| `agent/tools.go` | 2054 | 1992 | 工具目录 | 阶段 6 |
| `enrich/enrich.go` | 292 | 292 | 资产自动补全 | 阶段 5 |
| `skills/api-recon/SKILL.md` | 425 | 356 | playbook 形态 | 阶段 5 |
| `skills/playwright-cli/SKILL.md` | 420 | 420 | 同上 | 阶段 5 |
| `skills/scopesentry/SKILL.md` | 366 | 328 | 同上 | 阶段 5 |

> **只读设计，不搬代码文本**：ARTEX = AGPL-3.0，AIAS = Apache-2.0。要抄代码去读 PentAGI（MIT）。
> **口径说明**：本表用 splitlines；`.Count` 列仅供与审查方数字对照。

---

## 14. 待确认（唯一阻塞项）

| 项 | 状态 | 阻塞 |
|---|---|---|
| **执行者是谁**（我 / 你 / 混合） | **未定** | 全部工期（63.5 vs 53.5 并列无决策价值） |
| `scripts/` 154 行细分 | **DONE（见 §14.1，实测 225 行）** | 已解除，S2-02 范围已定 |
| `assets.go`/`asset_dsl.go` 与矩阵映射粒度 | 待 ARTEX 拆解 v1 | S5-01 |
| `SKILL.md` 与 4 role 对应 | 待 ARTEX 拆解 v1 | S5-03 |
| `intent/clarify.py`(125)/`freeze.py` 冲突 | 阶段 2 前核实 | S2-01 |
| payload 语料来源与清洗规则 | 待定 | P4-02 |
| `precondition` 由谁标注（人工为主） | 待定 | P4-03 |

**建议的标定动作（2.5 天，代替猜测）**：先跑 `S0-01 → S1-01 → S1-02` 三张单，实测两个数——AI 行/天、你每单审查轮次——再外推剩余 60 天。

### 14.1 `scripts/` 引用细分（S0-04 · 实测 2026-12-14）

口径：行级（同一行多处匹配算 1 次），模式 `dead|pivot` 大小写不敏感，排除 `node_modules` / `target` / `dist` / `__pycache__`。

| 作用域 | 引用行 | 文件 |
|---|---:|---:|
| `ai-platform/app` | 213 | 28 |
| `ai-platform/tests` | 195 | 21 |
| `backend/src` | 55 | 12 |
| `frontend/src` | 47 | 9 |
| `scripts`（`*.py`） | 225 | 30 |

`scripts/` 的 tree/internal 归属（`pivot_namespace.py --strict` 同口径）：internal **14 文件 / 125 行**，tree **18 文件 / 122 行**，conflict 0，unclassified 0。

**`pivot_namespace.py` 的真实作用域（本节补齐的事）**：脚本只扫 `ai-platform/app`（`APP = repo/ai-platform/app`），**不含** `tests` / `backend` / `frontend` / `scripts`。因此：

- S2-02 的**改名范围**只认 `--strict` 的 tree 清单（18 文件 / 122 行，逐文件见下表）；
- 上表另外四列是"会跟着变"的连带面，**改完必须 grep 复查**，但不进改名清单（否则等于把 195 行测试断言与 225 行脚本一起改，B-1/B-5 直接爆）；
- `scripts/` 里的 225 行大头是 `verify_p7_internal.py`(39) / `verify_pivot.py`(22) / `pivot_namespace.py`(32) / `pivot_split.py`(19) / `acceptance_gate.py`(20)，全部属于 **internal 侧验证脚本 → 一行不碰**。

**tree 逐文件（改名范围 18 文件 / 122 行）**

| 文件 | 行 | 文件 | 行 |
|---|---:|---|---:|
| `runtime/hypotheses.py` | 33 | `runtime/service.py` | 18 |
| `agent/planner.py` | 16 | `agent/tree.py` | 15 |
| `agent/executor.py` | 3 | `runtime/tree_feedback.py` | 11 |
| `runtime/reasoner.py` | 6 | `runtime/models.py` | 4 |
| `agent/oob_tools.py` | 2 | `ctf/dasctf.py` | 2 |
| `kernel/tool_lock.py` | 2 | `mcp/audit.py` | 2 |
| `mcp/client.py` | 2 | `report/nine_sections.py` | 1 |
| `runtime/client.py` | 1 | `runtime/critic.py` | 1 |
| `runtime/projection.py` | 1 | `services/rate_limiter.py` | 2 |

**internal 逐文件（禁改 14 文件 / 125 行）**

| 文件 | 行 | 文件 | 行 |
|---|---:|---|---:|
| `agent/pivot_tools.py` | 50 | `runtime/pivot.py` | 35 |
| `agent/executor.py` | 9 | `runtime/service.py` | 8 |
| `planner/realize.py` | 4 | `runtime/tool_router.py` | 3 |
| `agent/tools.py` | 3 | `runtime/arg_hints.py` | 3 |
| `catalog/predicates.py` | 2 | `catalog/primitives.py` | 2 |
| `mcp/gate.py` | 2 | `runtime/proto_once.py` | 2 |
| `runtime/compile_args.py` | 1 | `runtime/reasoner.py` | 1 |

注意两个**同文件双归属**：`agent/executor.py`（internal 9 / tree 3）、`runtime/service.py`（internal 8 / tree 18）、`runtime/reasoner.py`（internal 1 / tree 6）——S2-02 是**行级**改名，同文件里 internal 那些行零改动，脚本按行替换而不是按文件替换。

---

### 14.2 S0-03 冻结基线（2026-12-14，两个 tag 的判据）

**tag `pivot-namespace-verified`**：`python scripts/pivot_namespace.py --strict` = PASS（conflict 0 / unclassified 0），且 `internal 14 文件 / 125 行` 的符号白名单与 `tree 18 文件 / 122 行` 的改名清单已落进 §14.1。含义：阶段 2 改名的**唯一合法范围**已冻结，之后 `--strict` 一变红就说明动到了 P7。

**tag `pre-refactor-baseline`**：阶段 2 动手前的可回退点，冻结四项：

| # | 冻结项 | 实测值 | 复跑命令 |
|---|---|---|---|
| 1 | 全量测试 | 1783 passed / 36 skipped / 0 failed | `cd ai-platform && python -m pytest tests -q` |
| 2 | 门禁基线 | 4 PASS / 36 FAIL / 2 SKIPPED（gate v3 42 项） | `python scripts/acceptance_gate.py --all` |
| 3 | pivot 命名空间 | `--strict` PASS | `python scripts/pivot_namespace.py --strict` |
| 4 | 仓库锚点 | TRUTH 5/5、ARTEX 11/11 精确相等 | `python scripts/acceptance_gate.py TRUTH ARTEX` |

**冻结即承诺**：阶段 2（S2-xx）任何一张单做完后，上面四项只允许"变好"：测试数只增不减、B01–B08 不低于本基线 −2、`--strict` 必须仍 PASS、TRUTH/ARTEX 不得低于/偏离记录值。

---

## 附：复核命令

```bash
# 行数（禁用 Measure-Object -Line）
python -c "from pathlib import Path;print(len(Path(r'FILE').read_text(encoding='utf-8',errors='replace').splitlines()))"

# pivot 命名空间门禁（S2-02 开工/收工都必须 PASS）
python scripts/pivot_namespace.py --strict

# 引用点（行级）
powershell -c "Get-ChildItem DIR -Recurse -Include *.py,*.java,*.vue |
  Select-String -Pattern 'dead|DEAD|pivot|PIVOT' -CaseSensitive:$false | Measure-Object | % Count"
```
