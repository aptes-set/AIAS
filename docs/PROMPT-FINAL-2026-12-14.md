# 最终执行规范 · 全面超过 ARTEX（2026-12-14 · FINAL）

> **本文件替换 PLAN-MASTER v2 的阶段 5，并修正阶段 4 两处定义。阶段 0–3、6 不变。**
> 验收依据：`ACCEPTANCE-2026-12-14.md` + `ARTEX-PARITY-MATRIX.md`。
> 门禁：`scripts/acceptance_gate.py`（**47 项**）。
> 总工期：**87.5 天 ≈ 17.5 周**，任务单 **41 张**（原 37 + S5-01d/S5-07/S5-06b/S5-01b-c 拆分）。

---

## 0. 一句话目标

**ARTEX 的每一个字段、每一个方法都必须在，然后在其上增加。**
不是"用更少的行做同样的事"——那是删减。删减由门禁拦截。

---

## 1. 三处纠正（不读会做错方向）

| # | 原来 | 现在 |
|---|---|---|
| 1 | payload 库替代即兴构造 | **即兴是主力**。库 = 弹药 + 语境先验 + 回流。执行顺序：查库 → 不通即兴变异 → 成功回流 |
| 2 | 攻击矩阵「系统枚举 cell」 | **矩阵是账本不是执行器**：资产驱动生成 + 预算 ≤20% + 终止=前沿空 |
| 3 | 资产图 550 行够 | **750 → 1190 行**。按 ARTEX 40 个字段 + 30 个方法逐项对齐 |

---

## 2. 阶段 5 · 分两批（用户已确认）

### 批 1 · 对齐（22 天 / 3140 行）→ 交付后**不弱于 ARTEX**

| 序 | 单 | 内容 | 行 | 天 | 门禁 |
|---|---|---|---:|---:|---|
| 1 | **S5-01** | 资产图：Asset **40 字段** + AuthItem 7 + ParamItem 5 + PortService + **30 方法**（7 upsert / 2 append / 1 link / 2 归并 / 4 删除 / 12 查询 / 3 校验 / 3 新增）+ 自动建矩阵 cell | 1190 | 9 | `S5-01` `S5-01b` `S5-01d` |
| 2 | **S5-01d** | 查询 DSL：lexer + 递归下降 parser + 参数化 WHERE + **5 入口含 `query_dsl_in_scope`** + 15 字段 + 3 别名 | 450 | 3 | `S5-01c` |
| 3 | **S5-07** | 探索图：**≥65 方法**（8 状态机 / 5 创建 / 5 关联 / 10 查询 / 7 判定 / 2 边 / 5 事实血缘 / **15 Activity** / 3 Token / 3 Session / 3 清理 / 3 新增） | 1500 | 10 | `S5-07` |

**批 1 内部顺序**：S5-01 → S5-01d（依赖资产模型）→ S5-07（独立，可与 S5-01 并行）

### 批 2 · 加强（15.5 天 / 2980 行）→ 交付后**超过 ARTEX**

| 序 | 单 | 内容 | 行 | 天 | 门禁 |
|---|---|---|---:|---:|---|
| 4 | **S5-02** | 攻击矩阵（账本定位）：cell 资产驱动 / 预算 ≤20% / 4 态无 dead / 关联 evidence | 400 | 4 | `S5-02` |
| 5 | **S5-06** | 薯塔索引 + **回流层**（成功变异写回 + target_fp + evidence_id） | 450 | 3 | `S5-06` `S5-06b` |
| 6 | **S5-03** | 4 份 role playbook（每份必含：失败模式 / 判据 / 工具选择表 三段） | 1770 | 5 | `S5-03` |
| 7 | **S5-04** | verifier（只读白名单 + 干净上下文重打 + 结论写回 confidence） | 300 | 2.5 | `S5-04` |
| 8 | **S5-05** | 模型分档（recon 便宜 / exploit 贵） | 60 | 0.5 | `S5-05` |

**批 2 内部依赖**：S5-02 依赖 S5-01 + S1-02；S5-06 依赖 P4-05；S5-04/S5-05 依赖 S5-03。
S5-02 与 S5-06 可并行。

---

## 3. 阶段 4 的两处定义修正

### P4-01 · 字典冻结

必须写进字典文档：

> **本库是弹药与语境先验，不替代即兴构造。**
> 执行顺序：查库 → 不通则即兴变异 → 成功后回流（S5-06 ③）。
> "库里没有" ≠ "打不了"。

### P4-03 · precondition 从四维扩到五维

