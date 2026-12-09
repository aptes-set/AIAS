# 归档测试（P10，2026-12-09）

这些测试覆盖的是**已退役的旧控制面**：旧 `pentest` / `orchestrator` / `branches` /
`verification` / `authz` / `business` / `web` 算法栈，以及依赖 `app/routers/agent.py`
（未挂载的旧路由，P10 已删除）的 CP 系列 API 测试。它们 import 的 `app.agents.*`
在 P10 已物理删除。

## 为什么归档而不是删

- 保留“当年断言了什么”的历史，便于对照 P12 新判定器是否覆盖了同样的语义；
- 直接删除会让能力缺口（下面标 **能力缺口** 的几行）失去出处，也没法评估要不要补实现。

## 收集策略

`ai-platform/pytest.ini` 的 `norecursedirs = archive` 只在宿主生效：ai 容器只挂载
`app/tests/scripts/data/knowledge`，`/app/pytest.ini` 不存在。所以真正的排除写在该目录的
上一级 `tests/conftest.py`：

```python
collect_ignore = ["archive"]
collect_ignore_glob = ["archive/*"]
```

## 现在对应的能力在哪

### 第一批（CP 系列 API）

| 旧测试 | 现行实现 |
|---|---|
| `test_cp4_api.py`（JWT/OAuth/GraphQL/IDOR 旧 API） | P12-A 工具 + 404 契约（`/api/v1/agent/*` 不再注册） |
| `test_cp5_api.py`（upload/LFI/反序列化旧 API） | P12-B 工具 + 判定器 |
| `test_cp6_api.py`（业务模型/TDG 旧 API） | P12-C 工具 + 判定器 |
| `test_pentest_api.py`（旧 pentest 启动/停止） | TaskRuntime `/api/v1/tasks/**` |
| `test_ai_strategy.py` / `test_cve_planner.py`（旧编排策略） | P12-D 机制库 + 攻击链 |

### 第二批（P10 迁移时归档的 46 个模块）

