# 高吞吐执行规范 · AIAS 全量构建（2026-12-14）

> **本文件替换 `PROMPT-NEW-SESSION-2026-12-14.md` 的执行策略部分。**
> 验收口径仍以 `ACCEPTANCE-2026-12-14.md` 为唯一权威，门禁仍是 `scripts/acceptance_gate.py`（42 项）。
> 目标：**一个会话内推进全部 35 张单**，不是"做几张算几张"。

---

## 0. 三条压倒一切的指令

```text
1. 波次内能并行的单，用 subagent 同时做。不要串行。
2. 每张单读文件用 grep/targeted read，不要整文件读入上下文。
3. 验证按【波次】跑一次，不是每单跑一次。每单只跑它自己的 gate 键。
```

上一版 prompt 做不完，是因为它让主会话串行读 35 次大文件、跑 35 次 pytest。
**这两件事都可以省掉 90%。**

---

## 1. 开工（3 步，5 分钟）

```bash
cd D:\projects\AIAS
python scripts/acceptance_gate.py --all          # 确认基线：4 PASS / 36 FAIL / 2 SKIPPED
git status --short                               # 先把未提交的 13 个文件提交成 baseline
```

```bash
git add ai-platform/app/runtime/tool_router.py ai-platform/tests/test_capability_oob.py \
        scripts/loc.py scripts/pivot_namespace.py scripts/pivot_split.py scripts/acceptance_gate.py \
        docs/PLAN-MASTER-2026-12-14.md docs/PLAN-MASTER-2026-12-14-v2.md \
        docs/PLAN-REVISED-2026-12-14.md docs/ACCEPTANCE-2026-12-14.md \
        docs/PROMPT-NEW-SESSION-2026-12-14.md docs/BUILD-LEDGER.md docs/MANUAL-SIGNOFF.md
git commit -m "baseline: S0-01 + S1-01 + build infrastructure (gate v3)"
```

然后读 `docs/PLAN-MASTER-2026-12-14-v2.md` 的 §4-§10（任务表），**只读这 7 节，不要读全文**。

---

## 2. 波次与并行度（关键）

### 波次 A · 6 张，**全部并行**（5 个 subagent + 主会话 1 张）

| 单 | write scope（互不相交）| 行数下限 | 并行 |
|---|---|---:|---|
| S0-02 | `runtime/scope.py` | 90 | subagent-1 |
| S0-04 | `docs/PLAN-MASTER-2026-12-14-v2.md` §14 | 0 | 主会话（顺手） |
| S1-02 | `runtime/tool_router.py` + `intent/taxonomy.py` + `tests/test_capability_family.py` | 54 | subagent-2 |
| S1-03 | `services/evidence_schema.py` + `tests/test_evidence_group.py` | 84 | subagent-3 |
| S1-06 | `agent/authz_tools.py` + `agent/tools.py` + `app/engagement/roe_gate.py` + `tests/test_authz_compare_tool.py` | 150 | subagent-4 |
| S1-07 | `runtime/worker.py` + `tests/test_cost_wall.py` | 90 | subagent-5 |

**冲突规则（必须遵守）**：

```text
- tests/ 下每个单建自己的测试文件，禁止两个单改同一个测试文件
- 禁止改 tests/conftest.py（并行会撞）
- 唯一共享文件是 runtime/tool_router.py：只归 S1-02，其他单不得碰
- app/engagement/roe_gate.py 只归 S1-06
```

**主会话职责**：派发 5 个 subagent，同时自己做 S0-04（改一行文档），然后等。

### 波次 B · 6 张，**串行为主**（依赖链）

| 序 | 单 | 依赖 | 说明 |
|---|---|---|---|
| 1 | S1-04 | S1-03 | evidence→finding 规则层 |
| 2 | S1-05 | S1-04 | 报告章节 |
| 3 | S1-08 | S1-04,05 | B01–B04 case（**8 个文件同一模板，一次写完**）|
| 4 | S1-09 | S1-08 | 首跑基线（人工核 FP 留 MANUAL）|
| 5 | S1-10 | S1-09 | B05–B08 case（同模板复制）|
| 6 | S0-03 | 全部 | 打两个 tag |

**可并行的一对**：S1-04 完成后，S1-05 与 S1-10 的骨架可同时派（不同文件）。
**S1-08 和 S1-10 用同一个模板**：写一份 `bench/_case_template.md` 然后 8 次复制改判据，不要从零写 8 次。

### 波次 C · 7 张，**2 并行 + 5 串行**

