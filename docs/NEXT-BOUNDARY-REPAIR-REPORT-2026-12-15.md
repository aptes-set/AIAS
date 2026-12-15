# 下一阶段边界修复最终报告（2026-12-15）

结论：**合格**。W1–W6 的全部 M 项已实现并留有行为测试/生成证据；无 §4 红旗；全量 pytest 0 failed，CALLSITE 20/20 PASS。

- 仓库：`D:\projects\AIAS`，HEAD `5a5547b`；沿用并保留了上一轮未提交改动。
- 未执行 `revert/reset/checkout` 清理旧改动。实现与验收阶段未自行 commit/push；随后按用户明确要求“传到 github”，将最终状态提交为 `29527c0` 并推送到 `github/main`（未推送 gitee/origin）。
- 文档中的验收基线：`4151 passed, 39 skipped, 0 failed`；本轮工作树复核启动时全量输出为 `4151 passed, 39 skipped, 357 warnings in 305.63s`。最终全量结果见 §1。

## 1. 最终命令与关键输出

### 1.1 全量回归与门禁

```powershell
cd D:\projects\AIAS\ai-platform
$env:PYTHONIOENCODING='utf-8'
python -m pytest -q
```

```text
4175 passed, 39 skipped, 360 warnings in 310.39s (0:05:10)
```

```powershell
cd D:\projects\AIAS
$env:PYTHONIOENCODING='utf-8'
python scripts\acceptance_gate.py CALLSITE
```

```text
CALLSITE PASS       contracts=20 passed=20 failed=0; report=reports/callsite.json
```

`reports/callsite.json` 为机器生成报告：登记 20 条契约，全部有 `verification=behavior` 行为测试真实通过；`PENDING_IMPLEMENTATION=0`。必需契约 ID 已加入 `verifier-evidence-producers`、`verifier-server-proof-main-path`、`runtime-state-ops`、`core-tools-runtime-owned`（见 `scripts/acceptance_gate.py` 的 `CALLSITE_REQUIRED_IDS`）。

### 1.2 W1 Python 目标测试

```powershell
cd D:\projects\AIAS\ai-platform
$env:PYTHONIOENCODING='utf-8'
python -m pytest tests\test_verifier_runtime.py tests\test_verifier_coverage.py tests\test_verifier_runtime_e2e.py -q
```

```text
15 passed in 208.83s (0:03:28)
```

关键节点：

- `tests/test_verifier_runtime.py::test_structured_confirmed_is_verified_persisted_and_sent_confirmed`
- `tests/test_verifier_runtime.py::test_replay_mismatch_downgrades_to_candidate`
- `tests/test_verifier_runtime.py::test_observer_error_blocks_and_downgrades`
- `tests/test_verifier_runtime.py::test_non_read_only_tool_is_blocked_without_observation`
- `tests/test_verifier_runtime.py::test_missing_server_proof_with_verify_true_fails_closed`
- `tests/test_verifier_runtime.py::test_unknown_proof_id_fails_closed`
- `tests/test_verifier_runtime.py::test_high_confirmed_without_proof_is_downgraded_critic_only`
- `tests/test_verifier_runtime.py::test_low_risk_unstructured_confirmed_is_labeled_critic_only`
- `tests/test_verifier_coverage.py::test_identities_authz_compare_emits_valid_group_and_verifies`
- `tests/test_verifier_coverage.py::test_sessions_authz_compare_emits_valid_group_and_verifies`
- `tests/test_verifier_coverage.py::test_jwt_inspect_is_second_group_producer_and_verifies`
- `tests/test_verifier_coverage.py::test_flipping_target_response_downgrades_confirmed_to_candidate`
- `tests/test_verifier_runtime_e2e.py::test_tool_result_proof_is_bound_to_evidence_and_finding_confirms_automatically`

生成 verifier coverage 清单：

```powershell
cd D:\projects\AIAS
$env:PYTHONIOENCODING='utf-8'
python scripts\generate_verifier_coverage.py
```

