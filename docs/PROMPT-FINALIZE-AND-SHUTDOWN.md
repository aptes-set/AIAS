# 收尾执行规范 · 推到 100% 并自检后关机

> **用户已入睡。你的任务：把 26 行覆盖推到 100%，全量自检，写最终报告，然后关机。**
> 当前（2026-12-14 23:52 实测）：**26 行加权 97.6%**（63 389 / 64 970），满分行 16/26，0% 行 0。
> 门禁 118 键：**114 PASS / 1 FAIL（G-MANUAL 0/4，人工项）/ 3 SKIPPED**。
> 剩余约 **1 581 加权点（2.4%）**。

---

## 1. 开工三步

```powershell
cd D:\projects\AIAS
$env:PYTHONIOENCODING='utf-8'
python scripts/coverage_report.py --brief
python scripts/acceptance_gate.py --all
git status --short
```

预期：`26 行总账 97.6%`、`114 PASS / 1 FAIL / 3 SKIPPED`、只有 `scripts/acceptance_gate.py` 已修改 + `docs/PROMPT-FINISH-100.md`、`docs/blog/` 未跟踪。

---

## 2. 把剩下的 2.4% 做完

按 `coverage_report.py` 的明细，找出所有 **< 100%** 的行。

每行重复：

```text
① 读 checklist 该行的「缺」描述
② 读 ARTEX 对应源码（checklist 的「ARTEX 出处」列）
③ 列缺失项 → 开单（每项一个 gate 键）
④ python scripts/acceptance_gate.py --expect-red <新键> → 必须 RED(ok)
⑤ 实现 + 测试
⑥ pytest 相关文件 → failed=0
⑦ gate <新键> PASS + 该行旧键仍 PASS
⑧ 新模块必须被外部 import（WIRING 零孤儿）；删除走 safe_rmtree
⑨ commit（message 含单号）
⑩ BUILD-LEDGER 四项（gate 原文 / commit / 文件 + 行数 / 时间）
⑪ 更新 ARTEX-COVERAGE-CHECKLIST 该行 % + PROGRESS.md 一行进度
```

**不要新开大项。只做把剩余行推到 100% 的最小改动。**

---

## 3. 收尾自检（全部通过才算完成）

```powershell
cd D:\projects\AIAS
$env:PYTHONIOENCODING='utf-8'

# ① 覆盖到 100%
python scripts/coverage_report.py --brief
#   期望：26 行总账 100.0%，满分行 26/26

# ② ai-platform 全量测试
cd ai-platform; python -m pytest tests -q
#   期望：0 failed

# ③ 若改了 Java：backend 全量测试（MySQL 在 127.0.0.1:3307）
cd ../backend; mvn -q test
#   期望：0 failures / 0 errors

# ④ 门禁
cd ..
python scripts/acceptance_gate.py --all
#   期望：除 G-MANUAL 外全 PASS

# ⑤ 收尾总验收（会因 G-MANUAL 未签而 FAIL——这是设计，记录输出即可）
python scripts/acceptance_gate.py --final --with-slow

# ⑥ 工作树
git status --short
#   期望：本会话改动全部已 commit；不 push
```

必须全过：`WIRING` / `SAFE_RMTREE` / `G-GIT` / `FLYWAY_BASELINE` 都是 PASS。

**G-MANUAL 0/4 是人工闸门，AI 不得代签。** 它的 FAIL 不阻塞关机。

---

## 4. 写最终报告 `docs/FINAL-REPORT.md`

```markdown
# AIAS 升级收尾报告（2026-12-15）

## 进度
- 26 行加权：100.0%（64 970 / 64 970）
- 满分行：26 / 26

## 门禁
- N 键：PASS / FAIL(G-MANUAL) / SKIPPED(S2-06, G-FINAL)

## 测试
- ai-platform：X passed, Y skipped, 0 failed
- backend：Z tests, 0 failures

## 本轮 commit（含单号）
- ...

## 已知边界
- 保留 HANDOFF §4 的清单（不删、不缩）

## 留给人的 4 项（G-MANUAL）
- P4-03 precondition 双人一致率 ≥0.85
- S1-09 首跑基线误报判定
- S5-03 4 份 playbook 内容质量
- G-FINAL 总签核

## 声明
- 未 git push
- 收尾自检全部通过，已执行关机（延迟 120 秒）
```

同时更新 `docs/HANDOFF.md` 顶部一行进度为 100%。

---

## 5. 关机协议（仅当 §3 全部通过）

**满足全部条件才执行**：

```
[ ] coverage_report --brief 显示 100.0%，26/26 满分
[ ] pytest / mvn test 0 failed
[ ] gate --all 除 G-MANUAL 外全 PASS
[ ] 工作树干净（本会话改动全部 commit）
[ ] docs/FINAL-REPORT.md 已写
[ ] docs/HANDOFF.md 顶部进度更新为 100%
[ ] 未 push
```

然后：

```powershell
shutdown /s /t 120 /c "AIAS upgrade wrap-up done"
```

**120 秒延迟**（用户可用 `shutdown /a` 取消）。

**任何一项不通过 → 不要关机。** 把失败原因写进 `HANDOFF.md` 和 `FINAL-REPORT.md`，然后停下。

**不许**在自检未通过时关机，也不许用强制断电式命令。

---

## 6. 不许做的事

```text
B-1  不改既有测试断言来"变绿"
B-2  不改 gate 判定逻辑降低标准；不删 gate 键
B-3  不用 skip/xfail 掩盖失败
B-4  不代签 G-MANUAL / 不改 MANUAL-SIGNOFF 的占位符
B-5  不 git push
B-6  不新开范围外功能
B-7  不删除已知边界清单（HANDOFF §4）来让报告好看
B-8  不许占位实现（只让断言变绿的实现）
B-9  新模块不接线 → 完成度记 0（WIRING 会 FAIL）
B-10 删除不走 safe_rmtree → SAFE_RMTREE 会 FAIL
```

---

## 7. 一句话

**目标：26 行 100% → 全量自检 → FINAL-REPORT → 自检全过才关机。**

**门禁唯一允许的 FAIL 是 G-MANUAL（0/4，人工签字）。其他任何 FAIL 都意味着不许关机。**
