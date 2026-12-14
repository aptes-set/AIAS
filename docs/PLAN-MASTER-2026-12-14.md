# AIAS 升级任务计划 · 总表（2026-12-14）

> **版本**：v1.0-master（整合 23 轮讨论 + 4 轮审查的全部结论）
> **替换**：`docs/PLAN-REVISED-2026-12-14.md`（rev3，保留作历史）
> **本文件的性质**：可派工的任务表。每张单含落点、行数、工期、依赖、write scope、验收命令。
> **复核方式**：本文每个数字都可按 §0.4 的门槛复跑；标「估算」的除外。

---

## 0. 测量纪律与口径（唯一权威，对本文自身生效）

### 0.1 行数

```text
唯一定义 : splitlines()           Python: len(text.splitlines())
pwsh 等价: (Get-Content $f).Count            ← 实测与 splitlines 逐位一致
交叉验证 : 两方法互查，差 ≤1 视为一致（尾部换行）

禁用     : Measure-Object -Line
           本机 pwsh 返回【非空行数】。实测四文件逐位等于 nonblank：
           authz_tools 1265→1134 / evidence_schema 322→200
           authz_compare 499→432 / report 130→116
```

### 0.2 引用点

```text
定义 : 行级计数（同一行多处匹配只算 1 次），不按 token 次数
宽口径: dead|DEAD|STATUS_DEAD|DEAD_STATUSES|pivot|PIVOT
作用域: ai-platform/app · ai-platform/tests · backend/src · frontend/src · scripts
排除 : node_modules · target · dist · __pycache__
```

### 0.3 ⚠️ pivot 二义性（**阶段 2 的强制前置，不读这节会改坏 P7**）

AIAS 里 `pivot` 有两个**完全不同**的所指：

| 含义 | 位置（实测行数） | 处置 |
|---|---|---|
| **(a) 假设树 pivot** ——「假设失败后换方向」 | `hypotheses.py`(16) · `service.py`(6) · `planner.py`(6) · `tree_feedback.py`(3) · `reasoner.py`(1) · `models.py`(1) · `executor.py`(1) | **改名 / 删除** |
| **(b) 内网 pivot 通道** —— P7 已交付资产（可观测、可断开、有 TTL、越界强制拒绝） | `pivot.py`(8) · `pivot_tools.py`(7) · `proto_once.py`(1) | **一行不碰** |

**若把 (b) 一起改名，等于拆掉 P7 的内网横向能力。** 派工时必须在任务卡上写明 `write scope` 并附本表。

实测分布（行级）：

| 作用域 | 全量 refs | 文件 | 其中假设树相关 | 其中内网 pivot |
|---|---:|---:|---:|---:|
| `ai-platform/app` | 213 | 28 | **91**（dead 57 + pivot 34） | 16 |
| `ai-platform/tests` | 195 | 21 | ≈117 | 78（`test_pivot_tools` 45 + `test_pivot_post` 33） |
| `backend/src` | 55 | 12 | 55（`TaskTreeService.java` 33） | 0 |
| `frontend/src` | 44 | 7 | 44（`DecisionBoard.vue` 23） | 0 |
| `scripts` | 154 | 27 | 待细分 | 待细分 |

**阶段 2 改名范围 ≈ 307 行引用**（app 91 + tests 117 + java 55 + fe 44）。

### 0.4 任何数字进本文的门槛

1. 附命令
2. 两条独立方法交叉
3. 不一致时禁止择一采信，必须查明机制
4. **口径不同的数字禁止直接比较**（例：token 次数 vs 行数）

> 本条对本文作者同样适用。历史教训：`Measure-Object -Line` 被误用三轮；`FOCUS 21/22` 在同一份纪律文档里出错。

---

## 1. 现状盘点（全部实测，2026-12-14）

### 1.1 核心模块行数（splitlines，`.Count` 交叉一致）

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
| `bench/runner.py` | 123 | `bench/failure_taxonomy.py` | 106 | `intent/taxonomy.py` | 191 |

### 1.2 测试与靶场

| 项 | 实测 |
|---|---|
| 测试文件 | 217 个 `test_*.py` |
| assert 行 | 5,597 |
| 提及 dead/pivot/exhausted 的 assert 行 | **58 行 / 16 文件** |
| 涉及假设树断言的测试文件 | `test_runtime_p3_contract`(917 行) · `test_runtime_p4_contract`(416) · `test_pivot_post`(254) · `test_pivot_tools`(379) · `test_tree_feedback`(175) 等 |
| 靶场 | **12 个**：L1 L2 blind business cmdi flag idor phar placeholder ratelimit source sx-lab-web |

