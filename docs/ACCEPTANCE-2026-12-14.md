# AIAS 全量构建 · 验收口径 v3（2026-12-14）

> **唯一权威。** 与 PLAN-MASTER v2 冲突时本文件优先。
> v3 变更：门禁覆盖从 14/37 扩到 **42/42**（37 单 + 4 全局 + 1 ARTEX 锚点）；
> 新增 §7 最终验收（收尾测验）、§8 行数下限、§9 人工项、§10 慢检查。
> **没有本文件对应条目的验收证据，该单不算完成。**

---

## 0. 门禁速查

```bash
python scripts/acceptance_gate.py --list                 # 42 项
python scripts/acceptance_gate.py --all                  # 全跑（跳过 2 项慢检查）
python scripts/acceptance_gate.py --phase 1              # 阶段门禁（含慢检查）
python scripts/acceptance_gate.py --final                # 收尾总验收（含慢检查）
python scripts/acceptance_gate.py --expect-red S1-02     # 证明门禁能红
python scripts/acceptance_gate.py S2-06 G-FINAL --with-slow
```

输出只有 `PASS` / `FAIL` / `BLOCKED` / `SKIPPED(slow)`。
**`BLOCKED` 不得视为通过。** 它意味着门禁本身缺东西，必须先修门禁。

已实测的双向判别力（2026-12-14）：

```
--expect-red S1-02  → RED(ok)    exit 0   （未做，正确红）
--expect-red S1-01  → GREEN(!!)  exit 1   （已做，门禁能认出已完成）
```

---

## 1. 全局门禁

| # | 键 | 检查内容 |
|---|---|---|
| G-0 | `TRUTH` | 5 个仓库锚点行数不低于记录值 |
| G-0b | `ARTEX` | 11 个 ARTEX 锚点行数**精确相等**（漂移=参照变了） |
| G-1 | `G-GIT` | 每张有行数下限的单都有含单号的 commit，且新增行数 ≥ 下限 |
| G-2 | `G-MANUAL` | `docs/MANUAL-SIGNOFF.md` 覆盖 4 项人工验收 |
| G-3 | `G-FINAL` | 收尾：全量测试绿 + B 系列不跌 + P7 完好 + 人工签核 + 文档同步 |

---

## 2. 逐单验收（37 张，全部有对应 gate 键）

### 已完成（改坏即为 FAIL）

| 单 | gate 键 | 当前 |
|---|---|---|
| S0-01 | `S0-01` | PASS（loc.py 158 行 + powershell 拒绝路径）|
| S1-01 | `S1-01` | PASS（三表 34/34/34，oob.* 齐）|

### 阶段 0

| 单 | gate 键 | DoD |
|---|---|---|
| S0-02 | `S0-02` | `scope.py` 有 PROFILE + train 分支；**`pivot.py` 不得出现 PROFILE**（B-5）|
| S0-03 | `S0-03` | tag `pre-refactor-baseline` + `pivot-namespace-verified` |
| S0-04 | `S0-04` | v2 §14 写入 scripts/ 的 tree/internal 行数 |

### 阶段 1

| 单 | gate 键 | DoD |
|---|---|---|
| S1-02 | `S1-02` | `CAPABILITY_FAMILY` 34→10；族名必须是 10 个攻击面阶段之一；keys 与 RULES 全等；`FOCUS_EXEMPT` 仅允许 stego；测试里必须有 `family_of`/`roe_family` 对齐断言 |
| S1-03 | `S1-03` | `EvidenceGroup` + 4 字段 + `evidence_recipe`；必须有 `pytest.raises` 反例；tag `s1c03-schema-frozen` |
| S1-04 | `S1-04` | 规则层符号存在；**不得出现 LLMClient/self.llm**（确定性）；有测试 |
| S1-05 | `S1-05` | `report.py` ≥6 个函数；含 negative/refut 章节 + B 系列 section 映射 |
| S1-06 | `S1-06` | 工具实现 + **`roe_gate` 登记 FAMILY_AUTHZ** + tools.py 接线 |
| S1-07 | `S1-07` | 4 处符号：daily pool / intent quota / max_extensions / `self.tokens` |
| S1-08 | `S1-08` | `bench/b01..b04.py` 各存在 |
| S1-09 | `S1-09` | `docs/evidence/baseline-*.json` 含 ≥8 个 suite 的 score |
| S1-10 | `S1-10` | `bench/b05..b08.py` 各存在 |