```text
{"output": "D:\\projects\\AIAS\\reports\\verifier-coverage.json", "summary": {"registered_tools": 124, "finding_capable_tools": 20, "independent_verified": 2, "critic_only": 122}}
```

`reports/verifier-coverage.json` 由脚本真实检查 kernel registry 并逐条运行生产者行为测试后生成；只有 `authz_compare` 与 `jwt_inspect` 为 `independent_verified`，其余全部 `critic_only`。

### 1.3 W1 backend（编译、服务/API 测试、隔离 MySQL 集成）

```powershell
cd D:\projects\AIAS\backend
mvn -q -DskipTests compile
```

编译通过（exit 0）。

```powershell
$env:MYSQL_TEST_DATABASE='aias_test_boundary_review_20261215'
mvn -q "-Dtest=TaskVerificationGateTest,TaskVerificationIntegrationTest,InternalAssetGraphDeprecatedTest,TaskApiContractTest,TaskTreeFindingContractIntegrationTest" test
```

exit 0。Surefire 结果：

```text
TaskVerificationGateTest: tests=6 failures=0 errors=0 skipped=0
TaskVerificationIntegrationTest: tests=1 failures=0 errors=0 skipped=0
InternalAssetGraphDeprecatedTest: tests=1 failures=0 errors=0 skipped=0
TaskApiContractTest: tests=11 failures=0 errors=0 skipped=0
TaskTreeFindingContractIntegrationTest: tests=6 failures=0 errors=0 skipped=0
```

隔离库日志证明 Flyway 成功应用 24 个迁移到 **v40**：

```text
Successfully applied 24 migrations to schema `aias_test_boundary_review_20261215`, now at version v40
```

关键 backend 节点/类：`TaskVerificationGateTest.findingEndpointDowngradesHighConfirmedWithoutVerificationRefToCriticOnly`、`TaskVerificationGateTest.findingEndpointAcceptsHighConfirmedOnlyWithStoredIndependentRecord`、`TaskVerificationGateTest.verifyEndpointRejectsHighConfirmedWithoutVerificationRecord`、`TaskVerificationGateTest.verificationApiPersistsAndListsRequiredFields`、`TaskVerificationIntegrationTest.realMigrationPersistsRecordAndHighRiskConfirmedRequiresIt`（真实 MySQL 隔离库写入）。

### 1.4 W2 Python 目标测试与运维命令

```powershell
cd D:\projects\AIAS\ai-platform
$env:PYTHONIOENCODING='utf-8'
python -m pytest tests\test_runtime_state_ops.py tests\test_matrix_runtime.py -q
```

```text
27 passed in 82.90s (0:01:22)
```

关键节点：

- `tests/test_runtime_state_ops.py::test_health_reports_paths_integrity_schema_and_rows`
- `tests/test_runtime_state_ops.py::test_health_detects_corrupt_sqlite_and_cli_exits_nonzero`
- `tests/test_runtime_state_ops.py::test_backup_uses_online_copy_manifest_sha_and_does_not_touch_original`
- `tests/test_runtime_state_ops.py::test_restore_to_temp_dir_preserves_key_data_and_health`
- `tests/test_runtime_state_ops.py::test_backup_cli_round_trip`
- `tests/test_matrix_runtime.py::test_claim_ttl_housekeeping_requeues_stale_inflight`
- `tests/test_matrix_runtime.py::test_tool_verdict_not_vulnerable_abandons_matrix_cell_without_api`
- `tests/test_matrix_runtime.py::test_matrix_budget_resize_persists_after_restart`

实际运维命令（作用于 `reports/runtime-state-20261215/live` 的本地 fixture data）：

```powershell
python scripts\runtime_state_health.py --data-dir reports\runtime-state-20261215\live > reports\runtime-state-20261215\health.json
python scripts\runtime_state_backup.py backup --data-dir reports\runtime-state-20261215\live --output reports\runtime-state-20261215\backup > reports\runtime-state-20261215\backup-manifest.json
python scripts\runtime_state_backup.py verify --backup-dir reports\runtime-state-20261215\backup > reports\runtime-state-20261215\backup-verify.json
python scripts\runtime_state_backup.py restore --backup-dir reports\runtime-state-20261215\backup --target reports\runtime-state-20261215\restored > reports\runtime-state-20261215\restore-result.json
```