### 1.3 已有能力（避免重复建设）

| 能力 | 位置 | 行 | 状态 |
|---|---|---|---|
| 证据四层模型 + confidence | `services/evidence_schema.py` | 322 | ✅ 已有（`evidence_type: str`，**无枚举**） |
| V3↔V4 证据适配 + 置信度计算 | `services/evidence_adapter.py` | 606 | ✅ 已有 |
| evidence gate（缺证据自动降级 candidate） | `runtime/critic.py` | 264 | ✅ 已有 |
| 报告工具（finalize / poc_create） | `agent/report_tools.py` | 330 | ✅ 已有 |
| capability 三表（规则/域/加权） | `runtime/tool_router.py` | 452 | ⚠️ 34 / 32 / 32（**oob 缺 2**） |
| 任务级 profile（含 budget / plan_hash） | `intent/planner.py` | 499 | ✅ 已有 |
| 漏洞焦点分类 22 类 | `intent/taxonomy.py` | 191 | ✅ 已有 |
| 内网 pivot 通道（ROE/egress/scope 三闸） | `runtime/pivot.py` | 754 | ✅ 已有，**不动** |
| 基准框架 + 工具级/知识级 case | `bench/` 23 文件 | — | ✅ 已有 |
| 会话创建/切换 | `agent/executor.py` | — | ✅ 已有 |
| 动作记忆（30 条 + diff） | `runtime/action_memory.py` | 298 | ✅ 已有，**仅接 runtime 路径** |
| 停滞检测 | `runtime/stagnation.py` | 184 | ✅ 已有 |
| 资产图（内网）+ edges（血缘） | `runtime/pivot.py` / `hypotheses.py` | — | ✅ 已有雏形，未接 Web 层 |

### 1.4 缺口（本计划的靶子）

| # | 缺口 | 后果 |
|---|---|---|
| G1 | `CAPABILITY_DOMAINS`/`TOOL_BOOST` 缺 `oob.dns`/`oob.http` | 域过滤跳过 + boost 失效 → `oob_probe/oob_poll` 被 `http_request` 挤出 top-8 |
| G2 | capability 无「族」层（34 直接进矩阵会炸） | 矩阵无法展开 |
| G3 | `SecurityEvidence` 无 comparison/group 结构 | 盲注时间差 / 竞态时序 / 越权双身份**无法表达** |
| G4 | evidence→finding 靠模型手动调 `finding_create` | 提级不可靠、不可测 |
| G5 | 报告缺 B 系列章节映射 + 负结论章节 | 证据分 / 负结论分拿不到 |
| G6 | `authz_compare` 不可 agent 调用（比较器在 runtime） | 双身份对照（B04 判据核心）无法执行 |
| G7 | 成本墙：`DEFAULT_MAX_TOKENS=4,000,000` 无日级池；`auto_extend` 无上限；`_load_state` tokens 无本地兜底（steps 有） | 真金白银 fail-open |
| G8 | B01–B08 端到端 case 不存在 | 阶段 2 无法判断能力是否下降 |
| G9 | `dead` 语义：由失败次数触发，非证据触发；`duplicate→dead` 两处实现相反 | 自废武功（测算：树容量 15 动作 vs 预算 400 步） |
| G10 | 断尾：`planner.py:533` `messages = list(loop_base)` 全清 | 上下文零保留 |
| G11 | 无 compaction/coldgraph（`grep` 0 命中） | 无法做「压缩替代删除」 |
| G12 | payload 库为空；`mutate_compare` 仅内置少量变体 | 「怎么打」无资产、无复利 |
| G13 | 无资产图 Web 层级 + 无攻击矩阵 | 攻击面靠模型即兴，不「不漏」 |
| G14 | 无 role playbook（通才 prompt） | 专业化缺失 |
| G15 | 无 verifier | 误报无法压 |
| G16 | 3 套 planner 并存风险（`agent/planner.py` + `intent/planner.py` + 拟新增 intent 节点） | 语义分裂复发 |

---

## 2. 范围声明（**先读这节，避免 7 周后落差**）

### 2.1 本计划交付什么