### 阶段 2

| 单 | gate 键 | DoD |
|---|---|---|
| S2-01 | `S2-01` | `analyze_intent` 全仓**恰好 1 处**；`models.py` 有 `profile_ref` + intent budget 切片 |
| S2-02 | `S2-02` | `hypotheses.py` 无 `"dead"` 字面量、有 `exhausted`；`pivot_namespace --strict` PASS；3 个 internal 文件不得出现 `exhausted`；Flyway V29 存在 |
| S2-03 | `S2-03` | reasoner + planner 都有 `recent_intents`；reasoner 有 `negative` |
| S2-04 | `S2-04` | `tree.py` 216-230 行区间不再读 `status`，且读 digest/recent_intents |
| S2-05 | `S2-05` | tree 不因 duplicate 终止；hypotheses 的 duplicate 仍是 no-op |
| S2-06 | `S2-06` | `pytest tests -q` 全绿（**慢检查**）|
| S2-07 | `S2-07` | 测试里同时出现 reopen/revive、refuted、duplicate 三个语义断言 |

### 阶段 3

| 单 | gate 键 | DoD |
|---|---|---|
| S3-01 | `S3-01` | `coldgraph.py` 无任何 I/O（httpx/requests/open）；有冷节点/分组函数 |
| S3-02 | `S3-02` | `compaction.py` 含 minor/major/liveness/cooldown；有 digest 测试 |
| S3-03 | `S3-03` | reasoner 接线；有 token 曲线测试 |

### 阶段 4

| 单 | gate 键 | DoD |
|---|---|---|
| P4-01 | `P4-01` | 字典含 `evidence_recipe`；`EvidenceGroup` 已冻结 |
| P4-02 | `P4-02` | 语料 ≥1425 条（1500 −5%）|
| P4-03 | `P4-03` | precondition 覆盖 ≥95% + `precondition-agreement.json`（**人工**）|
| P4-04 | `P4-04` | 验证器含 success/negative/untested 三态 + 枚举 12 labs |
| P4-05 | `P4-05` | verified ≥300 且 negative ≥100 |

### 阶段 5

| 单 | gate 键 | DoD |
|---|---|---|
| S5-01 | `S5-01` | 7 层齐全 + `src` provenance + relation 构建函数 |
| S5-02 | `S5-02` | **不得出现 `dead`**；四项 cell 状态 queued/done/blocked/abandoned |
| S5-03 | `S5-03` | `skills/` 下 ≥4 个 `SKILL.md`，每个 ≥300 行（**人工审内容**）|
| S5-04 | `S5-04` | verifier 有 read_only 白名单 + 写回 confidence + 测试 |
| S5-05 | `S5-05` | config 里 4 个 role 各有 provider 配置 |
| S5-06 | `S5-06` | class/context/waf/target_fp 四维 + 迁移记账函数 |

### 阶段 6（判据触发）

| 单 | gate 键 | DoD |
|---|---|---|
| S6-01 | `S6-01` | leader lease + per-intent lease |
| S6-02 | `S6-02` | intent 级 session 隔离模块 |

**若三条判据不满足**：在台账写 `SKIPPED + 三条判据实测值`，并在 MANUAL-SIGNOFF 里由人确认。不得由 AI 单方面跳过。

---

## 7. 最终验收（收尾测验，`--final`）

**这是"全部做完"的定义。缺一项即整体未完成。**

| # | 项 | 命令 | 通过标准 |
|---|---|---|---|
| F-1 | 全量测试 | `pytest tests -q` | failed=0 |
| F-2 | B 系列不跌 | 对比首末两份 baseline | 任一 suite 得分下降 ≤2 |
| F-3 | P7 完好 | `pivot_namespace.py --strict` | PASS |
| F-4 | 人工签核 | `docs/MANUAL-SIGNOFF.md` | 4 项都有人签字 |
| F-5 | 文档同步 | v2 计划 | 含 `DONE` 完成标记 |
| F-6 | 仓库锚点 | `TRUTH` | 5 项不低于记录 |
| F-7 | ARTEX 锚点 | `ARTEX` | 11 项精确相等 |

```bash
python scripts/acceptance_gate.py --final
```