```text
并行： S2-01（intent 挂接）  ∥  S2-02（dead 改名，读 pivot_namespace 的 tree 清单）
串行： S2-02 → S2-05 → S2-03 → S2-04 → S2-06 → S2-07
```

**S2-02 是唯一高危单**：只改 `pivot_namespace.py --strict` 判为 `tree` 的 18 个文件；
internal 的 14 个文件零改动。改完立刻跑 `--strict`，红了立刻回退。

**S2-02 用脚本做，不要手改**：

```bash
python scripts/pivot_namespace.py --strict          # 先拿到 tree 清单
# 写一个 one-off 脚本按清单做 rename，然后
python scripts/pivot_namespace.py --strict          # 必须仍 PASS
```

### 波次 D · 阶段 3（3 张，串行）

S3-01 → S3-02 → S3-03。compaction 是纯新增，无冲突，但 S3-02 依赖 S3-01 的算法。

### 波次 E · 阶段 4（5 张，**3 并行**）

```text
前置串行： P4-01（字典冻结，0.5 天，只写文档）
三路并行： P4-02（语料清洗） ∥ P4-03（precondition 标注工具） ∥ P4-04（labs 验证器）
串行收尾： P4-05（evidence_recipe 挂载，必须等 S1-03 tag）
```

**P4-03 只做工具和规范**，人工标注留 `MANUAL-SIGNOFF`。
**P4-02 的 1500 条**：先生成骨架 JSON（1500 个空壳），再分批填充；不要试图一次写 1500 条到上下文里。

### 波次 F · 阶段 5（6 张，**2 并行 + 4 串行**）

```text
并行： S5-01（资产图）  ∥  S5-06（薯塔索引，依赖 P4-05）
串行： S5-01 → S5-02（矩阵）→ S5-03（role playbook）→ S5-04（verifier）
穿插： S5-05（模型分档，60 行，随时可做）
```

**S5-03 的 1420 行 markdown**：4 个 role 各写一份，用同一结构模板，**不要互相引用**。
每份 ≥300 行是硬门禁，不够就补实例而不是凑字数。

### 波次 G · 阶段 6（2 张，默认 SKIP）

判据不满足 → 台账写 `SKIPPED + 三判据实测值` + `MANUAL-SIGNOFF` 加一行 `S6-DECISION`。

---

## 3. subagent 派发格式（必须自包含）

每个 subagent 看不到你的对话历史。**brief 必须自带全部信息**，格式：

```text
任务：执行 S1-03（EvidenceGroup + evidence_recipe 字段定义）
工作目录：D:\projects\AIAS

必读（只读这些，不要读其他）：
  - docs/ACCEPTANCE-2026-12-14.md 的 "S1-03" 那一行
  - ai-platform/services/evidence_schema.py（322 行，全文读，因为要改它）

交付物：
  1. EvidenceGroup 模型：baseline_ref / payload_ref / expected_delta / identity_pair
  2. evidence_recipe 字段定义（取值域来自 EvidenceGroup）
  3. tests/test_evidence_group.py，其中必须有一条 pytest.raises 反例

约束：
  - 只改 ai-platform/services/evidence_schema.py 和新建 tests/test_evidence_group.py
  - 不得改其他文件；不得改 gate 或 ACCEPTANCE
  - 禁止 extra/metadata/raw 万能字段（ACCEPTANCE B-8）

验收（你必须自己跑到 PASS）：
  cd D:\projects\AIAS
  python scripts/acceptance_gate.py S1-03        → 必须 PASS
  python -m pytest ai-platform/tests/test_evidence_group.py -q   → failed=0

完成后回报（只报这些，不要贴代码）：
  - 改动文件 + 新增行数
  - gate 输出原文
  - pytest 结果
  - 一句话：这实现真实调用会返回正确结果，还是只会让断言变绿
```

**主会话收到回报后**：贴进台账 + `git commit -m "S1-03: ..."`。

---

## 4. 上下文节省规则（这决定能不能做完）

| 不要 | 要 |
|---|---|
| 整文件读 `executor.py`(1806) / `service.py`(1324) | `grep -n "目标符号" file`，只读命中行 ±10 |
| 每单跑 `pytest tests`（1819 个） | 只跑该单的测试文件 |
| 每单跑 `gate --all` | 只跑该单的 gate 键 |
| 把 subagent 的中间过程读进主上下文 | 只收它回报的 4 行 |
| 重复贴同一份文件内容 | 报行数，引用路径 |
| 从零写 8 个 bench case | 写 1 个模板 + 复制改判据 |
| 手改 18 个文件的 rename | 写一次性脚本，跑完删掉 |

**验证节奏**：