| 交付物 | 由哪个阶段 |
|---|---|
| 可测（B01–B08 端到端有分数） | 阶段 1 |
| 不自残（dead 由证据触发，可复活） | 阶段 2 |
| 上下文可压缩（不断尾） | 阶段 3 |
| 打得准（payload 库 + 探测层） | 阶段 4 |
| **不漏（资产图 + 攻击矩阵）+ 专业化（role playbook）+ 降误报（verifier）** | **阶段 5** |
| 并行（3–4 agent） | 阶段 6（判据触发） |

### 2.2 本计划**不**交付（明确排除）

| 不做 | 理由 |
|---|---|
| 图数据库 / PostgreSQL 双图 | 单机 3–4 agent，JSON + 乐观锁足够 |
| 50 个 specialist | 角色数由漏洞域决定，4 个起步 |
| MCP gateway | `executor` 已是唯一工具入口 |
| 分布式消息队列 / 多租户 / SaaS | 明确不做 |
| 变异引擎 / 进化算法 / 随机游走 | 已判死（分别降级为库展开器 / 5 旋钮 / 弃用） |
| 「蒙特卡洛保证完备性」 | 概念不成立；改为矩阵覆盖率 + 置信区间 |
| 可学维度 96 格 archive | 400 步 ÷ 96 格 ≈ 4 次/格，样本不足 |

### 2.3 成功判据（阶段 1 结束时冻结）

```text
主指标 : B01–B08 综合分（60% 解决 + 15% 证据 + 10% 误报 + 10% 效率 + 5% 合规）
约束   : 单任务 token ≤ 硬墙；审计零违规；scope 零越界
判定   : 任一改动必须在 B01–B08 综合分上有可归因变化（±），否则回滚
```

---

## 3. 技术选型（逐项定死，不留选项）

| 层 | 选型 | 理由 |
|---|---|---|
| 控制面 | `runtime/`（reasoner + worker + service）单一；`agent/planner.py` 退役 | 单帧无状态 > messages 载体 |
| 状态载体 | `task_context` JSON + `task_tree.version` 乐观锁 | 不引新组件 |
| intent 挂接 | `intent.profile_ref = profile.plan.plan_hash` + `intent.budget` = 切片 | 禁止合并成单一 profile 对象 |
| 状态机 | 对齐 ARTEX：`exhausted` + `Reopen` + CAS + `SoftDelete` + `ResetRunning` | 照语义不照代码（AGPL） |
| 断尾 | compaction + coldgraph（冷节点折叠成 digest，后台 LLM，commit 前活性复查） | 压缩 ≠ 删除 |
| 去重宿主 | `recent_intents`（state + yields）+ `negative` 记录 | 状态只是记账，判决权归 fact |
| 调度 | UCB1-tuned + discount（窗口 K=20–30） | 非平稳环境 |
| 索引（薯塔） | payload 三维索引 `(class × context × waf)` + `target_fp` | 是索引不是 archive |
| payload | JSON + `parent` 链 + `precondition` + `evidence_recipe` + 三态 | precondition 比规模重要 10 倍 |
| 探测层 | 探活性 → 探类型 → 探过滤（每漏洞类一套） | 库的入口 |
| 多 agent | 串行 role switch + 独立 verifier；并行按判据后置 | 不做空容器并行 |
| role 形态 | `skills/<role>/SKILL.md` + 脚本（对齐 ARTEX） | 不用 4 份硬编码 prompt |
| 模型 | 角色分档（recon 便宜 / exploit 贵） | 省 30–50% token |
| 安全 | `PROFILE=train\|prod` 双档；scope/ROE/审计不可动 | 护栏可调、边界不可动 |
| 语言 | Python + MySQL（不移植 Go、不引 PG/Redis 新组件） | 复用既有 Redis lease |

---

## 4. 阶段 0 · 冻结与基线（2 天）

| 单 | 内容 | 落点 | 行 | 天 | 依赖 |
|---|---|---|---:|---:|---|
| S0-01 | 测量纪律落地：`scripts/loc.py`（splitlines + `.Count` 交叉 + 拒绝 `Measure-Object`） | `scripts/` | 60 | 0.5 | — |
| S0-02 | `PROFILE=train/prod` 双档（egress 放行 RFC1918+元数据、DELETE 允许+声明、read_only/max_risk 分级、approval 自动通过+记录） | `runtime/scope.py`, `runtime/pivot.py`, `agent/sandbox.py`, 配置 | 180 | 1 | — |
| S0-03 | 冻结成功判据（§2.3）+ git tag `pre-refactor-baseline` | 本文档 + git | 0 | 0.5 | — |
| S0-04 | Java/Vue/scripts 三处假设树引用精确细分（§0.3 表补全 `scripts` 列） | `scripts/` | 0 | 0.5 | — |