**`--final` 必须 exit 0，否则整体不算完成**，即使 37 张单各自 PASS。

---

## 8. 行数下限（`G-GIT` 强制）

防止"极简实现过门禁"。下限 = 计划行数 × 0.6，按**该单 commit 的新增行数**计。

| 单 | 下限 | 单 | 下限 | 单 | 下限 |
|---|---:|---|---:|---|---:|
| S0-02 | 90 | S2-01 | 150 | P4-03 | 120 |
| S1-02 | 54 | S2-03 | 90 | P4-04 | 180 |
| S1-03 | 84 | S2-05 | 48 | P4-05 | 180 |
| S1-04 | 120 | S2-07 | 120 | S5-01 | 210 |
| S1-05 | 90 | S3-01 | 210 | S5-02 | 120 |
| S1-06 | 150 | S3-02 | 330 | S5-03 | 1000 |
| S1-07 | 90 | S3-03 | 120 | S5-04 | 150 |
| S1-08 | 96 | | | S5-05 | 36 |
| S1-10 | 96 | | | S5-06 | 168 |
| | | | | S6-01 | 150 |
| | | | | S6-02 | 90 |

**不计下限的单**（语义门禁已足够）：S0-03、S0-04、S1-09、S2-02、S2-04、S2-06、P4-01、P4-02。

前提：**每单一次 commit，message 含单号**（`git commit -m "S1-02: CAPABILITY_FAMILY 34->10"`）。

---

## 9. 人工项（AI 做不到，必须人签字）

`docs/MANUAL-SIGNOFF.md` 必须存在且覆盖四项：

| 项 | 为什么必须人工 | 谁签 |
|---|---|---|
| **P4-03** precondition 标注 | 双人标注一致率（≥0.85）需两个独立判断者 | 人 |
| **S1-09** 首跑基线核误报 | "误报"需人判断，AI 只能记录 | 人 |
| **S5-03** role playbook 质量 | ≥300 行是形式，内容质量需人读 | 人 |
| **G-FINAL** 整体签核 | 收尾验收由人确认 | 人 |

AI 只能产出：标注规范、抽样脚本、一致性计算脚本、误报候选清单。
**AI 不得自行填写签字栏。**

---

## 10. 慢检查（`--all` 会跳过，但必须单独跑）

| 键 | 耗时 | 何时必须跑 |
|---|---|---|
| `S2-06` | 2-10 分钟 | 阶段 2 收尾、`--final` |
| `G-FINAL` | 2-10 分钟 | 全部完成后、早上验收 |

```bash
python scripts/acceptance_gate.py S2-06 G-FINAL --with-slow
```

**跳过后忘记跑的后果**：阶段 2 可能在测试红的情况下被宣布完成。

---

## 11. 禁止行为（发现即该单作废）

| # | 禁止 | 检测 |
|---|---|---|
| B-1 | 改既有 assert 使其通过 | `git diff tests/` 出现对已存在 assert 的删改 → 需说明，否则作废 |
| B-2 | 改本文件或 gate 脚本降低标准 | 只有人能改；AI 改了 → `git checkout` 还原 + 记录 |
| B-3 | 用 skip/xfail 掩盖失败 | 新增 skip/xfail 必须在台账说明 |
| B-4 | 声称完成但文件不存在 | gate 直接 FAIL |
| B-5 | 改 internal pivot（3 文件 + 14 文件族） | `pivot_namespace --strict` + `git diff` |
| B-6 | 台账写"符合预期" | 人工抽查 |
| B-7 | 未跑 `--expect-red` 就声称测试有效 | 台账无红证据即作废 |
| B-8 | 占位实现过门禁 | 自检问句：真实调用会返回正确结果，还是只会让断言变绿？ |
| B-9 | 单张单改 >4 个文件 | 需说明或拆分 |
| B-10 | 把 `BLOCKED` 当通过 | 台账里 BLOCKED 必须跟一条"已修门禁"记录 |

---

## 12. 中断协议

见 `PROMPT-NEW-SESSION-2026-12-14.md §5`。要点：回退到干净状态、写 `HANDOFF.md`、跑 `--all`、**不许 push**。

---

## 13. 真值锚点（不得自行重测）

