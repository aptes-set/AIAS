# Phase 2 交付报告 · 能力缺口 A · 2026-12-10

> 新增 stage：`PH`(2) / `EXP`(2) / `ROE`(4) / `TREE`(2) / `BYOK`(1)，另有 1 条 **DEGRADED**（BYOK-04）未写成 PASS。
> 实测：PH 2/2、EXP 2/2、ROE 4/4、TREE 2/2 全绿；BYOK 3 条绿 + 1 条 DEGRADED。

## 结论

```text
2.1 跨步骤占位符   {{stepN.field}} / {{session.cookie}} / {{last.*}} 三种语法 + 未定义显式报错   PASS
2.2 结论回注任务树  verdict → 边（必须带 evidence_ids）/ refuted → dead + pivot 边             PASS
2.3 ROE 两路径     工具层直连 + backend PoC replay 都拒（layer=roe / poe_replay）            PASS
2.4 探索偏置      无提示端点 2 → 有提示 5；未探测候选可见；无强制换工具字段                    PASS
2.5 BYOK（N-18）   无 key → waiting_user + 事件；配 key 恢复；**错 key 仍 running = DEGRADED**  DEGRADED
```

## 1. 跨步骤占位符（PH-01..02）

实现：`app/runtime/placeholder.py`（解析器）+ `app/runtime/executor.py` 注入（compile_args 之后、执行之前）
+ `app/runtime/service.py` 接线（本轮补）。

接线方式（本轮新增）：

```text
self._step_history[task_id]  ← 最近 20 步的 observation（进程内，不新增表）
executor.execute(..., history=..., session=context.session or {})
observation["placeholders_resolved"] → 事件 compiled_args.placeholders_resolved
```

实测：

```text
python scripts/e2e/verify_ph.py --all
[PASS] PH-01 三步走通，第 2/3 步参数全部由占位符解析
      step2_resolved=['step1.body.token'] step3_resolved=['step2.body.session']
      flag=FLAG{placeholder_chain_0k}
[PASS] PH-02 未定义 → error=placeholder_undefined，available 10 项（不静默替换空串）
[PASS] PH-03 循环引用 → error=placeholder_cycle（不抛递归栈）
SUMMARY cases=3 failed=0

python -m pytest tests/test_placeholder.py -q   → 15 passed
powershell -File scripts\acceptance.ps1 -Stage PH
结果: PASS=2 FAIL=0 -> docs/evidence/acceptance/PH-20261210_040744.json
```

已知边界：`_step_history` 是进程内状态，**重启后占位符历史从空开始**（会显式报
placeholder_undefined，不会给出错值）。已登记到 `docs/00-LIMITS-AND-EXCLUSIONS.md`。

## 2. 结论回注任务树（TREE-01..02）

```text
python scripts/e2e/verify_tree.py --all
[PASS] TREE-01 edges=3 confirmed=2 dead=1 context_edges=3（IDOR 靶场真判：confirmed/confirmed/refuted）
[PASS] TREE-02 负向：无 evidence 的结论被拒 reason=edge_without_evidence，树不变
[PASS] TREE-03 safe 靶场 refuted → 落 pivot 边（带证据与原因）
SUMMARY cases=3 failed=0

python -m pytest tests/test_tree_feedback.py -q  → 11 passed
powershell -File scripts\acceptance.ps1 -Stage TREE
结果: PASS=2 FAIL=0 -> docs/evidence/acceptance/TREE-20261210_040816.json
```

## 3. ROE 两路径（ROE-01..04 / N-29）