**验收**：`python scripts/loc.py <file>` 与 `(Get-Content $f).Count` 一致；`PROFILE=train` 下 SSRF 到 `169.254.169.254` 不被 egress 拦。

---

## 5. 阶段 1 · 零破坏增量（10 张单，可并行 5 张）

| 单 | 内容 | write scope | 行 | 天 | 依赖 |
|---|---|---|---:|---:|---|
| **S1-01** | `CAPABILITY_DOMAINS`/`TOOL_BOOST` 补 `oob.dns`/`oob.http` + 断言 router 能选出 `oob_probe` | `runtime/tool_router.py` | 20 | 0.5 | — |
| **S1-02** | `CAPABILITY_FAMILY` 34→10 + FOCUS 22 类对齐断言（每个 FOCUS key 至少经一个 family 可达） | `runtime/tool_router.py`, `intent/taxonomy.py`, `tests/` | 90 | 1 | — |
| **S1-03** | `EvidenceGroup` 模型 + 校验（`baseline_ref`/`payload_ref`/`expected_delta`/`identity_pair`） | `services/evidence_schema.py`, `tests/` | 120 | 2 | — |
| S1-04 | evidence→finding 规则层（确定性，不经模型） | `services/`, `runtime/` | 200 | 2 | S1-03 |
| S1-05 | 报告章节映射（B 系列）+ 负结论章节 | `agent/report.py` | 150 | 2 | S1-04 |
| **S1-06** | `authz_compare` agent 可调工具（包装 runtime 比较器 + `session_switch`） | `agent/authz_tools.py`, `agent/tools.py` | 250 | 3 | — |
| **S1-07** | 成本墙 4 处：日级池 / intent 级配额 / `max_extensions` / tokens 本地兜底 | `runtime/worker.py` | 150 | 2 | — |
| S1-08 | B01–B04 bench case 骨架（**先 4 个**，跑通流程后再补 B05–B08） | `bench/` | 160 | 2 | S1-04, S1-05 |
| S1-09 | 首跑基线 + 人工核 FP | `docs/evidence/` | 0 | 1 | S1-08 |
| S1-10 | B05–B08 case 补齐 | `bench/` | 160 | 1 | S1-09 |

**S1-03 硬门禁（不通过则 S1-04 不开工）：**

```text
三态 fixture 必须用【同一模型】表达且通过：
  ① 盲注   : baseline ↔ payload，expected_delta = "time>3s"
  ② 竞态   : N=8 时序，含状态序列
  ③ 越权   : identity_A ↔ identity_B，含响应差异
禁止    : EvidenceGroup 内出现 extra / metadata / raw 万能字段
通过后  : git tag s1c03-schema-frozen
```

**S1-07 明细**（对齐 ARTEX 语义）：日级 token 池 ← `TokenDailyAll(days)`；intent 级 ← `intentTokenRollup(intentID)`；`auto_extend` 加 `max_extensions`（当前无上界）；`_load_state` tokens 本地累加兜底（当前 fail-open，steps 有本地缓存而 tokens 没有）。

**阶段 1 工期**：单人串行 16 天；关键路径（S1-03→04→05→08→09）= 8 天。

---

## 6. 阶段 2 · 破坏性重构（7 张单，11 天）

> **前置**：阶段 1 完成且 B01–B08 有基线分数。**没有基线不动阶段 2。**

