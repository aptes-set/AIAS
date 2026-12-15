# CALLSITE 契约门禁

`c_CALLSITE` 是 `scripts/acceptance_gate.py` 里的独立检查，用来替代「import 存在 = 已接线」的 `c_WIRING` 口径（`c_WIRING` 语义保持不变）。它读取版本化契约登记表 [callsite-contracts.json](callsite-contracts.json)，把每条契约同时对照：

1. `scripts/audit_callsite.py` 的静态可达性判定：`R1` 运行时可达 / `R2` 仅 API·数据管道 / `R3` 仅测试 / `R4` 孤立；
2. `verification=behavior` 契约声明的 pytest 用例——真的运行，不手写 PASS。

当前登记了 20 条契约，全部已通过（0 条 `PENDING_IMPLEMENTATION`）；契约状态与行为证据以 `callsite-contracts.json` 为准，没有 known-gaps 白名单。

## 运行

```powershell
cd D:\projects\AIAS
$env:PYTHONIOENCODING = 'utf-8'

# 只跑 CALLSITE（当前预期：exit 0，20/20 PASS）
python scripts\acceptance_gate.py CALLSITE

# 只评估、不写 reports/callsite.json；审计报告也不会被重写
python scripts\acceptance_gate.py CALLSITE --no-side-effects

# 查看是否进入门禁与阶段
python scripts\acceptance_gate.py --list

# 门禁自身单测（fake registry / 纯函数）
cd ai-platform
python -m pytest tests\test_acceptance_callsite_gate.py -q
```

普通运行会写出机器可读报告 `reports/callsite.json`，包含每条契约的声明状态、静态实际状态（`actual_status`）、每个 anchor 的判定/调用方/路径、行为测试的通过状态与尾日志、以及 `errors`。`--no-side-effects` 仅跳过该报告的写出，仍然执行完整评估并返回真实退出码。`audit_callsite.analyze()` 是纯分析入口，不会写 `docs/AUDIT-CALLSITE-2026-12-15.md`、`reports/audit-callsite-2026-12-15*.{json,md}`。

## 状态语义

| status | 通过条件 | 失败示例 |
|---|---|---|
| `R1` | 每个 anchor 静态判定为 `R1`；必须 `verification=behavior` 且声明的行为测试全部真实通过 | anchor 只有 import / 仅测试可达（`R3`/`R4`）→ FAIL |
| `API_ONLY` | 每个 anchor 静态判定为 `R2`（API/数据管道）且不能是 `R1` | 声明 API_ONLY 但 anchor 已变 `R1` → FAIL |
| `REFERENCE_ONLY` | 每个 anchor 只在 `R3`/`R4`（参考实现/测试可达），不进入运行时或 API | anchor 变成 `R1`/`R2` → FAIL |
| `RETIRED` | 每个 anchor 只在 `R3`/`R4`，视为已退役 | anchor 重新进入运行时/API → FAIL |
| `PENDING_IMPLEMENTATION` | 永远 FAIL，直到实现、补行为测试并显式升级状态 | 当前无此状态条目；新增占位条目仍按 FAIL 处理 |

其他硬性失败条件：

- 登记表缺失/不可解析、`schema_version != 1`、`contracts` 为空；
- 必需契约缺失（`CALLSITE_REQUIRED_IDS`：goals-in-reasoner、userintent-propagation、custom-mcp-skill-tool-plane、task-assets-api-only、task-assets-in-context、runtime-asset-view、scheduler/intent-session/intent-rollup/tree-feedback reference-only、legacy-planner-retired、asset-unification、exploration-provenance、verifier、verifier-evidence-producers、verifier-server-proof-main-path、runtime-state-ops、core-tools-runtime-owned、matrix）；
- anchor 的模块未知（`unknown_module`）或符号不存在（`missing_anchor`）；`must_path` 不存在或不在 anchor 的 R1 路径上；
- `REFERENCE_ONLY` / `RETIRED` 契约允许 anchor 指向 `reference.legacy.*` 归档文件：gate 只做文件 AST 符号存在性校验并记为 R3，绝不把它算运行时可覆盖；同一归档 anchor 若声明成 R1/API_ONLY 直接 FAIL；
- 行为测试文件不存在或 pytest 节点失败/未运行；
- `decision_date` 在未来、`review_by` 已过期、登记表 `reviewed_at + review_ttl_days` 已过期（当前为 90 天）；
- `previous_status` 比当前 `status` 更强（降级）但缺少完整的 `downgrade_approval`（`approved_by` / `approved_on` / `reason`）。

## 登记一条契约

```json
{
  "id": "my-contract",
  "title": "一句话说明",
  "status": "R1",
  "verification": "behavior",
  "owner": "team/owner",
  "anchors": [{"module": "app.runtime.foo", "symbol": "Foo.bar"}],
  "must_path": ["app.runtime.foo.Foo.bar"],
  "behavior_tests": ["tests/test_foo.py::test_bar"],
  "rationale": "为什么是这个状态，证据是什么",
  "decision_date": "2026-12-15",
  "review_by": "2027-03-15"
}
```

- anchor 必须是审计公开符号（`ai-platform/app` 下不以 `_` 开头的 class/function/method）；Python 模块名 + 符号限定名，例如 `app.runtime.reasoner` + `Reasoner.decide`。
- `must_path` 可选；对 `R1` 契约，其中每个符号必须是 `R1` 且出现在至少一个 anchor 的审计 BFS 路径上。
- `behavior_tests` 的路径相对 `ai-platform/`；`verification=behavior` 时不能为空。静态 audit 无法建模动态工具源/任务字段的语义，这类契约必须靠行为测试证明。
- 每条契约必须带 `owner`、`rationale`、`decision_date`、`review_by`；过期复核会让门禁 FAIL，需要重新评审并更新日期。
- 任何状态降级（如 `R1 -> REFERENCE_ONLY`）必须在契约里附 `previous_status` 与 `downgrade_approval`，否则 FAIL。

## 与文档口径的关系

`docs/PROGRESS.md`、`docs/RELEASE-9.0.md`、`docs/FINAL-REPORT.md` 顶部的「100% / 真实完成度」曾经只反映静态实现 + 单元测试覆盖，不代表 AI 主循环运行时覆盖。三份文档顶部已加口径提示；历史章节与数字保留未删，以 [CALL-SITE 审计](../AUDIT-CALLSITE-2026-12-15.md) 和 [修复路线](../REPAIR-PLAN-CALLSITE-2026-12-15.md) 为准。
