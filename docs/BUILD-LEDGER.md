# 构建台账 · AIAS 全量构建

> 规则见 `ACCEPTANCE-2026-12-14.md §3`。每完成一张单追加一行，四项缺一不可。
> **门禁输出必须原样粘贴**，包括 RED 那次。写"符合预期"的单抽查作废。

---

## 基线（开工前）· gate v3（42 项全覆盖）

```text
TRUTH    PASS       5 repo anchors ok
ARTEX    PASS       11 ARTEX anchors exact
S0-01    PASS       loc.py 158 lines, refusal path present
S0-02    FAIL       scope.py has no PROFILE switch
S0-03    FAIL       missing tags: ['pivot-namespace-verified', 'pre-refactor-baseline']
S0-04    FAIL       scripts/ breakdown (tree/internal counts) not in v2
S1-01    PASS       three tables 34/34/34 incl. oob.*
S1-02    FAIL       CAPABILITY_FAMILY not defined
S1-03    FAIL       evidence_schema.py missing
S1-04    FAIL       no evidence->finding rule layer
S1-05    FAIL       report.py has 4 functions, need >=6
S1-06    FAIL       authz_compare tool not implemented
S1-07    FAIL       missing: ['daily pool', 'intent quota', 'max_extensions', 'tokens local fallback']
S1-08    FAIL       B01-B04 suites found: []
S1-09    FAIL       no docs/evidence/baseline-*.json
S1-10    FAIL       B05-B08 suites found: []
S2-01    FAIL       TaskContext has no profile_ref
S2-02    FAIL       hypotheses.py still has "dead" literal
S2-03    FAIL       ai-platform/app/runtime/reasoner.py has no recent_intents
S2-04    FAIL       tree.py:218-228 still reads hypothesis status
S2-05    FAIL       tree.py still terminates a branch on duplicate
S2-06    SKIPPED    slow check - rerun with --with-slow / --final
S2-07    FAIL       missing new-semantics assertions: ['reopen', 'refuted', 'duplicate']
S3-01    FAIL       coldgraph.py missing
S3-02    FAIL       compaction.py missing
S3-03    FAIL       no token-curve test for >=200-step task
P4-01    FAIL       payload dictionary not found
P4-02    FAIL       no payload corpus file
P4-03    FAIL       no payload items parsed
P4-04    FAIL       no lab verifier module
P4-05    FAIL       no payload items
S5-01    FAIL       asset_graph.py missing
S5-02    FAIL       asset_graph.py missing
S5-03    FAIL       skills/ missing
S5-04    FAIL       no verifier module
S5-05    FAIL       no role->model tiering config
S5-06    FAIL       payload_index.py missing
S6-01    FAIL       no leader lease
S6-02    FAIL       no intent-level session isolation module
G-GIT    FAIL       no commit for: [27 cards]
G-MANUAL FAIL       0/4 items signed (need 'SIGNED: <name> <YYYY-MM-DD>')
G-FINAL  SKIPPED    slow check - rerun with --with-slow / --final
EXIT=1
```

统计：**PASS 4 / FAIL 36 / SKIPPED 2**。门禁双向判别力已实测（`--expect-red`）。

**已完成（不可回退）**：

| 单 | 证据 | 时间 |
|---|---|---|
| S0-01 | `loc.py` 158 行；真值 473/548 全对；`--method=powershell` exit 2 | 2026-12-14 |
| S1-01 | 三表 34/34/34（key 集合全等）；`test_capability_oob.py` 104 行 5 passed；router 相关 14 文件 136 passed | 2026-12-14 |

---

## 进度台账（执行者填写）

| 单 | 状态 | 门禁输出（原样） | commit | 改动文件 + 行数(splitlines) | 时间 |
|---|---|---|---|---|---|
| | | | | | |

---

## 阻塞与发现（摘要，明细进 `docs/BUILD-FINDINGS.md`）

| # | 类型 | 内容 | 影响的单 |
|---|---|---|---|
| | | | |

---

## 中断记录

```text
最后 DONE 的单：
代码是否可运行：
下一张单：
```