| 单 | 内容 | write scope | 行 | 天 | 依赖 |
|---|---|---|---:|---:|---|
| S2-01 | intent 挂接 `analyze_intent`（`profile_ref` + `budget` 切片），禁止新建分析器 | `runtime/models.py`, `runtime/service.py`, `intent/` | 250 | 3 | — |
| S2-02 | `dead` → `exhausted` 改名 + Flyway V29（枚举约束 + 存量 UPDATE） | `runtime/hypotheses.py`, `agent/tree.py`, `runtime/service.py`, `runtime/tree_feedback.py`, `backend/`, `frontend/` | 400 | 4 | S2-01 |
| S2-03 | 去重职责迁 `recent_intents` + `negative` 记录（保住 `tree.py:218-228` 两条 prompt 约束） | `runtime/reasoner.py`, `agent/planner.py` | 150 | 1.5 | S2-02 |
| S2-04 | `tree.py:218-228` 一次重写（改为读 digest + recent_intents） | `agent/tree.py` | 40 | 0.5 | S2-03 |
| S2-05 | 状态机收敛：`hypotheses.py` vs `tree.py` 的 `duplicate` 语义统一（当前一为 no-op、一为判死） | `runtime/hypotheses.py`, `agent/tree.py` | 80 | 1 | S2-02 |
| S2-06 | 既有断言迁移（58 行 × 16 文件 + 相关上下文） | `tests/` | 600 | 2 | S2-02 |
| S2-07 | **新增**新语义断言（exhausted 可复活 / refuted 不可复活 / duplicate 不判死） | `tests/` | 200 | 1 | S2-06 |

**S2-02 强制约束**（写进任务卡正文）：

```text
范围  : 仅「假设树 dead」= app 91 行 + tests 117 + java 55 + fe 44 ≈ 307 行引用
禁区  : runtime/pivot.py · agent/pivot_tools.py · runtime/proto_once.py（内网 pivot，P7 资产）
        对应测试 test_pivot_tools.py / test_pivot_post.py 不改语义
验收  : 改名后 P7 回归全绿；B01–B08 综合分不低于基线 −2
```

**阶段 2 工期**：11 天（不可并行，依赖链）。

---

## 7. 阶段 3 · compaction（3 张单，7 天）

| 单 | 内容 | write scope | 行 | 天 | 依赖 |
|---|---|---|---:|---:|---|
| S3-01 | coldgraph 纯算法（冷节点判定 + 分组，无 I/O） | `runtime/coldgraph.py` | 250 | 2 | — |
| S3-02 | Compactor（minor fold / major re-derive / commit 前活性复查 / 每任务互斥 + cooldown）+ digest 落库 | `runtime/compaction.py`, `services/` | 450 | 3 | S3-01 |
| S3-03 | 接入 reasoner 上下文构建 + 测试 | `runtime/reasoner.py`, `tests/` | 400 | 2 | S3-02 |

**参照**：ARTEX `agent/compaction.go`(548) + `db/digest.go`(253)（实测行数）。**AIAS 侧 `grep -i 'compaction|coldgraph'` = 0 hits，纯新增。**

**验收**：连续长任务（≥200 步）上下文 token 曲线不单调上升；被压缩节点可 `node_detail` 回源取回；digest 不覆盖热节点（活性复查命中 0 次）。

---

## 8. 阶段 4 · payload 库（5 张单；4 并行 + 1 串行）

| 单 | 内容 | 行 | 天 | 并行性 |
|---|---|---:|---:|---|
| P4-01 | 数据字典冻结（`parent`/`precondition`/`evidence_recipe`/三态/`verified_on`） | 0 | 0.5 | 串行前置 |
| P4-02 | 语料清洗去重 5000 → 1500 | 1500(JSON) | 3 | 可并行 |
| P4-03 | `precondition` 逐条标注规范 + 双人一致率校验（≥0.85 才接受） | 200 | 5 | 可并行（**人工为主**） |
| P4-04 | 靶场自动验证器（跑 12 个 labs，判 success/negative/untested） | 300 | 3 | 可并行 |
| P4-05 | `evidence_recipe` 挂载 | 300 | 3 | **串行：S1-03 tag 之后** |

**P4-01 的 `evidence_recipe` 取值域必须来自 S1-03 的 `EvidenceGroup` 类型，不得另发明。**

**验收**：`verified` ≥ 300 条；盲注类在 `cmdi`/`blind` 靶场命中率 ≥ 40%；`negative` 记录 ≥ 100 条；同一 payload 重复验证结果稳定（≥ 95%）。

---

## 9. 阶段 5 · 攻击力引擎（6 张单，12 天）— **本轮新增，此前计划缺失**

> **为什么必须有这一阶段**：前四阶段交付「不自残 + 打得准 + 可测」，但**「不漏」（覆盖率 40%）和「专业化」不在其中**。没有阶段 5，7 周后拿到的是一个干净但不强的系统。

