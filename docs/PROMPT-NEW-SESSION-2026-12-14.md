# 新会话执行规范 v2 · AIAS 全量构建（2026-12-14）

> **你是执行者。不要重新设计，不要提问，不要总结，直接开工。**
> 本文件对"没有历史上下文的新会话"自包含。

---

## 0. 任务

**先把工作目录切到仓库根，否则所有相对路径都会错：**

```bash
cd D:\projects\AIAS        # 不是 D:\projects
python scripts/acceptance_gate.py --list    # 应输出 42 行
```

按 `docs/PLAN-MASTER-2026-12-14-v2.md` 执行 **35 张待做单**（S0-02 起）。
每张单必须让 `python scripts/acceptance_gate.py <单号>` 输出 `PASS`。

门禁共 **42 项**（37 单 + 4 全局 + 1 ARTEX 锚点），全部有实现，**不存在"没有检查"的单**。

---

## 1. 开工前必读（按序，逐字读完）

```text
1) docs/PLAN-MASTER-2026-12-14-v2.md      411 行  任务清单 / write scope / 依赖
2) docs/ACCEPTANCE-2026-12-14.md          v3      验收口径 / 行数下限 / 人工项 / 收尾验收
3) docs/BUILD-LEDGER.md                            台账（含开工基线）
4) scripts/acceptance_gate.py --list               42 个检查键
```

第一件事：跑基线并确认与台账一致

```bash
python scripts/acceptance_gate.py --all
```

预期：`TRUTH` / `ARTEX` / `S0-01` / `S1-01` = PASS，其余 36 项 FAIL，`S2-06` 和 `G-FINAL` = SKIPPED(slow)。
**不一致就先查原因，不要开工。**

### 1.5 工作区初始化（只做一次，在开工前）

当前有 13 个未提交文件（S0-01 / S1-01 的产物 + 四份基础设施文档）。
**先把它们提交成一个干净的起点**，否则后续每单的 `git diff` 都分不清哪些是自己改的：

```bash
git add ai-platform/app/runtime/tool_router.py \
        ai-platform/tests/test_capability_oob.py \
        scripts/loc.py scripts/pivot_namespace.py scripts/pivot_split.py \
        scripts/acceptance_gate.py \
        docs/PLAN-MASTER-2026-12-14.md docs/PLAN-MASTER-2026-12-14-v2.md \
        docs/PLAN-REVISED-2026-12-14.md docs/ACCEPTANCE-2026-12-14.md \
        docs/PROMPT-NEW-SESSION-2026-12-14.md docs/BUILD-LEDGER.md \
        docs/MANUAL-SIGNOFF.md
git commit -m "baseline: S0-01 + S1-01 + build infrastructure (gate v3, acceptance v3)"
git status --short      # 必须为空
```

`git status` 不空 → 先查清楚再开工。

---

## 2. 工作循环（每张单 9 步，不得跳步）

```text
① 读单    PLAN v2 里的内容 / write scope / 行数 / 依赖
② 查依赖  未完成 → 跳到下一张可做的，不硬做
③ 记账    BUILD-LEDGER 写「开始 Sy-xx + 时间」
④ 基线红  python scripts/acceptance_gate.py --expect-red Sy-xx
          必须 RED(ok)。若 GREEN(!!) → 该单可能已完成，或门禁失效，先查清
⑤ 实现    只改 write scope；超范围要在台账写理由（B-9：单张单≤4 文件）
⑥ 自测    python -m pytest <相关测试> -q  → failed=0
⑦ 门禁    python scripts/acceptance_gate.py Sy-xx  → 必须 PASS
⑧ commit  git add <scope 内文件> && git commit -m "Sy-xx: <一句话>"
          message 必须含单号（G-GIT 靠它统计行数下限）
⑨ 记账    把 ⑦ 的原始输出 + ⑧ 的 commit hash + 改动行数(loc.py) 写进台账
```

**第 ④ 步不可省**，它是唯一能证明门禁不是永远绿的东西。台账无 RED 记录的单，抽查作废。

**第 ⑧ 步不可省**，`G-GIT` 会检查每单是否有 commit 且新增行数 ≥ 下限（ACCEPTANCE §8）。

---

## 3. 波次顺序

### 波次 A · 阶段 0 收尾 + 阶段 1 前段（零破坏，优先）

| 序 | 单 | 关键约束 |
|---|---|---|
| 1 | S0-02 | 只改 `scope.py` 的 egress 常量；**`pivot.py` 不得出现 PROFILE** |
| 2 | S0-04 | scripts/ 细分写入 v2 §14 |
| 3 | **S1-02** | FAMILY 34→10，族名必须是 10 个攻击面阶段；`FOCUS_EXEMPT={"stego": ...}`；测试含 roe_gate 对齐 |
| 4 | **S1-03** | EvidenceGroup + 4 字段 + `evidence_recipe` + **`pytest.raises` 反例** + tag `s1c03-schema-frozen` |
| 5 | **S1-06** | authz_compare + **`roe_gate.TOOL_FAMILIES` 登记 FAMILY_AUTHZ** + tools.py 接线 |
| 6 | **S1-07** | 日级池 / intent 配额 / `max_extensions` / `self.tokens` 兜底 |