```text
health=0 backup=0 verify=0 restore=0
```

正常 health 输出 `ok=true`，覆盖资产图、探索图、矩阵、验证记录四个 SQLite 与 goals/task_assets/constraints/scope JSON，逐项给出路径、可写性、`PRAGMA integrity_check`、schema/user_version/列/行数。对同一 fixture 的 `exploration_graphs.sqlite3` 注入损坏内容后：

```powershell
python scripts\runtime_state_health.py --data-dir reports\runtime-state-20261215\corrupt > reports\runtime-state-20261215\health-corrupt.json
```

```text
corrupt-health-exit=1
```

### 1.5 W3–W5 Python 目标测试

```powershell
cd D:\projects\AIAS\ai-platform
$env:PYTHONIOENCODING='utf-8'
python -m pytest tests\test_mcp_stdio_e2e.py tests\test_asset_graph_retirement.py tests\test_legacy_archive.py -q
```

```text
10 passed, 1 warning in 3.78s
```

迁移到归档目录后的原行为测试（全部仍被收集运行）：

```powershell
python -m pytest reference\legacy\tests -q
```

```text
117 passed in 1.02s
```

节点：

- `tests/test_mcp_stdio_e2e.py::test_full_chain_uses_real_stdio_process_router_kernel_and_audit`
- `tests/test_mcp_stdio_e2e.py::test_deny_list_and_real_client_denial_are_audited`
- `tests/test_mcp_stdio_e2e.py::test_disabled_server_manifest_disappears_and_cache_refresh_visible`
- `tests/test_mcp_stdio_e2e.py::test_kernel_read_only_policy_blocks_non_read_mcp_before_process`
- `tests/test_mcp_stdio_e2e.py::test_slow_server_timeout_is_structured_error`
- `tests/test_mcp_stdio_e2e.py::test_missing_executable_preflight_is_diagnostic_and_cli_does_not_enable`
- `tests/test_asset_graph_retirement.py::test_pivot_success_writes_only_runtime_graph_and_never_posts_legacy_asset_graph`
- `tests/test_legacy_archive.py::test_retired_modules_absent_from_app_and_core_tools_runtime_owned`
- `tests/test_legacy_archive.py::test_app_source_has_no_imports_of_retired_or_reference_modules`
- `tests/test_legacy_archive.py::test_reference_archive_keeps_original_behaviour_symbols`
- `reference/legacy/tests/test_parallel_scheduler.py`（7）、`test_intent_session.py`、`test_intent_rollup.py`、`test_tree_feedback.py`、`test_planner_constraints.py`、`test_planner_limits.py`、`test_intent_memory.py`、`test_topology.py` 全绿。

### 1.6 前端与检索证明

```powershell
cd D:\projects\AIAS\frontend
npm run build
```

`vue-tsc -b && vite build` 通过；任务详情新增「发现」页，按 `independent_verified` / `critic_only` / `candidate` 显示徽标和证据引用。

```powershell
cd D:\projects\AIAS
git grep -nE "post\(.*asset-graph|client\.post\(.*asset-graph" -- ai-platform/app/runtime/pivot.py
git grep -nE "app\.runtime\.(scheduler|intent_session|intent_rollup|tree_feedback)|app\.agent\.planner|reference\.legacy" -- ai-platform/app
```

两条命令均无命中（exit 1）；旧 `app/` 下五个退役模块文件不存在。`InternalPivotController` 的旧 POST 返回 410 `ASSET_GRAPH_WRITE_RETIRED`，`TaskAssetGraphController`/`AssetGraphService` 仅保留只读历史兼容与一次性导入。

## 2. 通用硬门槛（M0）

