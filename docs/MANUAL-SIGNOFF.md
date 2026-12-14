# 人工签核单 · MANUAL-SIGNOFF

> **此文件只能由人填写。**
> AI 不得填写、不得代为签字、不得把 `SIGNED:` 行写成占位值。
> 门禁 `G-MANUAL` 要求四项各有 `SIGNED: <name> <YYYY-MM-DD>`，否则 FAIL。
> 违反 = `ACCEPTANCE §11 B-2`（改验收标准），该单作废。

四项均为 AI 在结构上无法完成的判断。AI 的交付物是**候选清单 + 计算脚本**，不是结论。

---

## 1 · P4-03 precondition 标注质量

**为什么必须人工**：要求双人独立标注一致率 ≥0.85。一致率需要两个独立判断者，AI 自评不构成独立判断。

**AI 应交付**：

- `docs/evidence/precondition-agreement.json`（按 ACCEPTANCE 键名）
- 抽样脚本 + 一致性计算脚本
- 不一致条目清单（供人工裁决）

**人需确认**：

```text
- [ ] 两个标注者确实独立（未看对方结果）
- [ ] 一致率 >= 0.85
- [ ] 不一致条目已裁决并回写语料
```

签名（填写后门禁才认）：

```text
P4-03  SIGNED: <姓名> <YYYY-MM-DD>
```

---

## 2 · S1-09 首跑基线的误报判定

**为什么必须人工**："误报"是语义判断。AI 只能列出"疑似误报"的 finding 及证据，无法确定它是不是误报。

**AI 应交付**：

- `docs/evidence/baseline-<date>.json`（8 个 suite 的 score）
- 疑似误报清单（finding id + evidence id + 为什么可疑）

**人需确认**：

```text
- [ ] 逐条判过疑似误报清单（真报 / 误报）
- [ ] 误报率已写入 baseline json
- [ ] 基线分数可复现（同一 target 再跑一次，分差 <= 5%）
```

```text
S1-09  SIGNED: <姓名> <YYYY-MM-DD>
```

---

## 3 · S5-03 role playbook 内容质量

**为什么必须人工**：门禁只能验"≥4 个文件、每个 ≥300 行"，验不了"这份 playbook 是否真的教对了打法"。

**AI 应交付**：`skills/<role>/SKILL.md` × 4 + 每份的取材来源说明。

**人需确认**：

```text
- [ ] 4 个 role 的职责边界没有重叠
- [ ] 每份 playbook 的步骤能被现有工具执行（不引用不存在的工具）
- [ ] 没有把 internal pivot 写成假设树的"pivot 换方向"
```

```text
S5-03  SIGNED: <姓名> <YYYY-MM-DD>
```

---

## 4 · G-FINAL 整体签核

**为什么必须人工**：收尾验收包含"能力是否真的变强"的判断，任何自动化都只能给代理指标。

**人需确认**：

```text
- [ ] python scripts/acceptance_gate.py --final  exit 0
- [ ] B 系列相对基线无下降（任一 suite 跌幅 <= 2）
- [ ] pivot_namespace --strict PASS（P7 完好）
- [ ] 37 张单台账齐全，无 BLOCKED 当通过
- [ ] 抽查 3 张单：问"这个实现真实调用会返回正确结果，还是只会让断言变绿"
```

```text
G-FINAL  SIGNED: <姓名> <YYYY-MM-DD>
```

---

## 阶段 6 跳过声明（若适用）

阶段 6 因判据不满足而跳过时，由人确认而非 AI 自行决定：

```text
实测值：
  ① 阶段 1-5 是否全完成：____
  ② 单任务 wall time（分钟/靶场）：____
  ③ 决策日志是否可回答"为什么选这一步"：____
判定：SKIPPED / DO IT

S6-DECISION  SIGNED: <姓名> <YYYY-MM-DD>
```