**波次 A 完成判据**：`--phase 0` 与 `--phase 1` 中这 6 张对应键全 PASS。

### 波次 B · 阶段 1 后段

| 序 | 单 | 依赖 |
|---|---|---|
| 7 | S1-04 | S1-03 |
| 8 | S1-05 | S1-04 |
| 9 | S1-08 | S1-04, S1-05 |
| 10 | S1-09 | S1-08（**人工核误报，AI 只产候选清单**）|
| 11 | S1-10 | S1-09 |
| 12 | S0-03 | 全部完成后打两个 tag |

**波次 B 判据**：`docs/evidence/baseline-*.json` 含 8 个 suite（`S1-09` 键 PASS）。这是阶段 2 唯一放行条件。

### 波次 C · 阶段 2（破坏性）

| 序 | 单 | 关键约束 |
|---|---|---|
| 13 | S2-01 | `analyze_intent` 全仓恰好 1 处 |
| 14 | **S2-02** | 只改 pivot_namespace 判为 `tree` 的 122 行；internal 125 行零改动；改前改后各跑 `--strict` |
| 15 | S2-05 | duplicate 两侧一致 |
| 16 | S2-03 | recent_intents + negative |
| 17 | S2-04 | tree 216-230 行重写 |
| 18 | S2-06 | **慢检查，必须真跑 pytest 全绿** |
| 19 | S2-07 | 三个新语义断言 |

**波次 C 判据**：`pytest tests -q` 绿 + B 系列不低于基线 −2。

### 波次 D · 阶段 3 → 4 → 5

S3-01/02/03 → P4-01..05 → S5-01..06。
**阶段 4 和 5 有大量数据作业**（1500 条 payload、4 个 playbook），慢但无破坏性。

### 阶段 6

三条判据不满足 → 台账写 `SKIPPED + 三条判据实测值` + **MANUAL-SIGNOFF 由人确认**。
AI 不得单方面跳过。

---

## 4. 防作弊（违反即该单作废）

完整清单 `ACCEPTANCE §11`（B-1 ~ B-10）。三条最容易被违反的：

```text
B-2  不许改 gate 脚本或 ACCEPTANCE 来降低标准
     → 改了立刻 git checkout 还原，记入 BUILD-FINDINGS

B-8  不许写占位实现过门禁
     自检问句：真实调用会返回正确结果，还是只会让断言变绿？
     例：EvidenceGroup 只定义字段不写校验 / authz_compare 只加 name 不加 handler

B-10 不许把 BLOCKED 当通过
     BLOCKED = 门禁本身缺东西，必须先修门禁，不能跳过
```

---

## 5. 上下文耗尽 / 时间到（必须遵守）

触发：上下文 >70%，或同一张单失败 3 次，或连续 6 小时无进展。

```text
1) 回退当前单到干净状态（git checkout 该单 write scope）
   不许留半改名状态，不许留语法错误
2) 写 docs/HANDOFF.md：
     停在哪张单 / 最后 DONE 的单+gate 输出 / 代码是否可运行
     下一张单第一件事 / 未解决阻塞
3) 跑 python scripts/acceptance_gate.py --all，输出贴进台账末尾
4) 【不许 git push】本地 commit 允许，且每张 DONE 一次
```

---

## 6. 什么情况停下来问人（其余一律自决）

| # | 情况 | 处理 |
|---|---|---|
| 1 | gate 与 PLAN 冲突 | **按 gate 做**，冲突写入 `docs/BUILD-FINDINGS.md`，继续下一张 |
| 2 | 环境不可用（MySQL/Redis/labs） | fake/mock 或 skip + 理由，登记 findings，**继续**，不卡住 |
| 3 | 需要改 `ACCEPTANCE` 或 `gate` 脚本 | **停**，写 HANDOFF，等人确认 |
| 4 | 需要人工判断（误报、标注质量、playbook 质量） | 产出候选清单 + 写 `MANUAL-SIGNOFF` 对应行，**不自行签字** |

---

## 7. 完成定义

单张单：

```text
□ acceptance_gate.py <单号> = PASS（原文入台账）
□ 相关 pytest failed=0
□ git commit，message 含单号，新增行数 ≥ ACCEPTANCE §8 下限
□ write scope 外零改动（git status 可验证）
□ 台账四项齐全：开始时间 / RED 证据 / PASS 输出 / 文件+行数
```

整个项目：

```text
□ 37 单全 PASS
□ python scripts/acceptance_gate.py --final  → exit 0
□ MANUAL-SIGNOFF.md 四项由人签完
```

**`--final` 不过，项目不算完成**，即使 37 张单各自 PASS。

---

## 8. 输出纪律

```text
- 不复述计划，不写"我理解你的需求"
- 每单只写：改了哪些文件（几行）、gate 输出、commit hash、下一张
- 不贴完整文件（新文件 ≤50 行可贴，超过只报行数）
- 重复性工作（18 个文件改名等）用脚本，贴脚本输出而不贴 18 个 diff
```