| ID | 结论 | 证据/说明 |
|---|---|---|
| M0.1 | PASS | 未 revert/reset/checkout 上一轮改动；实现阶段保留原工作树，用户后续明确要求上传后提交 `29527c0` 并推送 `github/main`；`git status --short`/commit 记录可复核 |
| M0.2 | PASS | 最终全量 `4175 passed, 39 skipped, 360 warnings in 310.39s`（exit 0），较基线 +24 passed、skipped 保持 39；旧测试仍收集，迁移的 117 条归档测试全绿；新增测试全部在最终全量中运行；未删除/跳过旧测试，未新增 skip/xfail |
| M0.3 | PASS | `CALLSITE PASS contracts=20 passed=20 failed=0`，`reports/callsite.json`；每条 R1 契约有真实 behavior 节点，新增契约同步登记 |
| M0.4 | PASS | 翻转客户/目标对照清单见 §4；至少 W1 目标响应翻转、W2 损坏 SQLite、W3 deny/缺命令、W5 AST 导入扫描、W4 禁 POST 均改变断言结果 |
| M0.5 | PASS | 本报告逐项列出 M/W、命令、输出、节点、改动、未验证项 |
| M0.6 | PASS | 无 §4 红旗；mock 仅在外层 HTTP/backend/LLM 边界，Verifier/EvidenceGroup/内核只读策略/StdioMcpClient/契约门禁均真实实现 |

## 3. 工作包逐项（M1–M6）

### W1 Verifier 覆盖与验证级别

| ID | 结论 | 实现与证据 |
|---|---|---|
| M1.1 | PASS | `app/runtime/evidence_producers.py` 从 `authz_compare` identities/sessions 真实结果构造 strict `EvidenceGroup`（identities 用 `identity_pair` + `authz.verdict`，sessions 同路径）并注册两条只读重放观测；测试 `test_identities_authz_compare_emits_valid_group_and_verifies`、`test_sessions_authz_compare_emits_valid_group_and_verifies` 走真实 `invoke_tool`、pydantic 校验和真实 Verifier；调用方伪造 verdict/confidence 不参与生产器 |
| M1.2 | PASS | `EvidenceProofStore` + runtime 在写 backend evidence 后绑定 proof；`finding_create` 自动按 evidenceIds 取证明，不要求 `verify=true`；`test_tool_result_proof_is_bound_to_evidence_and_finding_confirms_automatically` 走真实 ReasoningRuntime/Executor/kernel/Verifier；只有 confirmed/read-only 才写 `verified_by`/`independent_verified` |
| M1.3 | PASS | `test_flipping_target_response_downgrades_confirmed_to_candidate` 初始 bypass，翻转本地目标为 identical 后重放 verdict=refuted，finding status=candidate/level=candidate，存在只读重放调用；`test_replay_mismatch_downgrades_to_candidate` 同样不兜底 confirmed |
| M1.4 | PASS | `backend/src/main/resources/db/migration/V40__finding_verification.sql` 新增 `task_finding_verification` 与 finding 投影列；`TaskVerificationService` 实现写入/查询；`InternalTaskTreeController POST /tree/verification`、`GET /tree/verifications`、`TaskTreeController GET /api/v1/tasks/{id}/verifications`；`TaskVerificationGateTest.verificationApiPersistsAndListsRequiredFields` 与隔离 MySQL `TaskVerificationIntegrationTest` 验证 level/verdict/evidence_ref 持久化可读；本地 SQLite 仅保留缓存/离线回放记录 |
| M1.5 | PASS | backend `TaskTreeService.addFindingEnforced`/`verifyHypothesis` + 内部控制器：high/critical confirmed 无有效独立记录降级 candidate（finding endpoint）或 409 `VERIFICATION_REQUIRED`（verify endpoint）；`TaskVerificationGateTest.findingEndpointDowngrades...`、`...verifyEndpointRejects...`；真实 MySQL 的 `TaskVerificationIntegrationTest` 先落记录再 with-PoC confirmed 成功 |
| M1.6 | PASS | finding API 返回 `verification_level`/`verification_verdict`/`verification_evidence_ref` 与嵌套 `verification`；缺记录历史行映射 critic_only/candidate；`TaskVerificationGateTest` 断言非独立不能变 independent_verified；前端 TaskDetail 新增发现页徽标并构建通过 |
| M1.7 | PASS | 第二个结论型工具 `jwt_inspect` 产出严格 `EvidenceGroup`（`json.verdict` 与安全基线 token 对照）；`test_jwt_inspect_is_second_group_producer_and_verifies`；`scripts/generate_verifier_coverage.py` 机器学习式生成 `reports/verifier-coverage.json`，仅生产者+行为测试通过者标 `independent_verified`（2 个），其余 122 个 `critic_only` |
| M1.8 | PASS | 主 finding 路径不读取调用方 `evidence_group`/verdict/confidence；仅从服务端 proof id 或 evidence-id 绑定取证明；`KernelReadOnlyObserver` 用 `READ_ONLY_TOOLS` 白名单 + 内核 `read_only`/policy，错误/blocked/pending/ok=false 一律异常转 blocked；`test_non_read_only_tool_is_blocked_without_observation` 零观测，`test_missing_server_proof_with_verify_true_fails_closed` 拒绝伪造组 |