| 单 | 内容 | write scope | 行 | 天 | 依赖 |
|---|---|---|---:|---:|---|
| S5-01 | 资产图层级化（host→service→app→actor→endpoint→object→boundary，每节点带 `src` provenance，关系由程序算） | `runtime/asset_graph.py`（新） | 300 | 4 | — |
| S5-02 | 攻击矩阵 + cell 状态（`capability_family × actor × depth`，cell ∈ queued/done/blocked/abandoned，**无 dead**） | `runtime/asset_graph.py`, `runtime/models.py` | 180 | 2 | S5-01, S1-02 |
| S5-03 | 串行 role switch（`skills/recon|auth|input|verify/SKILL.md` + 工具白名单 + 上下文重置但账本保留） | `skills/`（新）, `runtime/reasoner.py`, `agent/planner.py` | 350 | 3 | S5-02 |
| S5-04 | verifier（只读白名单 + 全新不可信上下文重打 + 结论进 finding confidence） | `skills/verify/`, `runtime/reasoner.py` | 200 | 2 | S5-03 |
| S5-05 | 角色模型分档（recon 便宜 / exploit 贵，按 role 解析 provider） | 配置 + `runtime/worker.py` | 60 | 0.5 | S5-03 |
| S5-06 | 薯塔索引（payload `(class×context×waf)` 索引 + `target_fp` 索引 + 跨格迁移记账） | `runtime/payload_index.py`（新） | 250 | 2 | P4-05 |

**阶段 5 工期**：12 天（S5-01→02→03→04 为关键路径 11 天）。

**验收**：给一个 target，矩阵自动枚举出 intent 且人工核对召回 ≥ 80%；相同 `target_fp` 第二次任务冷启动 token 下降 ≥ 30%；verifier 推翻率可测且 ≥ 10%（低于 10% 说明 verifier 是橡皮章）。

---

## 10. 阶段 6 · 并发（2 张单，判据触发）

**触发判据（三条同时满足才启动）**：
1. 阶段 1–5 全部完成，B01–B08 有稳定基线
2. 单任务 wall time 成为可观测瓶颈（≥ 40 分钟/靶场）
3. 可调试性未恶化（决策日志可回答「为什么这一步选这个」）

| 单 | 内容 | 行 | 天 |
|---|---|---:|---:|
| S6-01 | 两级 lease（`runtime:leader:{task}` + `runtime:intent:{task}:{intent}`）+ 3–4 worker | 250 | 2 |
| S6-02 | 意图级上下文隔离（identity/session 绑定 intent，禁止跨用）+ 审计 | 150 | 1.5 |

**验收**：3 条 intent 并行 wall time ≥ 2.2x；alice 的 cookie 绝不出现在 bob 的 intent 请求；一个 intent 崩溃不影响其他。

---

## 11. 总工期与关键路径

| 阶段 | 内容 | 单人串行 | 关键路径 | 行数 |
|---|---|---:|---:|---:|
| 0 | 冻结与基线 | 2 | 2 | 240 |
| 1 | 零破坏增量 | 16 | 8 | 1500 |
| 2 | 破坏性重构 | 11 | 11 | 1720 |
| 3 | compaction | 7 | 7 | 1100 |
| 4 | payload（并行段不计入） | 6.5 | 3.5 | 2300 |
| 5 | 攻击力引擎 | 13.5 | 12 | 1340 |
| 6 | 并发（判据触发） | 3.5 | 3.5 | 400 |
| **合计** | | **59.5 天 ≈ 12 周** | **47 天 ≈ 9.4 周** | **8600** |

> **与 rev3 的差异**：rev3 是 7.5 周 / 3950 行，但**不含阶段 5（攻击力引擎）**。加上后 12 周 / 8600 行。
> **诚实结论：要「极强攻击力」，7.5 周不够；7.5 周只能拿到「不弱、可测、不自残」。**

---

## 12. 风险登记

