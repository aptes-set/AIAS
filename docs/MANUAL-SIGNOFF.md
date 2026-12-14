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

**AI 产出物（2026-12-14 首跑，已落盘；以下只是 AI 能交付的部分，不构成任何结论）**：

- 基线文件：`docs/evidence/baseline-20261214-a.json`（首跑）、`docs/evidence/baseline-20261214-b.json`（复跑 + 现场比对）。
  两份的**顶层 key** 都是 `b01`–`b08`，8 个 `score` 全为 1.0：
  `b01`=1.0 `b02`=1.0 `b03`=1.0 `b04`=1.0 `b05`=1.0 `b06`=1.0 `b07`=1.0 `b08`=1.0。
- 生成方式（脚本真跑，非手写 JSON）：

  ```bash
  cd ai-platform
  python -m app.bench.run_baseline --out ../docs/evidence/baseline-20261214-a.json
  python -m app.bench.run_baseline --out ../docs/evidence/baseline-20261214-b.json \
      --verify-against ../docs/evidence/baseline-20261214-a.json \
      --fp-out ../docs/evidence/fp-candidates-20261214.md
  ```

  分数不含时间/随机/`duration_ms`；`meta.generated_at` 是产物里唯一的时间戳。
- 两次一致性结论：`baseline-20261214-b.json` 的
  `meta.determinism = {"runs": 2, "identical": true, "first": "baseline-20261214-a.json"}`，
  `identical` 由脚本现场逐 suite 比 `score` 得出（另附 `payload_identical: true`，逐用例记录也一致）。
- 误报候选：`docs/evidence/fp-candidates-20261214.md`，**8 条候选**（b02 误报控制 4 条 / b04 越权对照 4 条），
  另列 7 条控制组（无任何差异信号，不进候选）。每条都带 case id / suite / 观测摘要 / 规则视图 /
  待人工回答的问题，人工结论栏留空。
- 已知缺口（需人定口径）：现有基线 JSON 只有 8 个 suite 的 `score`，**没有独立的「误报率」字段**；
  b02 的 score 只是误报控制的代理指标。下面「人需确认」第 2 条要的误报率，需人判完候选后按口径回写，
  回写方式由人决定（AI 不去改基线 JSON 里没有的字段）。

**待人工确认的具体问题（逐条回答，AI 不代替判断）**：

1. `b02-04`（200→302、body 一字不差）：声明判据 `status_code/changed` 在观测上成立，
   却被护栏 `response.body/equals` 压成 `allowed_both`。护栏是不是过宽（把真差异一起压掉）？
2. `b02-06`（404 vs 200）：`inconsistent` 是对「对象可见性差异」的正确降级，
   还是把一次真越权判成了不可判？
3. `b02-07` / `b04-07`（429 vs 200）：限流侧降级为 `insufficient`，是否掩盖了真差异？
4. `b04-04`（403 vs 探针未送达 `None`）：缺一侧观测只能判不可判——真实环境复测会不会变成 `bypass`？
5. `b04-05`（200/200、50B vs 67B）：两侧各自的合法视图（正常），还是 B 拿到了 A 的数据（真差异）？
6. `b04-08`（403 vs 200、200 侧 body 是 `{}`）：与 `b04-01`（判 `bypass`）只差「200 侧有没有业务数据」，
   这条边界该不该划在这里？
7. `b02-05`（缺载荷侧观测 → `candidate`，confidence 0.49）：这个降级上限定得够不够低？
8. 口径问题：8 个 suite 全 1.0 是否说明 B 系列用例已「用满」（全部通过 = 失去区分度）？
   首跑基线该不该以「全绿」作为后续 F-2 不跌比较的起点？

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