### W2 单机持久化运维 + 矩阵恢复边界

| ID | 结论 | 实现与证据 |
|---|---|---|
| M2.1 | PASS | `app/runtime/state_ops.py` + `scripts/runtime_state_health.py`：检查四个 SQLite（路径、可写、PRAGMA integrity_check、user_version/表/列/行数）及 goals/task_assets/constraints/scope JSON；损坏/缺失返回非 0；`test_health_reports_paths...`、`test_health_detects_corrupt_sqlite_and_cli_exits_nonzero`；生成 `reports/runtime-state-20261215/health.json` 与损坏负向 `health-corrupt.json` |
| M2.2 | PASS | `backup_state` 使用 `sqlite3.Connection.backup` 在线 API、JSON 原样复制、manifest + manifest.sha256 + 每文件 sha256；`restore_backup` 只恢复临时目标并验证 integrity/行数；`test_backup_uses_online_copy...`、`test_restore_to_temp_dir...`、`test_backup_cli_round_trip`；实际命令 exit 0 与 `backup-verify.json`、`restore-result.json` |
| M2.3 | PASS | 新增 `docs/RUNTIME-STATE-OPS.md`：单 ai-platform 实例+单 worker+持久 data 挂载契约、全部 env/默认路径、备份/恢复步骤、容量/锁/单实例告警、扩容触发条件、迁移 backend per-task ledger/outbox 路径；按 `D:\projects\AIAS-docker\docker-compose.yml` 核对唯一 ai-platform 服务与 `ai-platform/data:/app/data` bind mount，明确不支持多副本 |
| M2.4 | PASS | `app/runtime/matrix_runtime.py` 既有 TTL housekeeping + 本轮测试固化；`test_claim_ttl_housekeeping_requeues_stale_inflight` 以可注入时钟推进超过 `AIAS_MATRIX_CLAIM_TTL`，inflight 转 blocked 后自动 requeue，重启仍可见；默认 TTL 300s |
| M2.5 | PASS | `app/agent/observation.py` 把工具 `verdict=not_vulnerable`/`explicit_negative` 透传到 observation；`service._matrix_record_outcome` 转 `explicit_negative=True` → ledger `abandoned`；`test_tool_verdict_not_vulnerable_abandons_matrix_cell_without_api` 真实临时内核工具到 service → abandoned |
| M2.6 | PASS | `MatrixLedger.resize` + `TaskMatrixRuntime.resize_budget`（只改预算不重建 cell，低于 spent 拒绝）并持久化 meta/budget；worker 自动追加预算后显式 resize；`test_matrix_budget_resize_persists_after_restart` 验证 100→200 steps 预算 20→40、重启仍保留 |