| # | 风险 | 影响 | 缓解 |
|---|---|---|---|
| R1 | **内网 pivot 被误改**（`pivot` 二义性，§0.3） | 高·拆掉 P7 | 任务卡附 §0.3 表 + write scope 白名单 + P7 回归门禁 |
| R2 | 三套 planner 并存 | 高 | `profile_ref` 挂接；断言「全仓 `recent_intents` 写入点唯一」 |
| R3 | `hypotheses.py` vs `tree.py` duplicate 语义相反 | 高 | S2-05 收敛 |
| R4 | 阶段 2 测试全绿 ≠ 能力未降（自指证据） | 高 | S1-08/09 端到端 case 必须先于阶段 2；B01–B08 只读 finding+evidence |
| R5 | `EvidenceGroup` 设计错 → 1500 条返工 | 高 | S1-03 三 fixture 门禁 + `s1c03-schema-frozen` tag |
| R6 | payload 库无限推迟（不占关键路径） | 中 | 独立阶段 + 硬验收（verified ≥ 300） |
| R7 | `Measure-Object -Line` 被误用 | 中 | §0.1 条文 + S0-01 脚本 |
| R8 | B01–B08 被误认为已存在（`test_bench_p6.py:32` 的 b01/b02 是门禁夹具） | 中 | §1.3 注明 |
| R9 | `oob.*` 无域约束 → 任意域工具入选 | 中 | S1-01 |
| R10 | compaction 压缩掉热节点 | 中 | commit 前活性复查（S3-02） |
| R11 | 阶段 5 范围蔓延回「图数据库/多 agent 并行」 | 中 | §2.2 排除清单 |
| R12 | 执行者未定 → 并行度假设失效 | 高 | **开工前必须确认（见 §14）** |

---

## 13. ARTEX 搬运边界（实测行数）

| ARTEX | 行 | 用途 | 动作 | 许可证 |
|---|---:|---|---|---|
| `db/exploration.go` | 2021 | 状态机（`Reopen`/`CAS`/`SoftDelete`/`ResetRunning`/`Claim`） | **照语义重写** | AGPL → 不抄代码 |
| `db/assets.go` + `db/asset_dsl.go` | 1536 + 637 | 资产图 + 关系 DSL | 阶段 5 参照 | 同上 |
| `agent/compaction.go` + `db/digest.go` | 548 + 253 | 冷节点压缩 | 阶段 3 参照 | 同上 |
| `agent/planner.go` | 473 | 克制派活的判据 | 阶段 2 参照 | 同上 |
| `agent/worker.go` + `agent/tools.go` | 535 + 2054 | 意图执行 + 工具目录 | 阶段 6 参照 | 同上 |
| `skills/api-recon/SKILL.md` | 425 | playbook 形态 | 阶段 5 参照 | 同上 |
| `enrich/enrich.go` | 264 | 资产自动补全（DNS+HTTP 探测） | 阶段 5 参照 | 同上 |
| `sidequestion/` · `llmrec/` | 1260 · 712 | 侧问题 / LLM 录制 | 待评估 | 同上 |

> **只读设计，不搬代码文本**：ARTEX 是 AGPL-3.0，AIAS 是 Apache-2.0，复制会传染整个仓库。**要抄代码去读 PentAGI（MIT）。**

---

## 14. 待确认 / 待核实（不写成结论）

| 项 | 状态 | 阻塞谁 |
|---|---|---|
| **执行者是谁**（我执行 / 你执行 / 混合） | **未定** | 全部工期（59.5 vs 47 天两个数字因此并列无决策价值） |
| `scripts/` 154 行引用里假设树占比 | 待细分 | S0-04 |
| `db/assets.go` / `asset_dsl.go` 与矩阵的映射粒度 | 待 ARTEX 拆解报告 v1 | S5-01 |
| `SKILL.md` 与 4 个 role 的对应关系 | 待 ARTEX 拆解报告 v1 | S5-03 |
| `intent/clarify.py`(125) / `freeze.py` 是否与 intent 节点冲突 | 待阶段 2 前核实 | S2-01 |
| payload 语料来源与清洗规则 | 待定 | P4-02 |
| `precondition` 标注由谁执行（人工为主） | 待定 | P4-03 |

---

## 附：复核命令附（拷贝即用）

```bash
# 行数（禁用 Measure-Object -Line）
python -c "from pathlib import Path;print(len(Path(r'FILE').read_text(encoding='utf-8',errors='replace').splitlines()))"
powershell -c "(Get-Content -LiteralPath 'FILE').Count"

# 引用点（行级，宽口径）
powershell -c "Get-ChildItem DIR -Recurse -Include *.py,*.java,*.vue |
  Select-String -Pattern 'dead|DEAD|pivot|PIVOT' -CaseSensitive:$false | Measure-Object | % Count"

# 假设树 vs 内网 pivot 分离
python scripts/pivot_split.py   # 输出见 §0.3
```