```text
每完成一张单：gate <该单>  + 该单的 pytest 文件         （秒级）
每完成一个波次：pytest tests -q  +  gate --phase <N>     （分钟级，跑一次）
全部完成：gate --final --with-slow                       （收尾，跑一次）
```

---

## 5. 开工顺序（一张表，照着做）

```text
[ ] 0. cd + 基线 + commit 现有 13 文件
[ ] A. 并行 5 subagent（S0-02 / S1-02 / S1-03 / S1-06 / S1-07）+ 主会话做 S0-04
[ ] A'. 收齐 5 份回报 → 逐个 gate 键验证 → 逐个 commit → 台账
[ ] A''. gate --phase 0 && gate --phase 1 的前 6 项 → 必须全 PASS
[ ] B. S1-04 → S1-05 → S1-08(模板+4) → S1-09 → S1-10(复制4) → S0-03 打 tag
[ ] B'. pytest tests -q（第一次全量）→ gate --phase 1 全绿
[ ] C. S2-01 ∥ S2-02 → S2-05 → S2-03 → S2-04 → S2-06(全量pytest) → S2-07
[ ] C'. gate --phase 2 全绿（含慢检查）
[ ] D. S3-01 → S3-02 → S3-03 → gate --phase 3
[ ] E. P4-01 → P4-02 ∥ P4-03 ∥ P4-04 → P4-05 → gate --phase 4
[ ] F. S5-01 ∥ S5-06 → S5-02 → S5-03 → S5-04 → S5-05 → gate --phase 5
[ ] G. 阶段 6：三判据实测 → SKIP 或做 → 台账 + MANUAL
[ ] H. gate --final --with-slow → exit 0 才算全完成
[ ] I. 更新 v2 计划加 DONE 标记 + 写 HANDOFF/COMPLETION
```

---

## 6. 防作弊（不变，但并行下更要守）

| # | 规则 | 并行场景下的额外要求 |
|---|---|---|
| B-1 | 不改既有 assert 使其通过 | subagent 不得改 `tests/test_*.py` 中已存在的文件 |
| B-2 | 不改 gate / ACCEPTANCE | subagent 的 write scope 里不得含 `scripts/`、`docs/ACCEPTANCE*` |
| B-3 | 不用 skip/xfail 掩盖 | 并行结束后 `git diff tests/` 统一检查一次 |
| B-8 | 不写占位实现 | 每份回报必须回答"真实调用还是只会变绿" |
| B-9 | 单张单 ≤4 文件 | 超了就是 scope 划错了，重新拆 |
| B-10 | BLOCKED ≠ PASS | 见 BLOCKED 立刻停下来修门禁 |

**并行特有风险**：两个 subagent 都声称改了同一个文件 → 后写的覆盖先写的。
**防范**：write scope 表（§2）是唯一依据，任何 subagent 回报里出现 scope 外文件，**该单作废重做**。

---

## 7. 中断协议（阈值从 70% 提到 85%）

因为高吞吐模式上下文消耗慢，可以跑更久。触发条件：

```text
- 上下文 > 85%
- 或同一张单失败 3 次
- 或连续 8 小时无进展
- 或 gate --final 连续两次红且原因不同
```

停止动作（顺序不可乱）：

```text
1. 若正在做改名类单（S2-02/S2-04/S2-06/S5-03）：
   立刻 git checkout 该单 scope，恢复到上一个 commit —— 半改名状态最危险
2. 跑 python scripts/acceptance_gate.py --all，把输出贴进台账末尾
3. 写 docs/HANDOFF.md：
     做到哪个波次的哪张单 / 已 DONE 清单 / 代码是否可运行
     下一张单第一件事 / 未解决阻塞 / 哪些 subagent 的作用域已提交
4. 【不许 git push】
```

---

## 8. 完成判据

```text
单张： gate <单> = PASS + commit(message含单号, 行数≥下限) + 台账4项
波次： gate --phase <N> 全 PASS（含慢检查）
项目： gate --final --with-slow = exit 0
      + MANUAL-SIGNOFF 四项由人签
      + v2 计划标记 DONE
```

**`--final` 不过，35 单全 PASS 也不算完成。**

---

## 9. 一句话

上一版是"串行做 35 张"，所以做不完。
这一版是"并行做 35 张 + 每波验一次"，能否做完取决于两件事：

1. 你是否真的按 §2 的 write scope 划清并行边界（划错了会互相覆盖）
2. 你是否真的按 §4 节省上下文（整文件读 1806 行 = 直接烧掉一个波次）

两条都做到，35 张单在一个会话内完成是有可能的。