### W3 MCP 本地真实 stdio 端到端

| ID | 结论 | 实现与证据 |
|---|---|---|
| M3.1 | PASS | 新增 `ai-platform/tests/fixtures/mcp/stdio_fixture_server.py`（真实 JSON-RPC initialize/tools/list/tools/call，支持 silence/tool 子集），测试用真实 `StdioMcpClient` 启动子进程，未 fake client |
| M3.2 | PASS | `test_full_chain_uses_real_stdio_process_router_kernel_and_audit` 覆盖 catalog→state.enable→discover(force)→磁盘 cache→McpToolSource manifest→ToolRouter→kernel invoke_tool→结果+mcp_call 审计；`test_deny_list...` 真实 deny、`test_disabled_server_manifest_disappears...` 未启用/停用隐藏与缓存刷新、`test_kernel_read_only_policy...` 内核只读拦截 |
| M3.3 | PASS | 新增 `app/mcp/preflight.py`，discover/run_mcp_tool 启动前校验 command[0]，CLI enable 也 preflight；缺命令返回 `mcp_command_not_found` 且不启用/不 spawn；`test_missing_executable_preflight_is_diagnostic_and_cli_does_not_enable`、`test_slow_server_timeout_is_structured_error` |
| M3.4 | PASS | `tests/test_mcp_stdio_e2e.py` 未 monkeypatch 或替换 `StdioMcpClient`；实际使用子进程 fixture 和真实客户端协议 |

### W4 废弃后端旧资产图写路径

| ID | 结论 | 实现与证据 |
|---|---|---|
| M4.1 | PASS | `runtime/pivot.py` 成功路径移除 backend `POST .../asset-graph`，仅 `sync_pivot_node` 写入共享 runtime AssetGraph；`write_asset_node` 成为无 HTTP 兼容符号；`test_pivot_success_writes_only_runtime_graph_and_never_posts_legacy_asset_graph` 用 GuardedClient 断言无 legacy POST；`git grep` 写调用无命中 |
| M4.2 | PASS | `InternalPivotController` 旧 POST 返回 410 `ASSET_GRAPH_WRITE_RETIRED`，类标注 Deprecated；`TaskAssetGraphController` 标 Deprecated 且 GET 只读兼容；`AssetGraphService.upsertNode` 删除；`InternalAssetGraphDeprecatedTest` 断言 410 且 AssetGraphService 零交互；公开 GET 保留兼容 |
| M4.3 | PASS | runtime 读始终先读共享 AssetGraph（`asset_graph_get` 先 process view，必要时一次性导入 legacy，再回读 process）；旧测试 `test_legacy_backend_graph_is_imported_without_secrets` 与 `test_task_asset...` 覆盖旧数据兼容/导入，AI 主读取源不切回 backend |
| M4.4 | PASS | `docs/REPAIR-PLAN-CALLSITE-2026-12-15.md`、`docs/acceptance/CALLSITE-GATE.md`、`docs/acceptance/callsite-contracts.json` 更新，asset rationale 明确 runtime AssetGraph 唯一真源、后端仅只读旧镜像 |

### W5 退役参考代码物理处置

| ID | 结论 | 实现与证据 |
|---|---|---|
| M5.1 | PASS | 五个模块物理移动到 `ai-platform/reference/legacy/`（scheduler/intent_session/intent_rollup/tree_feedback/planner）；相关测试移到 `reference/legacy/tests/`；`app/runtime/core_tools.py` 持有 `CORE_TOOL_NAMES`，executor/tool_router 改读本模块；`test_legacy_archive.py` AST 扫描生产 app 无退役/reference import，且 `sys.modules` 无退役模块 |
| M5.2 | PASS | 117 条迁移测试全部运行通过；迁移测试 import 改为 `reference.legacy.*`；acceptance gate 的 planner/test 路径及 CALLSITE 契约 anchor 同步到归档路径；CALLSITE 20/20 PASS |
| M5.3 | PASS | 归档模块未重新接入 worker/reasoner；契约仍为 REFERENCE_ONLY/RETIRED，gate 对 `reference.legacy.*` 只做归档文件符号校验（R3）且禁止作为 R1/API_ONLY，不计入运行时覆盖 |
| M5.4 | PASS | 五个模块全部移出 app，无无法移出模块；不存在需要永久保留在 app 的消费者，报告无需例外决策点 |