```
sink           参数进入的上下文（SQL/命令/模板/路径/反序列化）
quote          引号/转义状态（none/single/double/escaped）
error_visible  是否回显错误
waf            已知拦截特征（未知填 unknown）
bypass_hint    该 sink 下常见绕过方向（注释/大小写/编码/分块/参数污染）   ← 新增
```

`bypass_hint` 是把「这条有效」升级成「这类怎么变形才有效」——**这是给即兴用的，不是给库用的**。

---

## 4. 门禁 47 项（阶段 5 占 12 项）

```bash
python scripts/acceptance_gate.py --list          # 47 项
python scripts/acceptance_gate.py --phase 5       # 12 项，必须全 PASS
python scripts/acceptance_gate.py --all           # 全跑（跳过 2 项慢检查）
python scripts/acceptance_gate.py --final         # 收尾
```

阶段 5 的 12 项：

```
S5-01    7 层 + src + relation builder
S5-01b   Asset 40 字段逐个 + AuthItem 7 + ParamItem 5 + company
S5-01c   DSL ≥15 字段 + ≥3 别名 + 3 入口 + 必须含 InScope
S5-01d   资产方法 ≥30，7 upsert + 4 delete 按名存在
S5-02    4 态无 dead + 资产驱动 + 预算上限
S5-03    ≥4 份 SKILL.md，每份 ≥300 行
S5-04    read_only + confidence + 测试
S5-05    4 role 有 provider 配置
S5-06    四维索引 + target_fp
S5-06b   回流层 + target_fp + evidence_id
S5-07    探索图 ≥62 方法 + 8 状态机按名 + Activity ≥14 + Token ≥3 + Session ≥3
```

**行数下限**（`G-GIT` 强制，新增行数）：

```
S5-01 700 · S5-01d 270 · S5-07 900 · S5-02 240 · S5-06 270 · S5-03 1062 · S5-04 180 · S5-05 36
```

---

## 5. "超过 ARTEX"的可测判据

| 维度 | ARTEX | AIAS 必须 |
|---|---|---|
| 资产字段 | 40 | **≥40 + 4 个 AIAS 新增**（matrix_cell_ids / evidence_ids / injection_points / first_seen_ts）|
| 资产方法 | 27 | **≥30** |
| AuthItem | 5 字段 | **7**（+expires_at +scope_hint）|
| ParamItem | 4 字段 | **5**（+sink +precondition_ref）|
| DSL | 4 入口 | **5**（+query_by_evidence）|
| 探索图方法 | 62 | **≥65** |
| 上下文压缩 | compaction+coldgraph | 压缩率 ≥ ARTEX（同长度上下文 token 降幅，可测）|
| playbook | 3 份 | **4 份，每份三段**（失败模式/判据/工具表）|
| payload | 即兴 | 即兴 + 1500 条语境库 + **回流**（ARTEX 无）|
| 误报 | intercept 人工 | **独立 verifier + confidence 回写**（ARTEX 无）|
| 覆盖 | 意图驱动 | **意图 + 矩阵账本**（ARTEX 无）|
| 可测 | 无公开 bench | **B01–B08 + 47 项门禁** |

**前 6 项是追平，后 5 项是超过。全部达到 = 全面超过。**

---

## 6. 给正在执行的会话的指令

```text
1. 若还在阶段 0–4：继续，不要打断。本文件只影响阶段 4 的两处定义和阶段 5。
2. 阶段 4 开工前重读 §3（P4-01 加"库不替代即兴"；P4-03 加第五维 bypass_hint）。
3. 阶段 5 按 §2 分两批：
   批 1 = S5-01 → S5-01d → S5-07（22 天），做完跑 gate --phase 5 的这 5 项
   批 2 = S5-02 / S5-06 并行 → S5-03 → S5-04 / S5-05
4. 每张单都必须让对应 gate 键 PASS，且 commit message 含单号。
5. 台账单独为 S5-01d / S5-06b / S5-07 建行。
6. 严禁"用更少的行做同样的事"——字段/方法缺一个，S5-01b/c/d/07 会 FAIL。
```

---

## 7. 完成判据

```text
批 1 完成：gate --phase 5 中 S5-01 / S5-01b / S5-01c / S5-01d / S5-07 全 PASS
           → 系统在资产图/DSL/探索图上【不弱于 ARTEX】
批 2 完成：其余 7 项全 PASS
           → 系统在 payload/verifier/矩阵/playbook 上【超过 ARTEX】
全部完成：gate --final --with-slow exit 0
```