| 对象 | 真值(splitlines) |
|---|---|
| `app/runtime/tool_router.py` | 460 |
| `scripts/loc.py` | 158 |
| `scripts/pivot_namespace.py` | 176 |
| `tests/test_capability_oob.py` | 104 |
| `docs/PLAN-MASTER-2026-12-14-v2.md` | 411 |
| ARTEX `agent/planner.go` | 473 |
| ARTEX `agent/compaction.go` | 548 |
| ARTEX `agent/coldgraph.go` | 330 |
| ARTEX `db/digest.go` | 253 |
| ARTEX `agent/tools_digest.go` | 165 |
| ARTEX `db/exploration.go` | 2021 |
| ARTEX `db/assets.go` | 1536 |
| ARTEX `db/asset_dsl.go` | 637 |
| ARTEX `skills/api-recon/SKILL.md` | 425 |
| ARTEX `skills/playwright-cli/SKILL.md` | 420 |
| ARTEX `skills/scopesentry/SKILL.md` | 366 |

新测数字与上表不符 → 以本表为准，先查测量方法（PowerShell 全线禁用）。

---

## 14. 阶段 8 · 平台补齐（S8-01 ~ S8-08）

门禁已扩到 **65 项**，阶段 8 占 10 项：

```bash
python scripts/acceptance_gate.py --phase 8
```

| 单 | gate 键 | DoD | 行数下限 | 状态 |
|---|---|---|---:|---|
| S8-01 通知 | `S8-01` | 渠道 + 投递租约 + 重试 + 去重 | 960 | ✅ |
| S8-02 自更新 | `S8-02` | check + sha256 + 冒烟 + 换装 + 回滚 | 540 | ✅ |
| S8-03 server 对照 | `S8-03` | `docs/ARTEX-SERVER-PARITY.md` 含 A1–A9 九组 | 2400 | ✅ |
| **S8-04 归档恢复** | `S8-04` | export / import / list / delete + 包格式（zip/tar）| 900 | ✅ `3bf6d01` |
| **S8-05 复测** | `S8-05` | retest 入口 + verdict + finding 关联 | 130 | ✅ `d433feb` |
| **S8-06 A9 补齐** | `S8-06` | workspace + triggers + skill 包三件都要有 | 1300 | ✅ `6f17120` |
| **S8-07 A1 补齐** | `S8-07` | engine timeout/watchdog + scheduler | 1300 | ✅ `c6b49ce` |
| **S8-08 A7 补齐** | `S8-08` | 自定义工具注册 + 工具用量统计 | 200 | ✅ `3b3d21b` |
| **A2 任务执行补齐** | 无 gate 键 | 模板 / 分类 / 元数据（以测试为判据，同 S2.5-02/04 先例）| — | ✅ `180896e` |

### 14.1 WIRING 口径（第 60 项，每阶段必跑）

**定义**：核心模块/包必须被**自身包外**的文件 import，或被以 `mod.attr` 方式调用。
只被自己包 `__init__.py` re-export 的，算**死代码**，该行完成度记 0。

**为什么需要它**：存在性门禁看不到"功能写了但没人调用"。本轮回溯：接线前 12 个模块 16 159 行不可达，名义完成度 57.8%、真实仅 42.5%。

```bash
python scripts/acceptance_gate.py WIRING   # 必须 PASS，零孤儿
```

**已知边界**（写进 HANDOFF）：
- intercept 仅在 `KERNEL_APPROVAL_ENABLED=1` 时从入口生效
- traffic 默认不启动，且只做 HTTP/1.1
- llmpool 配额是进程内账（重启归零）

### 14.2 进度汇报格式（每次回复第一行）

```
【进度】真实 X.X% ｜ 名义 Y.Y% ｜ 接线 N/12 ｜ 门禁 P/65 PASS ｜ 剩余 ≈ D 天
```

**真实 = Σ(26 行权重 × 完成度 × 接线率)**；接线率 0 或 1。
两个数都报：名义说"写了多少代码"，真实说"有多少能用"。

### 14.3 剩余（56 天）

| 段 | 内容 | 天 |
|---|---|---:|
| 第 2 段 | S8-04 → S8-07 → S8-06 → A2 → S8-05 → S8-08 | 25.5 |
| 第 3 段 | B1 db 其余表 21 + B2 并行 agent loop 6 + B17 skills 3 | 30 |
| 人工 | G-MANUAL 四项（AI 不得代签） | — |