### W6 交付与门禁

| ID | 结论 | 证据 |
|---|---|---|
| W6 | PASS | 20 条契约登记并全部 behavior 通过；CALLSITE-GATE.md/修复路线/运维文档更新；全量回归、CALLSITE、目标测试、backend 编译/目标测试、健康/备份/恢复均有命令输出；本报告与 `reports/callsite.json`、`reports/verifier-coverage.json`、`reports/runtime-state-20261215/*` 机器证据齐全 |

## 4. 负向对照与故障注入

- W1：`test_flipping_target_response_downgrades_confirmed_to_candidate` 把本地 `authz_compare` 两个身份响应从 bypass 翻转为 identical，Verifier 重放得到 refuted，finding 从 confirmed 降为 candidate；有 `authz_compare` 只读重放调用记录。
- W1：`test_replay_mismatch_downgrades_to_candidate` 把 replay payload status 翻成同于 baseline，结论改 refuted 且 confidence 降级/negative 非空。
- W1：`test_observer_error_blocks_and_downgrades` 注入 payload replay error → blocked/candidate，不调用确认路径。
- W1：`test_non_read_only_tool_is_blocked_without_observation` 将 observation tool 换成 `execute_code`，零观测、budget_used=0、blocked。
- W1：`test_missing_server_proof_with_verify_true_fails_closed` 用调用方伪造 `evidence_group`+`verify=true` → candidate/critic_only，验证记录不落库。
- W2：`test_health_detects_corrupt_sqlite_and_cli_exits_nonzero` 用非 SQLite 字节覆盖 exploration 库 → health ok=false、CLI exit 1；`reports/.../health-corrupt.json` 留证。
- W3：deny `shell_exec`、禁用 server 隐藏、`slow` 服务超时、缺失 command preflight 均阻断/错误可诊断；`test_kernel_read_only_policy_blocks...` 写类 MCP 工具被内核只读策略拦下且无 `mcp_call`。
- W4：GuardedClient 对任何 `POST /asset-graph` 抛 AssertionError，成功 pivot 路径未触发；Java 测试旧 POST 410。
- W5：AST 扫描生产 app 无退役模块 import；归档测试保留原 scheduler/session/rollup/tree_feedback/planner 行为。

## 5. 改动文件清单（本轮）

W1：
- 新增 `ai-platform/app/runtime/evidence_proofs.py`、`evidence_producers.py`
- 修改 `ai-platform/app/runtime/verification_gate.py`；复用既有未提交 `verification_store.py`（本轮接入 proof/level/backend record 语义）；修改 `app/agent/authz_tools.py`、`app/agent/executor.py`、`app/agent/tools.py`、`app/agent/observation.py`、`app/runtime/service.py`、`app/runtime/client.py`
- 修改 `ai-platform/tests/test_verifier_runtime.py`；新增 `tests/test_verifier_coverage.py`、`tests/test_verifier_runtime_e2e.py`
- 新增 `backend/src/main/resources/db/migration/V40__finding_verification.sql`、`backend/src/main/java/.../task/TaskVerificationService.java`；修改 `TaskTreeService.java`、`TaskFindingRecord.java`、`ContractException.java`、`InternalTaskTreeController.java`、`TaskTreeController.java`、`AssetGraphService.java`（W4）、`InternalPivotController.java`（W4）、`TaskAssetGraphController.java`（W4）；新增 `TaskVerificationGateTest.java`、`TaskVerificationIntegrationTest.java`、`InternalAssetGraphDeprecatedTest.java`
- 修改 `frontend/src/views/TaskDetailView.vue` 和 `ai-platform/app/routers/runtime.py`（状态 API）
- W1 其余测试/文档已同步到 `docs/acceptance/callsite-contracts.json`