| 旧测试 | 旧栈模块 | 现行实现 |
|---|---|---|
| `test_authz_jwt.py` / `test_authz_jwt_advanced.py` | `authz.jwt_toolkit` | `app/agent/authz_tools.py`：`decode_jwt` / `analyze_claims` / `judge_alg_none` / `judge_kid_traversal` / `judge_weak_hmac` / `jwt_forge`（覆盖见 `tests/test_authz_tools.py`） |
| `test_authz_oauth_flow.py` / `test_authz_oauth_graphql.py` / `test_authz_graphql_enum.py` | `authz.oauth` / `graphql` / `graphql_enum` | `authz_tools.py`：`oauth_flow_map` / `judge_redirect` / `graphql_schema_dump` / `judge_dangerous_fields` |
| `test_authz_idor.py` / `test_idor_sessions.py` | `authz.idor` / `verification`（会话对照） | **能力缺口**：IDOR 会话比对未随 P12 迁入 `authz_tools`，需新写判定才能恢复覆盖 |
| `test_web_upload.py` / `test_web_lfi.py` / `test_web_deserialization.py` / `test_web_planner.py` | `web.upload` / `lfi` / `deserialization` / `planner` | `app/agent/construct_tools.py`：`build_upload_probes` / `judge_upload_probes` / `build_traversal_payloads` / `judge_traversal` / `build_deser_payloads` / `judge_deserialize` |
| `test_business_judges.py` / `test_business_concurrency.py` / `test_business_state_space.py` | `business.judges` / `state_space` | `app/agent/logic_tools.py`：`judge_state_space` / `judge_race` / `judge_amount_tamper` / `judge_idempotency` |
| `test_business_models.py` / `test_business_rules.py` / `test_business_tdg.py` | `business.models` / `rules` / `tdg` | **能力缺口**：业务模型库、规则推理、事务依赖图未迁 |
| `test_business_steps.py` / `test_steps_html.py` | `steps`（`{{s1.json:field}}` / `{{s1.html:name}}` 占位符） | **能力缺口**：占位符解析随旧 runner 删除 |
| `test_mechanism_library.py` | `mechanism_library` | `app/mechanisms/catalog.py`（`normalize_mechanism` / `select_mechanisms` / `load_catalog`，覆盖见 `tests/test_p12d_mechanisms_platform.py`） |
| `test_attack_chain.py` / `test_attack_chain_feedback.py` | `attack_chain` / `dag_view` | `app/mechanisms/chain.py`（`build_chain`） |
| `test_attack_tree_wiring.py` / `test_dendrite_core.py` | `attack_tree` / `branches` / `branch_integrator` / `prompts` | `app/agent/tree.py` + `app/mechanisms/catalog.py` |
| `test_dag.py` / `test_persister.py` / `e2e_0_2c.py` | `dag` / `persister` | 任务树 `app/agent/tree.py` + backend 节点存储 |
| `test_finding_events.py` / `test_finding_persister.py` / `e2e_0_3_finding.py` | `event_bus` / `finding_persister` | `app/agent/task_registry.py`（事件截断上报）+ backend findings API |
| `test_agents.py` / `test_orchestrator_stop.py` / `test_pentest_runner.py` / `manual_chain_smoke.py` | `Orchestrator` / `runner` / `BaseAgent` 等 | 现行编排 `app/agent/planner.py`；停止条件 `app/runtime/stagnation.py` |
| `test_verification.py` / `test_cp4_verification.py` | `verification` / `reflection` | 判定器 `app/agent/{construct,logic,authz}_tools.py` |
| `test_slicer.py` | `context_slicer` | `app/runtime/projection.py`（分区限额 + trim，覆盖见 `tests/test_runtime_p45_projection.py`） |
| `test_report_chain.py` / `test_report_and_hint.py` | `runner._build_report` | `app/report/nine_sections.py` / `poc.py` |
| `test_playbooks.py` | `code_audit` / `command_hunter` / `engine_baseline` / `phar_hunter` | `app/services/`（`rule_gen` / `vuln_analysis`）+ `app/agent/*_tools.py` |
| `test_flag_hunter.py` | `flag_hunter` | `app/agent/flags.py`（覆盖见 `tests/test_flag_format.py`） |
| `test_auth_bootstrap.py` | `auth_bootstrap` | `app/auth/service.py`（覆盖见 `tests/test_auth_flow.py`） |
| `test_browser_agent.py` | `browser_agent` | `app/collector/browser_engine.py`（覆盖见 `tests/test_browser_engine.py`） |
| `test_mission.py` | `mission` / `research_bridge` | 旧 mission 编排已删除 |

迁移而不是归档的 4 个模块（仍留在 `tests/`）：`test_redaction.py`（→ `app/security/redact`）、
`test_p1_gate.py`（→ `app/kernel/policy`）、`test_approval_scope.py` / `test_approval_resume.py`
（→ `app/kernel/context` + `app/agent/executor.py` 的审批消费边界）。

## 能力缺口清单（P10 归档后确认"新栈确实没有对应实现"的）

下表是**逐条在 `ai-platform/app` 里扫过、确认没有等价实现**的旧能力。它们不是"被 P12 判定器替代"，
而是随旧栈一起消失了；报告里若要写"没有阉割"，这 8 条必须单独说明（或排期补实现）。