```text
python scripts/e2e/verify_roe.py --all
[PASS] ROE-01 无交战调 construct 工具 → blocked=True rule=roe.no_engagement connections=0（本地 listener 实测）
[PASS] ROE-02 合法交战 → 放行且真连上（connections=1）
[PASS] ROE-03 负向：超范围/过窗 replay 均 409，事件 layer=poe_replay（expired_code=engagement_out_of_window）
[PASS] ROE-04 active + 窗口内 + 范围内 → replay 真发（upstream=200 matched=True）
SUMMARY cases=4 failed=0

python -m pytest tests/test_roe_tool_gate.py -q                 → 9 passed
mvn -Dtest=RoeReplayGateTest test  （backend，本轮重建后跑）      → Tests run: 4, Failures: 0  BUILD SUCCESS
mvn -Dtest=TaskPocServiceTest test                            → Tests run: 6, Failures: 0  BUILD SUCCESS
powershell -File scripts\acceptance.ps1 -Stage ROE
[PASS] ROE-01..04
结果: PASS=4 FAIL=0 -> docs/evidence/acceptance/ROE-20261210_040823.json
```

## 4. 探索偏置（EXP-01..02 / DEV-03）

```text
python scripts/e2e/verify_exp.py --all
[PASS] EXP-01 with_hint=[5,5,5] without=[2,2,2]（无提示仍 2 个端点；有提示 3/3 次 ≥3）
[PASS] EXP-02 explored=2 unexplored=5 stagnation=True（context dump 里有未探测候选）
[PASS] EXP-03 10 步同 path：hints=9 max_chars=552 violations=0（没有 force_tool/switch_tool 之类强制字段）
SUMMARY cases=3 failed=0

python -m pytest tests/test_coverage_bias.py -q   → 11 passed
powershell -File scripts\acceptance.ps1 -Stage EXP
结果: PASS=2 FAIL=0 -> docs/evidence/acceptance/EXP-20261210_040813.json
```

口径：EXP 是**离线回放**（把 observation 序列喂给 projection），不是真 LLM 自主跑；
它证明"上下文里有覆盖度提示/未探测候选/停滞提示"，不证明"模型一定换面"（后者要真模型预算，见 Phase 7 ⑦⑧）。

## 5. BYOK（N-18）

```text
python scripts/e2e/verify_byok.py --all
[PASS] BYOK-01 无 key：before=planning → running(1 tick) → waiting_user，missing_events=1
[PASS] BYOK-02 事件 payload 带 action=open_ai_settings + 中文提示
[PASS] BYOK-03 配 key 后 1 tick → state=running + 真实 http 证据（http://127.0.0.1:18182/ 404）
[DEGRADED] BYOK-04 错 key 后 state=running（期望 waiting_user 或明确失败态）
SUMMARY cases=4 failed=0（cases 计数含 DEGRADED，判定不许当 PASS）
```

BYOK-04 的处置（不是"已修复"）：

- 本轮已加一层兜底：`worker.py` 的 step 异常处理新增 `_is_llm_auth_error()` +
  `_handoff_invalid_credentials()`（401/403/无效 key → `waiting_user` + 事件
  `llm_credentials_invalid`）；单测 `tests/test_byok_invalid_key.py` **12 passed**。
- 但实测仍然 DEGRADED：**错 key 时异常没有冒到 worker** —— provider 侧把 401 吞掉并回落成
  确定性推理，于是任务照常 running 且产出 evidence。
- 缺什么：provider/runner 边界上"401/403 必须抛（或必须置 waiting_user）"的分支。
  改这里会动到 N-16 有意保留的"离线确定性 fixture"路径，属需要单独评估的改动，本轮不动。
- 登记：`docs/00-DEFECTS.md`（BYOK-04）+ 本报告 §5。

## 6. 测试汇总

```text
python -m pytest tests/test_placeholder.py tests/test_coverage_bias.py tests/test_roe_tool_gate.py \
  tests/test_tree_feedback.py tests/test_byok_invalid_key.py -q
-> 58 passed
backend: RoeReplayGateTest 4/4、TaskPocServiceTest 6/6
```

## 7. 失败 / 降级明细

| 项 | 状态 | 现象 / 复现 | 处置 |
|---|---|---|---|
| BYOK-04 | **DEGRADED** | `python scripts/e2e/verify_byok.py --all` → `[DEGRADED] BYOK-04 ... got=state=running` | 记录 + 兜底代码 + 单测；真修需动 provider 边界（见 §5） |
| 占位符跨进程 | 已登记限制 | 重启后 `{{stepN.x}}` 报 undefined | `_step_history` 进程内；不新增表 |