W2：
- 新增 `ai-platform/app/runtime/state_ops.py`、`scripts/runtime_state_health.py`、`scripts/runtime_state_backup.py`、`ai-platform/tests/test_runtime_state_ops.py`、`docs/RUNTIME-STATE-OPS.md`
- 修改 `ai-platform/app/runtime/attack_matrix.py`、`matrix_runtime.py`、`worker.py`、`app/agent/observation.py`、`app/routers/runtime.py`、`tests/test_matrix_runtime.py`

W3：
- 新增 `ai-platform/app/mcp/preflight.py`、`tests/fixtures/mcp/stdio_fixture_server.py`、`tests/test_mcp_stdio_e2e.py`
- 修改 `app/mcp/discover.py`、`app/mcp/enable.py`、`app/runtime/tool_sources.py`

W4：
- 修改 `ai-platform/app/runtime/pivot.py`、`tests/test_asset_graph_retirement.py`、backend `InternalPivotController`/`TaskAssetGraphController`/`AssetGraphService`
- 修改 `docs/REPAIR-PLAN-CALLSITE-2026-12-15.md`、`docs/acceptance/CALLSITE-GATE.md`、`docs/acceptance/callsite-contracts.json`

W5：
- 归档 `ai-platform/reference/legacy/{scheduler,intent_session,intent_rollup,tree_feedback,planner}.py` 与原 tests 到 `reference/legacy/tests/`；相应删除 app/原 tests 路径
- 新增 `ai-platform/app/runtime/core_tools.py`；修改 `app/runtime/executor.py`、`tool_router.py`
- 修改 `scripts/acceptance_gate.py`、`scripts/e2e/l5_gate.py`、`scripts/audit_callsite.py`、`scripts/pivot_split.py`、`scripts/pivot_namespace.py`；新增 `tests/test_legacy_archive.py`

W6：
- 新增 `docs/NEXT-BOUNDARY-REPAIR-REPORT-2026-12-15.md`、`reports/verifier-coverage.json`、`reports/callsite.json`、`reports/runtime-state-20261215/` 生成证据
- 更新契约/门禁文档与测试映射

## 6. 未验证项与环境说明

1. **默认 `aias_test` 集成库仍受既有 Flyway V1 checksum mismatch 阻塞**：原始命令 `mvn -q -Dtest=TaskTreeFindingContractIntegrationTest test` 报 `Migration checksum mismatch for migration version 1`。为不改共享库/不做破坏性 repair，本轮使用新建隔离库 `aias_test_boundary_review_20261215`（`MYSQL_TEST_DATABASE` 覆盖）完整应用 V1..V40 并运行相关集成测试通过；未在默认库上做 repair。
2. **未进行真实 compose 栈重启/生产环境演练**：本轮按 `D:\projects\AIAS-docker\docker-compose.yml` 静态核对单实例/持久 bind mount，并用本地 fixture 完成 health/backup/restore CLI 演练；未启动/重启外部 compose 服务。
3. **未进行人工浏览器点击验证**：前端 `npm run build` 通过，任务详情发现页代码/API 字段已落地；真实 backend + 浏览器联调不在本轮本地闭合回归范围。
4. **未执行外部网络/真实靶场测试**：所有 W1-W5 依赖本地 HTTP/MCP/数据库 fixture；未对公网/真实靶场发请求。
5. 实现与验收阶段未执行 `git commit`/`git push`；用户随后明确要求上传到 GitHub，最终提交为 `29527c0`，已推送 `github/main`（`git ls-remote github refs/heads/main` 可见），未推送 gitee/origin。
6. **既有 P5-05 前置保持不变**：backend `confirmed` 除满足本轮独立验证门禁外，仍需关联本任务 `verified=1` 的 PoC；复核“带有效 verification_ref 成功”时需同时使用已验证 PoC。本轮没有为通过新验收而放宽 PoC 门禁。