| # | 旧能力 | 旧位置 | 新栈现状（扫过 app/ 确认） | 归档的用例 |
|---|---|---|---|---|
| 1 | **IDOR / 会话越权比对**（拿"自己会话 vs 他人对象"对照判越权） | `app/agents/authz/idor.py`、`verification` 的 IDOR 会话对照 | `authz_tools.py` 只有 `graphql_schema_dump` / `jwt_*` / `oauth_flow_map` / `js_api_extract`，没有 idor 判定函数 | `test_authz_idor.py`(14)、`test_idor_sessions.py`(2) |
| 2 | **业务模型库 / 规则推理 / 事务依赖图**（从信号推断实体→建状态机→推违规假设） | `app/agents/business/{models,rules,tdg}.py` | `logic_tools.py` 只有探测+判定（`state_space_probe` / `race_probe` / `amount_tamper_probe` / `idempotency_probe`），没有模型层 | `test_business_models.py`(6)、`test_business_rules.py`(7)、`test_business_tdg.py`(8)、`test_business_planner.py`(7) |
| 3 | **跨步骤占位符解析**（`{{s1.json:field}}` / `{{s1.html:name}}` 从上游结果取值） | `app/agents/steps.py` | 全库无 `resolve_args/resolve_string/has_placeholder` 的等价实现 | `test_business_steps.py`(6)、`test_steps_html.py`(4) |
| 4 | **flag 主动探测**（按 hint 探 `/flag`、`/flag.txt` 等路径并回填 objective_hit 事件） | `app/agents/flag_hunter.py` | `app/agent/flags.py` 只从已有文本 `extract_flags` / `has_flag_candidate`，不主动发请求 | `test_flag_hunter.py`(7) |
| 5 | **源码审计引擎**（`audit_source` + 5 个 `build_lenses` 视角结论） | `app/agents/code_audit.py` | `app/report/nine_sections.py` 只有 code_audit「镜头」措辞；`app/services/{rule_gen,vuln_analysis}.py` 是规则分析，不是源码审计引擎 | `test_playbooks.py`（部分） |
| 6 | **phar 反序列化 hunter**（`hunt_phar` / `looks_like_phar_source`） | `app/agents/phar_hunter.py` | `app/catalog/primitives.py` 登记了 `deser.php` 机制与 `phar_disabled` 失败模式，但没有 hunter 实现 | `test_playbooks.py`（部分） |
| 7 | **命令注入 hunter**（`hunt_command_injection` 专用探针） | `app/agents/command_hunter.py` | `app/runtime/tool_router.py` 把 `web.command_injection` 路由到 `http_request` / `mutate_compare`，无专用探针 | `test_playbooks.py`（部分） |
| 8 | **研究结论回注任务树**（`analyze_research` 把研究结果转成探索分支） | `app/agents/research_bridge.py` | `app/research/{campaign,oracle,surface}.py` 有研究链路，但没有回注到 `app/agent/tree.py` 的桥 | `test_mission.py`（部分） |

另有两条**语义被替代但不等价**的，按需在报告里点一句：

- **跨分支归并去重**（`branch_integrator.BranchIntegrator`）：新栈只有 `runtime/critic._dedupe`、
  `research/campaign._dedupe_findings` 的局部去重，没有"多分支结果归并 + 冲突消解"（`test_dendrite_core.py`、`test_verification.py`）。
- **按置信度裁剪 fact 的 ContextSlicer**：`runtime/projection.py` 有分区限额与整体 trim，但没有"按 confidence 排序丢弃 fact"（`test_slicer.py`）。

反之，下面这些是**语义被 P12 架构替代**（不是缺口）：`orchestrator` / `planner_agent` / `reflection` /
`verification` / `branches` / `attack_tree` / `dag` / `persister` / `event_bus` / `finding_persister` /
`mechanism_library` / `runner`（`_build_report`）/ `auth_bootstrap` / `browser_agent` / `mission`，
以及 `authz`、`web`、`business` 三个包里**已经重写成 dict 判定函数**的部分
（`authz_tools.py` 25 例、`construct_tools.py` 18 例、`logic_tools.py` 16 例、`p12d_mechanisms_platform.py` 18 例覆盖）。

## 恢复方式

```powershell
git mv tests/archive/<file> tests/<file>
# 同时需要恢复被引用的旧模块（app/agents/**、app/routers/agent.py 等），否则收集阶段就会报 ModuleNotFoundError
```
