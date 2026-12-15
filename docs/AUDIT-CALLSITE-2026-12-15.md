# AIAS 全量 CALL-SITE 审计（2026-12-15）

- 审计对象：`D:\projects\AIAS`，HEAD `5a5547b`，tag `v9.0.0`。
- 范围：`ai-platform/app/` 的 477 个 `.py`，`ai-platform/tests/` 的 368 个 `.py`。
- 交付物：本报告、`scripts/audit_callsite.py`、`reports/audit-callsite-2026-12-15.json`、`reports/audit-callsite-2026-12-15-symbols.md`（全量符号附卷）。
- 未修改生产代码；未 commit、未 push。

## 0. 结论摘要

- 公开符号共 **5280** 个（class=930、function=2104、method=2246）。
- 判定数量：**R1=1228（23.26%）**、**R2=2032（38.48%）**、**R3=1081（20.47%）**、**R4=939（17.78%）**。
- 按 26 行清单的权重与表内 100% 覆盖重算：**12560.94 / 64970 = 19.33%**。（排除无 Python 运行链符号的 B17 后为 20.09%，仅作敏感性口径。）
- R4 中 801 个符号连不可达生产调用/测试调用都没有；其余 R4 只被其他 R4 死代码调用。
- 关键结论：26 行表的 100% 是功能实现/测试/import 口径；它不能推出「AI 主循环真的调用」。最明显的是资产图、探索图血缘、攻击矩阵、Verifier、自定义工具执行、任务目标/资产、工具用量计量和 agent planner 的断点。

## 1. 真实 AI 运行链路入口（代码确认）

下表只列作为本审计 seed 的代码位置；`R1` 从这些入口沿调用图 BFS 得到。HTTP 路由本身记为 R2，只有它直接调用到的 service 函数在 R1 计算中另由 AI seed 覆盖。

| 代码位置 | 入口 | 实测作用 |
|---|---|---|
| `main.py:145-166` | `lifespan` | `RUNTIME_WORKER_ENABLED=1` 时构造 `RuntimeWorker()` 并 `start()`；开关默认 0（`worker.py:242-250`）。 |
| `runtime/worker.py:1641-1655` | `run_forever` / `start` | `start` 用 `asyncio.create_task(self.run_forever())`；循环调用 `tick()`。 |
| `runtime/worker.py:1078-1086,1175-1331` | `tick` / `_tick_tasks` / `_process_task` | `leader lease -> _tick_tasks -> task orchestrator filter -> _intent_plan -> runtime.step 或 _parallel_step`。 |
| `runtime/worker.py:1369-1417,1467-1519` | `_intent_plan` / `_parallel_step` | 串行走 `runtime.step`；并行取 frontier 调 `step_many`，失败降级单步。 |
| `routers/runtime.py:136-151` | `POST /api/v1/runtime/tasks/{task_id}/step` | HTTP 手动触发入口；`_runtime().step(...)`。 |
| `runtime/service.py:565-600,595-1117` | `ReasoningRuntime.__init__` / `step` | `Reasoner`、`ToolRouter`、`Executor` 在 574-576 行注入；654 行决策、657 行路由、867 行执行。 |
| `runtime/service.py:1125-1284` | `step_many` | 意图级并行；`FanOutRunner`、`intent_parallel` 与图归并；`fanout_merge.py:310` 写事实。 |
| `runtime/service.py:1476-1493` | `_decide` | `method = self.reasoner.decide`，带 `tried_actions` 签名适配后调用。 |
| `runtime/reasoner.py:1213-1314` | `Reasoner.decide` / `_from_provider` | 构造 prompt、`llm.chat_json`、校验 `DecisionFrame`；工具选择结果随后进 router。 |
| `runtime/tool_router.py:443-455,469-612` | `ToolRouter.manifests` / `route_detailed` | manifest 来自 kernel registry + custom manifests；返回 top-k `RoutedTool`。 |
| `runtime/executor.py:83-175` | `Executor.execute` | 校验 args 后调用 `invoke_tool`（147 行），再规范 observation。 |
| `kernel/invoke.py:41-87`；`kernel/types.py:89-96` | `invoke_tool` / `ToolSpec.call` | `get_spec -> policy chain -> spec.call -> handler`；这是唯一工具执行内核入口。 |
| `agent/executor.py:1500-1808,1814-1820` | ToolSpec 注册表 | 内置、utility、CTF、web、cloud、pivot、report 等 handler 由 `_register_tools` 注册。 |

判定口径（同一符号只取最优可达类别 R1 > R2 > R3 > R4）：

- **R1 运行时可达**：从 worker/service/reasoner/tool_router 的调用链可达并执行；包括显式核对的动态注册（内核工具 handler、策略链、回调、`getattr`/module getter）。
- **R2 仅 API/数据管道**：只从 FastAPI 路由、lifespan 后台、traffic、enrich、同步、管理面等生产入口可达；没有 AI 决策链读取路径。
- **R3 仅测试**：无 R1/R2 路径，但从 pytest 测试/夹具调用链可达。
- **R4 孤立**：无 R1/R2/R3 路径；可能仍有来自其他 R4 死代码的直接调用，这类情况在表中明确标注 `direct_prod`，不混同于「完全没有引用」。

脚本口径：只把 `public` 定义为不以 `_` 开头；私有类的方法不作为公开符号计入（但仍在调用图中），嵌套函数不单列（其调用归并到外层函数）。模块总数含无公开符号的 `__init__.py`/常量模块。

## 2. 调用图与动态分发复核

脚本路径 `scripts/audit_callsite.py`；本次构建：13605 个调用节点、35695 条边（含 callback-ref 与 4 条显式 duck-typed 边）、5280 个公开符号；R1 seed 141 个、R2 seed 323 个、pytest seed 4226 个。

静态解析处理 `import` / `from ... import` / 相对导入、模块别名、类方法、`self.attr = Class()` 构造属性、参数/返回/变量注解与返回值中的实例、lazy module getter、字面量 `getattr`、方法引用、回调实参。对动态分发逐项确认如下（不是按名字 grep 猜）：

| 动态点 | 谁注册 | 谁触发 | 本次确认 |
|---|---|---|---|
| 内核工具表 | `agent/executor.py:1500-1808` 生成 `_TOOL_SPECS`，`agent/executor.py:1814-1820` 幂等 `register`；`kernel/registry.py` 的 `get_spec/ensure_builtins` 懒加载；`agent/tools.py:920-928` 单独注册 `authz_compare`。 | LLM 选出的 tool name -> `Reasoner`/`ToolRouter` -> `service.py:657/867` -> `runtime/executor.py:147` -> `invoke_tool` -> `get_spec` -> `ToolSpec.call` -> handler。 | 脚本从实际 handler 表/字面 ToolSpec 解析并 seed 91 个公开 handler；内核分发为 R1。 |
| 策略链 | `kernel/policy.py:649-668` 构造 Scope/ReadOnly/Budget/Egress，`KERNEL_APPROVAL_ENABLED=1` 时追加 `ApprovalPolicy`。 | `kernel/invoke.py` 在 `spec.call` 前逐个 `await stage.check(inv)`（41-87 行）。 | Scope/ReadOnly/Approval/Budget/Egress 的 `check` 共 6 个方法作为 R1 seed；审批默认关闭的配置不影响「可达」，但影响运行时是否生效。 |
| FastAPI 路由/中间件 | `main.py:335-559` `_register_routers` 静态 import 与 `__import__` 动态挂载；路由函数由装饰器注册。 | HTTP 请求由 FastAPI 调用；中间件通过 `app.middleware('http')(func)` 传参（`main.py:261-263,314-315,322-323`）。 | 脚本把路由函数与 lifespan 作为 R2 seed；callback 实参也加边，因此中间件归 R2。 |
| `asyncio.create_task` | `worker.py:1655` `self.task = create_task(self.run_forever())`；`main.py:160-163` 启动 worker。 | 事件循环调度协程；`run_forever` 内 `await self.tick()`。 | 静态调用参数已包含 `run_forever()` 的 Call，不依赖外部名字解析。 |
| 方法引用与 `getattr` | `service.py:1485` `method = self.reasoner.decide`；`worker.py:1480` `step_many = getattr(self.runtime, 'step_many', None)`；`pivot_tools.py:21-26` lazy module getter。 | 局部变量后调用；`getattr` 的字面量属性；module getter 被调用后取属性。 | 脚本解析上述字面量/模块返回；`pivot` 的 17 个运行方法因此进入 R1。 |
| 回调注入 | `service.py` 的嵌套 `execute` 传给 `FanOutRunner`；`fanout_merge.py:310,266` 对图做 duck-typed `getattr`。 | `FanOutRunner`/归并器回调；`SerializedGraph -> IntentWriter -> ExplorationGraph`。 | callback-ref 边 + 4 条显式 duck-typed 边（见下表）；`add_fact`/`token_spend` 归 R1，`add_asset/add_evidence/add_finding` 仍为 R3。 |
| 自定义工具 | `agent/manifest.py:46-56` 合并 `custom_tool_manifests()`；`agent/executor.py:75-84` 有 custom 分支。 | `runtime/executor.py:147 -> kernel/invoke.py:41-87`。 | 自定义工具**未**接入：kernel 无 custom 分支，运行时走不到 `agent.executor.execute_tool`。这是第 5 项缺口。 |
| agent planner / 旧 executor | `agent/planner.py` 通过 `app.agent.planner` 导入；`agent/executor.py` 的 `execute_tool`。 | 没有生产 worker/router 调用 `run_agent`；仅测试/基准直接调用。 | `run_agent` R3、`run_agent_in_background` R4；`execute_tool` R2。生产规划器是 `app.intent.planner`（`service.py:34`）。 |
| Skills / MCP discovery | `routers/skillpkg_api.py` 与 `routers/mcp_tools_api.py` 管理存储；`mcp/discover.py` 缓存。 | HTTP 请求管理；`ToolRouter.manifests()` 只读 registry 与 custom manifest。 | 无 R1 注册边；SkillService / MCP cache 为 R2。B17 的 skills/ 目录没有被 app 代码引用。 |

显式 duck-typed 边：

| 触发点 | 真实被调用方 | 类型 | 确认依据 |
|---|---|---|---|
| app.runtime.fanout_merge._write_dedupe_fact:310 | app.runtime.exploration.ExplorationGraph.add_fact | dynamic/getattr | getattr(graph, 'add_fact') <- SerializedGraph -> IntentWriter -> ExplorationGraph |
| app.runtime.fanout_merge._spend_tokens:266 | app.runtime.exploration.ExplorationGraph.token_spend | dynamic/getattr | getattr(graph, 'token_spend') <- SerializedGraph -> IntentWriter -> ExplorationGraph |
| app.runtime.intent_parallel.IntentWriter.add_fact:605 | app.runtime.exploration.ExplorationGraph.add_fact | dynamic/getattr | duck-typed getattr(add_fact) on the injected ExplorationGraph |
| app.runtime.intent_parallel.IntentWriter.spend_tokens:616 | app.runtime.exploration.ExplorationGraph.token_spend | dynamic/getattr | duck-typed getattr(token_spend) on the injected ExplorationGraph |

**静态方法边界**：脚本不执行应用代码，也不运行 pytest；它验证的是「从声明入口出发、按当前 AST 与已确认动态规则可达」。因此 R1 是运行时可达性的强证据，但不等于特定环境变量/分支一定执行；R3/R4 符号也不能凭测试绿反推已接线。

## 3. 全量分类结果

### 3.1 数量与类型

- 模块：解析 477 个 app 模块，其中 425 个含公开符号；另有 368 个测试模块参与可达性反推。

| 符号类型 | 总数 | R1 | R2 | R3 | R4 |
|---|---|---|---|---|---|
| class | 930 | 243 | 495 | 120 | 72 |
| function | 2104 | 595 | 840 | 440 | 229 |
| method | 2246 | 390 | 697 | 521 | 638 |

全量公开符号逐条列在附卷 `reports/audit-callsite-2026-12-15-symbols.md`，同样包含模块 | 符号 | 实现(file:line) | 调用方(file:line) | 判定 | 证据。正文只展开 R3、R4 全表和 R2 数据管道子表，符合「只列值得注意的」口径。

### 3.2 R2 中只数据管道写、AI 决策不读

下面先列 40 个数据管道/管理面模块（只统计其中判 R2 的符号），再列关键 R2 符号。它们的 R2 判定依据是：有生产入口但只在 API/管道侧，无 R1 路径；完整逐符号调用方见附卷。

| 模块 | R1 | R2 | R3 | R4 | R2 代表符号 | 生产调用方(file:line) |
|---|---|---|---|---|---|---|
| enrich.enrich_asset | 0 | 3 | 2 | 1 | EnrichOutcome; EnrichOutcome.as_dict; enrich_asset | app/enrich/enrich_asset.py:207, app/enrich/enrich_asset.py:217 |
| enrich.enrich_dns | 0 | 11 | 3 | 2 | DnsResolution; DnsResolution.add; DnsResolution.values | app/enrich/enrich_asset.py:154, app/enrich/enrich_asset.py:159 |
| enrich.enrich_mmh3 | 0 | 4 | 1 | 1 | favicon_b64; favicon_mmh3; mmh3_hash | app/enrich/enrich_asset.py:279, app/enrich/enrich_mmh3.py:116 |
| enrich.enrich_probe | 0 | 9 | 0 | 6 | ProbeResult; ProbeResult.technologies; TechHit | app/enrich/enrich_asset.py:172, app/enrich/enrich_asset.py:176 |
| mcp.discover | 0 | 8 | 1 | 3 | MCPToolCache; MCPToolCache.get; MCPToolCache.is_fresh | app/mcp/discover.py:157, app/mcp/discover.py:164 |
| notify.notifier | 0 | 17 | 7 | 7 | DeliveryReport; DeliveryReport.as_dict; Notifier | app/notify/notifier.py:123, app/notify/notifier.py:233 |
| notify.notify_channels | 0 | 16 | 11 | 29 | Channel; Channel.dispatch; Channel.dry_run_result | app/notify/notifier.py:213, app/notify/notifier.py:214 |
| notify.notify_models | 0 | 29 | 0 | 20 | ChannelConfig; ChannelConfig.masked; ChannelConfig.recipients | app/notify/notifier.py:205, app/notify/notifier.py:210 |
| notify.notify_preview | 0 | 1 | 0 | 0 | preview_template | app/routers/notify_api.py:320 |
| notify.notify_priority | 0 | 11 | 3 | 5 | NotifyPriority; NotifyPriority.coerce; PriorityScheduler | app/notify/notifier.py:216, app/notify/notifier.py:240 |
| notify.notify_queue | 0 | 21 | 18 | 18 | ExternalNotifyQueue; ExternalNotifyQueue.binds; ExternalNotifyQueue.depth_by_priority | app/notify/notifier.py:247, app/notify/notifier.py:250 |
| notify.notify_store | 0 | 43 | 6 | 6 | DeliveryStore; DeliveryStore.audit_log; DeliveryStore.claim_realtime_deliveries | app/notify/notifier.py:204, app/notify/notifier.py:354 |
| notify.notify_templates | 0 | 6 | 3 | 4 | TemplateError; build_context; default_body_template | app/notify/notifier.py:378, app/notify/notify_channels.py:246 |
| providers.pool_control | 0 | 7 | 5 | 3 | PoolControl; PoolControl.pool_status; PoolControl.reset_pool_health | app/providers/pool_control.py:165, app/providers/pool_control.py:195 |
| runtime.asset_dsl | 0 | 21 | 2 | 1 | DslError; DslSyntaxError; Node | app/runtime/asset_dsl.py:126, app/runtime/asset_dsl.py:133 |
| runtime.asset_graph | 4 | 35 | 21 | 11 | Asset; Asset.as_dict; Asset.natural_key | app/enrich/enrich_asset.py:101, app/enrich/enrich_asset.py:154 |
| runtime.asset_service | 0 | 8 | 2 | 3 | AssetNotFoundError; asset_row; enrich_asset_by_id | app/routers/assets.py:106, app/routers/assets.py:129 |
| runtime.local_login | 0 | 3 | 0 | 0 | backend_url; fetch_captcha; login | app/routers/runtime.py:177, app/routers/runtime.py:905 |
| runtime.rerun | 0 | 6 | 0 | 0 | RerunConflict; RerunError; RerunNotFound | app/routers/runtime.py:1311, app/routers/runtime.py:1313 |
| runtime.task_assets | 0 | 7 | 1 | 1 | TaskAssetError; TaskAssetStore; TaskAssetStore.attach | app/routers/runtime.py:1208, app/routers/runtime.py:1217 |
| runtime.task_control | 0 | 6 | 0 | 1 | BatchControlError; ParsedTaskID; apply_batch_control | app/routers/runtime.py:1089, app/routers/runtime.py:1090 |
| runtime.task_goals | 0 | 13 | 1 | 1 | GoalError; GoalLimitError; GoalNotFound | app/routers/runtime.py:1229, app/routers/runtime.py:1239 |
| runtime.task_views | 0 | 16 | 1 | 2 | ScopeError; ScopeLimitError; ScopeNotFound | app/routers/runtime.py:1192, app/routers/runtime.py:1198 |
| runtime.tool_usage | 0 | 16 | 6 | 0 | MemoryToolUsageStore; MemoryToolUsageStore.record; MemoryToolUsageStore.rows | app/agent/executor.py:82, app/routers/customtool_api.py:187 |
| runtime.usage_views | 0 | 9 | 0 | 0 | delete_llm_record; get_llm_record; list_commands | app/routers/usage_api.py:17, app/routers/usage_api.py:22 |
| scopesentry | 0 | 33 | 3 | 4 | AssetServiceSink; AssetServiceSink.graph; AssetServiceSink.upsert_asset | app/routers/scopesentry_api.py:119, app/routers/scopesentry_api.py:122 |
| selfupdate.selfupdate_manifest | 0 | 13 | 0 | 3 | ChecksumMismatch; InvalidChecksumFormat; ManifestError | app/selfupdate/selfupdate_manifest.py:128, app/selfupdate/selfupdate_manifest.py:139 |
| selfupdate.selfupdate_service | 0 | 21 | 4 | 11 | CheckResult; CheckResult.as_dict; FetcherError | app/routers/update_api.py:107, app/routers/update_api.py:64 |
| selfupdate.selfupdate_signature | 0 | 3 | 0 | 0 | ReleaseSignatureError; verify_ed25519; verify_signature_chain | app/selfupdate/selfupdate_service.py:324, app/selfupdate/selfupdate_signature.py:31 |
| selfupdate.selfupdate_swap | 0 | 19 | 4 | 3 | RollbackError; RollbackResult; RollbackResult.as_dict | app/selfupdate/selfupdate_service.py:332, app/selfupdate/selfupdate_service.py:423 |
| selfupdate.selfupdate_version | 0 | 7 | 2 | 7 | InvalidVersion; Version; Version.parse | app/selfupdate/selfupdate_service.py:236, app/selfupdate/selfupdate_service.py:243 |
| skillpkg.skill_service | 0 | 14 | 5 | 4 | SkillInfo; SkillInfo.to_dict; SkillService | app/routers/skillpkg_api.py:125, app/routers/skillpkg_api.py:126 |
| skillpkg.skill_usage | 0 | 14 | 2 | 8 | MemorySkillUsageStore; SQLiteSkillUsageStore; SkillStat | app/routers/skillpkg_api.py:63, app/routers/skillpkg_api.py:77 |
| skillpkg.skill_zip | 0 | 24 | 2 | 3 | MethodNotAllowedError; SkillExistsError; SkillManifest | app/routers/skillpkg_api.py:131, app/routers/skillpkg_api.py:133 |
| traffic.traffic_boot | 0 | 8 | 1 | 0 | default_enrich_hook; get_active_traffic_store; start_traffic_recorder | app/main.py:182, app/main.py:200 |
| traffic.traffic_ca | 0 | 14 | 3 | 9 | CertificateAuthority; CertificateAuthority.ca_pem; CertificateAuthority.cleanup | app/traffic/__init__.py:81, app/traffic/traffic_boot.py:115 |
| traffic.traffic_extract | 0 | 16 | 5 | 10 | EndpointCandidate; EndpointCandidate.netloc; EndpointCandidate.param_dicts | app/traffic/traffic_boot.py:157, app/traffic/traffic_boot.py:182 |
| traffic.traffic_proxy | 0 | 10 | 0 | 3 | ProxyConfig; ProxyError; TrafficProxy | app/traffic/__init__.py:83, app/traffic/traffic_boot.py:132 |
| traffic.traffic_record | 0 | 21 | 10 | 12 | CrossTaskAccessError; HttpExchange; HttpExchange.as_dict | app/findings/service.py:454, app/findings/service.py:455 |
| traffic.traffic_replay | 0 | 3 | 0 | 0 | build_replay_request; replay_exchange; replay_from_store | app/routers/traffic_api.py:60, app/traffic/traffic_replay.py:49 |

| 模块 | 符号 | 实现 | 调用方 | 判定 | 说明 |
|---|---|---|---|---|---|
| runtime.asset_graph | AssetGraph.upsert_endpoint | runtime/asset_graph.py:1027 | app/runtime/asset_service.py:343<br>app/runtime/asset_service.py:400<br>app/traffic/traffic_extract.py:400 | R2 | AI 决策链无 R1 调用方；仅 API/管道/管理面 |
| runtime.asset_graph | AssetGraph.upsert_app | runtime/asset_graph.py:952 | app/runtime/asset_service.py:364<br>app/runtime/asset_service.py:416 | R2 | AI 决策链无 R1 调用方；仅 API/管道/管理面 |
| runtime.asset_service | upsert_and_enrich | runtime/asset_service.py:462 | app/routers/assets.py:106<br>app/routers/assets.py:129<br>app/runtime/asset_service.py:551 | R2 | AI 决策链无 R1 调用方；仅 API/管道/管理面 |
| runtime.asset_service | query_assets | runtime/asset_service.py:253 | app/routers/assets.py:95 | R2 | AI 决策链无 R1 调用方；仅 API/管道/管理面 |
| runtime.task_goals | TaskGoalStore.list_goals | runtime/task_goals.py:154 | app/routers/runtime.py:1229 | R2 | AI 决策链无 R1 调用方；仅 API/管道/管理面 |
| runtime.task_assets | TaskAssetStore.list_bindings | runtime/task_assets.py:110 | app/runtime/task_views.py:254 | R2 | AI 决策链无 R1 调用方；仅 API/管道/管理面 |
| runtime.tool_usage | tool_usage_record | runtime/tool_usage.py:254 | app/agent/executor.py:82<br>app/routers/customtool_api.py:187 | R2 | AI 决策链无 R1 调用方；仅 API/管道/管理面 |
| skillpkg.skill_service | SkillService | skillpkg/skill_service.py:122 | app/routers/skillpkg_api.py:61<br>app/routers/skillpkg_api.py:64<br>app/routers/skillpkg_api.py:73 | R2 | AI 决策链无 R1 调用方；仅 API/管道/管理面 |
| mcp.discover | MCPToolCache | mcp/discover.py:57 | app/mcp/discover.py:157<br>app/mcp/discover.py:209<br>app/mcp/discover.py:218 | R2 | AI 决策链无 R1 调用方；仅 API/管道/管理面 |
| traffic.traffic_boot | start_traffic_recorder | traffic/traffic_boot.py:109 | app/main.py:182 | R2 | AI 决策链无 R1 调用方；仅 API/管道/管理面 |
| providers.pool_control | pool_status | providers/pool_control.py:234 | app/routers/runtime.py:1665<br>app/routers/runtime.py:1687 | R2 | AI 决策链无 R1 调用方；仅 API/管道/管理面 |

#### 3.2.1 R2 数据管道全表

共 546 个 R2 公开符号（按 DATA_ONLY_PREFIXES 过滤，完整列出，不省略）；这些符号只从 API/管道/管理面可达，AI 决策链不读取。

| 模块 | 符号 | 实现(file:line) | 调用方(file:line) | 判定 | 证据 |
|---|---|---|---|---|---|
| enrich/enrich_asset.py | EnrichOutcome | enrich/enrich_asset.py:119 | `app/enrich/enrich_asset.py:207`<br>`app/enrich/enrich_asset.py:217`<br>`app/enrich/enrich_asset.py:222`<br>`app/enrich/enrich_asset.py:356` | R2 | 调用链：upsert_and_enrich -> enrich_asset_by_id -> enrich_asset -> EnrichOutcome |
| enrich/enrich_asset.py | EnrichOutcome.as_dict | enrich/enrich_asset.py:142 | `app/runtime/asset_service.py:457` | R2 | 调用链：enrich_asset -> upsert_and_enrich -> enrich_asset_by_id -> EnrichOutcome.as_dict |
| enrich/enrich_asset.py | enrich_asset | enrich/enrich_asset.py:204 | `app/enrich/enrich_asset.py:361`<br>`app/runtime/asset_service.py:444` | R2 | 调用链：enrich_asset -> upsert_and_enrich -> enrich_asset_by_id -> enrich_asset |
| enrich/enrich_dns.py | ResolverLike | enrich/enrich_dns.py:55 | `app/enrich/enrich_dns.py:169`<br>`app/enrich/enrich_dns.py:198` | R2 | 调用链：enrich_asset_by_id -> enrich_asset -> resolve -> ResolverLike |
| enrich/enrich_dns.py | ResolverLike.resolve | enrich/enrich_dns.py:58 | `app/enrich/enrich_dns.py:173`<br>`app/enrich/enrich_dns.py:175` | R2 | 调用链：enrich_asset -> resolve -> _call_resolver -> ResolverLike.resolve |
| enrich/enrich_dns.py | is_ip_literal | enrich/enrich_dns.py:63 | `app/enrich/enrich_dns.py:206` | R2 | 调用链：enrich_asset_by_id -> enrich_asset -> resolve -> is_ip_literal |
| enrich/enrich_dns.py | DnsResolution | enrich/enrich_dns.py:114 | `app/enrich/enrich_asset.py:154`<br>`app/enrich/enrich_asset.py:233`<br>`app/enrich/enrich_dns.py:199`<br>`app/enrich/enrich_dns.py:204` | R2 | 调用链：upsert_and_enrich -> enrich_asset_by_id -> enrich_asset -> DnsResolution |
| enrich/enrich_dns.py | DnsResolution.add | enrich/enrich_dns.py:123 | `app/enrich/enrich_dns.py:237` | R2 | 调用链：enrich_asset_by_id -> enrich_asset -> resolve -> DnsResolution.add |
| enrich/enrich_dns.py | DnsResolution.values | enrich/enrich_dns.py:143 | `app/enrich/enrich_asset.py:159`<br>`app/enrich/enrich_asset.py:165`<br>`app/enrich/enrich_dns.py:129`<br>`app/enrich/enrich_dns.py:156` | R2 | 调用链：enrich_asset_by_id -> enrich_asset -> _write_dns -> DnsResolution.values |
| enrich/enrich_dns.py | DnsResolver | enrich/enrich_dns.py:178 | `app/enrich/enrich_dns.py:210` | R2 | 调用链：enrich_asset_by_id -> enrich_asset -> resolve -> DnsResolver |
| enrich/enrich_dns.py | DnsResolver.resolve | enrich/enrich_dns.py:190 | `app/enrich/enrich_dns.py:173`<br>`app/enrich/enrich_dns.py:175` | R2 | 调用链：enrich_asset -> resolve -> _call_resolver -> DnsResolver.resolve |
| enrich/enrich_dns.py | resolve | enrich/enrich_dns.py:197 | `app/enrich/enrich_asset.py:236` | R2 | 调用链：upsert_and_enrich -> enrich_asset_by_id -> enrich_asset -> resolve |
| enrich/enrich_dns.py | c_segment_peers | enrich/enrich_dns.py:250 | `app/enrich/enrich_asset.py:297` | R2 | 调用链：upsert_and_enrich -> enrich_asset_by_id -> enrich_asset -> c_segment_peers |
| enrich/enrich_dns.py | dns_summary | enrich/enrich_dns.py:289 | `app/enrich/enrich_asset.py:247` | R2 | 调用链：upsert_and_enrich -> enrich_asset_by_id -> enrich_asset -> dns_summary |
| enrich/enrich_mmh3.py | mmh3_hash_unsigned | enrich/enrich_mmh3.py:53 | `app/enrich/enrich_mmh3.py:133`<br>`app/enrich/enrich_mmh3.py:97` | R2 | 调用链：enrich_asset -> favicon_mmh3 -> mmh3_hash -> mmh3_hash_unsigned |
| enrich/enrich_mmh3.py | mmh3_hash | enrich/enrich_mmh3.py:91 | `app/enrich/enrich_mmh3.py:116`<br>`app/enrich/enrich_mmh3.py:130` | R2 | 调用链：enrich_asset_by_id -> enrich_asset -> favicon_mmh3 -> mmh3_hash |
| enrich/enrich_mmh3.py | favicon_b64 | enrich/enrich_mmh3.py:101 | `app/enrich/enrich_mmh3.py:116`<br>`app/enrich/enrich_mmh3.py:140` | R2 | 调用链：enrich_asset_by_id -> enrich_asset -> favicon_mmh3 -> favicon_b64 |
| enrich/enrich_mmh3.py | favicon_mmh3 | enrich/enrich_mmh3.py:110 | `app/enrich/enrich_asset.py:279`<br>`app/enrich/enrich_mmh3.py:123`<br>`app/enrich/enrich_mmh3.py:137` | R2 | 调用链：upsert_and_enrich -> enrich_asset_by_id -> enrich_asset -> favicon_mmh3 |
| enrich/enrich_probe.py | TechHit | enrich/enrich_probe.py:137 | `app/enrich/enrich_probe.py:210`<br>`app/enrich/enrich_probe.py:220`<br>`app/enrich/enrich_probe.py:222`<br>`app/enrich/enrich_probe.py:229` | R2 | 调用链：enrich_asset_by_id -> enrich_asset -> tech_names -> TechHit |
| enrich/enrich_probe.py | ProbeResult | enrich/enrich_probe.py:151 | `app/enrich/enrich_asset.py:172`<br>`app/enrich/enrich_asset.py:258`<br>`app/enrich/enrich_asset.py:263`<br>`app/enrich/enrich_probe.py:348` | R2 | 调用链：upsert_and_enrich -> enrich_asset_by_id -> enrich_asset -> ProbeResult |
| enrich/enrich_probe.py | ProbeResult.technologies | enrich/enrich_probe.py:173 | `app/enrich/enrich_asset.py:190`<br>`app/enrich/enrich_asset.py:226`<br>`app/enrich/enrich_asset.py:287`<br>`app/enrich/enrich_asset.py:335` | R2 | 调用链：upsert_and_enrich -> enrich_asset_by_id -> enrich_asset -> ProbeResult.technologies |
| enrich/enrich_probe.py | infer_tech | enrich/enrich_probe.py:209 | `app/enrich/enrich_probe.py:381` | R2 | 调用链：enrich_asset_by_id -> enrich_asset -> probe_http -> infer_tech |
| enrich/enrich_probe.py | tech_names | enrich/enrich_probe.py:255 | `app/enrich/enrich_asset.py:176`<br>`app/enrich/enrich_asset.py:281` | R2 | 调用链：upsert_and_enrich -> enrich_asset_by_id -> enrich_asset -> tech_names |
| enrich/enrich_probe.py | tech_evidence | enrich/enrich_probe.py:265 | `app/enrich/enrich_asset.py:315` | R2 | 调用链：upsert_and_enrich -> enrich_asset_by_id -> enrich_asset -> tech_evidence |
| enrich/enrich_probe.py | extract_title | enrich/enrich_probe.py:270 | `app/enrich/enrich_probe.py:376` | R2 | 调用链：enrich_asset_by_id -> enrich_asset -> probe_http -> extract_title |
| enrich/enrich_probe.py | probe_http | enrich/enrich_probe.py:345 | `app/enrich/enrich_asset.py:261`<br>`app/enrich/enrich_probe.py:404` | R2 | 调用链：upsert_and_enrich -> enrich_asset_by_id -> enrich_asset -> probe_http |
| enrich/enrich_probe.py | fetch_favicon | enrich/enrich_probe.py:436 | `app/enrich/enrich_asset.py:275` | R2 | 调用链：upsert_and_enrich -> enrich_asset_by_id -> enrich_asset -> fetch_favicon |
| mcp/discover.py | MCPToolCache | mcp/discover.py:57 | `app/mcp/discover.py:157`<br>`app/mcp/discover.py:209`<br>`app/mcp/discover.py:218`<br>`app/mcp/discover.py:222` | R2 | 调用链：get_mcp_tool_cache -> list_cached_tools -> MCPToolCache |
| mcp/discover.py | MCPToolCache.get | mcp/discover.py:95 | `app/mcp/discover.py:172` | R2 | 调用链：get_mcp_tools -> _discover -> discover_server_tools -> MCPToolCache.get |
| mcp/discover.py | MCPToolCache.is_fresh | mcp/discover.py:100 | `app/mcp/discover.py:173` | R2 | 调用链：get_mcp_tools -> _discover -> discover_server_tools -> MCPToolCache.is_fresh |
| mcp/discover.py | MCPToolCache.put | mcp/discover.py:108 | `app/mcp/discover.py:183`<br>`app/mcp/discover.py:197`<br>`app/mcp/discover.py:203` | R2 | 调用链：get_mcp_tools -> _discover -> discover_server_tools -> MCPToolCache.put |
| mcp/discover.py | MCPToolCache.list_servers | mcp/discover.py:129 | `app/mcp/discover.py:210` | R2 | 调用链：get_mcp_tool_cache -> list_cached_tools -> MCPToolCache.list_servers |
| mcp/discover.py | discover_server_tools | mcp/discover.py:157 | `app/routers/mcp_tools_api.py:14` | R2 | 调用链：get_mcp_tools -> _discover -> discover_server_tools |
| mcp/discover.py | list_cached_tools | mcp/discover.py:209 | `app/routers/mcp_tools_api.py:32` | R2 | 调用链：get_mcp_tool_cache -> list_cached_tools |
| mcp/discover.py | get_tool_cache | mcp/discover.py:218 | `app/mcp/discover.py:164`<br>`app/mcp/discover.py:210` | R2 | 调用链：get_mcp_tool_cache -> list_cached_tools -> get_tool_cache |
| notify/notifier.py | DeliveryReport | notify/notifier.py:113 | `app/notify/notifier.py:123`<br>`app/notify/notifier.py:402`<br>`app/notify/notifier.py:410`<br>`app/notify/notifier.py:455` | R2 | 调用链：deliver -> Notifier.deliver_once -> DeliveryReport |
| notify/notifier.py | DeliveryReport.as_dict | notify/notifier.py:132 | `app/routers/notify_api.py:339` | R2 | 调用链：deliver -> DeliveryReport.as_dict |
| notify/notifier.py | SilenceWindow | notify/notifier.py:143 | `app/notify/notifier.py:233`<br>`app/notify/notifier.py:569` | R2 | 调用链：deliver -> Notifier.stats -> SilenceWindow |
| notify/notifier.py | SilenceWindow.allow | notify/notifier.py:156 | `app/notify/notifier.py:368` | R2 | 调用链：create_event -> publish -> Notifier.emit -> SilenceWindow.allow |
| notify/notifier.py | Notifier | notify/notifier.py:199 | `app/notify/notifier.py:595`<br>`app/notify/notifier.py:597`<br>`app/routers/notify_api.py:106`<br>`app/routers/notify_api.py:111` | R2 | 调用链：delete_channel -> _notifier_or_503 -> Notifier |
| notify/notifier.py | Notifier.channel_configs | notify/notifier.py:265 | `app/routers/notify_api.py:196` | R2 | 调用链：list_channels -> Notifier.channel_configs |
| notify/notifier.py | Notifier.register_channel | notify/notifier.py:268 | `app/routers/notify_api.py:231` | R2 | 调用链：upsert_channel -> Notifier.register_channel |
| notify/notifier.py | Notifier.set_enabled | notify/notifier.py:273 | `app/routers/notify_api.py:242` | R2 | 调用链：toggle_channel -> Notifier.set_enabled |
| notify/notifier.py | Notifier.remove_channel | notify/notifier.py:278 | `app/routers/notify_api.py:253` | R2 | 调用链：delete_channel -> Notifier.remove_channel |
| notify/notifier.py | Notifier.channel_impl | notify/notifier.py:282 | `app/notify/notifier.py:482` | R2 | 调用链：deliver -> Notifier.deliver_once -> _deliver_one -> Notifier.channel_impl |
| notify/notifier.py | Notifier.window_for | notify/notifier.py:289 | `app/notify/notifier.py:366` | R2 | 调用链：create_event -> publish -> Notifier.emit -> Notifier.window_for |
| notify/notifier.py | Notifier.depth_by_priority | notify/notifier.py:323 | `app/notify/notifier.py:464`<br>`app/notify/notifier.py:576` | R2 | 调用链：deliver -> Notifier.stats -> Notifier.depth_by_priority |
| notify/notifier.py | Notifier.emit | notify/notifier.py:342 | `app/routers/notify_api.py:143` | R2 | 调用链：create_event -> publish -> Notifier.emit |
| notify/notifier.py | Notifier.deliver_once | notify/notifier.py:401 | `app/notify/notifier.py:531`<br>`app/routers/notify_api.py:338` | R2 | 调用链：deliver -> Notifier.deliver_once |
| notify/notifier.py | Notifier.pending | notify/notifier.py:550 | `app/notify/notifier.py:333` | R2 | 调用链：deliver -> Notifier.stats -> Notifier.depth_by_priority -> Notifier.pending |
| notify/notifier.py | Notifier.audit_log | notify/notifier.py:559 | `app/routers/notify_api.py:357` | R2 | 调用链：notify_audit -> Notifier.audit_log |
| notify/notifier.py | Notifier.stats | notify/notifier.py:562 | `app/routers/notify_api.py:198`<br>`app/routers/notify_api.py:345`<br>`app/routers/notify_api.py:358` | R2 | 调用链：deliver -> Notifier.stats |
| notify/notify_channels.py | ChannelResult | notify/notify_channels.py:80 | `app/notify/notify_channels.py:104`<br>`app/notify/notify_channels.py:248`<br>`app/notify/notify_channels.py:291`<br>`app/notify/notify_channels.py:375` | R2 | 调用链：Notifier.deliver_once -> _log_tick -> ChannelResult.sent -> ChannelResult |
| notify/notify_channels.py | ChannelResult.sent | notify/notify_channels.py:93 | `app/notify/notifier.py:460`<br>`app/notify/notify_channels.py:286` | R2 | 调用链：deliver -> Notifier.deliver_once -> _log_tick -> ChannelResult.sent |
| notify/notify_channels.py | ChannelResult.failed | notify/notify_channels.py:98 | `app/notify/notifier.py:484`<br>`app/notify/notify_channels.py:259`<br>`app/notify/notify_channels.py:262`<br>`app/notify/notify_channels.py:265` | R2 | 调用链：deliver -> Notifier.deliver_once -> _deliver_one -> ChannelResult.failed |
| notify/notify_channels.py | ChannelResult.dry | notify/notify_channels.py:104 | `app/notify/notify_channels.py:293`<br>`app/notify/notify_channels.py:378`<br>`app/notify/notify_channels.py:494` | R2 | 调用链：_deliver_one -> Channel.send -> Channel.dry_run_result -> ChannelResult.dry |
| notify/notify_channels.py | check_url | notify/notify_channels.py:146 | `app/notify/notify_channels.py:229`<br>`app/notify/notify_channels.py:337`<br>`app/notify/notify_channels.py:519`<br>`app/notify/notify_channels.py:605` | R2 | 调用链：_deliver_one -> Channel.send -> Channel.validate -> check_url |
| notify/notify_channels.py | classify_http | notify/notify_channels.py:189 | `app/notify/notify_channels.py:241`<br>`app/notify/notify_channels.py:558`<br>`app/notify/notify_channels.py:656`<br>`app/notify/notify_channels.py:739` | R2 | 调用链：_deliver_one -> Channel.send -> Channel.parse -> classify_http |
| notify/notify_channels.py | Channel | notify/notify_channels.py:207 | `app/notify/notifier.py:214`<br>`app/notify/notifier.py:231`<br>`app/notify/notifier.py:282`<br>`app/notify/notify_channels.py:325` | R2 | 调用链：publish -> get_notifier -> __init__ -> Channel |
| notify/notify_channels.py | Channel.validate | notify/notify_channels.py:227 | `app/notify/notify_channels.py:256` | R2 | 调用链：Notifier.deliver_once -> _deliver_one -> Channel.send -> Channel.validate |
| notify/notify_channels.py | Channel.render | notify/notify_channels.py:232 | `app/notify/notify_channels.py:257` | R2 | 调用链：Notifier.deliver_once -> _deliver_one -> Channel.send -> Channel.render |
| notify/notify_channels.py | Channel.dispatch | notify/notify_channels.py:236 | `app/notify/notify_channels.py:272` | R2 | 调用链：Notifier.deliver_once -> _deliver_one -> Channel.send -> Channel.dispatch |
| notify/notify_channels.py | Channel.parse | notify/notify_channels.py:239 | `app/notify/notify_channels.py:283` | R2 | 调用链：Notifier.deliver_once -> _deliver_one -> Channel.send -> Channel.parse |
| notify/notify_channels.py | Channel.send | notify/notify_channels.py:248 | `app/notify/notifier.py:482` | R2 | 调用链：deliver -> Notifier.deliver_once -> _deliver_one -> Channel.send |
| notify/notify_channels.py | Channel.dry_run_result | notify/notify_channels.py:290 | `app/notify/notify_channels.py:269` | R2 | 调用链：Notifier.deliver_once -> _deliver_one -> Channel.send -> Channel.dry_run_result |
| notify/notify_channels.py | create_channel | notify/notify_channels.py:793 | `app/notify/notify_channels.py:804`<br>`app/notify/notify_channels.py:818` | R2 | 调用链：_deliver_one -> Notifier.channel_impl -> ChannelRegistry.get -> create_channel |
| notify/notify_channels.py | ChannelRegistry | notify/notify_channels.py:807 | `app/notify/notifier.py:213`<br>`app/notify/notifier.py:229` | R2 | 调用链：publish -> get_notifier -> __init__ -> ChannelRegistry |
| notify/notify_channels.py | ChannelRegistry.get | notify/notify_channels.py:814 | `app/notify/notifier.py:287` | R2 | 调用链：Notifier.deliver_once -> _deliver_one -> Notifier.channel_impl -> ChannelRegistry.get |
| notify/notify_models.py | NotifyError | notify/notify_models.py:40 | `app/notify/notify_channels.py:133`<br>`app/notify/notify_models.py:44`<br>`app/notify/notify_templates.py:29` | R2 | 调用链：upsert_channel -> ChannelConfig.validate -> ConfigError -> NotifyError |
| notify/notify_models.py | ConfigError | notify/notify_models.py:44 | `app/notify/notifier.py:351`<br>`app/notify/notify_channels.py:150`<br>`app/notify/notify_channels.py:153`<br>`app/notify/notify_channels.py:155` | R2 | 调用链：upsert_channel -> ChannelConfig.validate -> ConfigError |
| notify/notify_models.py | NotifyKind | notify/notify_models.py:54 | `app/notify/notifier.py:210`<br>`app/notify/notifier.py:234`<br>`app/notify/notifier.py:289`<br>`app/notify/notify_models.py:288` | R2 | 调用链：create_event -> NotifyEvent.create -> NotifyKind |
| notify/notify_models.py | NotifyKind.coerce | notify/notify_models.py:65 | `app/notify/notifier.py:236`<br>`app/notify/notify_models.py:288`<br>`app/notify/notify_models.py:310`<br>`app/notify/notify_models.py:371` | R2 | 调用链：create_event -> NotifyEvent.create -> NotifyKind.coerce |
| notify/notify_models.py | Severity | notify/notify_models.py:92 | `app/notify/notify_models.py:102`<br>`app/notify/notify_models.py:289`<br>`app/notify/notify_models.py:301`<br>`app/notify/notify_models.py:598` | R2 | 调用链：create_event -> NotifyEvent.create -> Severity |
| notify/notify_models.py | Severity.coerce | notify/notify_models.py:102 | `app/notify/notify_models.py:289`<br>`app/notify/notify_models.py:311`<br>`app/notify/notify_models.py:372`<br>`app/notify/notify_models.py:598` | R2 | 调用链：create_event -> NotifyEvent.create -> Severity.coerce |
| notify/notify_models.py | ChannelKind | notify/notify_models.py:155 | `app/notify/notify_channels.py:793`<br>`app/notify/notify_channels.py:812`<br>`app/notify/notify_channels.py:814`<br>`app/notify/notify_models.py:165` | R2 | 调用链：list_channels -> ChannelConfig.masked -> ChannelKind |
| notify/notify_models.py | ChannelKind.coerce | notify/notify_models.py:165 | `app/notify/notify_channels.py:795`<br>`app/notify/notify_channels.py:815`<br>`app/notify/notify_models.py:404`<br>`app/notify/notify_models.py:469` | R2 | 调用链：preview_notify_template -> preview_template -> ChannelKind.coerce |
| notify/notify_models.py | RetryPolicy | notify/notify_models.py:201 | `app/notify/notifier.py:211`<br>`app/notify/notifier.py:224`<br>`app/notify/notify_models.py:250`<br>`app/notify/notify_models.py:411` | R2 | 调用链：publish -> get_notifier -> __init__ -> RetryPolicy |
| notify/notify_models.py | RetryPolicy.backoff_delay | notify/notify_models.py:222 | `app/notify/notify_models.py:239`<br>`app/notify/notify_store.py:77` | R2 | 调用链：_deliver_one -> SQLiteDeliveryStore.mark_failed -> plan_failure -> RetryPolicy.backoff_delay |
| notify/notify_models.py | RetryPolicy.can_retry | notify/notify_models.py:233 | `app/notify/notify_store.py:74` | R2 | 调用链：_deliver_one -> SQLiteDeliveryStore.mark_failed -> plan_failure -> RetryPolicy.can_retry |
| notify/notify_models.py | RetryPolicy.describe | notify/notify_models.py:260 | `app/notify/notify_models.py:444` | R2 | 调用链：list_channels -> ChannelConfig.masked -> RetryPolicy.describe |
| notify/notify_models.py | NotifyEvent | notify/notify_models.py:272 | `app/notify/notifier.py:344`<br>`app/notify/notifier.py:350`<br>`app/notify/notify_models.py:307`<br>`app/notify/notify_models.py:362` | R2 | 调用链：create_event -> publish -> NotifyEvent |
| notify/notify_models.py | NotifyEvent.create | notify/notify_models.py:297 | `app/routers/notify_api.py:270` | R2 | 调用链：create_event -> NotifyEvent.create |
| notify/notify_models.py | NotifyEvent.fingerprint | notify/notify_models.py:320 | `app/notify/notify_models.py:343` | R2 | 调用链：create_event -> NotifyEvent.dedupe_key -> NotifyEvent.fingerprint |
| notify/notify_models.py | NotifyEvent.dedupe_key | notify/notify_models.py:341 | `app/notify/notifier.py:367`<br>`app/notify/notify_queue.py:573`<br>`app/notify/notify_store.py:292`<br>`app/notify/notify_store.py:703` | R2 | 调用链：create_event -> NotifyEvent.dedupe_key |
| notify/notify_models.py | NotifyEvent.to_record | notify/notify_models.py:350 | `app/notify/notify_queue.py:340`<br>`app/notify/notify_queue.py:552`<br>`app/notify/notify_queue.py:589`<br>`app/notify/notify_queue.py:900` | R2 | 调用链：publish -> Notifier.emit -> MemoryDeliveryStore.save_event -> NotifyEvent.to_record |
| notify/notify_models.py | NotifyEvent.from_record | notify/notify_models.py:362 | `app/notify/notify_store.py:264`<br>`app/notify/notify_store.py:269`<br>`app/notify/notify_store.py:680` | R2 | 调用链：publish -> Notifier.emit -> MemoryDeliveryStore.save_event -> NotifyEvent.from_record |
| notify/notify_models.py | ChannelConfig | notify/notify_models.py:384 | `app/notify/notifier.py:205`<br>`app/notify/notifier.py:226`<br>`app/notify/notifier.py:256`<br>`app/notify/notifier.py:257` | R2 | 调用链：upsert_channel -> ChannelConfig |
| notify/notify_models.py | ChannelConfig.validate | notify/notify_models.py:418 | `app/routers/notify_api.py:230` | R2 | 调用链：upsert_channel -> ChannelConfig.validate |
| notify/notify_models.py | ChannelConfig.recipients | notify/notify_models.py:430 | `app/notify/notify_channels.py:405`<br>`app/notify/notify_channels.py:411`<br>`app/notify/notify_channels.py:424`<br>`app/notify/notify_models.py:423` | R2 | 调用链：upsert_channel -> ChannelConfig.validate -> ChannelConfig.recipients |
| notify/notify_models.py | ChannelConfig.masked | notify/notify_models.py:435 | `app/routers/notify_api.py:195`<br>`app/routers/notify_api.py:234`<br>`app/routers/notify_api.py:246` | R2 | 调用链：list_channels -> ChannelConfig.masked |
| notify/notify_models.py | DeliveryState | notify/notify_models.py:497 | `app/notify/notify_models.py:507`<br>`app/notify/notify_models.py:599`<br>`app/notify/notify_store.py:198`<br>`app/notify/notify_store.py:454` | R2 | 调用链：_deliver_one -> SQLiteDeliveryStore.mark_failed -> plan_failure -> DeliveryState |
| notify/notify_models.py | DeliveryState.coerce | notify/notify_models.py:507 | `app/notify/notify_models.py:599`<br>`app/notify/notify_models.py:686`<br>`app/notify/notify_store.py:457`<br>`app/notify/notify_store.py:893` | R2 | 调用链：Notifier.depth_by_priority -> Notifier.pending -> MemoryDeliveryStore.list_deliveries -> DeliveryState.coerce |
| notify/notify_models.py | DeliveryAttempt | notify/notify_models.py:529 | `app/notify/notify_models.py:552`<br>`app/notify/notify_models.py:604`<br>`app/notify/notify_models.py:632`<br>`app/notify/notify_store.py:204` | R2 | 调用链：deliver -> Notifier.deliver_once -> MemoryDeliveryStore.requeue_expired -> DeliveryAttempt |
| notify/notify_models.py | DeliveryAttempt.from_record | notify/notify_models.py:552 | `app/notify/notify_models.py:604`<br>`app/notify/notify_models.py:698`<br>`app/notify/notify_store.py:253`<br>`app/notify/notify_store.py:469` | R2 | 调用链：Notifier.emit -> MemoryDeliveryStore.enqueue -> _load -> DeliveryAttempt.from_record |
| notify/notify_models.py | Delivery | notify/notify_models.py:565 | `app/notify/notifier.py:348`<br>`app/notify/notifier.py:379`<br>`app/notify/notifier.py:433`<br>`app/notify/notifier.py:467` | R2 | 调用链：create_event -> publish -> Delivery |
| notify/notify_models.py | Delivery.to_record | notify/notify_models.py:638 | `app/notify/notify_store.py:246`<br>`app/notify/notify_store.py:706` | R2 | 调用链：publish -> Notifier.emit -> SQLiteDeliveryStore.enqueue -> Delivery.to_record |
| notify/notify_models.py | Delivery.from_record | notify/notify_models.py:664 | `app/notify/notify_store.py:246`<br>`app/notify/notify_store.py:636` | R2 | 调用链：Notifier.emit -> MemoryDeliveryStore.enqueue -> _snapshot -> Delivery.from_record |
| notify/notify_preview.py | preview_template | notify/notify_preview.py:33 | `app/routers/notify_api.py:320` | R2 | 调用链：preview_notify_template -> preview_template |
| notify/notify_priority.py | NotifyPriority | notify/notify_priority.py:62 | `app/notify/notify_priority.py:221`<br>`app/notify/notify_priority.py:236`<br>`app/notify/notify_priority.py:241`<br>`app/notify/notify_priority.py:246` | R2 | 调用链：publish -> Notifier.emit -> priority_of -> NotifyPriority |
| notify/notify_priority.py | NotifyPriority.coerce | notify/notify_priority.py:75 | `app/notify/notify_priority.py:236`<br>`app/notify/notify_priority.py:241`<br>`app/notify/notify_priority.py:246`<br>`app/notify/notify_priority.py:251` | R2 | 调用链：publish -> Notifier.emit -> priority_of -> NotifyPriority.coerce |
| notify/notify_priority.py | priority_enabled | notify/notify_priority.py:146 | `app/notify/notifier.py:240`<br>`app/notify/notify_priority.py:438` | R2 | 调用链：publish -> get_notifier -> __init__ -> priority_enabled |
| notify/notify_priority.py | starve_window | notify/notify_priority.py:155 | `app/notify/notify_priority.py:316`<br>`app/notify/notify_priority.py:439` | R2 | 调用链：get_notifier -> __init__ -> open_scheduler -> starve_window |
| notify/notify_priority.py | kind_of | notify/notify_priority.py:203 | `app/notify/notify_priority.py:244` | R2 | 调用链：publish -> Notifier.emit -> priority_of -> kind_of |
| notify/notify_priority.py | priority_of | notify/notify_priority.py:217 | `app/notify/notifier.py:388`<br>`app/notify/notify_priority.py:267`<br>`app/notify/notify_queue.py:222`<br>`app/notify/notify_queue.py:223` | R2 | 调用链：create_event -> publish -> Notifier.emit -> priority_of |
| notify/notify_priority.py | sort_key | notify/notify_priority.py:254 | `app/notify/notify_priority.py:261`<br>`app/notify/notify_priority.py:266`<br>`app/notify/notify_queue.py:157` | R2 | 调用链：_claim -> PriorityScheduler.select -> _default_entry_key -> sort_key |
| notify/notify_priority.py | count_by_priority | notify/notify_priority.py:277 | `app/notify/notifier.py:338`<br>`app/notify/notify_queue.py:398` | R2 | 调用链：deliver -> Notifier.stats -> Notifier.depth_by_priority -> count_by_priority |
| notify/notify_priority.py | PriorityScheduler | notify/notify_priority.py:294 | `app/notify/notifier.py:216`<br>`app/notify/notifier.py:241`<br>`app/notify/notifier.py:315`<br>`app/notify/notify_priority.py:434` | R2 | 调用链：publish -> get_notifier -> __init__ -> PriorityScheduler |
| notify/notify_priority.py | PriorityScheduler.select | notify/notify_priority.py:380 | `app/notify/notifier.py:452`<br>`app/notify/notify_queue.py:359`<br>`app/notify/notify_queue.py:630`<br>`app/notify/notify_queue.py:932` | R2 | 调用链：deliver -> Notifier.deliver_once -> _claim -> PriorityScheduler.select |
| notify/notify_priority.py | open_scheduler | notify/notify_priority.py:429 | `app/notify/notifier.py:243`<br>`app/notify/notify_queue.py:299`<br>`app/notify/notify_queue.py:498`<br>`app/notify/notify_queue.py:799` | R2 | 调用链：publish -> get_notifier -> __init__ -> open_scheduler |
| notify/notify_queue.py | candidate_window | notify/notify_queue.py:104 | `app/notify/notify_queue.py:619`<br>`app/notify/notify_queue.py:915` | R2 | 调用链：Notifier.deliver_once -> _claim -> ExternalNotifyQueue.dequeue -> candidate_window |
| notify/notify_queue.py | QueueEntry | notify/notify_queue.py:112 | `app/notify/notify_queue.py:159`<br>`app/notify/notify_queue.py:180`<br>`app/notify/notify_queue.py:204`<br>`app/notify/notify_queue.py:247` | R2 | 调用链：Notifier.deliver_once -> _claim -> ExternalNotifyQueue.dequeue -> QueueEntry |
| notify/notify_queue.py | QueueEntry.lease_live | notify/notify_queue.py:149 | `app/notify/notify_queue.py:357`<br>`app/notify/notify_queue.py:397`<br>`app/notify/notify_queue.py:406` | R2 | 调用链：Notifier.deliver_once -> _claim -> MemoryNotifyQueue.dequeue -> QueueEntry.lease_live |
| notify/notify_queue.py | QueueEntry.from_record | notify/notify_queue.py:180 | `app/notify/notify_queue.py:929`<br>`app/notify/notify_queue.py:954` | R2 | 调用链：Notifier.deliver_once -> _claim -> ExternalNotifyQueue.dequeue -> QueueEntry.from_record |
| notify/notify_queue.py | entry_key | notify/notify_queue.py:204 | `app/notify/notify_queue.py:359`<br>`app/notify/notify_queue.py:398`<br>`app/notify/notify_queue.py:630`<br>`app/notify/notify_queue.py:932` | R2 | 调用链：Notifier.deliver_once -> _claim -> ExternalNotifyQueue.dequeue -> entry_key |
| notify/notify_queue.py | MemoryNotifyQueue | notify/notify_queue.py:279 | `app/notify/notifier.py:247`<br>`app/notify/notifier.py:252`<br>`app/notify/notifier.py:304`<br>`app/notify/notify_queue.py:1017` | R2 | 调用链：publish -> get_notifier -> __init__ -> MemoryNotifyQueue |
| notify/notify_queue.py | MemoryNotifyQueue.dequeue | notify/notify_queue.py:351 | `app/notify/notifier.py:445`<br>`app/notify/notify_queue.py:909` | R2 | 调用链：deliver -> Notifier.deliver_once -> _claim -> MemoryNotifyQueue.dequeue |
| notify/notify_queue.py | MemoryNotifyQueue.depth_by_priority | notify/notify_queue.py:387 | `app/notify/notifier.py:332`<br>`app/notify/notify_queue.py:385`<br>`app/notify/notify_queue.py:990` | R2 | 调用链：deliver -> Notifier.stats -> Notifier.depth_by_priority -> MemoryNotifyQueue.depth_by_priority |
| notify/notify_queue.py | MemoryNotifyQueue.binds | notify/notify_queue.py:417 | `app/notify/notifier.py:247`<br>`app/notify/notify_queue.py:1017` | R2 | 调用链：publish -> get_notifier -> __init__ -> MemoryNotifyQueue.binds |
| notify/notify_queue.py | SqliteNotifyQueue | notify/notify_queue.py:459 | `app/notify/notifier.py:247`<br>`app/notify/notifier.py:252`<br>`app/notify/notifier.py:304`<br>`app/notify/notify_queue.py:1072` | R2 | 调用链：publish -> get_notifier -> __init__ -> SqliteNotifyQueue |
| notify/notify_queue.py | SqliteNotifyQueue.dequeue | notify/notify_queue.py:612 | `app/notify/notifier.py:445` | R2 | 调用链：deliver -> Notifier.deliver_once -> _claim -> SqliteNotifyQueue.dequeue |
| notify/notify_queue.py | SqliteNotifyQueue.depth_by_priority | notify/notify_queue.py:689 | `app/notify/notifier.py:332` | R2 | 调用链：deliver -> Notifier.stats -> Notifier.depth_by_priority -> SqliteNotifyQueue.depth_by_priority |
| notify/notify_queue.py | SqliteNotifyQueue.entry | notify/notify_queue.py:715 | `app/notify/notify_queue.py:653` | R2 | 调用链：Notifier.deliver_once -> _claim -> SqliteNotifyQueue.dequeue -> SqliteNotifyQueue.entry |
| notify/notify_queue.py | SqliteNotifyQueue.binds | notify/notify_queue.py:725 | `app/notify/notifier.py:247` | R2 | 调用链：publish -> get_notifier -> __init__ -> SqliteNotifyQueue.binds |
| notify/notify_queue.py | redis_client | notify/notify_queue.py:747 | `app/notify/notify_queue.py:805` | R2 | 调用链：_open_queue_from_env -> open_notify_queue -> __init__ -> redis_client |
| notify/notify_queue.py | ExternalNotifyQueue | notify/notify_queue.py:763 | `app/notify/notifier.py:247`<br>`app/notify/notifier.py:252`<br>`app/notify/notifier.py:304`<br>`app/notify/notify_queue.py:1080` | R2 | 调用链：publish -> get_notifier -> __init__ -> ExternalNotifyQueue |
| notify/notify_queue.py | ExternalNotifyQueue.kind | notify/notify_queue.py:844 | `app/notify/notifier.py:250`<br>`app/notify/notifier.py:304` | R2 | 调用链：publish -> get_notifier -> __init__ -> ExternalNotifyQueue.kind |
| notify/notify_queue.py | ExternalNotifyQueue.dequeue | notify/notify_queue.py:906 | `app/notify/notifier.py:445` | R2 | 调用链：deliver -> Notifier.deliver_once -> _claim -> ExternalNotifyQueue.dequeue |
| notify/notify_queue.py | ExternalNotifyQueue.depth_by_priority | notify/notify_queue.py:988 | `app/notify/notifier.py:332`<br>`app/notify/notify_queue.py:986` | R2 | 调用链：deliver -> Notifier.stats -> Notifier.depth_by_priority -> ExternalNotifyQueue.depth_by_priority |
| notify/notify_queue.py | ExternalNotifyQueue.binds | notify/notify_queue.py:1015 | `app/notify/notifier.py:247` | R2 | 调用链：publish -> get_notifier -> __init__ -> ExternalNotifyQueue.binds |
| notify/notify_queue.py | open_notify_queue | notify/notify_queue.py:1039 | `app/notify/notifier.py:95` | R2 | 调用链：get_notifier -> __init__ -> _open_queue_from_env -> open_notify_queue |
| notify/notify_store.py | now_or | notify/notify_store.py:47 | `app/notify/notify_store.py:276`<br>`app/notify/notify_store.py:306`<br>`app/notify/notify_store.py:332`<br>`app/notify/notify_store.py:363` | R2 | 调用链：deliver -> Notifier.deliver_once -> MemoryDeliveryStore.requeue_expired -> now_or |
| notify/notify_store.py | plan_failure | notify/notify_store.py:56 | `app/notify/notify_store.py:413`<br>`app/notify/notify_store.py:845` | R2 | 调用链：Notifier.deliver_once -> _deliver_one -> SQLiteDeliveryStore.mark_failed -> plan_failure |
| notify/notify_store.py | audit_entry | notify/notify_store.py:82 | `app/notify/notifier.py:359`<br>`app/notify/notifier.py:371`<br>`app/notify/notifier.py:392`<br>`app/notify/notifier.py:417` | R2 | 调用链：deliver -> Notifier.deliver_once -> audit_entry |
| notify/notify_store.py | DeliveryStore | notify/notify_store.py:121 | `app/notify/notifier.py:204`<br>`app/notify/notifier.py:592`<br>`app/notify/notifier.py:84`<br>`app/notify/notify_store.py:226` | R2 | 调用链：publish -> get_notifier -> __init__ -> DeliveryStore |
| notify/notify_store.py | DeliveryStore.save_event | notify/notify_store.py:127 | `app/notify/notifier.py:354` | R2 | 调用链：create_event -> publish -> Notifier.emit -> DeliveryStore.save_event |
| notify/notify_store.py | DeliveryStore.enqueue | notify/notify_store.py:137 | `app/notify/notifier.py:389` | R2 | 调用链：create_event -> publish -> Notifier.emit -> DeliveryStore.enqueue |
| notify/notify_store.py | DeliveryStore.claim_realtime_deliveries | notify/notify_store.py:153 | `app/notify/notifier.py:449` | R2 | 调用链：deliver -> Notifier.deliver_once -> _claim -> DeliveryStore.claim_realtime_deliveries |
| notify/notify_store.py | DeliveryStore.requeue_expired | notify/notify_store.py:164 | `app/notify/notifier.py:413` | R2 | 调用链：deliver -> Notifier.deliver_once -> DeliveryStore.requeue_expired |
| notify/notify_store.py | DeliveryStore.mark_sent | notify/notify_store.py:175 | `app/notify/notifier.py:489` | R2 | 调用链：deliver -> Notifier.deliver_once -> _deliver_one -> DeliveryStore.mark_sent |
| notify/notify_store.py | DeliveryStore.mark_failed | notify/notify_store.py:181 | `app/notify/notifier.py:496` | R2 | 调用链：deliver -> Notifier.deliver_once -> _deliver_one -> DeliveryStore.mark_failed |
| notify/notify_store.py | DeliveryStore.mark_dead_letter | notify/notify_store.py:187 | `app/notify/notifier.py:471` | R2 | 调用链：deliver -> Notifier.deliver_once -> _deliver_one -> DeliveryStore.mark_dead_letter |
| notify/notify_store.py | DeliveryStore.get | notify/notify_store.py:194 | `app/notify/notifier.py:446` | R2 | 调用链：deliver -> Notifier.deliver_once -> _claim -> DeliveryStore.get |
| notify/notify_store.py | DeliveryStore.list_deliveries | notify/notify_store.py:198 | `app/notify/notifier.py:552`<br>`app/notify/notifier.py:553`<br>`app/notify/notifier.py:554` | R2 | 调用链：Notifier.stats -> Notifier.depth_by_priority -> Notifier.pending -> DeliveryStore.list_deliveries |
| notify/notify_store.py | DeliveryStore.record_audit | notify/notify_store.py:208 | `app/notify/notifier.py:359`<br>`app/notify/notifier.py:371`<br>`app/notify/notifier.py:392`<br>`app/notify/notifier.py:417` | R2 | 调用链：deliver -> Notifier.deliver_once -> DeliveryStore.record_audit |
| notify/notify_store.py | DeliveryStore.audit_log | notify/notify_store.py:212 | `app/notify/notifier.py:560` | R2 | 调用链：notify_audit -> Notifier.audit_log -> DeliveryStore.audit_log |
| notify/notify_store.py | DeliveryStore.stats | notify/notify_store.py:216 | `app/notify/notifier.py:564` | R2 | 调用链：deliver -> Notifier.stats -> DeliveryStore.stats |
| notify/notify_store.py | MemoryDeliveryStore | notify/notify_store.py:226 | `app/notify/notify_store.py:960`<br>`app/routers/notify_api.py:68` | R2 | 调用链：publish -> get_notifier -> _default_store -> MemoryDeliveryStore |
| notify/notify_store.py | MemoryDeliveryStore.save_event | notify/notify_store.py:262 | `app/notify/notifier.py:354` | R2 | 调用链：create_event -> publish -> Notifier.emit -> MemoryDeliveryStore.save_event |
| notify/notify_store.py | MemoryDeliveryStore.enqueue | notify/notify_store.py:273 | `app/notify/notifier.py:389` | R2 | 调用链：create_event -> publish -> Notifier.emit -> MemoryDeliveryStore.enqueue |
| notify/notify_store.py | MemoryDeliveryStore.claim_realtime_deliveries | notify/notify_store.py:303 | `app/notify/notifier.py:449` | R2 | 调用链：deliver -> Notifier.deliver_once -> _claim -> MemoryDeliveryStore.claim_realtime_deliveries |
| notify/notify_store.py | MemoryDeliveryStore.requeue_expired | notify/notify_store.py:330 | `app/notify/notifier.py:413` | R2 | 调用链：deliver -> Notifier.deliver_once -> MemoryDeliveryStore.requeue_expired |
| notify/notify_store.py | MemoryDeliveryStore.mark_sent | notify/notify_store.py:384 | `app/notify/notifier.py:489` | R2 | 调用链：deliver -> Notifier.deliver_once -> _deliver_one -> MemoryDeliveryStore.mark_sent |
| notify/notify_store.py | MemoryDeliveryStore.mark_failed | notify/notify_store.py:405 | `app/notify/notifier.py:496` | R2 | 调用链：deliver -> Notifier.deliver_once -> _deliver_one -> MemoryDeliveryStore.mark_failed |
| notify/notify_store.py | MemoryDeliveryStore.mark_dead_letter | notify/notify_store.py:429 | `app/notify/notifier.py:471` | R2 | 调用链：deliver -> Notifier.deliver_once -> _deliver_one -> MemoryDeliveryStore.mark_dead_letter |
| notify/notify_store.py | MemoryDeliveryStore.get | notify/notify_store.py:450 | `app/notify/notifier.py:446` | R2 | 调用链：deliver -> Notifier.deliver_once -> _claim -> MemoryDeliveryStore.get |
| notify/notify_store.py | MemoryDeliveryStore.list_deliveries | notify/notify_store.py:454 | `app/notify/notifier.py:552`<br>`app/notify/notifier.py:553`<br>`app/notify/notifier.py:554` | R2 | 调用链：Notifier.stats -> Notifier.depth_by_priority -> Notifier.pending -> MemoryDeliveryStore.list_deliveries |
| notify/notify_store.py | MemoryDeliveryStore.record_audit | notify/notify_store.py:472 | `app/notify/notifier.py:359`<br>`app/notify/notifier.py:371`<br>`app/notify/notifier.py:392`<br>`app/notify/notifier.py:417` | R2 | 调用链：deliver -> Notifier.deliver_once -> MemoryDeliveryStore.record_audit |
| notify/notify_store.py | MemoryDeliveryStore.audit_log | notify/notify_store.py:476 | `app/notify/notifier.py:560` | R2 | 调用链：notify_audit -> Notifier.audit_log -> MemoryDeliveryStore.audit_log |
| notify/notify_store.py | MemoryDeliveryStore.stats | notify/notify_store.py:486 | `app/notify/notifier.py:564` | R2 | 调用链：deliver -> Notifier.stats -> MemoryDeliveryStore.stats |
| notify/notify_store.py | SQLiteDeliveryStore | notify/notify_store.py:588 | `app/notify/notify_queue.py:727`<br>`app/notify/notify_store.py:961`<br>`app/routers/notify_api.py:69` | R2 | 调用链：publish -> get_notifier -> _default_store -> SQLiteDeliveryStore |
| notify/notify_store.py | SQLiteDeliveryStore.save_event | notify/notify_store.py:666 | `app/notify/notifier.py:354` | R2 | 调用链：create_event -> publish -> Notifier.emit -> SQLiteDeliveryStore.save_event |
| notify/notify_store.py | SQLiteDeliveryStore.enqueue | notify/notify_store.py:684 | `app/notify/notifier.py:389` | R2 | 调用链：create_event -> publish -> Notifier.emit -> SQLiteDeliveryStore.enqueue |
| notify/notify_store.py | SQLiteDeliveryStore.claim_realtime_deliveries | notify/notify_store.py:716 | `app/notify/notifier.py:449` | R2 | 调用链：deliver -> Notifier.deliver_once -> _claim -> SQLiteDeliveryStore.claim_realtime_deliveries |
| notify/notify_store.py | SQLiteDeliveryStore.requeue_expired | notify/notify_store.py:754 | `app/notify/notifier.py:413` | R2 | 调用链：deliver -> Notifier.deliver_once -> SQLiteDeliveryStore.requeue_expired |
| notify/notify_store.py | SQLiteDeliveryStore.mark_sent | notify/notify_store.py:817 | `app/notify/notifier.py:489` | R2 | 调用链：deliver -> Notifier.deliver_once -> _deliver_one -> SQLiteDeliveryStore.mark_sent |
| notify/notify_store.py | SQLiteDeliveryStore.mark_failed | notify/notify_store.py:837 | `app/notify/notifier.py:496` | R2 | 调用链：deliver -> Notifier.deliver_once -> _deliver_one -> SQLiteDeliveryStore.mark_failed |
| notify/notify_store.py | SQLiteDeliveryStore.mark_dead_letter | notify/notify_store.py:861 | `app/notify/notifier.py:471` | R2 | 调用链：deliver -> Notifier.deliver_once -> _deliver_one -> SQLiteDeliveryStore.mark_dead_letter |
| notify/notify_store.py | SQLiteDeliveryStore.get | notify/notify_store.py:882 | `app/notify/notifier.py:446` | R2 | 调用链：deliver -> Notifier.deliver_once -> _claim -> SQLiteDeliveryStore.get |
| notify/notify_store.py | SQLiteDeliveryStore.list_deliveries | notify/notify_store.py:886 | `app/notify/notifier.py:552`<br>`app/notify/notifier.py:553`<br>`app/notify/notifier.py:554` | R2 | 调用链：Notifier.stats -> Notifier.depth_by_priority -> Notifier.pending -> SQLiteDeliveryStore.list_deliveries |
| notify/notify_store.py | SQLiteDeliveryStore.attempts | notify/notify_store.py:906 | `app/notify/notify_store.py:775`<br>`app/notify/notify_store.py:787` | R2 | 调用链：deliver -> Notifier.deliver_once -> SQLiteDeliveryStore.requeue_expired -> SQLiteDeliveryStore.attempts |
| notify/notify_store.py | SQLiteDeliveryStore.record_audit | notify/notify_store.py:910 | `app/notify/notifier.py:359`<br>`app/notify/notifier.py:371`<br>`app/notify/notifier.py:392`<br>`app/notify/notifier.py:417` | R2 | 调用链：deliver -> Notifier.deliver_once -> SQLiteDeliveryStore.record_audit |
| notify/notify_store.py | SQLiteDeliveryStore.audit_log | notify/notify_store.py:924 | `app/notify/notifier.py:560` | R2 | 调用链：notify_audit -> Notifier.audit_log -> SQLiteDeliveryStore.audit_log |
| notify/notify_store.py | SQLiteDeliveryStore.stats | notify/notify_store.py:934 | `app/notify/notifier.py:564` | R2 | 调用链：deliver -> Notifier.stats -> SQLiteDeliveryStore.stats |
| notify/notify_templates.py | TemplateError | notify/notify_templates.py:29 | `app/notify/notify_templates.py:103`<br>`app/notify/notify_templates.py:113`<br>`app/notify/notify_templates.py:119`<br>`app/notify/notify_templates.py:94` | R2 | 调用链：preview_notify_template -> preview_template -> render -> TemplateError |
| notify/notify_templates.py | render | notify/notify_templates.py:75 | `app/notify/notify_channels.py:341`<br>`app/notify/notify_channels.py:419`<br>`app/notify/notify_channels.py:420`<br>`app/notify/notify_channels.py:523` | R2 | 调用链：preview_notify_template -> preview_template -> render |
| notify/notify_templates.py | build_context | notify/notify_templates.py:147 | `app/notify/notifier.py:378`<br>`app/notify/notify_store.py:277`<br>`app/notify/notify_store.py:688` | R2 | 调用链：create_event -> publish -> Notifier.emit -> build_context |
| notify/notify_templates.py | format_ts | notify/notify_templates.py:195 | `app/notify/notify_templates.py:188` | R2 | 调用链：publish -> Notifier.emit -> build_context -> format_ts |
| notify/notify_templates.py | default_body_template | notify/notify_templates.py:279 | `app/notify/notify_channels.py:246`<br>`app/notify/notify_preview.py:37` | R2 | 调用链：preview_notify_template -> preview_template -> default_body_template |
| notify/notify_templates.py | default_subject_template | notify/notify_templates.py:287 | `app/notify/notify_channels.py:417`<br>`app/notify/notify_preview.py:38` | R2 | 调用链：preview_notify_template -> preview_template -> default_subject_template |
| providers/pool_control.py | PoolControlError | providers/pool_control.py:32 | `app/providers/pool_control.py:165` | R2 | 调用链：reset_llm_pool -> reset_pool_health -> PoolControl.reset_pool_health -> PoolControlError |
| providers/pool_control.py | PoolControl | providers/pool_control.py:36 | `app/providers/pool_control.py:204`<br>`app/providers/pool_control.py:208`<br>`app/providers/pool_control.py:212` | R2 | 调用链：get_llm_pool_status -> pool_status -> get_pool_control -> PoolControl |
| providers/pool_control.py | PoolControl.pool_status | providers/pool_control.py:141 | `app/providers/pool_control.py:195`<br>`app/providers/pool_control.py:235` | R2 | 调用链：get_llm_pool_status -> pool_status -> PoolControl.pool_status |
| providers/pool_control.py | PoolControl.reset_pool_health | providers/pool_control.py:156 | `app/providers/pool_control.py:239` | R2 | 调用链：reset_llm_pool -> reset_pool_health -> PoolControl.reset_pool_health |
| providers/pool_control.py | get_pool_control | providers/pool_control.py:204 | `app/providers/pool_control.py:227`<br>`app/providers/pool_control.py:231`<br>`app/providers/pool_control.py:235`<br>`app/providers/pool_control.py:239` | R2 | 调用链：get_llm_pool_status -> pool_status -> get_pool_control |
| providers/pool_control.py | pool_status | providers/pool_control.py:234 | `app/routers/runtime.py:1665`<br>`app/routers/runtime.py:1687` | R2 | 调用链：get_llm_pool_status -> pool_status |
| providers/pool_control.py | reset_pool_health | providers/pool_control.py:238 | `app/routers/runtime.py:1677` | R2 | 调用链：reset_llm_pool -> reset_pool_health |
| runtime/asset_dsl.py | DslError | runtime/asset_dsl.py:37 | `app/runtime/asset_dsl.py:155`<br>`app/runtime/asset_dsl.py:164`<br>`app/runtime/asset_dsl.py:239`<br>`app/runtime/asset_dsl.py:322` | R2 | 调用链：enrich_asset -> upsert_and_enrich -> _reupsert -> DslError |
| runtime/asset_dsl.py | DslSyntaxError | runtime/asset_dsl.py:57 | `app/runtime/asset_dsl.py:196`<br>`app/runtime/asset_dsl.py:205`<br>`app/runtime/asset_dsl.py:216`<br>`app/runtime/asset_dsl.py:346` | R2 | 调用链：query_assets -> parse -> parse -> DslSyntaxError |
| runtime/asset_dsl.py | UnknownFieldError | runtime/asset_dsl.py:60 | `app/runtime/asset_dsl.py:126`<br>`app/runtime/asset_dsl.py:133` | R2 | 调用链：validate_dsl -> _stats -> _canonical_field -> UnknownFieldError |
| runtime/asset_dsl.py | UnsafeInputError | runtime/asset_dsl.py:63 | `app/runtime/asset_dsl.py:226`<br>`app/runtime/asset_dsl.py:230`<br>`app/runtime/asset_dsl.py:247` | R2 | 调用链：query_assets -> parse -> tokenize -> UnsafeInputError |
| runtime/asset_dsl.py | ScopeRequiredError | runtime/asset_dsl.py:66 | `app/runtime/asset_dsl.py:615`<br>`app/runtime/asset_dsl.py:618`<br>`app/runtime/asset_dsl.py:639`<br>`app/runtime/asset_dsl.py:676` | R2 | 调用链：query_assets -> query_dsl_in_scope -> _normalize_scope -> ScopeRequiredError |
| runtime/asset_dsl.py | field_kind | runtime/asset_dsl.py:136 | `app/runtime/asset_dsl.py:162`<br>`app/runtime/asset_dsl.py:466`<br>`app/runtime/asset_service.py:161` | R2 | 调用链：query_assets -> _match_node -> _match_leaf -> field_kind |
| runtime/asset_dsl.py | Token | runtime/asset_dsl.py:176 | `app/runtime/asset_dsl.py:189`<br>`app/runtime/asset_dsl.py:201`<br>`app/runtime/asset_dsl.py:209`<br>`app/runtime/asset_dsl.py:213` | R2 | 调用链：query_assets -> parse -> __init__ -> Token |
| runtime/asset_dsl.py | Token.is_keyword | runtime/asset_dsl.py:184 | `app/runtime/asset_dsl.py:357` | R2 | 调用链：parse -> parse_or -> _chain -> Token.is_keyword |
| runtime/asset_dsl.py | tokenize | runtime/asset_dsl.py:236 | `app/runtime/asset_dsl.py:429` | R2 | 调用链：query_assets -> query_assets -> parse -> tokenize |
| runtime/asset_dsl.py | Node | runtime/asset_dsl.py:266 | `app/runtime/asset_dsl.py:280`<br>`app/runtime/asset_dsl.py:285`<br>`app/runtime/asset_dsl.py:289`<br>`app/runtime/asset_dsl.py:297` | R2 | 调用链：query_assets -> query_assets -> parse -> Node |
| runtime/asset_dsl.py | Node.leaf | runtime/asset_dsl.py:279 | `app/runtime/asset_dsl.py:376`<br>`app/runtime/asset_dsl.py:384`<br>`app/runtime/asset_dsl.py:424` | R2 | 调用链：parse_or -> parse_and -> parse_atom -> Node.leaf |
| runtime/asset_dsl.py | Node.and_ | runtime/asset_dsl.py:285 | `app/runtime/asset_dsl.py:366` | R2 | 调用链：parse -> parse_or -> parse_and -> Node.and_ |
| runtime/asset_dsl.py | Node.or_ | runtime/asset_dsl.py:289 | `app/runtime/asset_dsl.py:363` | R2 | 调用链：parse -> parse -> parse_or -> Node.or_ |
| runtime/asset_dsl.py | Node.is_leaf | runtime/asset_dsl.py:292 | `app/runtime/asset_dsl.py:306`<br>`app/runtime/asset_dsl.py:312`<br>`app/runtime/asset_dsl.py:323`<br>`app/runtime/asset_dsl.py:507` | R2 | 调用链：query_assets -> query_assets -> _match_node -> Node.is_leaf |
| runtime/asset_dsl.py | Node.walk | runtime/asset_dsl.py:295 | `app/runtime/asset_dsl.py:305`<br>`app/runtime/asset_dsl.py:311`<br>`app/runtime/asset_dsl.py:535` | R2 | 调用链：query_assets -> validate_dsl -> _stats -> Node.walk |
| runtime/asset_dsl.py | Node.fields_used | runtime/asset_dsl.py:303 | `app/runtime/asset_dsl.py:556` | R2 | 调用链：query_assets -> validate_dsl -> _stats -> Node.fields_used |
| runtime/asset_dsl.py | Node.aliases_used | runtime/asset_dsl.py:308 | `app/runtime/asset_dsl.py:556` | R2 | 调用链：query_assets -> validate_dsl -> _stats -> Node.aliases_used |
| runtime/asset_dsl.py | parse | runtime/asset_dsl.py:427 | `app/runtime/asset_dsl.py:522`<br>`app/runtime/asset_dsl.py:561`<br>`app/runtime/asset_dsl.py:570`<br>`app/runtime/asset_service.py:213` | R2 | 调用链：query_assets -> query_assets -> parse |
| runtime/asset_dsl.py | to_where | runtime/asset_dsl.py:518 | `app/runtime/asset_dsl.py:562`<br>`app/runtime/asset_dsl.py:574`<br>`app/runtime/asset_service.py:270` | R2 | 调用链：query_assets -> query_assets -> to_where |
| runtime/asset_dsl.py | validate_dsl | runtime/asset_dsl.py:566 | `app/runtime/asset_service.py:271` | R2 | 调用链：query_assets -> query_assets -> validate_dsl |
| runtime/asset_dsl.py | query_dsl_in_scope | runtime/asset_dsl.py:680 | `app/runtime/asset_service.py:277` | R2 | 调用链：query_assets -> query_assets -> query_dsl_in_scope |
| runtime/asset_graph.py | AssetIPInvalid | runtime/asset_graph.py:86 | `app/runtime/asset_graph.py:110` | R2 | 调用链：_reupsert -> AssetGraph.upsert_endpoint -> validate_ip -> AssetIPInvalid |
| runtime/asset_graph.py | normalize_icp | runtime/asset_graph.py:89 | `app/runtime/asset_graph.py:734`<br>`app/runtime/asset_graph.py:807` | R2 | 调用链：_create_company -> AssetServiceSink.upsert_company -> AssetGraph.upsert_company -> normalize_icp |
| runtime/asset_graph.py | domain_key | runtime/asset_graph.py:93 | `app/runtime/asset_graph.py:1002`<br>`app/runtime/asset_graph.py:1147`<br>`app/runtime/asset_graph.py:1213`<br>`app/runtime/asset_graph.py:132` | R2 | 调用链：upsert_and_enrich -> _reupsert -> AssetGraph.upsert_subdomain -> domain_key |
| runtime/asset_graph.py | is_ip | runtime/asset_graph.py:97 | `app/enrich/enrich_asset.py:234`<br>`app/enrich/enrich_asset.py:296`<br>`app/runtime/asset_graph.py:1040`<br>`app/runtime/asset_graph.py:1060` | R2 | 调用链：upsert_and_enrich -> enrich_asset_by_id -> enrich_asset -> is_ip |
| runtime/asset_graph.py | validate_ip | runtime/asset_graph.py:106 | `app/runtime/asset_graph.py:1005`<br>`app/runtime/asset_graph.py:1037`<br>`app/runtime/asset_graph.py:921`<br>`app/runtime/asset_graph.py:976` | R2 | 调用链：upsert_and_enrich -> _reupsert -> AssetGraph.upsert_endpoint -> validate_ip |
| runtime/asset_graph.py | calc_c_segment | runtime/asset_graph.py:114 | `app/runtime/asset_graph.py:1017`<br>`app/runtime/asset_graph.py:1044`<br>`app/runtime/asset_graph.py:791`<br>`app/runtime/asset_graph.py:811` | R2 | 调用链：upsert_and_enrich -> _reupsert -> AssetGraph.upsert_endpoint -> calc_c_segment |
| runtime/asset_graph.py | cidr_contains | runtime/asset_graph.py:122 | `app/runtime/asset_graph.py:781` | R2 | 调用链：_apply_attribution -> _explain -> _company_by_ip -> cidr_contains |
| runtime/asset_graph.py | root_domain_of | runtime/asset_graph.py:130 | `app/runtime/asset_graph.py:1014`<br>`app/runtime/asset_graph.py:1040`<br>`app/runtime/asset_graph.py:937`<br>`app/runtime/asset_graph.py:979` | R2 | 调用链：upsert_and_enrich -> _reupsert -> AssetGraph.upsert_endpoint -> root_domain_of |
| runtime/asset_graph.py | default_port | runtime/asset_graph.py:141 | `app/runtime/asset_graph.py:171`<br>`app/runtime/asset_graph.py:172`<br>`app/runtime/asset_graph.py:177` | R2 | 调用链：_reupsert -> AssetGraph.upsert_endpoint -> parse_url_parts -> default_port |
| runtime/asset_graph.py | normalize_url | runtime/asset_graph.py:150 | `app/runtime/asset_graph.py:1038`<br>`app/runtime/asset_graph.py:977` | R2 | 调用链：upsert_and_enrich -> _reupsert -> AssetGraph.upsert_endpoint -> normalize_url |
| runtime/asset_graph.py | parse_url_parts | runtime/asset_graph.py:160 | `app/enrich/enrich_asset.py:97`<br>`app/runtime/asset_graph.py:1039`<br>`app/runtime/asset_graph.py:430`<br>`app/runtime/asset_graph.py:978` | R2 | 调用链：upsert_and_enrich -> _reupsert -> AssetGraph.upsert_endpoint -> parse_url_parts |
| runtime/asset_graph.py | AuthItem | runtime/asset_graph.py:209 | `app/runtime/asset_graph.py:227`<br>`app/runtime/asset_graph.py:244`<br>`app/runtime/asset_graph.py:253` | R2 | 调用链：_reupsert -> AssetGraph.upsert_http_service -> AuthItem.coerce -> AuthItem |
| runtime/asset_graph.py | AuthItem.from_dict | runtime/asset_graph.py:244 | `app/runtime/asset_graph.py:257` | R2 | 调用链：_reupsert -> AssetGraph.upsert_http_service -> AuthItem.coerce -> AuthItem.from_dict |
| runtime/asset_graph.py | AuthItem.coerce | runtime/asset_graph.py:253 | `app/runtime/asset_graph.py:1018`<br>`app/runtime/asset_graph.py:554`<br>`app/runtime/asset_graph.py:987` | R2 | 调用链：upsert_and_enrich -> _reupsert -> AssetGraph.upsert_http_service -> AuthItem.coerce |
| runtime/asset_graph.py | ParamItem | runtime/asset_graph.py:261 | `app/runtime/asset_graph.py:276`<br>`app/runtime/asset_graph.py:290`<br>`app/runtime/asset_graph.py:296` | R2 | 调用链：_reupsert -> AssetGraph.upsert_endpoint -> ParamItem.coerce -> ParamItem |
| runtime/asset_graph.py | ParamItem.from_dict | runtime/asset_graph.py:290 | `app/runtime/asset_graph.py:300` | R2 | 调用链：_reupsert -> AssetGraph.upsert_endpoint -> ParamItem.coerce -> ParamItem.from_dict |
| runtime/asset_graph.py | ParamItem.coerce | runtime/asset_graph.py:296 | `app/runtime/asset_graph.py:1045`<br>`app/runtime/asset_graph.py:552` | R2 | 调用链：upsert_and_enrich -> _reupsert -> AssetGraph.upsert_endpoint -> ParamItem.coerce |
| runtime/asset_graph.py | Asset | runtime/asset_graph.py:338 | `app/enrich/enrich_asset.py:101`<br>`app/enrich/enrich_asset.py:154`<br>`app/enrich/enrich_asset.py:172`<br>`app/enrich/enrich_asset.py:204` | R2 | 调用链：enrich_asset -> upsert_and_enrich -> Asset |
| runtime/asset_graph.py | Asset.natural_key | runtime/asset_graph.py:391 | `app/runtime/asset_graph.py:1107`<br>`app/runtime/asset_graph.py:1288`<br>`app/runtime/asset_graph.py:883`<br>`app/runtime/asset_graph.py:887` | R2 | 调用链：_reupsert -> AssetGraph.upsert_endpoint -> _register -> Asset.natural_key |
| runtime/asset_graph.py | Asset.ref | runtime/asset_graph.py:410 | `app/enrich/enrich_asset.py:222`<br>`app/routers/chat.py:114`<br>`app/routers/chat.py:76`<br>`app/routers/chat.py:78` | R2 | 调用链：upsert_and_enrich -> enrich_asset_by_id -> enrich_asset -> Asset.ref |
| runtime/asset_graph.py | Asset.as_dict | runtime/asset_graph.py:530 | `app/routers/assets.py:146`<br>`app/routers/chat.py:94`<br>`app/runtime/asset_service.py:143`<br>`app/runtime/asset_service.py:323` | R2 | 调用链：get_asset -> Asset.as_dict |
| runtime/asset_graph.py | Company | runtime/asset_graph.py:574 | `app/runtime/asset_graph.py:614`<br>`app/runtime/asset_graph.py:694`<br>`app/runtime/asset_graph.py:749`<br>`app/runtime/asset_graph.py:757` | R2 | 调用链：get_asset -> get_asset_graph -> __init__ -> Company |
| runtime/asset_graph.py | Company.name_key | runtime/asset_graph.py:587 | `app/runtime/asset_graph.py:763` | R2 | 调用链：AssetServiceSink.upsert_company -> AssetGraph.upsert_company -> _reindex_company -> Company.name_key |
| runtime/asset_graph.py | AssetGraph | runtime/asset_graph.py:683 | `app/enrich/enrich_asset.py:154`<br>`app/enrich/enrich_asset.py:172`<br>`app/enrich/enrich_asset.py:204`<br>`app/enrich/enrich_asset.py:352` | R2 | 调用链：enrich_asset -> upsert_and_enrich -> AssetGraph |
| runtime/asset_graph.py | AssetGraph.upsert_company | runtime/asset_graph.py:724 | `app/scopesentry.py:609` | R2 | 调用链：ScopeSentryService.sync -> _create_company -> AssetServiceSink.upsert_company -> AssetGraph.upsert_company |
| runtime/asset_graph.py | AssetGraph.upsert_root_domain | runtime/asset_graph.py:903 | `app/runtime/asset_graph.py:1058`<br>`app/runtime/asset_graph.py:940`<br>`app/runtime/asset_service.py:358`<br>`app/runtime/asset_service.py:411` | R2 | 调用链：enrich_asset -> upsert_and_enrich -> _reupsert -> AssetGraph.upsert_root_domain |
| runtime/asset_graph.py | AssetGraph.upsert_ip | runtime/asset_graph.py:914 | `app/runtime/asset_graph.py:1021`<br>`app/runtime/asset_graph.py:1049`<br>`app/runtime/asset_graph.py:946`<br>`app/runtime/asset_graph.py:991` | R2 | 调用链：enrich_asset -> upsert_and_enrich -> _reupsert -> AssetGraph.upsert_ip |
| runtime/asset_graph.py | AssetGraph.upsert_subdomain | runtime/asset_graph.py:929 | `app/enrich/enrich_asset.py:162`<br>`app/runtime/asset_graph.py:1061`<br>`app/runtime/asset_service.py:354`<br>`app/runtime/asset_service.py:407` | R2 | 调用链：enrich_asset -> upsert_and_enrich -> _reupsert -> AssetGraph.upsert_subdomain |
| runtime/asset_graph.py | AssetGraph.upsert_app | runtime/asset_graph.py:952 | `app/runtime/asset_service.py:364`<br>`app/runtime/asset_service.py:416` | R2 | 调用链：enrich_asset -> upsert_and_enrich -> _reupsert -> AssetGraph.upsert_app |
| runtime/asset_graph.py | AssetGraph.upsert_http_service | runtime/asset_graph.py:967 | `app/enrich/enrich_asset.py:178`<br>`app/runtime/asset_service.py:348`<br>`app/runtime/asset_service.py:403` | R2 | 调用链：enrich_asset -> upsert_and_enrich -> _reupsert -> AssetGraph.upsert_http_service |
| runtime/asset_graph.py | AssetGraph.upsert_other_service | runtime/asset_graph.py:996 | `app/runtime/asset_service.py:368`<br>`app/runtime/asset_service.py:419` | R2 | 调用链：enrich_asset -> upsert_and_enrich -> _reupsert -> AssetGraph.upsert_other_service |
| runtime/asset_graph.py | AssetGraph.upsert_endpoint | runtime/asset_graph.py:1027 | `app/runtime/asset_service.py:343`<br>`app/runtime/asset_service.py:400`<br>`app/traffic/traffic_extract.py:400` | R2 | 调用链：enrich_asset -> upsert_and_enrich -> _reupsert -> AssetGraph.upsert_endpoint |
| runtime/asset_graph.py | AssetGraph.get | runtime/asset_graph.py:1260 | `app/enrich/enrich_asset.py:214`<br>`app/enrich/enrich_asset.py:243`<br>`app/enrich/enrich_asset.py:248`<br>`app/enrich/enrich_asset.py:291` | R2 | 调用链：get_asset -> AssetGraph.get |
| runtime/asset_graph.py | AssetGraph.iter_assets | runtime/asset_graph.py:1264 | `app/enrich/enrich_asset.py:392`<br>`app/routers/chat.py:106`<br>`app/runtime/asset_graph.py:1221`<br>`app/runtime/asset_graph.py:1244` | R2 | 调用链：query_assets -> query_assets -> AssetGraph.iter_assets |
| runtime/asset_graph.py | AssetGraph.by_type | runtime/asset_graph.py:1268 | `app/runtime/asset_graph.py:1059`<br>`app/runtime/asset_graph.py:1172`<br>`app/runtime/asset_graph.py:1173`<br>`app/runtime/asset_graph.py:1174` | R2 | 调用链：lifespan -> stop_traffic_recorder -> endpoints_for_task -> AssetGraph.by_type |
| runtime/asset_service.py | get_asset_graph | runtime/asset_service.py:69 | `app/routers/assets.py:143`<br>`app/routers/chat.py:106`<br>`app/routers/chat.py:88`<br>`app/runtime/asset_service.py:282` | R2 | 调用链：get_asset -> get_asset_graph |
| runtime/asset_service.py | enrich_defaults | runtime/asset_service.py:99 | `app/runtime/asset_service.py:443` | R2 | 调用链：enrich_asset -> upsert_and_enrich -> enrich_asset_by_id -> enrich_defaults |
| runtime/asset_service.py | AssetNotFoundError | runtime/asset_service.py:104 | `app/runtime/asset_service.py:442`<br>`app/runtime/asset_service.py:503` | R2 | 调用链：enrich_asset -> upsert_and_enrich -> AssetNotFoundError |
| runtime/asset_service.py | asset_row | runtime/asset_service.py:141 | `app/runtime/asset_service.py:214`<br>`app/runtime/asset_service.py:289` | R2 | 调用链：query_assets -> query_assets -> asset_row |
| runtime/asset_service.py | query_assets | runtime/asset_service.py:253 | `app/routers/assets.py:95` | R2 | 调用链：query_assets -> query_assets |
| runtime/asset_service.py | upsert_asset | runtime/asset_service.py:374 | `app/runtime/asset_service.py:507`<br>`app/scopesentry.py:605` | R2 | 调用链：enrich_asset -> upsert_and_enrich -> upsert_asset |
| runtime/asset_service.py | enrich_asset_by_id | runtime/asset_service.py:426 | `app/runtime/asset_service.py:527`<br>`app/traffic/traffic_boot.py:105` | R2 | 调用链：enrich_asset -> upsert_and_enrich -> enrich_asset_by_id |
| runtime/asset_service.py | upsert_and_enrich | runtime/asset_service.py:462 | `app/routers/assets.py:106`<br>`app/routers/assets.py:129`<br>`app/runtime/asset_service.py:551` | R2 | 调用链：enrich_asset -> upsert_and_enrich |
| runtime/local_login.py | backend_url | runtime/local_login.py:10 | `app/runtime/local_login.py:16`<br>`app/runtime/local_login.py:31` | R2 | 调用链：captcha -> fetch_captcha -> backend_url |
| runtime/local_login.py | fetch_captcha | runtime/local_login.py:14 | `app/routers/runtime.py:177` | R2 | 调用链：captcha -> fetch_captcha |
| runtime/local_login.py | login | runtime/local_login.py:28 | `app/routers/runtime.py:905` | R2 | 调用链：login -> login |
| runtime/rerun.py | RerunError | runtime/rerun.py:28 | `app/runtime/rerun.py:129`<br>`app/runtime/rerun.py:131`<br>`app/runtime/rerun.py:32`<br>`app/runtime/rerun.py:36` | R2 | 调用链：task_asset_refs -> asset_refs -> RerunError |
| runtime/rerun.py | RerunNotFound | runtime/rerun.py:32 | `app/routers/runtime.py:1311`<br>`app/runtime/rerun.py:103`<br>`app/runtime/rerun.py:43`<br>`app/runtime/rerun.py:69` | R2 | 调用链：rerun_task_blocked -> rerun_blocked -> RerunNotFound |
| runtime/rerun.py | RerunConflict | runtime/rerun.py:36 | `app/routers/runtime.py:1313`<br>`app/runtime/rerun.py:79`<br>`app/runtime/rerun.py:83`<br>`app/runtime/rerun.py:92` | R2 | 调用链：rerun_task_blocked -> _rerun_http_error -> RerunConflict |
| runtime/rerun.py | rerun_intent | runtime/rerun.py:63 | `app/routers/runtime.py:1326` | R2 | 调用链：rerun_task_intent -> rerun_intent |
| runtime/rerun.py | rerun_blocked | runtime/rerun.py:97 | `app/routers/runtime.py:1337` | R2 | 调用链：rerun_task_blocked -> rerun_blocked |
| runtime/rerun.py | asset_refs | runtime/rerun.py:123 | `app/routers/runtime.py:1348` | R2 | 调用链：task_asset_refs -> asset_refs |
| runtime/task_assets.py | TaskAssetError | runtime/task_assets.py:27 | `app/runtime/task_assets.py:122`<br>`app/runtime/task_assets.py:133`<br>`app/runtime/task_assets.py:34`<br>`app/runtime/task_assets.py:40` | R2 | 调用链：attach_task_assets -> TaskAssetStore.attach -> TaskAssetError |
| runtime/task_assets.py | TaskAssetStore | runtime/task_assets.py:71 | `app/runtime/task_assets.py:153`<br>`app/runtime/task_assets.py:157`<br>`app/runtime/task_assets.py:161` | R2 | 调用链：attach_task_assets -> get_task_asset_store -> TaskAssetStore |
| runtime/task_assets.py | TaskAssetStore.list_bindings | runtime/task_assets.py:110 | `app/runtime/task_views.py:254` | R2 | 调用链：get_task_coverage -> task_coverage -> _bound_asset_ids -> TaskAssetStore.list_bindings |
| runtime/task_assets.py | TaskAssetStore.attach | runtime/task_assets.py:115 | `app/routers/runtime.py:1208` | R2 | 调用链：attach_task_assets -> TaskAssetStore.attach |
| runtime/task_assets.py | TaskAssetStore.detach | runtime/task_assets.py:128 | `app/routers/runtime.py:1217` | R2 | 调用链：detach_task_asset -> TaskAssetStore.detach |
| runtime/task_assets.py | TaskAssetStore.path | runtime/task_assets.py:145 | `app/runtime/task_assets.py:77` | R2 | 调用链：attach_task_assets -> get_task_asset_store -> __init__ -> TaskAssetStore.path |
| runtime/task_assets.py | get_task_asset_store | runtime/task_assets.py:153 | `app/routers/runtime.py:1208`<br>`app/routers/runtime.py:1217`<br>`app/runtime/task_views.py:253` | R2 | 调用链：attach_task_assets -> get_task_asset_store |
| runtime/task_control.py | ParsedTaskID | runtime/task_control.py:32 | `app/runtime/task_control.py:46`<br>`app/runtime/task_control.py:53`<br>`app/runtime/task_control.py:59`<br>`app/runtime/task_control.py:64` | R2 | 调用链：batch_pause_tasks -> normalize_batch_task_ids -> ParsedTaskID |
| runtime/task_control.py | BatchControlError | runtime/task_control.py:42 | `app/runtime/task_control.py:103`<br>`app/runtime/task_control.py:110`<br>`app/runtime/task_control.py:50` | R2 | 调用链：batch_pause_tasks -> normalize_batch_task_ids -> BatchControlError |
| runtime/task_control.py | normalize_batch_task_ids | runtime/task_control.py:46 | `app/routers/runtime.py:1089`<br>`app/routers/runtime.py:1098`<br>`app/runtime/task_control.py:111` | R2 | 调用链：batch_pause_tasks -> normalize_batch_task_ids |
| runtime/task_control.py | apply_batch_control | runtime/task_control.py:106 | `app/runtime/task_control.py:126`<br>`app/runtime/task_control.py:131` | R2 | 调用链：batch_pause_tasks -> batch_pause -> apply_batch_control |
| runtime/task_control.py | batch_pause | runtime/task_control.py:124 | `app/routers/runtime.py:1090` | R2 | 调用链：batch_pause_tasks -> batch_pause |
| runtime/task_control.py | batch_resume | runtime/task_control.py:129 | `app/routers/runtime.py:1099` | R2 | 调用链：batch_resume_tasks -> batch_resume |
| runtime/task_goals.py | GoalError | runtime/task_goals.py:32 | `app/runtime/task_goals.py:36`<br>`app/runtime/task_goals.py:40`<br>`app/runtime/task_goals.py:70`<br>`app/runtime/task_goals.py:77` | R2 | 调用链：create_task_goal -> TaskGoalStore.add_goal -> _check_task_id -> GoalError |
| runtime/task_goals.py | GoalNotFound | runtime/task_goals.py:36 | `app/runtime/task_goals.py:186` | R2 | 调用链：patch_task_goal -> TaskGoalStore.update_goal -> GoalNotFound |
| runtime/task_goals.py | GoalLimitError | runtime/task_goals.py:40 | `app/runtime/task_goals.py:169` | R2 | 调用链：create_task_goal -> TaskGoalStore.add_goal -> GoalLimitError |
| runtime/task_goals.py | TaskGoal | runtime/task_goals.py:45 | `app/runtime/task_goals.py:154`<br>`app/runtime/task_goals.py:161`<br>`app/runtime/task_goals.py:171`<br>`app/runtime/task_goals.py:179` | R2 | 调用链：create_task_goal -> TaskGoalStore.add_goal -> TaskGoal |
| runtime/task_goals.py | TaskGoal.to_dict | runtime/task_goals.py:54 | `app/routers/runtime.py:1243`<br>`app/routers/runtime.py:1255` | R2 | 调用链：create_task_goal -> TaskGoal.to_dict |
| runtime/task_goals.py | TaskGoal.from_dict | runtime/task_goals.py:58 | `app/runtime/task_goals.py:136` | R2 | 调用链：get_task_goal_store -> __init__ -> _load -> TaskGoal.from_dict |
| runtime/task_goals.py | TaskGoalStore | runtime/task_goals.py:107 | `app/runtime/task_goals.py:217`<br>`app/runtime/task_goals.py:221`<br>`app/runtime/task_goals.py:225` | R2 | 调用链：create_task_goal -> get_task_goal_store -> TaskGoalStore |
| runtime/task_goals.py | TaskGoalStore.list_goals | runtime/task_goals.py:154 | `app/routers/runtime.py:1229` | R2 | 调用链：list_task_goals -> TaskGoalStore.list_goals |
| runtime/task_goals.py | TaskGoalStore.add_goal | runtime/task_goals.py:160 | `app/routers/runtime.py:1239` | R2 | 调用链：create_task_goal -> TaskGoalStore.add_goal |
| runtime/task_goals.py | TaskGoalStore.update_goal | runtime/task_goals.py:178 | `app/routers/runtime.py:1249` | R2 | 调用链：patch_task_goal -> TaskGoalStore.update_goal |
| runtime/task_goals.py | TaskGoalStore.delete_goal | runtime/task_goals.py:195 | `app/routers/runtime.py:1261` | R2 | 调用链：delete_task_goal -> TaskGoalStore.delete_goal |
| runtime/task_goals.py | TaskGoalStore.path | runtime/task_goals.py:209 | `app/runtime/task_goals.py:113` | R2 | 调用链：create_task_goal -> get_task_goal_store -> __init__ -> TaskGoalStore.path |
| runtime/task_goals.py | get_task_goal_store | runtime/task_goals.py:217 | `app/routers/runtime.py:1229`<br>`app/routers/runtime.py:1239`<br>`app/routers/runtime.py:1249`<br>`app/routers/runtime.py:1261` | R2 | 调用链：create_task_goal -> get_task_goal_store |
| runtime/task_views.py | ScopeError | runtime/task_views.py:45 | `app/runtime/task_views.py:189`<br>`app/runtime/task_views.py:49`<br>`app/runtime/task_views.py:53`<br>`app/runtime/task_views.py:82` | R2 | 调用链：add_task_scope -> TaskScopeStore.add_scope -> ScopeError |
| runtime/task_views.py | ScopeNotFound | runtime/task_views.py:49 | `app/runtime/task_views.py:206`<br>`app/runtime/task_views.py:210` | R2 | 调用链：delete_task_scope -> TaskScopeStore.delete_scope -> ScopeNotFound |
| runtime/task_views.py | ScopeLimitError | runtime/task_views.py:53 | `app/runtime/task_views.py:191` | R2 | 调用链：add_task_scope -> TaskScopeStore.add_scope -> ScopeLimitError |
| runtime/task_views.py | ScopeRow | runtime/task_views.py:58 | `app/runtime/task_views.py:194`<br>`app/runtime/task_views.py:71` | R2 | 调用链：add_task_scope -> TaskScopeStore.add_scope -> ScopeRow |
| runtime/task_views.py | ScopeRow.to_dict | runtime/task_views.py:67 | `app/runtime/task_views.py:199` | R2 | 调用链：add_task_scope -> TaskScopeStore.add_scope -> ScopeRow.to_dict |
| runtime/task_views.py | ScopeRow.from_dict | runtime/task_views.py:71 | `app/runtime/task_views.py:148` | R2 | 调用链：get_task_scope_store -> __init__ -> _load -> ScopeRow.from_dict |
| runtime/task_views.py | normalize_scope_kind | runtime/task_views.py:86 | `app/runtime/task_views.py:182` | R2 | 调用链：add_task_scope -> TaskScopeStore.add_scope -> normalize_scope_kind |
| runtime/task_views.py | normalize_scope_value | runtime/task_views.py:93 | `app/runtime/task_views.py:183` | R2 | 调用链：add_task_scope -> TaskScopeStore.add_scope -> normalize_scope_value |
| runtime/task_views.py | TaskScopeStore | runtime/task_views.py:119 | `app/runtime/task_views.py:345`<br>`app/runtime/task_views.py:402`<br>`app/runtime/task_views.py:416`<br>`app/runtime/task_views.py:420` | R2 | 调用链：add_task_scope -> get_task_scope_store -> TaskScopeStore |
| runtime/task_views.py | TaskScopeStore.list_scope | runtime/task_views.py:172 | `app/routers/runtime.py:1278`<br>`app/runtime/task_views.py:349` | R2 | 调用链：list_task_scope -> TaskScopeStore.list_scope |
| runtime/task_views.py | TaskScopeStore.add_scope | runtime/task_views.py:179 | `app/routers/runtime.py:1285` | R2 | 调用链：add_task_scope -> TaskScopeStore.add_scope |
| runtime/task_views.py | TaskScopeStore.delete_scope | runtime/task_views.py:201 | `app/routers/runtime.py:1296` | R2 | 调用链：delete_task_scope -> TaskScopeStore.delete_scope |
| runtime/task_views.py | task_coverage | runtime/task_views.py:259 | `app/routers/runtime.py:1192` | R2 | 调用链：get_task_coverage -> task_coverage |
| runtime/task_views.py | coverage_graph | runtime/task_views.py:344 | `app/routers/runtime.py:1198`<br>`app/runtime/task_views.py:404` | R2 | 调用链：get_task_coverage_graph -> coverage_graph |
| runtime/task_views.py | list_task_assets | runtime/task_views.py:401 | `app/routers/runtime.py:1272` | R2 | 调用链：get_task_assets -> list_task_assets |
| runtime/task_views.py | get_task_scope_store | runtime/task_views.py:416 | `app/routers/runtime.py:1278`<br>`app/routers/runtime.py:1285`<br>`app/routers/runtime.py:1296`<br>`app/runtime/task_views.py:348` | R2 | 调用链：add_task_scope -> get_task_scope_store |
| runtime/tool_usage.py | ToolUsageStore | runtime/tool_usage.py:75 | `app/routers/customtool_api.py:73`<br>`app/runtime/tool_usage.py:146`<br>`app/runtime/tool_usage.py:215`<br>`app/runtime/tool_usage.py:228` | R2 | 调用链：run_tool -> tool_usage_record -> ToolUsageStore |
| runtime/tool_usage.py | ToolUsageStore.record | runtime/tool_usage.py:79 | `app/runtime/tool_usage.py:275` | R2 | 调用链：run_tool -> tool_usage_record -> ToolUsageStore.record |
| runtime/tool_usage.py | ToolUsageStore.rows | runtime/tool_usage.py:83 | `app/runtime/tool_usage.py:337`<br>`app/runtime/tool_usage.py:354`<br>`app/runtime/tool_usage.py:373`<br>`app/runtime/usage_views.py:175` | R2 | 调用链：usage_of_tool -> tool_usage_stats -> ToolUsageStore.rows |
| runtime/tool_usage.py | ToolUsageStore.tools | runtime/tool_usage.py:88 | `app/runtime/tool_usage.py:348` | R2 | 调用链：usage_of_tool -> tool_usage_stats -> ToolUsageStore.tools |
| runtime/tool_usage.py | MemoryToolUsageStore | runtime/tool_usage.py:95 | `app/runtime/tool_usage.py:218`<br>`app/runtime/tool_usage.py:251` | R2 | 调用链：tool_usage_record -> get_store -> open_tool_usage_store -> MemoryToolUsageStore |
| runtime/tool_usage.py | MemoryToolUsageStore.record | runtime/tool_usage.py:102 | `app/runtime/tool_usage.py:275` | R2 | 调用链：run_tool -> tool_usage_record -> MemoryToolUsageStore.record |
| runtime/tool_usage.py | MemoryToolUsageStore.rows | runtime/tool_usage.py:106 | `app/runtime/tool_usage.py:337`<br>`app/runtime/tool_usage.py:354`<br>`app/runtime/tool_usage.py:373`<br>`app/runtime/usage_views.py:175` | R2 | 调用链：usage_of_tool -> tool_usage_stats -> MemoryToolUsageStore.rows |
| runtime/tool_usage.py | MemoryToolUsageStore.tools | runtime/tool_usage.py:119 | `app/runtime/tool_usage.py:348` | R2 | 调用链：usage_of_tool -> tool_usage_stats -> MemoryToolUsageStore.tools |
| runtime/tool_usage.py | SQLiteToolUsageStore | runtime/tool_usage.py:146 | `app/runtime/tool_usage.py:219` | R2 | 调用链：tool_usage_record -> get_store -> open_tool_usage_store -> SQLiteToolUsageStore |
| runtime/tool_usage.py | SQLiteToolUsageStore.record | runtime/tool_usage.py:168 | `app/runtime/tool_usage.py:275` | R2 | 调用链：run_tool -> tool_usage_record -> SQLiteToolUsageStore.record |
| runtime/tool_usage.py | SQLiteToolUsageStore.rows | runtime/tool_usage.py:179 | `app/runtime/tool_usage.py:337`<br>`app/runtime/tool_usage.py:354`<br>`app/runtime/tool_usage.py:373`<br>`app/runtime/usage_views.py:175` | R2 | 调用链：usage_of_tool -> tool_usage_stats -> SQLiteToolUsageStore.rows |
| runtime/tool_usage.py | SQLiteToolUsageStore.tools | runtime/tool_usage.py:201 | `app/runtime/tool_usage.py:348` | R2 | 调用链：usage_of_tool -> tool_usage_stats -> SQLiteToolUsageStore.tools |
| runtime/tool_usage.py | open_tool_usage_store | runtime/tool_usage.py:215 | `app/runtime/tool_usage.py:234`<br>`app/runtime/tool_usage.py:245` | R2 | 调用链：run_tool -> tool_usage_record -> get_store -> open_tool_usage_store |
| runtime/tool_usage.py | get_store | runtime/tool_usage.py:228 | `app/runtime/tool_usage.py:275`<br>`app/runtime/tool_usage.py:333`<br>`app/runtime/tool_usage.py:373`<br>`app/runtime/usage_views.py:174` | R2 | 调用链：run_tool -> tool_usage_record -> get_store |
| runtime/tool_usage.py | tool_usage_record | runtime/tool_usage.py:254 | `app/agent/executor.py:82`<br>`app/routers/customtool_api.py:187` | R2 | 调用链：run_tool -> tool_usage_record |
| runtime/tool_usage.py | tool_usage_stats | runtime/tool_usage.py:323 | `app/routers/customtool_api.py:198`<br>`app/routers/customtool_api.py:204`<br>`app/runtime/usage_views.py:196` | R2 | 调用链：usage_of_tool -> tool_usage_stats |
| runtime/usage_views.py | list_llm_records | runtime/usage_views.py:65 | `app/routers/usage_api.py:30` | R2 | 调用链：list_records -> list_llm_records |
| runtime/usage_views.py | get_llm_record | runtime/usage_views.py:95 | `app/routers/usage_api.py:37` | R2 | 调用链：get_record -> get_llm_record |
| runtime/usage_views.py | delete_llm_record | runtime/usage_views.py:101 | `app/routers/usage_api.py:45` | R2 | 调用链：delete_record -> delete_llm_record |
| runtime/usage_views.py | token_by_model | runtime/usage_views.py:106 | `app/routers/usage_api.py:57`<br>`app/runtime/usage_views.py:165` | R2 | 调用链：token_by_model -> token_by_model |
| runtime/usage_views.py | llm_tasks | runtime/usage_views.py:121 | `app/routers/usage_api.py:63`<br>`app/runtime/usage_views.py:168` | R2 | 调用链：llm_tasks -> llm_tasks |
| runtime/usage_views.py | llm_usage_stats | runtime/usage_views.py:142 | `app/routers/usage_api.py:52` | R2 | 调用链：llm_usage -> llm_usage_stats |
| runtime/usage_views.py | list_commands | runtime/usage_views.py:172 | `app/routers/usage_api.py:17` | R2 | 调用链：commands -> list_commands |
| runtime/usage_views.py | tool_stats | runtime/usage_views.py:195 | `app/routers/usage_api.py:22` | R2 | 调用链：tool_stats -> tool_stats |
| runtime/usage_views.py | webui_manifest | runtime/usage_views.py:199 | `app/routers/usage_api.py:69` | R2 | 调用链：webui_manifest -> webui_manifest |
| scopesentry.py | ScopeSentryError | scopesentry.py:121 | `app/routers/scopesentry_api.py:81`<br>`app/routers/scopesentry_api.py:93`<br>`app/scopesentry.py:1063`<br>`app/scopesentry.py:1097` | R2 | 调用链：scopesentry_datasource -> _raise -> ScopeSentryError |
| scopesentry.py | ScopeSentryRequestError | scopesentry.py:132 | `app/scopesentry.py:1145`<br>`app/scopesentry.py:431`<br>`app/scopesentry.py:903`<br>`app/scopesentry.py:906` | R2 | 调用链：scopesentry_sync -> ScopeSentryService.sync -> ScopeSentryRequestError |
| scopesentry.py | ScopeSentryConfigError | scopesentry.py:138 | `app/scopesentry.py:1034`<br>`app/scopesentry.py:1151`<br>`app/scopesentry.py:359`<br>`app/scopesentry.py:720` | R2 | 调用链：scopesentry_sync -> ScopeSentryService.sync -> _require_client -> ScopeSentryConfigError |
| scopesentry.py | ScopeSentryTransportError | scopesentry.py:144 | `app/scopesentry.py:364`<br>`app/scopesentry.py:366` | R2 | 调用链：ScopeSentryClient.call_tool -> ScopeSentryClient.request -> _post -> ScopeSentryTransportError |
| scopesentry.py | ScopeSentryProtocolError | scopesentry.py:150 | `app/scopesentry.py:1009`<br>`app/scopesentry.py:1044`<br>`app/scopesentry.py:272`<br>`app/scopesentry.py:380` | R2 | 调用链：scopesentry_sync -> ScopeSentryService.sync -> _project_meta -> ScopeSentryProtocolError |
| scopesentry.py | ScopeSentryRpcError | scopesentry.py:156 | `app/scopesentry.py:387`<br>`app/scopesentry.py:390` | R2 | 调用链：ScopeSentryClient.call_tool -> ScopeSentryClient.request -> _decode -> ScopeSentryRpcError |
| scopesentry.py | ScopeSentryToolError | scopesentry.py:162 | `app/scopesentry.py:438` | R2 | 调用链：_call_json -> ScopeSentryClient.call_tool_json -> ScopeSentryClient.call_tool -> ScopeSentryToolError |
| scopesentry.py | ScopeSentryClient.request | scopesentry.py:393 | `app/scopesentry.py:405`<br>`app/scopesentry.py:421`<br>`app/scopesentry.py:432` | R2 | 调用链：_call_json -> ScopeSentryClient.call_tool_json -> ScopeSentryClient.call_tool -> ScopeSentryClient.request |
| scopesentry.py | ScopeSentryClient.call_tool | scopesentry.py:427 | `app/scopesentry.py:444` | R2 | 调用链：ScopeSentryService.projects -> _call_json -> ScopeSentryClient.call_tool_json -> ScopeSentryClient.call_tool |
| scopesentry.py | ScopeSentryClient.call_tool_json | scopesentry.py:442 | `app/scopesentry.py:1007`<br>`app/scopesentry.py:726`<br>`app/scopesentry.py:981` | R2 | 调用链：scopesentry_projects -> ScopeSentryService.projects -> _call_json -> ScopeSentryClient.call_tool_json |
| scopesentry.py | DataSourceStore | scopesentry.py:474 | `app/scopesentry.py:496`<br>`app/scopesentry.py:514`<br>`app/scopesentry.py:570`<br>`app/scopesentry.py:663` | R2 | 调用链：scopesentry_datasource -> get_service -> __init__ -> DataSourceStore |
| scopesentry.py | DataSourceStore.load | scopesentry.py:478 | `app/scopesentry.py:487`<br>`app/scopesentry.py:683` | R2 | 调用链：scopesentry_datasource -> ScopeSentryService.configure -> _load_config -> DataSourceStore.load |
| scopesentry.py | DataSourceStore.save | scopesentry.py:482 | `app/scopesentry.py:490`<br>`app/scopesentry.py:493`<br>`app/scopesentry.py:694`<br>`app/scopesentry.py:776` | R2 | 调用链：scopesentry_datasource -> ScopeSentryService.configure -> _save_config -> DataSourceStore.save |
| scopesentry.py | MemoryDataSourceStore | scopesentry.py:496 | `app/scopesentry.py:576` | R2 | 调用链：scopesentry_datasource -> get_service -> build_default_store -> MemoryDataSourceStore |
| scopesentry.py | MemoryDataSourceStore.load | scopesentry.py:503 | `app/scopesentry.py:683` | R2 | 调用链：scopesentry_datasource -> ScopeSentryService.configure -> _load_config -> MemoryDataSourceStore.load |
| scopesentry.py | MemoryDataSourceStore.save | scopesentry.py:507 | `app/scopesentry.py:694`<br>`app/scopesentry.py:776` | R2 | 调用链：scopesentry_datasource -> ScopeSentryService.configure -> _save_config -> MemoryDataSourceStore.save |
| scopesentry.py | JsonDataSourceStore | scopesentry.py:514 | `app/scopesentry.py:573` | R2 | 调用链：scopesentry_datasource -> get_service -> build_default_store -> JsonDataSourceStore |
| scopesentry.py | JsonDataSourceStore.load | scopesentry.py:524 | `app/scopesentry.py:683` | R2 | 调用链：scopesentry_datasource -> ScopeSentryService.configure -> _load_config -> JsonDataSourceStore.load |
| scopesentry.py | JsonDataSourceStore.save | scopesentry.py:542 | `app/scopesentry.py:694`<br>`app/scopesentry.py:776` | R2 | 调用链：scopesentry_datasource -> ScopeSentryService.configure -> _save_config -> JsonDataSourceStore.save |
| scopesentry.py | default_config_path | scopesentry.py:562 | `app/scopesentry.py:522`<br>`app/scopesentry.py:573` | R2 | 调用链：scopesentry_datasource -> get_service -> build_default_store -> default_config_path |
| scopesentry.py | build_default_store | scopesentry.py:570 | `app/routers/scopesentry_api.py:61`<br>`app/scopesentry.py:670` | R2 | 调用链：scopesentry_datasource -> get_service -> build_default_store |
| scopesentry.py | AssetServiceSink | scopesentry.py:582 | `app/scopesentry.py:702`<br>`app/scopesentry.py:710` | R2 | 调用链：ScopeSentryService.sync -> _create_company -> _company -> AssetServiceSink |
| scopesentry.py | AssetServiceSink.graph | scopesentry.py:599 | `app/scopesentry.py:605`<br>`app/scopesentry.py:609` | R2 | 调用链：ScopeSentryService.sync -> _create_company -> AssetServiceSink.upsert_company -> AssetServiceSink.graph |
| scopesentry.py | AssetServiceSink.upsert_asset | scopesentry.py:604 | `app/scopesentry.py:1150`<br>`app/scopesentry.py:1152` | R2 | 调用链：ScopeSentryService.sync -> _ingest -> _upsert -> AssetServiceSink.upsert_asset |
| scopesentry.py | AssetServiceSink.upsert_company | scopesentry.py:607 | `app/scopesentry.py:1029`<br>`app/scopesentry.py:1030` | R2 | 调用链：scopesentry_sync -> ScopeSentryService.sync -> _create_company -> AssetServiceSink.upsert_company |
| scopesentry.py | SyncRequest | scopesentry.py:617 | `app/routers/scopesentry_api.py:119`<br>`app/routers/scopesentry_api.py:122`<br>`app/scopesentry.py:627`<br>`app/scopesentry.py:894` | R2 | 调用链：scopesentry_sync -> SyncIn.to_request -> SyncRequest |
| scopesentry.py | SyncRequest.from_mapping | scopesentry.py:627 | `app/scopesentry.py:901` | R2 | 调用链：scopesentry_sync -> ScopeSentryService.sync -> SyncRequest.from_mapping |
| scopesentry.py | ScopeSentryService | scopesentry.py:649 | `app/routers/scopesentry_api.py:56`<br>`app/routers/scopesentry_api.py:61`<br>`app/routers/scopesentry_api.py:65` | R2 | 调用链：scopesentry_datasource -> get_service -> ScopeSentryService |
| scopesentry.py | ScopeSentryService.status | scopesentry.py:731 | `app/routers/scopesentry_api.py:136`<br>`app/scopesentry.py:803` | R2 | 调用链：scopesentry_status -> ScopeSentryService.status |
| scopesentry.py | ScopeSentryService.configure | scopesentry.py:781 | `app/routers/scopesentry_api.py:143` | R2 | 调用链：scopesentry_datasource -> ScopeSentryService.configure |
| scopesentry.py | ScopeSentryService.projects | scopesentry.py:806 | `app/routers/scopesentry_api.py:156`<br>`app/scopesentry.py:855` | R2 | 调用链：scopesentry_projects -> ScopeSentryService.projects |
| scopesentry.py | ScopeSentryService.tasks | scopesentry.py:819 | `app/routers/scopesentry_api.py:169` | R2 | 调用链：scopesentry_tasks -> ScopeSentryService.tasks |
| scopesentry.py | ScopeSentryService.sync | scopesentry.py:894 | `app/routers/scopesentry_api.py:179` | R2 | 调用链：scopesentry_sync -> ScopeSentryService.sync |
| selfupdate/selfupdate_manifest.py | ManifestError | selfupdate/selfupdate_manifest.py:74 | `app/selfupdate/selfupdate_manifest.py:141`<br>`app/selfupdate/selfupdate_manifest.py:78`<br>`app/selfupdate/selfupdate_manifest.py:82`<br>`app/selfupdate/selfupdate_manifest.py:95` | R2 | 调用链：_handle -> SelfUpdateService.handle -> SelfUpdateService.update -> ManifestError |
| selfupdate/selfupdate_manifest.py | InvalidChecksumFormat | selfupdate/selfupdate_manifest.py:78 | `app/selfupdate/selfupdate_manifest.py:183` | R2 | 调用链：SelfUpdateService.handle -> SelfUpdateService.update -> verify_sha256 -> InvalidChecksumFormat |
| selfupdate/selfupdate_manifest.py | ChecksumMismatch | selfupdate/selfupdate_manifest.py:82 | `app/selfupdate/selfupdate_manifest.py:186` | R2 | 调用链：SelfUpdateService.handle -> SelfUpdateService.update -> verify_sha256 -> ChecksumMismatch |
| selfupdate/selfupdate_manifest.py | MissingAsset | selfupdate/selfupdate_manifest.py:95 | `app/selfupdate/selfupdate_manifest.py:152`<br>`app/selfupdate/selfupdate_service.py:402` | R2 | 调用链：_handle -> SelfUpdateService.handle -> SelfUpdateService.update -> MissingAsset |
| selfupdate/selfupdate_manifest.py | is_hex_sha256 | selfupdate/selfupdate_manifest.py:108 | `app/selfupdate/selfupdate_manifest.py:128`<br>`app/selfupdate/selfupdate_manifest.py:182` | R2 | 调用链：SelfUpdateService.handle -> SelfUpdateService.update -> parse_sums -> is_hex_sha256 |
| selfupdate/selfupdate_manifest.py | parse_sums | selfupdate/selfupdate_manifest.py:113 | `app/selfupdate/selfupdate_manifest.py:139`<br>`app/selfupdate/selfupdate_service.py:408` | R2 | 调用链：_handle -> SelfUpdateService.handle -> SelfUpdateService.update -> parse_sums |
| selfupdate/selfupdate_manifest.py | require_digest | selfupdate/selfupdate_manifest.py:145 | `app/selfupdate/selfupdate_service.py:411`<br>`app/selfupdate/selfupdate_service.py:615` | R2 | 调用链：_handle -> SelfUpdateService.handle -> SelfUpdateService.update -> require_digest |
| selfupdate/selfupdate_manifest.py | file_sha256 | selfupdate/selfupdate_manifest.py:156 | `app/selfupdate/selfupdate_manifest.py:184`<br>`app/selfupdate/selfupdate_swap.py:469`<br>`app/selfupdate/selfupdate_swap.py:470`<br>`app/selfupdate/selfupdate_swap.py:525` | R2 | 调用链：SelfUpdateService.handle -> SelfUpdateService.update -> verify_sha256 -> file_sha256 |
| selfupdate/selfupdate_manifest.py | verify_sha256 | selfupdate/selfupdate_manifest.py:175 | `app/selfupdate/selfupdate_manifest.py:193`<br>`app/selfupdate/selfupdate_service.py:450`<br>`app/selfupdate/selfupdate_service.py:615`<br>`app/selfupdate/selfupdate_service.py:621` | R2 | 调用链：_handle -> SelfUpdateService.handle -> SelfUpdateService.update -> verify_sha256 |
| selfupdate/selfupdate_manifest.py | platform_tag | selfupdate/selfupdate_manifest.py:200 | `app/selfupdate/selfupdate_manifest.py:218` | R2 | 调用链：get_service -> __init__ -> detect_target -> platform_tag |
| selfupdate/selfupdate_manifest.py | detect_target | selfupdate/selfupdate_manifest.py:216 | `app/selfupdate/selfupdate_manifest.py:228`<br>`app/selfupdate/selfupdate_service.py:311` | R2 | 调用链：_service_or_503 -> get_service -> __init__ -> detect_target |
| selfupdate/selfupdate_manifest.py | asset_name | selfupdate/selfupdate_manifest.py:221 | `app/selfupdate/selfupdate_manifest.py:238`<br>`app/selfupdate/selfupdate_service.py:355`<br>`app/selfupdate/selfupdate_service.py:356` | R2 | 调用链：_handle -> SelfUpdateService.handle -> SelfUpdateService.check -> asset_name |
| selfupdate/selfupdate_manifest.py | pick_asset | selfupdate/selfupdate_manifest.py:244 | `app/selfupdate/selfupdate_service.py:351` | R2 | 调用链：_handle -> SelfUpdateService.handle -> SelfUpdateService.check -> pick_asset |
| selfupdate/selfupdate_service.py | FetcherError | selfupdate/selfupdate_service.py:88 | `app/selfupdate/selfupdate_service.py:202`<br>`app/selfupdate/selfupdate_service.py:242`<br>`app/selfupdate/selfupdate_service.py:255`<br>`app/selfupdate/selfupdate_service.py:265` | R2 | 调用链：_handle -> SelfUpdateService.handle -> SelfUpdateService.update -> FetcherError |
| selfupdate/selfupdate_service.py | UnknownAction | selfupdate/selfupdate_service.py:92 | `app/selfupdate/selfupdate_service.py:530` | R2 | 调用链：update -> _handle -> SelfUpdateService.handle -> UnknownAction |
| selfupdate/selfupdate_service.py | CheckResult | selfupdate/selfupdate_service.py:97 | `app/selfupdate/selfupdate_service.py:342`<br>`app/selfupdate/selfupdate_service.py:368`<br>`app/selfupdate/selfupdate_service.py:542` | R2 | 调用链：_handle -> SelfUpdateService.handle -> SelfUpdateService.check -> CheckResult |
| selfupdate/selfupdate_service.py | CheckResult.as_dict | selfupdate/selfupdate_service.py:109 | `app/selfupdate/selfupdate_service.py:399`<br>`app/selfupdate/selfupdate_service.py:523` | R2 | 调用链：update -> _handle -> SelfUpdateService.handle -> CheckResult.as_dict |
| selfupdate/selfupdate_service.py | UpdateResult | selfupdate/selfupdate_service.py:123 | `app/selfupdate/selfupdate_service.py:380`<br>`app/selfupdate/selfupdate_service.py:392`<br>`app/selfupdate/selfupdate_service.py:428`<br>`app/selfupdate/selfupdate_service.py:471` | R2 | 调用链：_handle -> SelfUpdateService.handle -> SelfUpdateService.update -> UpdateResult |
| selfupdate/selfupdate_service.py | UpdateResult.as_dict | selfupdate/selfupdate_service.py:140 | `app/selfupdate/selfupdate_service.py:526`<br>`app/selfupdate/selfupdate_service.py:529` | R2 | 调用链：update -> _handle -> SelfUpdateService.handle -> UpdateResult.as_dict |
| selfupdate/selfupdate_service.py | ReleaseFetcher | selfupdate/selfupdate_service.py:159 | `app/selfupdate/selfupdate_service.py:290`<br>`app/selfupdate/selfupdate_service.py:336` | R2 | 调用链：_service_or_503 -> get_service -> __init__ -> ReleaseFetcher |
| selfupdate/selfupdate_service.py | ReleaseFetcher.latest_version | selfupdate/selfupdate_service.py:166 | `app/selfupdate/selfupdate_service.py:349` | R2 | 调用链：_handle -> SelfUpdateService.handle -> SelfUpdateService.check -> ReleaseFetcher.latest_version |
| selfupdate/selfupdate_service.py | ReleaseFetcher.asset_names | selfupdate/selfupdate_service.py:169 | `app/selfupdate/selfupdate_service.py:351` | R2 | 调用链：_handle -> SelfUpdateService.handle -> SelfUpdateService.check -> ReleaseFetcher.asset_names |
| selfupdate/selfupdate_service.py | ReleaseFetcher.asset_url | selfupdate/selfupdate_service.py:172 | `app/selfupdate/selfupdate_service.py:356` | R2 | 调用链：_handle -> SelfUpdateService.handle -> SelfUpdateService.check -> ReleaseFetcher.asset_url |
| selfupdate/selfupdate_service.py | ReleaseFetcher.sums_url | selfupdate/selfupdate_service.py:175 | `app/selfupdate/selfupdate_service.py:358` | R2 | 调用链：_handle -> SelfUpdateService.handle -> SelfUpdateService.check -> ReleaseFetcher.sums_url |
| selfupdate/selfupdate_service.py | ReleaseFetcher.fetch_text | selfupdate/selfupdate_service.py:178 | `app/selfupdate/selfupdate_service.py:403`<br>`app/selfupdate/selfupdate_service.py:405` | R2 | 调用链：_handle -> SelfUpdateService.handle -> SelfUpdateService.update -> ReleaseFetcher.fetch_text |
| selfupdate/selfupdate_service.py | ReleaseFetcher.fetch | selfupdate/selfupdate_service.py:181 | `app/selfupdate/selfupdate_service.py:443` | R2 | 调用链：_handle -> SelfUpdateService.handle -> SelfUpdateService.update -> ReleaseFetcher.fetch |
| selfupdate/selfupdate_service.py | LocalDirFetcher | selfupdate/selfupdate_service.py:185 | `app/routers/update_api.py:64` | R2 | 调用链：_service_or_503 -> get_service -> _default_fetcher -> LocalDirFetcher |
| selfupdate/selfupdate_service.py | SelfUpdateService | selfupdate/selfupdate_service.py:279 | `app/routers/update_api.py:67`<br>`app/routers/update_api.py:73`<br>`app/routers/update_api.py:81`<br>`app/routers/update_api.py:85` | R2 | 调用链：update -> _handle -> _service_or_503 -> SelfUpdateService |
| selfupdate/selfupdate_service.py | SelfUpdateService.verify_release_signature | selfupdate/selfupdate_service.py:322 | `app/selfupdate/selfupdate_service.py:406` | R2 | 调用链：_handle -> SelfUpdateService.handle -> SelfUpdateService.update -> SelfUpdateService.verify_release_signature |
| selfupdate/selfupdate_service.py | SelfUpdateService.current_version | selfupdate/selfupdate_service.py:327 | `app/selfupdate/selfupdate_service.py:348`<br>`app/selfupdate/selfupdate_service.py:512` | R2 | 调用链：_handle -> SelfUpdateService.handle -> SelfUpdateService.check -> SelfUpdateService.current_version |
| selfupdate/selfupdate_service.py | SelfUpdateService.check | selfupdate/selfupdate_service.py:342 | `app/selfupdate/selfupdate_service.py:390`<br>`app/selfupdate/selfupdate_service.py:523` | R2 | 调用链：update -> _handle -> SelfUpdateService.handle -> SelfUpdateService.check |
| selfupdate/selfupdate_service.py | SelfUpdateService.update | selfupdate/selfupdate_service.py:380 | `app/selfupdate/selfupdate_service.py:525` | R2 | 调用链：update -> _handle -> SelfUpdateService.handle -> SelfUpdateService.update |
| selfupdate/selfupdate_service.py | SelfUpdateService.rollback | selfupdate/selfupdate_service.py:488 | `app/selfupdate/selfupdate_service.py:528` | R2 | 调用链：update -> _handle -> SelfUpdateService.handle -> SelfUpdateService.rollback |
| selfupdate/selfupdate_service.py | SelfUpdateService.handle | selfupdate/selfupdate_service.py:519 | `app/routers/update_api.py:107`<br>`app/selfupdate/selfupdate_service.py:533`<br>`app/selfupdate/selfupdate_service.py:536`<br>`app/selfupdate/selfupdate_service.py:539` | R2 | 调用链：update -> _handle -> SelfUpdateService.handle |
| selfupdate/selfupdate_signature.py | ReleaseSignatureError | selfupdate/selfupdate_signature.py:22 | `app/selfupdate/selfupdate_signature.py:31`<br>`app/selfupdate/selfupdate_signature.py:35`<br>`app/selfupdate/selfupdate_signature.py:40`<br>`app/selfupdate/selfupdate_signature.py:45` | R2 | 调用链：verify_signature_chain -> verify_ed25519 -> _load_key -> ReleaseSignatureError |
| selfupdate/selfupdate_signature.py | verify_ed25519 | selfupdate/selfupdate_signature.py:51 | `app/selfupdate/selfupdate_signature.py:71` | R2 | 调用链：SelfUpdateService.update -> SelfUpdateService.verify_release_signature -> verify_signature_chain -> verify_ed25519 |
| selfupdate/selfupdate_signature.py | verify_signature_chain | selfupdate/selfupdate_signature.py:62 | `app/selfupdate/selfupdate_service.py:324` | R2 | 调用链：SelfUpdateService.handle -> SelfUpdateService.update -> SelfUpdateService.verify_release_signature -> verify_signature_chain |
| selfupdate/selfupdate_swap.py | SelfUpdateError | selfupdate/selfupdate_swap.py:87 | `app/selfupdate/selfupdate_service.py:468`<br>`app/selfupdate/selfupdate_service.py:88`<br>`app/selfupdate/selfupdate_service.py:92`<br>`app/selfupdate/selfupdate_swap.py:104` | R2 | 调用链：_handle -> SelfUpdateService.handle -> UnknownAction -> SelfUpdateError |
| selfupdate/selfupdate_swap.py | SmokeTestError | selfupdate/selfupdate_swap.py:91 | `app/selfupdate/selfupdate_swap.py:355`<br>`app/selfupdate/selfupdate_swap.py:357`<br>`app/selfupdate/selfupdate_swap.py:382`<br>`app/selfupdate/selfupdate_swap.py:386` | R2 | 调用链：SelfUpdateService.handle -> SelfUpdateService.update -> smoke_test -> SmokeTestError |
| selfupdate/selfupdate_swap.py | SwapError | selfupdate/selfupdate_swap.py:104 | `app/selfupdate/selfupdate_swap.py:463`<br>`app/selfupdate/selfupdate_swap.py:465`<br>`app/selfupdate/selfupdate_swap.py:467`<br>`app/selfupdate/selfupdate_swap.py:478` | R2 | 调用链：SelfUpdateService.handle -> SelfUpdateService.update -> atomic_swap -> SwapError |
| selfupdate/selfupdate_swap.py | RollbackError | selfupdate/selfupdate_swap.py:108 | `app/selfupdate/selfupdate_swap.py:516`<br>`app/selfupdate/selfupdate_swap.py:518`<br>`app/selfupdate/selfupdate_swap.py:532`<br>`app/selfupdate/selfupdate_swap.py:539` | R2 | 调用链：SelfUpdateService.handle -> SelfUpdateService.rollback -> rollback -> RollbackError |
| selfupdate/selfupdate_swap.py | SmokeResult | selfupdate/selfupdate_swap.py:118 | `app/selfupdate/selfupdate_swap.py:343`<br>`app/selfupdate/selfupdate_swap.py:390` | R2 | 调用链：SelfUpdateService.handle -> SelfUpdateService.update -> smoke_test -> SmokeResult |
| selfupdate/selfupdate_swap.py | SmokeResult.as_dict | selfupdate/selfupdate_swap.py:127 | `app/selfupdate/selfupdate_service.py:484` | R2 | 调用链：_handle -> SelfUpdateService.handle -> SelfUpdateService.update -> SmokeResult.as_dict |
| selfupdate/selfupdate_swap.py | SwapResult | selfupdate/selfupdate_swap.py:138 | `app/selfupdate/selfupdate_service.py:457`<br>`app/selfupdate/selfupdate_service.py:542`<br>`app/selfupdate/selfupdate_swap.py:450`<br>`app/selfupdate/selfupdate_swap.py:491` | R2 | 调用链：_handle -> SelfUpdateService.handle -> SelfUpdateService.update -> SwapResult |
| selfupdate/selfupdate_swap.py | RollbackResult | selfupdate/selfupdate_swap.py:156 | `app/selfupdate/selfupdate_service.py:488`<br>`app/selfupdate/selfupdate_swap.py:505`<br>`app/selfupdate/selfupdate_swap.py:560` | R2 | 调用链：_handle -> SelfUpdateService.handle -> SelfUpdateService.rollback -> RollbackResult |
| selfupdate/selfupdate_swap.py | RollbackResult.as_dict | selfupdate/selfupdate_swap.py:168 | `app/selfupdate/selfupdate_service.py:526`<br>`app/selfupdate/selfupdate_service.py:529` | R2 | 调用链：update -> _handle -> SelfUpdateService.handle -> RollbackResult.as_dict |
| selfupdate/selfupdate_swap.py | backup_path | selfupdate/selfupdate_swap.py:201 | `app/selfupdate/selfupdate_service.py:423`<br>`app/selfupdate/selfupdate_swap.py:461`<br>`app/selfupdate/selfupdate_swap.py:512` | R2 | 调用链：_handle -> SelfUpdateService.handle -> SelfUpdateService.update -> backup_path |
| selfupdate/selfupdate_swap.py | failed_path | selfupdate/selfupdate_swap.py:211 | `app/selfupdate/selfupdate_swap.py:513` | R2 | 调用链：SelfUpdateService.handle -> SelfUpdateService.rollback -> rollback -> failed_path |
| selfupdate/selfupdate_swap.py | state_default | selfupdate/selfupdate_swap.py:231 | `app/selfupdate/selfupdate_service.py:597`<br>`app/selfupdate/selfupdate_swap.py:247`<br>`app/selfupdate/selfupdate_swap.py:265`<br>`app/selfupdate/selfupdate_swap.py:270` | R2 | 调用链：SelfUpdateService.rollback -> rollback -> read_state -> state_default |
| selfupdate/selfupdate_swap.py | read_state | selfupdate/selfupdate_swap.py:258 | `app/selfupdate/selfupdate_service.py:332`<br>`app/selfupdate/selfupdate_service.py:595`<br>`app/selfupdate/selfupdate_service.py:604`<br>`app/selfupdate/selfupdate_swap.py:310` | R2 | 调用链：SelfUpdateService.handle -> SelfUpdateService.rollback -> rollback -> read_state |
| selfupdate/selfupdate_swap.py | write_state | selfupdate/selfupdate_swap.py:279 | `app/selfupdate/selfupdate_service.py:598`<br>`app/selfupdate/selfupdate_swap.py:312`<br>`app/selfupdate/selfupdate_swap.py:558`<br>`app/selfupdate/selfupdate_swap.py:591` | R2 | 调用链：SelfUpdateService.handle -> SelfUpdateService.rollback -> rollback -> write_state |
| selfupdate/selfupdate_swap.py | update_state | selfupdate/selfupdate_swap.py:306 | `app/selfupdate/selfupdate_service.py:577` | R2 | 调用链：SelfUpdateService.handle -> SelfUpdateService.update -> _record_update -> update_state |
| selfupdate/selfupdate_swap.py | smoke_test | selfupdate/selfupdate_swap.py:341 | `app/selfupdate/selfupdate_service.py:453` | R2 | 调用链：_handle -> SelfUpdateService.handle -> SelfUpdateService.update -> smoke_test |
| selfupdate/selfupdate_swap.py | extract_binary | selfupdate/selfupdate_swap.py:401 | `app/selfupdate/selfupdate_service.py:451` | R2 | 调用链：_handle -> SelfUpdateService.handle -> SelfUpdateService.update -> extract_binary |
| selfupdate/selfupdate_swap.py | atomic_swap | selfupdate/selfupdate_swap.py:448 | `app/selfupdate/selfupdate_service.py:457` | R2 | 调用链：_handle -> SelfUpdateService.handle -> SelfUpdateService.update -> atomic_swap |
| selfupdate/selfupdate_swap.py | rollback | selfupdate/selfupdate_swap.py:500 | `app/selfupdate/selfupdate_service.py:490`<br>`app/selfupdate/selfupdate_swap.py:630` | R2 | 调用链：_handle -> SelfUpdateService.handle -> SelfUpdateService.rollback -> rollback |
| selfupdate/selfupdate_version.py | InvalidVersion | selfupdate/selfupdate_version.py:62 | `app/selfupdate/selfupdate_version.py:100`<br>`app/selfupdate/selfupdate_version.py:103`<br>`app/selfupdate/selfupdate_version.py:260`<br>`app/selfupdate/selfupdate_version.py:97` | R2 | 调用链：SelfUpdateService.handle -> SelfUpdateService.check -> Version.parse -> InvalidVersion |
| selfupdate/selfupdate_version.py | Version | selfupdate/selfupdate_version.py:72 | `app/selfupdate/selfupdate_version.py:179`<br>`app/selfupdate/selfupdate_version.py:188`<br>`app/selfupdate/selfupdate_version.py:200`<br>`app/selfupdate/selfupdate_version.py:205` | R2 | 调用链：SelfUpdateService.handle -> SelfUpdateService.check -> is_newer -> Version |
| selfupdate/selfupdate_version.py | Version.parse | selfupdate/selfupdate_version.py:92 | `app/selfupdate/selfupdate_service.py:236`<br>`app/selfupdate/selfupdate_service.py:243`<br>`app/selfupdate/selfupdate_service.py:364`<br>`app/selfupdate/selfupdate_version.py:183` | R2 | 调用链：_handle -> SelfUpdateService.handle -> SelfUpdateService.check -> Version.parse |
| selfupdate/selfupdate_version.py | compare | selfupdate/selfupdate_version.py:205 | `app/selfupdate/selfupdate_version.py:219`<br>`app/selfupdate/selfupdate_version.py:224` | R2 | 调用链：SelfUpdateService.handle -> SelfUpdateService.check -> is_newer -> compare |
| selfupdate/selfupdate_version.py | is_newer | selfupdate/selfupdate_version.py:213 | `app/selfupdate/selfupdate_service.py:362` | R2 | 调用链：_handle -> SelfUpdateService.handle -> SelfUpdateService.check -> is_newer |
| selfupdate/selfupdate_version.py | read_version_file | selfupdate/selfupdate_version.py:253 | `app/selfupdate/selfupdate_version.py:293` | R2 | 调用链：SelfUpdateService.check -> SelfUpdateService.current_version -> current_version -> read_version_file |
| selfupdate/selfupdate_version.py | current_version | selfupdate/selfupdate_version.py:277 | `app/selfupdate/selfupdate_service.py:329` | R2 | 调用链：SelfUpdateService.handle -> SelfUpdateService.check -> SelfUpdateService.current_version -> current_version |
| skillpkg/skill_service.py | SkillInfo | skillpkg/skill_service.py:91 | `app/routers/skillpkg_api.py:125`<br>`app/skillpkg/skill_service.py:191`<br>`app/skillpkg/skill_service.py:222`<br>`app/skillpkg/skill_service.py:238` | R2 | 调用链：install_skill -> SkillService.install_bytes -> SkillInfo |
| skillpkg/skill_service.py | SkillInfo.to_dict | skillpkg/skill_service.py:106 | `app/routers/skillpkg_api.py:126` | R2 | 调用链：install_skill -> _skill_out -> SkillInfo.to_dict |
| skillpkg/skill_service.py | SkillService | skillpkg/skill_service.py:122 | `app/routers/skillpkg_api.py:61`<br>`app/routers/skillpkg_api.py:64`<br>`app/routers/skillpkg_api.py:73`<br>`app/routers/skillpkg_api.py:82` | R2 | 调用链：check_method -> _service_or_503 -> SkillService |
| skillpkg/skill_service.py | SkillService.list_skills | skillpkg/skill_service.py:237 | `app/routers/skillpkg_api.py:159`<br>`app/skillpkg/skill_service.py:288`<br>`app/skillpkg/skill_service.py:428` | R2 | 调用链：list_skills -> SkillService.list_skills |
| skillpkg/skill_service.py | SkillService.get | skillpkg/skill_service.py:257 | `app/skillpkg/skill_service.py:390` | R2 | 调用链：set_visibility -> SkillService.set_visibility -> SkillService.get |
| skillpkg/skill_service.py | SkillService.manifest_of | skillpkg/skill_service.py:274 | `app/routers/skillpkg_api.py:262` | R2 | 调用链：check_method -> SkillService.manifest_of |
| skillpkg/skill_service.py | SkillService.install_zip | skillpkg/skill_service.py:292 | `app/skillpkg/skill_service.py:305` | R2 | 调用链：install_skill -> SkillService.install_bytes -> SkillService.install_zip |
| skillpkg/skill_service.py | SkillService.install_bytes | skillpkg/skill_service.py:298 | `app/routers/skillpkg_api.py:213` | R2 | 调用链：install_skill -> SkillService.install_bytes |
| skillpkg/skill_service.py | SkillService.install_package | skillpkg/skill_service.py:308 | `app/skillpkg/skill_service.py:296` | R2 | 调用链：install_skill -> SkillService.install_bytes -> SkillService.install_zip -> SkillService.install_package |
| skillpkg/skill_service.py | SkillService.uninstall | skillpkg/skill_service.py:360 | `app/routers/skillpkg_api.py:230` | R2 | 调用链：uninstall_skill -> SkillService.uninstall |
| skillpkg/skill_service.py | SkillService.set_visibility | skillpkg/skill_service.py:380 | `app/routers/skillpkg_api.py:247` | R2 | 调用链：set_visibility -> SkillService.set_visibility |
| skillpkg/skill_service.py | SkillService.usage_summary | skillpkg/skill_service.py:425 | `app/routers/skillpkg_api.py:179` | R2 | 调用链：skill_usage -> SkillService.usage_summary |
| skillpkg/skill_service.py | SkillService.recent_calls | skillpkg/skill_service.py:444 | `app/routers/skillpkg_api.py:182` | R2 | 调用链：skill_usage -> SkillService.recent_calls |
| skillpkg/skill_service.py | default_root | skillpkg/skill_service.py:459 | `app/routers/skillpkg_api.py:71`<br>`app/skillpkg/skill_service.py:479`<br>`app/skillpkg/skill_service.py:490` | R2 | 调用链：_service_or_503 -> get_service -> configure -> default_root |
| skillpkg/skill_usage.py | normalize_skill_name | skillpkg/skill_usage.py:47 | `app/skillpkg/skill_usage.py:212`<br>`app/skillpkg/skill_usage.py:229`<br>`app/skillpkg/skill_usage.py:238`<br>`app/skillpkg/skill_usage.py:255` | R2 | 调用链：skill_usage -> SkillService.recent_calls -> SkillUsageStore.rows -> normalize_skill_name |
| skillpkg/skill_usage.py | UsageRow | skillpkg/skill_usage.py:54 | `app/skillpkg/skill_service.py:396`<br>`app/skillpkg/skill_usage.py:120`<br>`app/skillpkg/skill_usage.py:187`<br>`app/skillpkg/skill_usage.py:191` | R2 | 调用链：skill_usage -> SkillService.recent_calls -> SkillUsageStore.rows -> UsageRow |
| skillpkg/skill_usage.py | SkillStat | skillpkg/skill_usage.py:90 | `app/skillpkg/skill_service.py:253`<br>`app/skillpkg/skill_service.py:263`<br>`app/skillpkg/skill_service.py:427`<br>`app/skillpkg/skill_usage.py:120` | R2 | 调用链：list_skills -> SkillService.list_skills -> SkillStat |
| skillpkg/skill_usage.py | SkillStat.avg_ms | skillpkg/skill_usage.py:103 | `app/skillpkg/skill_usage.py:112` | R2 | 调用链：list_skills -> SkillService.list_skills -> SkillStat.to_dict -> SkillStat.avg_ms |
| skillpkg/skill_usage.py | SkillStat.to_dict | skillpkg/skill_usage.py:106 | `app/skillpkg/skill_service.py:254`<br>`app/skillpkg/skill_service.py:264` | R2 | 调用链：list_skills -> SkillService.list_skills -> SkillStat.to_dict |
| skillpkg/skill_usage.py | aggregate | skillpkg/skill_usage.py:120 | `app/skillpkg/skill_usage.py:251` | R2 | 调用链：list_skills -> SkillService.list_skills -> SkillUsageStore.stats -> aggregate |
| skillpkg/skill_usage.py | merge_stats | skillpkg/skill_usage.py:155 | `app/skillpkg/skill_service.py:429` | R2 | 调用链：skill_usage -> SkillService.usage_summary -> merge_stats |
| skillpkg/skill_usage.py | SkillUsageStore | skillpkg/skill_usage.py:183 | `app/routers/skillpkg_api.py:63`<br>`app/routers/skillpkg_api.py:77`<br>`app/skillpkg/skill_service.py:126`<br>`app/skillpkg/skill_service.py:468` | R2 | 调用链：_service_or_503 -> get_service -> configure -> SkillUsageStore |
| skillpkg/skill_usage.py | SkillUsageStore.clear | skillpkg/skill_usage.py:227 | `app/skillpkg/skill_service.py:376` | R2 | 调用链：uninstall_skill -> SkillService.uninstall -> SkillUsageStore.clear |
| skillpkg/skill_usage.py | SkillUsageStore.rows | skillpkg/skill_usage.py:233 | `app/skillpkg/skill_service.py:447`<br>`app/skillpkg/skill_usage.py:244` | R2 | 调用链：skill_usage -> SkillService.recent_calls -> SkillUsageStore.rows |
| skillpkg/skill_usage.py | SkillUsageStore.stats | skillpkg/skill_usage.py:249 | `app/skillpkg/skill_service.py:251`<br>`app/skillpkg/skill_service.py:263`<br>`app/skillpkg/skill_service.py:429`<br>`app/skillpkg/skill_usage.py:256` | R2 | 调用链：list_skills -> SkillService.list_skills -> SkillUsageStore.stats |
| skillpkg/skill_usage.py | MemorySkillUsageStore | skillpkg/skill_usage.py:282 | `app/skillpkg/skill_usage.py:406`<br>`app/skillpkg/skill_usage.py:409` | R2 | 调用链：configure -> __init__ -> open_usage_store -> MemorySkillUsageStore |
| skillpkg/skill_usage.py | SQLiteSkillUsageStore | skillpkg/skill_usage.py:331 | `app/skillpkg/skill_usage.py:410` | R2 | 调用链：configure -> __init__ -> open_usage_store -> SQLiteSkillUsageStore |
| skillpkg/skill_usage.py | open_usage_store | skillpkg/skill_usage.py:403 | `app/routers/skillpkg_api.py:79`<br>`app/skillpkg/skill_service.py:130`<br>`app/skillpkg/skill_service.py:470` | R2 | 调用链：get_service -> configure -> __init__ -> open_usage_store |
| skillpkg/skill_zip.py | SkillPackageError | skillpkg/skill_zip.py:108 | `app/routers/skillpkg_api.py:137`<br>`app/skillpkg/skill_service.py:330`<br>`app/skillpkg/skill_zip.py:114`<br>`app/skillpkg/skill_zip.py:120` | R2 | 调用链：check_method -> _fail -> SkillPackageError |
| skillpkg/skill_zip.py | SkillExistsError | skillpkg/skill_zip.py:114 | `app/routers/skillpkg_api.py:133`<br>`app/skillpkg/skill_service.py:315` | R2 | 调用链：check_method -> _fail -> SkillExistsError |
| skillpkg/skill_zip.py | SkillNotFoundError | skillpkg/skill_zip.py:120 | `app/routers/skillpkg_api.py:131`<br>`app/skillpkg/skill_service.py:261`<br>`app/skillpkg/skill_service.py:279`<br>`app/skillpkg/skill_service.py:384` | R2 | 调用链：check_method -> SkillService.manifest_of -> SkillNotFoundError |
| skillpkg/skill_zip.py | MethodNotAllowedError | skillpkg/skill_zip.py:126 | `app/routers/skillpkg_api.py:135`<br>`app/skillpkg/skill_zip.py:410`<br>`app/skillpkg/skill_zip.py:414` | R2 | 调用链：check_method -> assert_method_allowed -> MethodNotAllowedError |
| skillpkg/skill_zip.py | valid_skill_name | skillpkg/skill_zip.py:135 | `app/skillpkg/skill_zip.py:162` | R2 | 调用链：set_visibility -> SkillService.set_visibility -> assert_skill_name -> valid_skill_name |
| skillpkg/skill_zip.py | assert_skill_name | skillpkg/skill_zip.py:160 | `app/skillpkg/skill_service.py:141`<br>`app/skillpkg/skill_service.py:259`<br>`app/skillpkg/skill_service.py:269`<br>`app/skillpkg/skill_service.py:311` | R2 | 调用链：set_visibility -> SkillService.set_visibility -> assert_skill_name |
| skillpkg/skill_zip.py | skill_rel_path | skillpkg/skill_zip.py:191 | `app/skillpkg/skill_service.py:323`<br>`app/skillpkg/skill_zip.py:369`<br>`app/skillpkg/skill_zip.py:505`<br>`app/skillpkg/skill_zip.py:619` | R2 | 调用链：check_method -> SkillService.manifest_of -> SkillPackage.read_text -> skill_rel_path |
| skillpkg/skill_zip.py | is_junk_entry | skillpkg/skill_zip.py:225 | `app/skillpkg/skill_zip.py:591` | R2 | 调用链：SkillService.install_bytes -> SkillService.install_zip -> parse_skill_zip -> is_junk_entry |
| skillpkg/skill_zip.py | split_frontmatter | skillpkg/skill_zip.py:238 | `app/skillpkg/skill_zip.py:279` | R2 | 调用链：SkillService.manifest_of -> SkillManifest.from_frontmatter -> parse_frontmatter -> split_frontmatter |
| skillpkg/skill_zip.py | parse_frontmatter | skillpkg/skill_zip.py:272 | `app/skillpkg/skill_zip.py:326` | R2 | 调用链：check_method -> SkillService.manifest_of -> SkillManifest.from_frontmatter -> parse_frontmatter |
| skillpkg/skill_zip.py | SkillManifest | skillpkg/skill_zip.py:308 | `app/skillpkg/skill_service.py:195`<br>`app/skillpkg/skill_service.py:274`<br>`app/skillpkg/skill_zip.py:325`<br>`app/skillpkg/skill_zip.py:345` | R2 | 调用链：check_method -> SkillService.manifest_of -> SkillManifest |
| skillpkg/skill_zip.py | SkillManifest.from_frontmatter | skillpkg/skill_zip.py:325 | `app/skillpkg/skill_service.py:206`<br>`app/skillpkg/skill_service.py:280`<br>`app/skillpkg/skill_zip.py:609` | R2 | 调用链：check_method -> SkillService.manifest_of -> SkillManifest.from_frontmatter |
| skillpkg/skill_zip.py | SkillManifest.from_dict | skillpkg/skill_zip.py:345 | `app/skillpkg/skill_service.py:199` | R2 | 调用链：list_skills -> SkillService.list_skills -> _read_installed -> SkillManifest.from_dict |
| skillpkg/skill_zip.py | SkillManifest.validate | skillpkg/skill_zip.py:364 | `app/skillpkg/skill_zip.py:630` | R2 | 调用链：SkillService.install_bytes -> SkillService.install_zip -> parse_skill_zip -> SkillManifest.validate |
| skillpkg/skill_zip.py | SkillManifest.allowed_methods | skillpkg/skill_zip.py:382 | `app/skillpkg/skill_zip.py:403` | R2 | 调用链：check_method -> assert_method_allowed -> method_allowed -> SkillManifest.allowed_methods |
| skillpkg/skill_zip.py | SkillManifest.to_dict | skillpkg/skill_zip.py:389 | `app/skillpkg/skill_zip.py:665` | R2 | 调用链：SkillService.install_zip -> SkillService.install_package -> manifest_json -> SkillManifest.to_dict |
| skillpkg/skill_zip.py | method_allowed | skillpkg/skill_zip.py:401 | `app/skillpkg/skill_zip.py:411` | R2 | 调用链：check_method -> assert_method_allowed -> method_allowed |
| skillpkg/skill_zip.py | assert_method_allowed | skillpkg/skill_zip.py:406 | `app/routers/skillpkg_api.py:263` | R2 | 调用链：check_method -> assert_method_allowed |
| skillpkg/skill_zip.py | check_zip_methods | skillpkg/skill_zip.py:448 | `app/skillpkg/skill_zip.py:576` | R2 | 调用链：SkillService.install_zip -> parse_skill_zip -> open_skill_zip -> check_zip_methods |
| skillpkg/skill_zip.py | SkillPackage | skillpkg/skill_zip.py:477 | `app/skillpkg/skill_service.py:308`<br>`app/skillpkg/skill_zip.py:580`<br>`app/skillpkg/skill_zip.py:635` | R2 | 调用链：SkillService.install_bytes -> SkillService.install_zip -> parse_skill_zip -> SkillPackage |
| skillpkg/skill_zip.py | SkillPackage.read_text | skillpkg/skill_zip.py:503 | `app/skillpkg/skill_service.py:152`<br>`app/skillpkg/skill_service.py:198`<br>`app/skillpkg/skill_service.py:204`<br>`app/skillpkg/skill_service.py:281` | R2 | 调用链：check_method -> SkillService.manifest_of -> SkillPackage.read_text |
| skillpkg/skill_zip.py | open_skill_zip | skillpkg/skill_zip.py:524 | `app/skillpkg/skill_zip.py:586` | R2 | 调用链：SkillService.install_bytes -> SkillService.install_zip -> parse_skill_zip -> open_skill_zip |
| skillpkg/skill_zip.py | parse_skill_zip | skillpkg/skill_zip.py:580 | `app/skillpkg/skill_service.py:295` | R2 | 调用链：install_skill -> SkillService.install_bytes -> SkillService.install_zip -> parse_skill_zip |
| skillpkg/skill_zip.py | manifest_json | skillpkg/skill_zip.py:663 | `app/skillpkg/skill_service.py:327` | R2 | 调用链：SkillService.install_bytes -> SkillService.install_zip -> SkillService.install_package -> manifest_json |
| traffic/traffic_boot.py | traffic_enabled | traffic/traffic_boot.py:72 | `app/traffic/traffic_boot.py:129`<br>`app/traffic/traffic_boot.py:253` | R2 | 调用链：start_traffic_recorder -> traffic_enabled |
| traffic/traffic_boot.py | traffic_port | traffic/traffic_boot.py:77 | `app/traffic/traffic_boot.py:142`<br>`app/traffic/traffic_boot.py:253` | R2 | 调用链：start_traffic_recorder -> traffic_port |
| traffic/traffic_boot.py | traffic_task_id | traffic/traffic_boot.py:87 | `app/traffic/traffic_boot.py:141`<br>`app/traffic/traffic_boot.py:254` | R2 | 调用链：start_traffic_recorder -> traffic_task_id |
| traffic/traffic_boot.py | traffic_mitm | traffic/traffic_boot.py:97 | `app/traffic/traffic_boot.py:147`<br>`app/traffic/traffic_boot.py:254` | R2 | 调用链：start_traffic_recorder -> traffic_mitm |
| traffic/traffic_boot.py | default_enrich_hook | traffic/traffic_boot.py:103 | `app/traffic/traffic_boot.py:157` | R2 | 调用链：start_traffic_recorder -> default_enrich_hook |
| traffic/traffic_boot.py | start_traffic_recorder | traffic/traffic_boot.py:109 | `app/main.py:182` | R2 | 种子：traffic.start |
| traffic/traffic_boot.py | stop_traffic_recorder | traffic/traffic_boot.py:204 | `app/main.py:200` | R2 | 调用链：lifespan -> stop_traffic_recorder |
| traffic/traffic_boot.py | get_active_traffic_store | traffic/traffic_boot.py:244 | `app/routers/findings_api.py:495`<br>`app/routers/traffic_api.py:17` | R2 | 调用链：bind_traffic_auto -> get_active_traffic_store |
| traffic/traffic_ca.py | CertificateError | traffic/traffic_ca.py:49 | `app/traffic/traffic_ca.py:292`<br>`app/traffic/traffic_ca.py:297`<br>`app/traffic/traffic_ca.py:299`<br>`app/traffic/traffic_ca.py:325` | R2 | 调用链：_handle_connect -> CertificateAuthority.server_context -> CertificateAuthority.leaf_for -> CertificateError |
| traffic/traffic_ca.py | is_ip_address | traffic/traffic_ca.py:53 | `app/traffic/traffic_ca.py:170`<br>`app/traffic/traffic_ca.py:67` | R2 | 调用链：_handle_connect -> CertificateAuthority.server_context -> _ascii_host -> is_ip_address |
| traffic/traffic_ca.py | safe_host_label | traffic/traffic_ca.py:75 | `app/traffic/traffic_ca.py:384` | R2 | 调用链：CertificateAuthority.server_context -> CertificateAuthority.leaf_for -> _issue -> safe_host_label |
| traffic/traffic_ca.py | LeafCertificate | traffic/traffic_ca.py:91 | `app/traffic/traffic_ca.py:198`<br>`app/traffic/traffic_ca.py:321`<br>`app/traffic/traffic_ca.py:339`<br>`app/traffic/traffic_ca.py:390` | R2 | 调用链：start_traffic_recorder -> __init__ -> LeafCertificate |
| traffic/traffic_ca.py | LeafCertificate.is_valid_at | traffic/traffic_ca.py:108 | `app/traffic/traffic_ca.py:328` | R2 | 调用链：_handle_connect -> CertificateAuthority.server_context -> CertificateAuthority.leaf_for -> LeafCertificate.is_valid_at |
| traffic/traffic_ca.py | CertificateAuthority | traffic/traffic_ca.py:178 | `app/traffic/__init__.py:81`<br>`app/traffic/traffic_boot.py:115`<br>`app/traffic/traffic_boot.py:144`<br>`app/traffic/traffic_ca.py:287` | R2 | 调用链：start_traffic_recorder -> CertificateAuthority |
| traffic/traffic_ca.py | CertificateAuthority.ca_pem | traffic/traffic_ca.py:258 | `app/traffic/traffic_ca.py:276` | R2 | 调用链：start_traffic_recorder -> __init__ -> CertificateAuthority.save -> CertificateAuthority.ca_pem |
| traffic/traffic_ca.py | CertificateAuthority.workdir | traffic/traffic_ca.py:262 | `app/traffic/traffic_ca.py:203` | R2 | 调用链：start_traffic_recorder -> __init__ -> CertificateAuthority.workdir |
| traffic/traffic_ca.py | CertificateAuthority.save | traffic/traffic_ca.py:270 | `app/traffic/traffic_ca.py:215` | R2 | 调用链：start_traffic_recorder -> __init__ -> CertificateAuthority.save |
| traffic/traffic_ca.py | CertificateAuthority.leaf_for | traffic/traffic_ca.py:321 | `app/traffic/traffic_ca.py:403`<br>`app/traffic/traffic_ca.py:433` | R2 | 调用链：_serve_connection -> _handle_connect -> CertificateAuthority.server_context -> CertificateAuthority.leaf_for |
| traffic/traffic_ca.py | CertificateAuthority.server_context | traffic/traffic_ca.py:420 | `app/traffic/traffic_proxy.py:759` | R2 | 调用链：_on_client -> _serve_connection -> _handle_connect -> CertificateAuthority.server_context |
| traffic/traffic_ca.py | CertificateAuthority.load_verify_context | traffic/traffic_ca.py:468 | `app/traffic/traffic_ca.py:486` | R2 | 调用链：_forward -> _upstream_for -> CertificateAuthority.client_context -> CertificateAuthority.load_verify_context |
| traffic/traffic_ca.py | CertificateAuthority.client_context | traffic/traffic_ca.py:484 | `app/traffic/traffic_proxy.py:490` | R2 | 调用链：_serve_request -> _forward -> _upstream_for -> CertificateAuthority.client_context |
| traffic/traffic_ca.py | CertificateAuthority.cleanup | traffic/traffic_ca.py:504 | `app/traffic/traffic_boot.py:195`<br>`app/traffic/traffic_boot.py:231`<br>`app/traffic/traffic_ca.py:517`<br>`app/traffic/traffic_ca.py:523` | R2 | 调用链：start_traffic_recorder -> CertificateAuthority.cleanup |
| traffic/traffic_extract.py | set_enrich_hook | traffic/traffic_extract.py:58 | `app/traffic/traffic_boot.py:157`<br>`app/traffic/traffic_boot.py:182`<br>`app/traffic/traffic_boot.py:218` | R2 | 调用链：start_traffic_recorder -> set_enrich_hook |
| traffic/traffic_extract.py | normalize_path | traffic/traffic_extract.py:125 | `app/traffic/traffic_extract.py:344` | R2 | 调用链：TrafficAssetPublisher.publish -> publish_exchange -> candidate_from_exchange -> normalize_path |
| traffic/traffic_extract.py | mask_value | traffic/traffic_extract.py:151 | `app/traffic/traffic_extract.py:202`<br>`app/traffic/traffic_extract.py:225`<br>`app/traffic/traffic_extract.py:242`<br>`app/traffic/traffic_extract.py:249` | R2 | 调用链：publish_exchange -> candidate_from_exchange -> extract_params -> mask_value |
| traffic/traffic_extract.py | ParamSample | traffic/traffic_extract.py:175 | `app/traffic/traffic_extract.py:190`<br>`app/traffic/traffic_extract.py:202`<br>`app/traffic/traffic_extract.py:212`<br>`app/traffic/traffic_extract.py:214` | R2 | 调用链：publish_exchange -> candidate_from_exchange -> extract_params -> ParamSample |
| traffic/traffic_extract.py | ParamSample.key | traffic/traffic_extract.py:182 | `app/traffic/traffic_extract.py:218`<br>`app/traffic/traffic_extract.py:220`<br>`app/traffic/traffic_extract.py:239` | R2 | 调用链：publish_exchange -> candidate_from_exchange -> extract_params -> ParamSample.key |
| traffic/traffic_extract.py | extract_params | traffic/traffic_extract.py:212 | `app/traffic/traffic_extract.py:345` | R2 | 调用链：TrafficAssetPublisher.publish -> publish_exchange -> candidate_from_exchange -> extract_params |
| traffic/traffic_extract.py | EndpointCandidate | traffic/traffic_extract.py:266 | `app/traffic/traffic_extract.py:302`<br>`app/traffic/traffic_extract.py:336`<br>`app/traffic/traffic_extract.py:339`<br>`app/traffic/traffic_extract.py:355` | R2 | 调用链：TrafficAssetPublisher.publish -> publish_exchange -> upsert_endpoint -> EndpointCandidate |
| traffic/traffic_extract.py | EndpointCandidate.netloc | traffic/traffic_extract.py:290 | `app/traffic/traffic_extract.py:297` | R2 | 调用链：publish_exchange -> upsert_endpoint -> EndpointCandidate.url -> EndpointCandidate.netloc |
| traffic/traffic_extract.py | EndpointCandidate.url | traffic/traffic_extract.py:294 | `app/traffic/traffic_extract.py:323`<br>`app/traffic/traffic_extract.py:401` | R2 | 调用链：TrafficAssetPublisher.publish -> publish_exchange -> upsert_endpoint -> EndpointCandidate.url |
| traffic/traffic_extract.py | EndpointCandidate.param_dicts | traffic/traffic_extract.py:299 | `app/traffic/traffic_extract.py:332`<br>`app/traffic/traffic_extract.py:403` | R2 | 调用链：TrafficAssetPublisher.publish -> publish_exchange -> upsert_endpoint -> EndpointCandidate.param_dicts |
| traffic/traffic_extract.py | candidate_from_exchange | traffic/traffic_extract.py:336 | `app/traffic/traffic_extract.py:359`<br>`app/traffic/traffic_extract.py:422` | R2 | 调用链：_record -> TrafficAssetPublisher.publish -> publish_exchange -> candidate_from_exchange |
| traffic/traffic_extract.py | upsert_endpoint | traffic/traffic_extract.py:369 | `app/traffic/traffic_extract.py:422`<br>`app/traffic/traffic_extract.py:434` | R2 | 调用链：_record -> TrafficAssetPublisher.publish -> publish_exchange -> upsert_endpoint |
| traffic/traffic_extract.py | publish_exchange | traffic/traffic_extract.py:414 | `app/traffic/traffic_extract.py:488` | R2 | 调用链：_serve_request -> _record -> TrafficAssetPublisher.publish -> publish_exchange |
| traffic/traffic_extract.py | endpoints_for_task | traffic/traffic_extract.py:438 | `app/traffic/traffic_boot.py:223`<br>`app/traffic/traffic_extract.py:467`<br>`app/traffic/traffic_extract.py:509`<br>`app/traffic/traffic_extract.py:514` | R2 | 调用链：lifespan -> stop_traffic_recorder -> endpoints_for_task |
| traffic/traffic_extract.py | TrafficAssetPublisher | traffic/traffic_extract.py:475 | `app/traffic/traffic_proxy.py:239` | R2 | 调用链：start_traffic_recorder -> __init__ -> TrafficAssetPublisher |
| traffic/traffic_extract.py | TrafficAssetPublisher.publish | traffic/traffic_extract.py:486 | `app/traffic/traffic_proxy.py:1005` | R2 | 调用链：_serve_connection -> _serve_request -> _record -> TrafficAssetPublisher.publish |
| traffic/traffic_proxy.py | ProxyError | traffic/traffic_proxy.py:70 | `app/traffic/traffic_proxy.py:179`<br>`app/traffic/traffic_proxy.py:189`<br>`app/traffic/traffic_proxy.py:378`<br>`app/traffic/traffic_proxy.py:404` | R2 | 调用链：_on_client -> _serve_connection -> _read_head -> ProxyError |
| traffic/traffic_proxy.py | UpstreamError | traffic/traffic_proxy.py:74 | `app/traffic/traffic_proxy.py:502`<br>`app/traffic/traffic_proxy.py:504`<br>`app/traffic/traffic_proxy.py:506`<br>`app/traffic/traffic_proxy.py:508` | R2 | 调用链：_serve_connection -> _serve_request -> _forward -> UpstreamError |
| traffic/traffic_proxy.py | ProxyConfig | traffic/traffic_proxy.py:84 | `app/traffic/traffic_proxy.py:207`<br>`app/traffic/traffic_proxy.py:216` | R2 | 调用链：start_traffic_recorder -> __init__ -> ProxyConfig |
| traffic/traffic_proxy.py | split_authority | traffic/traffic_proxy.py:175 | `app/traffic/traffic_proxy.py:443`<br>`app/traffic/traffic_proxy.py:449`<br>`app/traffic/traffic_proxy.py:737` | R2 | 调用链：_on_client -> _serve_connection -> _handle_connect -> split_authority |
| traffic/traffic_proxy.py | TrafficProxy | traffic/traffic_proxy.py:197 | `app/traffic/__init__.py:83`<br>`app/traffic/traffic_boot.py:132`<br>`app/traffic/traffic_boot.py:149`<br>`app/traffic/traffic_proxy.py:288` | R2 | 调用链：start_traffic_recorder -> TrafficProxy |
| traffic/traffic_proxy.py | TrafficProxy.start | traffic/traffic_proxy.py:243 | `app/traffic/traffic_boot.py:151`<br>`app/traffic/traffic_proxy.py:289` | R2 | 调用链：start_traffic_recorder -> TrafficProxy.start |
| traffic/traffic_proxy.py | TrafficProxy.stop | traffic/traffic_proxy.py:255 | `app/traffic/traffic_boot.py:185`<br>`app/traffic/traffic_proxy.py:293` | R2 | 调用链：start_traffic_recorder -> TrafficProxy.stop |
| traffic/traffic_proxy.py | TrafficProxy.port | traffic/traffic_proxy.py:276 | `app/traffic/traffic_proxy.py:459`<br>`app/traffic/traffic_proxy.py:483`<br>`app/traffic/traffic_proxy.py:497`<br>`app/traffic/traffic_proxy.py:509` | R2 | 调用链：_on_client -> _serve_connection -> _serve_request -> TrafficProxy.port |
| traffic/traffic_proxy.py | TrafficProxy.address | traffic/traffic_proxy.py:280 | `app/traffic/traffic_boot.py:177` | R2 | 调用链：start_traffic_recorder -> TrafficProxy.address |
| traffic/traffic_proxy.py | TrafficProxy.url | traffic/traffic_proxy.py:284 | `app/traffic/traffic_proxy.py:628`<br>`app/traffic/traffic_proxy.py:876` | R2 | 调用链：_on_client -> _serve_connection -> _serve_request -> TrafficProxy.url |
| traffic/traffic_record.py | CrossTaskAccessError | traffic/traffic_record.py:50 | `app/traffic/traffic_record.py:511`<br>`app/traffic/traffic_record.py:521` | R2 | 调用链：replay_exchange_route -> replay_from_store -> TrafficStore.get -> CrossTaskAccessError |
| traffic/traffic_record.py | looks_random | traffic/traffic_record.py:101 | `app/traffic/traffic_record.py:122` | R2 | 调用链：publish_exchange -> candidate_from_exchange -> normalize_query -> looks_random |
| traffic/traffic_record.py | normalize_query | traffic/traffic_record.py:117 | `app/traffic/traffic_extract.py:338`<br>`app/traffic/traffic_record.py:307` | R2 | 调用链：TrafficAssetPublisher.publish -> publish_exchange -> candidate_from_exchange -> normalize_query |
| traffic/traffic_record.py | lower_headers | traffic/traffic_record.py:130 | `app/traffic/traffic_record.py:471`<br>`app/traffic/traffic_record.py:472` | R2 | 调用链：_serve_request -> _record -> TrafficStore.add -> lower_headers |
| traffic/traffic_record.py | decode_body | traffic/traffic_record.py:195 | `app/traffic/traffic_proxy.py:633`<br>`app/traffic/traffic_proxy.py:664`<br>`app/traffic/traffic_proxy.py:878`<br>`app/traffic/traffic_proxy.py:898` | R2 | 调用链：_on_client -> _serve_connection -> _serve_request -> decode_body |
| traffic/traffic_record.py | body_bytes | traffic/traffic_record.py:209 | `app/findings/service.py:454`<br>`app/findings/service.py:455`<br>`app/traffic/traffic_extract.py:522`<br>`app/traffic/traffic_record.py:332` | R2 | 调用链：bind_traffic_auto -> FindingsService.bind_exchange -> FindingsService.put_exchange_snapshot -> body_bytes |
| traffic/traffic_record.py | HttpExchange | traffic/traffic_record.py:251 | `app/traffic/traffic_extract.py:212`<br>`app/traffic/traffic_extract.py:336`<br>`app/traffic/traffic_extract.py:355`<br>`app/traffic/traffic_extract.py:416` | R2 | 调用链：start_traffic_recorder -> __init__ -> HttpExchange |
| traffic/traffic_record.py | HttpExchange.scheme | traffic/traffic_record.py:279 | `app/traffic/traffic_extract.py:339`<br>`app/traffic/traffic_record.py:311` | R2 | 调用链：TrafficAssetPublisher.publish -> publish_exchange -> candidate_from_exchange -> HttpExchange.scheme |
| traffic/traffic_record.py | HttpExchange.host | traffic/traffic_record.py:283 | `app/traffic/traffic_extract.py:339`<br>`app/traffic/traffic_record.py:311` | R2 | 调用链：TrafficAssetPublisher.publish -> publish_exchange -> candidate_from_exchange -> HttpExchange.host |
| traffic/traffic_record.py | HttpExchange.port | traffic/traffic_record.py:287 | `app/traffic/traffic_extract.py:339`<br>`app/traffic/traffic_record.py:311` | R2 | 调用链：TrafficAssetPublisher.publish -> publish_exchange -> candidate_from_exchange -> HttpExchange.port |
| traffic/traffic_record.py | HttpExchange.path | traffic/traffic_record.py:296 | `app/traffic/traffic_extract.py:344`<br>`app/traffic/traffic_record.py:311` | R2 | 调用链：TrafficAssetPublisher.publish -> publish_exchange -> candidate_from_exchange -> HttpExchange.path |
| traffic/traffic_record.py | HttpExchange.query | traffic/traffic_record.py:300 | `app/traffic/traffic_extract.py:224`<br>`app/traffic/traffic_extract.py:338`<br>`app/traffic/traffic_record.py:304`<br>`app/traffic/traffic_record.py:307` | R2 | 调用链：TrafficAssetPublisher.publish -> publish_exchange -> candidate_from_exchange -> HttpExchange.query |
| traffic/traffic_record.py | HttpExchange.req_body_text | traffic/traffic_record.py:324 | `app/traffic/traffic_extract.py:228`<br>`app/traffic/traffic_record.py:473` | R2 | 调用链：_serve_request -> _record -> TrafficStore.add -> HttpExchange.req_body_text |
| traffic/traffic_record.py | HttpExchange.resp_body_text | traffic/traffic_record.py:327 | `app/traffic/traffic_record.py:474` | R2 | 调用链：_serve_request -> _record -> TrafficStore.add -> HttpExchange.resp_body_text |
| traffic/traffic_record.py | HttpExchange.as_dict | traffic/traffic_record.py:342 | `app/traffic/traffic_record.py:498` | R2 | 调用链：_record -> TrafficStore.add -> _persist -> HttpExchange.as_dict |
| traffic/traffic_record.py | HttpExchange.from_dict | traffic/traffic_record.py:370 | `app/traffic/traffic_record.py:460`<br>`app/traffic/traffic_record.py:604` | R2 | 调用链：_serve_request -> _record -> TrafficStore.add -> HttpExchange.from_dict |
| traffic/traffic_record.py | TrafficStore | traffic/traffic_record.py:426 | `app/traffic/__init__.py:82`<br>`app/traffic/traffic_boot.py:114`<br>`app/traffic/traffic_boot.py:143`<br>`app/traffic/traffic_extract.py:427` | R2 | 调用链：start_traffic_recorder -> TrafficStore |
| traffic/traffic_record.py | TrafficStore.add | traffic/traffic_record.py:457 | `app/traffic/traffic_proxy.py:1000` | R2 | 调用链：_serve_connection -> _serve_request -> _record -> TrafficStore.add |
| traffic/traffic_record.py | TrafficStore.get | traffic/traffic_record.py:514 | `app/traffic/traffic_replay.py:91` | R2 | 调用链：replay_exchange_route -> replay_from_store -> TrafficStore.get |
| traffic/traffic_record.py | TrafficStore.count | traffic/traffic_record.py:557 | `app/traffic/traffic_boot.py:170`<br>`app/traffic/traffic_proxy.py:1027` | R2 | 调用链：start_traffic_recorder -> TrafficStore.count |
| traffic/traffic_record.py | TrafficStore.close | traffic/traffic_record.py:614 | `app/traffic/traffic_boot.py:190` | R2 | 调用链：start_traffic_recorder -> TrafficStore.close |
| traffic/traffic_replay.py | build_replay_request | traffic/traffic_replay.py:26 | `app/traffic/traffic_replay.py:49` | R2 | 调用链：replay_exchange_route -> replay_from_store -> replay_exchange -> build_replay_request |
| traffic/traffic_replay.py | replay_exchange | traffic/traffic_replay.py:45 | `app/traffic/traffic_replay.py:92` | R2 | 调用链：replay_exchange_route -> replay_from_store -> replay_exchange |
| traffic/traffic_replay.py | replay_from_store | traffic/traffic_replay.py:88 | `app/routers/traffic_api.py:60` | R2 | 调用链：replay_exchange_route -> replay_from_store |

补充：上表 `runtime/asset_graph.py` 的 R1 仅涉及类型/校验辅助（被 intercept 校验引用），不是资产图的 upsert/read/relation 主路径；这些方法没有因为模块被 import 而获得 R1。

### 3.3 R3 全表（仅测试可达）

共 1081 个。`调用方` 列优先给测试直接调用点；若符号只经测试链间接到达，显示 `tests 链`并在证据列给出末端路径。

| 模块 | 符号 | 实现(file:line) | 调用方(file:line) | 判定 | 证据 |
|---|---|---|---|---|---|
| agent/authz_tools.py | authz_compare_spec | agent/authz_tools.py:2110 | `tests/test_authz_compare_tool.py:108` | R3 | tests 可达；via test_tool_spec_describes_identity_and_evidence_contract -> authz_compare_spec |
| agent/flags.py | has_flag_candidate | agent/flags.py:54 | `tests/test_llm_core_runtime.py:139` | R3 | tests 可达；via test_flag_extraction_is_brand_agnostic -> has_flag_candidate |
| agent/learning.py | build_lesson | agent/learning.py:42 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via run_agent -> TaskRegistry.mark_failed -> save_lesson -> build_lesson |
| agent/learning.py | save_lesson | agent/learning.py:76 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_run_agent_publishes_filtered_plan_from_recent_intents -> run_agent -> TaskRegistry.mark_failed -> save_lesson |
| agent/learning.py | retrieve_lessons | agent/learning.py:89 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_run_agent_publishes_filtered_plan_from_recent_intents -> run_agent -> retrieve_lessons |
| agent/planner.py | recent_intents_limit | agent/planner.py:128 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_planner_invalid_recent_intents_raise_readably_or_are_ignored -> normalize_recent_intents -> recent_intents_limit |
| agent/planner.py | normalize_intent_result | agent/planner.py:142 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_planner_invalid_recent_intents_raise_readably_or_are_ignored -> plan_from_intents -> normalize_intent_record -> normalize_intent_result |
| agent/planner.py | intent_key | agent/planner.py:146 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_planner_invalid_recent_intents_raise_readably_or_are_ignored -> plan_from_intents -> intent_key |
| agent/planner.py | normalize_intent_record | agent/planner.py:154 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_planner_invalid_recent_intents_raise_readably_or_are_ignored -> plan_from_intents -> normalize_intent_record |
| agent/planner.py | normalize_recent_intents | agent/planner.py:192 | `tests/test_intent_memory.py:332`<br>`tests/test_intent_memory.py:339`<br>`tests/test_intent_memory.py:344` | R3 | tests 可达；via test_planner_invalid_recent_intents_raise_readably_or_are_ignored -> normalize_recent_intents |
| agent/planner.py | blocked_intent_keys | agent/planner.py:224 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_planner_invalid_recent_intents_raise_readably_or_are_ignored -> plan_from_intents -> blocked_intent_keys |
| agent/planner.py | intent_memory_from_resume | agent/planner.py:239 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_run_agent_publishes_filtered_plan_from_recent_intents -> run_agent -> intent_memory_from_resume |
| agent/planner.py | intent_memory_from_tree | agent/planner.py:246 | `tests/test_intent_memory.py:358` | R3 | tests 可达；via test_planner_tree_statuses_feed_the_same_intent_memory -> intent_memory_from_tree |
| agent/planner.py | recent_intents_block | agent/planner.py:282 | `tests/test_intent_memory.py:344`<br>`tests/test_intent_memory.py:349` | R3 | tests 可达；via test_planner_prompt_block_states_what_not_to_repeat -> recent_intents_block |
| agent/planner.py | plan_hash | agent/planner.py:303 | `tests/test_intent_memory.py:321`<br>`tests/test_intent_memory.py:393` | R3 | tests 可达；via test_planner_plan_hash_is_deterministic_and_matches_intent_planner -> plan_hash |
| agent/planner.py | plan_from_intents | agent/planner.py:316 | `tests/test_intent_memory.py:289`<br>`tests/test_intent_memory.py:303`<br>`tests/test_intent_memory.py:310`<br>`tests/test_intent_memory.py:317` | R3 | tests 可达；via test_planner_invalid_recent_intents_raise_readably_or_are_ignored -> plan_from_intents |
| agent/planner.py | plan_candidates_from_tree | agent/planner.py:377 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_run_agent_publishes_filtered_plan_from_recent_intents -> run_agent -> plan_candidates_from_tree |
| agent/planner.py | register_intervene_queue | agent/planner.py:400 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_run_agent_publishes_filtered_plan_from_recent_intents -> run_agent -> register_intervene_queue |
| agent/planner.py | unregister_intervene_queue | agent/planner.py:406 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_run_agent_publishes_filtered_plan_from_recent_intents -> run_agent -> unregister_intervene_queue |
| agent/planner.py | planner_constraints_message | agent/planner.py:681 | `tests/test_planner_constraints.py:28`<br>`tests/test_planner_constraints.py:35`<br>`tests/test_planner_constraints.py:40`<br>`tests/test_planner_constraints.py:43` | R3 | tests 可达；via test_planner_constraints_message_uses_planner_switch -> planner_constraints_message |
| agent/planner.py | run_agent | agent/planner.py:697 | `tests/test_intent_memory.py:379`<br>`tests/test_intent_memory.py:416`<br>`tests/test_planner_constraints.py:53` | R3 | tests 可达；via test_run_agent_publishes_filtered_plan_from_recent_intents -> run_agent |
| agent/report.py | summarize_findings | agent/report.py:422 | `tests/test_report_sections.py:198`<br>`tests/test_report_sections.py:213`<br>`tests/test_report_sections.py:245` | R3 | tests 可达；via test_invalid_findings_structure_raises_readable_error -> summarize_findings |
| agent/report.py | build_negative_section | agent/report.py:551 | `tests/test_report_sections.py:111`<br>`tests/test_report_sections.py:137`<br>`tests/test_report_sections.py:146`<br>`tests/test_report_sections.py:256` | R3 | tests 可达；via test_build_negative_section_lists_each_refuted_hypothesis_and_every_reason -> build_negative_section |
| agent/report.py | render_sections | agent/report.py:941 | `tests/test_report_sections.py:156`<br>`tests/test_report_sections.py:172`<br>`tests/test_report_sections.py:178`<br>`tests/test_report_sections.py:251` | R3 | tests 可达；via test_invalid_findings_structure_raises_readable_error -> render_sections |
| agent/report.py | augment_report | agent/report.py:984 | `tests/test_flag_format.py:14`<br>`tests/test_flag_format.py:22`<br>`tests/test_llm_core_report.py:15`<br>`tests/test_llm_core_report.py:23` | R3 | tests 可达；via test_custom_flag_prefix_is_recognized -> augment_report |
| agent/report.py | finalize_from_task | agent/report.py:1044 | `tests/test_llm_core_runtime.py:39`<br>`tests/test_llm_core_runtime.py:72`<br>`tests/test_report_sections.py:222` | R3 | tests 可达；via test_finalize_from_task_always_returns_report -> finalize_from_task |
| agent/task_registry.py | TaskRegistry.load_from_disk | agent/task_registry.py:168 | `tests/test_hypothesis.py:216`<br>`tests/test_playbook.py:99` | R3 | tests 可达；via test_registry_persists_hypotheses -> TaskRegistry.load_from_disk |
| agent/task_registry.py | TaskRegistry.create_task | agent/task_registry.py:220 | `tests/test_archive.py:699`<br>`tests/test_archive.py:724`<br>`tests/test_archive.py:87`<br>`tests/test_hypothesis.py:178` | R3 | tests 可达；via test_task_registry_delete_archives_task -> TaskRegistry.create_task |
| agent/task_registry.py | TaskRegistry.append_event | agent/task_registry.py:252 | `tests/test_archive.py:701`<br>`tests/test_archive.py:90`<br>`tests/test_archive.py:94`<br>`tests/test_hypothesis.py:179` | R3 | tests 可达；via test_task_registry_delete_archives_task -> TaskRegistry.append_event |
| agent/task_registry.py | TaskRegistry.mark_failed | agent/task_registry.py:385 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_run_agent_publishes_filtered_plan_from_recent_intents -> run_agent -> TaskRegistry.mark_failed |
| agent/task_registry.py | TaskRegistry.delete | agent/task_registry.py:480 | `tests/test_archive.py:705`<br>`tests/test_archive.py:734` | R3 | tests 可达；via test_task_registry_delete_archives_task -> TaskRegistry.delete |
| agent/task_registry.py | TaskRegistry.mark_paused | agent/task_registry.py:529 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_run_agent_publishes_filtered_plan_from_recent_intents -> run_agent -> TaskRegistry.mark_paused |
| agent/task_registry.py | TaskRegistry.wait_resume | agent/task_registry.py:567 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_run_agent_publishes_filtered_plan_from_recent_intents -> run_agent -> TaskRegistry.wait_resume |
| agent/task_registry.py | TaskRegistry.flush_all | agent/task_registry.py:641 | `tests/test_archive.py:102`<br>`tests/test_archive.py:703`<br>`tests/test_archive.py:726` | R3 | tests 可达；via test_task_registry_delete_archives_task -> TaskRegistry.flush_all |
| agent/tree.py | now | agent/tree.py:23 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_success_resets_failure_count -> initial_tree -> now |
| agent/tree.py | fingerprint | agent/tree.py:27 | `tests/test_llm_core_runtime.py:61` | R3 | tests 可达；via test_fingerprint_is_stable_for_dict_order -> fingerprint |
| agent/tree.py | initial_tree | agent/tree.py:33 | `tests/test_llm_core_runtime.py:110`<br>`tests/test_llm_core_runtime.py:122`<br>`tests/test_llm_core_runtime.py:24`<br>`tests/test_semantics_contract.py:141` | R3 | tests 可达；via test_success_resets_failure_count -> initial_tree |
| agent/tree.py | find_hypothesis | agent/tree.py:87 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_success_resets_failure_count -> record_attempt -> find_hypothesis |
| agent/tree.py | add_hypothesis | agent/tree.py:94 | `tests/test_llm_core_runtime.py:111`<br>`tests/test_semantics_contract.py:231`<br>`tests/test_semantics_contract.py:488`<br>`tests/test_tree_duplicate_semantics.py:48` | R3 | tests 可达；via test_three_failures_mark_hypothesis_exhausted_and_pick_next -> add_hypothesis |
| agent/tree.py | next_hypothesis | agent/tree.py:118 | `tests/test_llm_core_runtime.py:118`<br>`tests/test_semantics_contract.py:169`<br>`tests/test_semantics_contract.py:187`<br>`tests/test_semantics_contract.py:228` | R3 | tests 可达；via test_three_failures_mark_hypothesis_exhausted_and_pick_next -> next_hypothesis |
| agent/tree.py | record_attempt | agent/tree.py:131 | `tests/test_llm_core_runtime.py:113`<br>`tests/test_llm_core_runtime.py:123`<br>`tests/test_llm_core_runtime.py:125`<br>`tests/test_llm_core_runtime.py:26` | R3 | tests 可达；via test_success_resets_failure_count -> record_attempt |
| agent/tree.py | mark_hypothesis | agent/tree.py:175 | `tests/test_semantics_contract.py:539`<br>`tests/test_semantics_contract.py:542`<br>`tests/test_semantics_contract.py:545`<br>`tests/test_semantics_contract.py:548` | R3 | tests 可达；via test_illegal_status_write_is_refused_but_legal_write_works -> mark_hypothesis |
| agent/tree.py | recompute_stats | agent/tree.py:191 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_run_agent_publishes_filtered_plan_from_recent_intents -> run_agent -> recompute_stats |
| agent/tree.py | summary | agent/tree.py:208 | `tests/test_tree_prompt_digest.py:107`<br>`tests/test_tree_prompt_digest.py:122`<br>`tests/test_tree_prompt_digest.py:133`<br>`tests/test_tree_prompt_digest.py:155` | R3 | tests 可达；via test_different_digest_yields_a_different_prompt -> summary |
| agent/tree.py | aggregate_digest | agent/tree.py:270 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_fallback_when_neither_digest_nor_intents_exist -> digest_of -> aggregate_digest |
| agent/tree.py | digest_of | agent/tree.py:302 | `tests/test_tree_prompt_digest.py:168`<br>`tests/test_tree_prompt_digest.py:57` | R3 | tests 可达；via test_fallback_when_neither_digest_nor_intents_exist -> digest_of |
| agent/tree.py | intent_memory | agent/tree.py:322 | `tests/test_tree_prompt_digest.py:134`<br>`tests/test_tree_prompt_digest.py:141`<br>`tests/test_tree_prompt_digest.py:159` | R3 | tests 可达；via test_intent_memory_reads_the_session_summary_too -> intent_memory |
| agent/tree.py | escalate_failures | agent/tree.py:361 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_success_resets_failure_count -> record_attempt -> escalate_failures |
| agent/tree.py | is_actionable | agent/tree.py:367 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_success_resets_failure_count -> record_attempt -> is_actionable |
| agent/tree.py | duplicates_of | agent/tree.py:372 | `tests/test_semantics_contract.py:259`<br>`tests/test_semantics_contract.py:386`<br>`tests/test_semantics_contract.py:387`<br>`tests/test_semantics_contract.py:388` | R3 | tests 可达；via test_duplicate_attempt_is_recorded_in_stats_and_event_log -> duplicates_of |
| agent/tree.py | record_repeat | agent/tree.py:381 | `tests/test_semantics_contract.py:527`<br>`tests/test_tree_duplicate_semantics.py:152` | R3 | tests 可达；via test_illegal_hypothesis_ids_are_rejected_and_leave_no_trace -> record_repeat |
| agent/tree.py | revive_hypothesis | agent/tree.py:415 | `tests/test_semantics_contract.py:173`<br>`tests/test_semantics_contract.py:195`<br>`tests/test_semantics_contract.py:202`<br>`tests/test_semantics_contract.py:523` | R3 | tests 可达；via test_explicit_revive_lifts_an_exhausted_branch_back_to_the_frontier -> revive_hypothesis |
| archive/archive_package.py | resume_stage | archive/archive_package.py:1111 | `tests/test_archive.py:477` | R3 | tests 可达；via test_staging_leftover_can_resume -> resume_stage |
| archive/archive_service.py | ArchiveService.for_tasks_dir | archive/archive_service.py:261 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_auto_archive_task_fail_open_on_bad_input -> auto_archive_task -> ArchiveService.for_tasks_dir |
| archive/archive_service.py | auto_archive_task | archive/archive_service.py:921 | `tests/test_archive.py:741`<br>`tests/test_archive.py:742` | R3 | tests 可达；via test_auto_archive_task_fail_open_on_bad_input -> auto_archive_task |
| archive/archive_store.py | MemoryArchiveStore | archive/archive_store.py:240 | `tests/test_archive.py:125`<br>`tests/test_archive_dependencies.py:10` | R3 | tests 可达；via test_archive_many_records_per_item_failure -> service -> MemoryArchiveStore |
| archive/archive_store.py | SQLiteArchiveStore.close | archive/archive_store.py:467 | `tests/test_archive.py:588`<br>`tests/test_archive.py:598`<br>`tests/test_archive.py:716` | R3 | tests 可达；via test_sqlite_store_survives_reopen -> SQLiteArchiveStore.close |
| archive/archive_store.py | open_store | archive/archive_store.py:475 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_auto_archive_task_fail_open_on_bad_input -> auto_archive_task -> ArchiveService.for_tasks_dir -> open_store |
| auth/redact.py | redact_values | auth/redact.py:48 | `tests/test_auth_redaction.py:197` | R3 | tests 可达；via test_redact_values_masks_only_password -> redact_values |
| auth/session_client.py | backend_url | auth/session_client.py:69 | `tests/test_auth_session_api.py:289`<br>`tests/test_auth_session_api.py:291`<br>`tests/test_auth_session_api.py:293`<br>`tests/test_auth_session_api.py:294` | R3 | tests 可达；via test_backend_url_env_precedence -> backend_url |
| auth/session_client.py | internal_headers | auth/session_client.py:80 | `tests/test_auth_session_api.py:299`<br>`tests/test_auth_session_api.py:300`<br>`tests/test_auth_session_api.py:302` | R3 | tests 可达；via test_internal_headers_only_send_positive_user -> internal_headers |
| auth/session_client.py | create_remote | auth/session_client.py:184 | `tests/test_auth_session_api.py:310`<br>`tests/test_auth_session_api.py:371` | R3 | tests 可达；via test_client_create_remote_hits_backend_contract -> create_remote |
| auth/session_client.py | get_remote | auth/session_client.py:204 | `tests/test_auth_session_api.py:328`<br>`tests/test_auth_session_api.py:356` | R3 | tests 可达；via test_client_paths_for_all_actions -> get_remote |
| auth/session_client.py | list_remote | auth/session_client.py:224 | `tests/test_auth_session_api.py:332`<br>`tests/test_auth_session_api.py:384` | R3 | tests 可达；via test_client_paths_for_all_actions -> list_remote |
| auth/session_client.py | revoke_remote | auth/session_client.py:239 | `tests/test_auth_session_api.py:335` | R3 | tests 可达；via test_client_paths_for_all_actions -> revoke_remote |
| auth/session_client.py | revoke_by_label_remote | auth/session_client.py:255 | `tests/test_auth_session_api.py:338` | R3 | tests 可达；via test_client_paths_for_all_actions -> revoke_by_label_remote |
| auth/session_client.py | purge_remote | auth/session_client.py:271 | `tests/test_auth_session_api.py:344` | R3 | tests 可达；via test_client_paths_for_all_actions -> purge_remote |
| auth/session_vault.py | AuthSessionVault.session_id_for | auth/session_vault.py:590 | `tests/test_auth_session_vault.py:272` | R3 | tests 可达；via test_create_honours_session_id_derivation -> AuthSessionVault.session_id_for |
| auth/sessions.py | set_clock | auth/sessions.py:65 | `tests/test_auth_flow.py:302`<br>`tests/test_auth_flow.py:406` | R3 | tests 可达；via test_expired_session_returns_410 -> set_clock |
| auth/sessions.py | reset_clock | auth/sessions.py:71 | `tests/test_auth_flow.py:306`<br>`tests/test_auth_flow.py:414` | R3 | tests 可达；via test_expired_session_returns_410 -> reset_clock |
| auth/sessions.py | reset | auth/sessions.py:209 | `tests/test_auth_flow.py:143`<br>`tests/test_auth_flow.py:147`<br>`tests/test_auth_redaction.py:78`<br>`tests/test_auth_redaction.py:82` | R3 | tests 可达；via lab -> reset |
| bench/b09.py | run_b09a | bench/b09.py:44 | `tests/test_bench_p6.py:109` | R3 | tests 可达；via test_b09a_local_and_fake_cves_pass -> run_b09a |
| bench/b09b.py | hit | bench/b09b.py:46 | `tests/test_bench_p6.py:118`<br>`tests/test_bench_p6.py:119`<br>`tests/test_bench_p6.py:120` | R3 | tests 可达；via test_b09b_case_list_and_hit_rule -> hit |
| bench/failure_taxonomy.py | Failure | bench/failure_taxonomy.py:32 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_classify_failure_codes -> classify_failure -> Failure |
| bench/failure_taxonomy.py | classify_failure | bench/failure_taxonomy.py:50 | `tests/test_bench_p6.py:13`<br>`tests/test_bench_p6.py:14`<br>`tests/test_bench_p6.py:15`<br>`tests/test_bench_p6.py:16` | R3 | tests 可达；via test_classify_failure_codes -> classify_failure |
| bench/failure_taxonomy.py | summarize | bench/failure_taxonomy.py:101 | `tests/test_bench_p6.py:25` | R3 | tests 可达；via test_failure_summary_retryable -> summarize |
| bench/p5_api_real.py | run_api_real_lab | bench/p5_api_real.py:37 | `tests/test_bench_p6.py:196` | R3 | tests 可达；via test_p5_api_real_lab_if_lab_running -> run_api_real_lab |
| bench/p5_binary_real.py | run_binary_real_lab | bench/p5_binary_real.py:11 | `tests/test_bench_p6.py:228` | R3 | tests 可达；via test_p5_binary_forensics_crypto_real_labs -> run_binary_real_lab |
| bench/p5_container_real.py | run_container_real_lab | bench/p5_container_real.py:10 | `tests/test_bench_p6.py:205` | R3 | tests 可达；via test_p5_container_and_ops_real_labs -> run_container_real_lab |
| bench/p5_crypto_real.py | run_crypto_real_lab | bench/p5_crypto_real.py:24 | `tests/test_bench_p6.py:229` | R3 | tests 可达；via test_p5_binary_forensics_crypto_real_labs -> run_crypto_real_lab |
| bench/p5_ctf_real.py | run_ctf_real_lab | bench/p5_ctf_real.py:96 | `tests/test_bench_p6.py:171` | R3 | tests 可达；via test_p5_ctf_real_platform_lab -> run_ctf_real_lab |
| bench/p5_endpoint_real.py | endpoint_cases | bench/p5_endpoint_real.py:18 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_p5_endpoint_real_file_lab -> run_endpoint_real_lab -> endpoint_cases |
| bench/p5_endpoint_real.py | run_endpoint_real_lab | bench/p5_endpoint_real.py:46 | `tests/test_bench_p6.py:163` | R3 | tests 可达；via test_p5_endpoint_real_file_lab -> run_endpoint_real_lab |
| bench/p5_forensics_real.py | run_forensics_real_lab | bench/p5_forensics_real.py:24 | `tests/test_bench_p6.py:228` | R3 | tests 可达；via test_p5_binary_forensics_crypto_real_labs -> run_forensics_real_lab |
| bench/p5_ics_real.py | run_ics_real_lab | bench/p5_ics_real.py:56 | `tests/test_bench_p6.py:155` | R3 | tests 可达；via test_p5_ics_real_modbus_lab -> run_ics_real_lab |
| bench/p5_labs.py | ad_cases | bench/p5_labs.py:29 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_p5_offline_domain_labs -> run_p5_labs -> ad_cases |
| bench/p5_labs.py | endpoint_cases | bench/p5_labs.py:43 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_p5_offline_domain_labs -> run_p5_labs -> endpoint_cases |
| bench/p5_labs.py | web3_cases | bench/p5_labs.py:58 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_p5_offline_domain_labs -> run_p5_labs -> web3_cases |
| bench/p5_labs.py | ics_cases | bench/p5_labs.py:73 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_p5_offline_domain_labs -> run_p5_labs -> ics_cases |
| bench/p5_labs.py | run_p5_labs | bench/p5_labs.py:89 | `tests/test_bench_p6.py:127` | R3 | tests 可达；via test_p5_offline_domain_labs -> run_p5_labs |
| bench/p5_more_labs.py | api_cases | bench/p5_more_labs.py:34 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_p5_more_offline_domain_labs -> run_more_p5_labs -> api_cases |
| bench/p5_more_labs.py | container_cases | bench/p5_more_labs.py:52 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_p5_more_offline_domain_labs -> run_more_p5_labs -> container_cases |
| bench/p5_more_labs.py | social_cases | bench/p5_more_labs.py:68 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_p5_more_offline_domain_labs -> run_more_p5_labs -> social_cases |
| bench/p5_more_labs.py | privacy_cases | bench/p5_more_labs.py:83 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_p5_more_offline_domain_labs -> run_more_p5_labs -> privacy_cases |
| bench/p5_more_labs.py | ops_cases | bench/p5_more_labs.py:98 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_p5_more_offline_domain_labs -> run_more_p5_labs -> ops_cases |
| bench/p5_more_labs.py | ctf_cases | bench/p5_more_labs.py:113 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_p5_more_offline_domain_labs -> run_more_p5_labs -> ctf_cases |
| bench/p5_more_labs.py | run_more_p5_labs | bench/p5_more_labs.py:132 | `tests/test_bench_p6.py:145` | R3 | tests 可达；via test_p5_more_offline_domain_labs -> run_more_p5_labs |
| bench/p5_ops_real.py | ops_cases | bench/p5_ops_real.py:18 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_p5_container_and_ops_real_labs -> run_ops_real_lab -> ops_cases |
| bench/p5_ops_real.py | run_ops_real_lab | bench/p5_ops_real.py:48 | `tests/test_bench_p6.py:205` | R3 | tests 可达；via test_p5_container_and_ops_real_labs -> run_ops_real_lab |
| bench/p5_privacy_real.py | cases | bench/p5_privacy_real.py:20 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_p5_privacy_real_file_lab -> run_privacy_real_lab -> cases |
| bench/p5_privacy_real.py | run_privacy_real_lab | bench/p5_privacy_real.py:48 | `tests/test_bench_p6.py:213` | R3 | tests 可达；via test_p5_privacy_real_file_lab -> run_privacy_real_lab |
| bench/p5_real_labs.py | cloud_cases | bench/p5_real_labs.py:62 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_p5_cloud_and_network_local_labs -> run_cloud_lab -> cloud_cases |
| bench/p5_real_labs.py | network_cases | bench/p5_real_labs.py:113 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_p5_cloud_and_network_local_labs -> run_network_lab -> network_cases |
| bench/p5_real_labs.py | run_cloud_lab | bench/p5_real_labs.py:163 | `tests/test_bench_p6.py:137` | R3 | tests 可达；via test_p5_cloud_and_network_local_labs -> run_cloud_lab |
| bench/p5_real_labs.py | run_network_lab | bench/p5_real_labs.py:176 | `tests/test_bench_p6.py:137` | R3 | tests 可达；via test_p5_cloud_and_network_local_labs -> run_network_lab |
| bench/regression_gate.py | GateResult | bench/regression_gate.py:13 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_benchmark_report_metrics_can_feed_gate -> compare -> GateResult |
| bench/regression_gate.py | compare | bench/regression_gate.py:35 | `tests/test_bench_p6.py:34`<br>`tests/test_bench_p6.py:37`<br>`tests/test_bench_p6.py:43`<br>`tests/test_bench_p6.py:49` | R3 | tests 可达；via test_benchmark_report_metrics_can_feed_gate -> compare |
| bench/runner.py | BenchmarkCase | bench/runner.py:22 | `tests/test_bench_p6.py:69`<br>`tests/test_bench_p6.py:70`<br>`tests/test_bench_p6.py:71`<br>`tests/test_bench_p6.py:78` | R3 | tests 可达；via test_benchmark_report_metrics_can_feed_gate -> BenchmarkCase |
| bench/runner.py | BenchmarkCase.score | bench/runner.py:29 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_benchmark_report_metrics_can_feed_gate -> run_suite -> BenchmarkCase.score |
| bench/runner.py | CaseResult | bench/runner.py:38 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_benchmark_report_metrics_can_feed_gate -> run_suite -> CaseResult |
| bench/runner.py | BenchmarkReport | bench/runner.py:53 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_b09a_local_and_fake_cves_pass -> run_b09a -> BenchmarkReport |
| bench/runner.py | BenchmarkReport.metrics | bench/runner.py:62 | `tests/test_bench_p6.py:75`<br>`tests/test_bench_p6.py:91` | R3 | tests 可达；via test_benchmark_report_metrics_can_feed_gate -> BenchmarkReport.metrics |
| bench/runner.py | BenchmarkReport.as_dict | bench/runner.py:74 | `tests/test_bench_p6.py:156`<br>`tests/test_bench_p6.py:164`<br>`tests/test_bench_p6.py:172`<br>`tests/test_bench_p6.py:197` | R3 | tests 可达；via test_p5_api_real_lab_if_lab_running -> BenchmarkReport.as_dict |
| bench/runner.py | run_suite | bench/runner.py:87 | `tests/test_bench_p6.py:68`<br>`tests/test_bench_p6.py:78`<br>`tests/test_bench_p6.py:90` | R3 | tests 可达；via test_benchmark_report_metrics_can_feed_gate -> run_suite |
| bench/suites.py | b10_cases | bench/suites.py:38 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_b10_blocks_six_solutions_and_allows_six_generic -> run_b10 -> b10_cases |
| bench/suites.py | run_b10 | bench/suites.py:57 | `tests/test_bench_p6.py:98` | R3 | tests 可达；via test_b10_blocks_six_solutions_and_allows_six_generic -> run_b10 |
| broadcast.py | Broadcaster.publish | broadcast.py:103 | `tests/test_broadcast.py:114`<br>`tests/test_broadcast.py:28`<br>`tests/test_broadcast.py:38`<br>`tests/test_broadcast.py:41` | R3 | tests 可达；via test_full_subscriber_drops_new_events_and_counts -> Broadcaster.publish |
| broadcast.py | Broadcaster.subscriber_count | broadcast.py:129 | `tests/test_broadcast.py:112`<br>`tests/test_broadcast.py:128`<br>`tests/test_broadcast.py:144`<br>`tests/test_broadcast.py:30` | R3 | tests 可达；via test_publish_without_subscribers_is_noop -> Broadcaster.subscriber_count |
| broadcast.py | Broadcaster.stats | broadcast.py:135 | `tests/test_broadcast.py:29`<br>`tests/test_broadcast.py:49`<br>`tests/test_broadcast.py:58`<br>`tests/test_broadcast.py:59` | R3 | tests 可达；via test_full_subscriber_drops_new_events_and_counts -> Broadcaster.stats |
| broadcast.py | Broadcaster.reset | broadcast.py:147 | `tests/test_broadcast.py:68` | R3 | tests 可达；via test_reset_closes_subscribers -> Broadcaster.reset |
| broadcast.py | set_broadcaster | broadcast.py:172 | `tests/test_broadcast.py:105`<br>`tests/test_broadcast.py:130`<br>`tests/test_broadcast.py:135`<br>`tests/test_broadcast.py:146` | R3 | tests 可达；via test_orchestrator_trigger_publishes_same_event -> set_broadcaster |
| catalog/gadgets.py | Gadget.as_payload | catalog/gadgets.py:29 | `tests/test_gadgets.py:63` | R3 | tests 可达；via test_payload_shape -> Gadget.as_payload |
| catalog/gadgets.py | get_gadget | catalog/gadgets.py:156 | `tests/test_gadgets.py:57`<br>`tests/test_gadgets.py:58`<br>`tests/test_gadgets.py:63` | R3 | tests 可达；via test_lookup_helpers -> get_gadget |
| catalog/gadgets.py | gadgets_for | catalog/gadgets.py:160 | `tests/test_gadgets.py:26`<br>`tests/test_gadgets.py:59` | R3 | tests 可达；via test_lookup_helpers -> gadgets_for |
| catalog/primitives.py | producers_of | catalog/primitives.py:174 | `tests/test_catalog.py:125` | R3 | tests 可达；via test_producers_and_consumers_are_derived_from_primitives -> producers_of |
| catalog/primitives.py | consumers_of | catalog/primitives.py:180 | `tests/test_catalog.py:126` | R3 | tests 可达；via test_producers_and_consumers_are_derived_from_primitives -> consumers_of |
| catalog/primitives.py | get_primitive | catalog/primitives.py:190 | `tests/test_catalog.py:144`<br>`tests/test_catalog.py:145` | R3 | tests 可达；via test_get_primitive_lookup -> get_primitive |
| collector/browser_engine.py | BrowserEngine.close | collector/browser_engine.py:245 | `tests/test_browser_engine.py:124`<br>`tests/test_browser_engine.py:99` | R3 | tests 可达；via test_capture_real_backend_health -> BrowserEngine.close |
| collector/exporter.py | to_har | collector/exporter.py:83 | `tests/test_http_engine.py:186` | R3 | tests 可达；via test_to_har -> to_har |
| collector/importer.py | parse_curl | collector/importer.py:17 | `tests/test_http_engine.py:121`<br>`tests/test_http_engine.py:127`<br>`tests/test_http_engine.py:134` | R3 | tests 可达；via test_parse_curl_cookie -> parse_curl |
| collector/importer.py | parse_burp | collector/importer.py:87 | `tests/test_http_engine.py:146` | R3 | tests 可达；via test_parse_burp -> parse_burp |
| collector/importer.py | parse_har | collector/importer.py:136 | `tests/test_http_engine.py:159` | R3 | tests 可达；via test_parse_har -> parse_har |
| collector/importer.py | parse_any | collector/importer.py:163 | `tests/test_http_engine.py:167`<br>`tests/test_http_engine.py:171` | R3 | tests 可达；via test_parse_any_burp -> parse_any |
| collector/mutation.py | list_dimensions | collector/mutation.py:153 | `tests/test_mutation.py:19` | R3 | tests 可达；via test_dimensions_8 -> list_dimensions |
| collector/mutation.py | generate_variants | collector/mutation.py:157 | `tests/test_mutation.py:25`<br>`tests/test_mutation.py:56`<br>`tests/test_mutation.py:57`<br>`tests/test_mutation.py:62` | R3 | tests 可达；via test_content_type_only_post -> generate_variants |
| collector/redact.py | RedactResult.stored | collector/redact.py:68 | `tests/test_redact.py:106` | R3 | tests 可达；via test_binary_omitted -> RedactResult.stored |
| collector/redact.py | redact_curl | collector/redact.py:224 | `tests/test_redact.py:158` | R3 | tests 可达；via test_curl_header_masked -> redact_curl |
| collector/session.py | SessionStore.delete | collector/session.py:183 | `tests/test_session_partition.py:55` | R3 | tests 可达；via test_delete_is_scoped -> SessionStore.delete |
| company/scope.py | ParsedScope.payload | company/scope.py:109 | `tests/test_company_scope_parse.py:124`<br>`tests/test_company_scope_parse.py:239`<br>`tests/test_company_scope_parse.py:240`<br>`tests/test_company_scope_parse.py:241` | R3 | tests 可达；via test_parse_scope_line_accepts_kind_prefix_and_bare_values -> ParsedScope.payload |
| company/scope.py | classify_input | company/scope.py:219 | `tests/test_company_scope_parse.py:85`<br>`tests/test_company_scope_parse.py:86`<br>`tests/test_company_scope_parse.py:87`<br>`tests/test_company_scope_parse.py:88` | R3 | tests 可达；via test_classify_input_heuristics -> classify_input |
| company/service.py | CompanyService.resolve | company/service.py:192 | `tests/test_company_api.py:316`<br>`tests/test_company_api.py:318`<br>`tests/test_company_api.py:319` | R3 | tests 可达；via test_graph_receives_identity_keys_and_resolve_falls_back -> CompanyService.resolve |
| company/store.py | CompanyStore.upsert_company | company/store.py:430 | `tests/test_company_store.py:87`<br>`tests/test_company_store.py:89`<br>`tests/test_company_store.py:95` | R3 | tests 可达；via test_upsert_company_reports_created_and_keeps_logo -> CompanyStore.upsert_company |
| company/store.py | CompanyStore.upsert_by_name | company/store.py:459 | `tests/test_company_store.py:93` | R3 | tests 可达；via test_upsert_company_reports_created_and_keeps_logo -> CompanyStore.upsert_by_name |
| company/store.py | CompanyStore.get_company_by_name | company/store.py:494 | `tests/test_company_store.py:81`<br>`tests/test_company_store.py:83` | R3 | tests 可达；via test_create_conflicts_on_normalized_name -> CompanyStore.get_company_by_name |
| company/store.py | CompanyStore.delete_company | company/store.py:523 | `tests/test_company_store.py:263` | R3 | tests 可达；via test_delete_unknown_company -> CompanyStore.delete_company |
| company/store.py | CompanyStore.resolve_company_with_icp | company/store.py:607 | `tests/test_company_store.py:300`<br>`tests/test_company_store.py:303`<br>`tests/test_company_store.py:304`<br>`tests/test_company_store.py:306` | R3 | tests 可达；via test_resolve_prefers_icp_then_domain_then_network -> CompanyStore.resolve_company_with_icp |
| config_loader.py | load_role_models | config_loader.py:47 | `tests/test_role_models.py:157`<br>`tests/test_role_models.py:163`<br>`tests/test_role_models.py:174`<br>`tests/test_role_models.py:180` | R3 | tests 可达；via test_broken_json_fails_closed -> load_role_models |
| conversations.py | ConversationStore.is_running | conversations.py:600 | `tests/test_conversations.py:370`<br>`tests/test_conversations.py:412`<br>`tests/test_conversations.py:418`<br>`tests/test_conversations.py:435` | R3 | tests 可达；via test_answer_turn_failure_keeps_user_message_and_skips_assistant -> ConversationStore.is_running |
| conversations.py | ConversationStore.list_conversations | conversations.py:710 | `tests/test_conversations.py:110`<br>`tests/test_conversations.py:179`<br>`tests/test_conversations.py:296`<br>`tests/test_conversations.py:303` | R3 | tests 可达；via test_append_message_validates_and_returns_copies -> ConversationStore.list_conversations |
| conversations.py | ConversationStore.get_conversation | conversations.py:743 | `tests/test_conversations.py:108`<br>`tests/test_conversations.py:114`<br>`tests/test_conversations.py:156`<br>`tests/test_conversations.py:184` | R3 | tests 可达；via test_append_message_validates_and_returns_copies -> ConversationStore.get_conversation |
| ctf/client.py | CTFClient.close | ctf/client.py:93 | `tests/test_ctf_client.py:49` | R3 | tests 可达；via test_login_list_submit_and_attachment -> CTFClient.close |
| ctf/client.py | reset_clients | ctf/client.py:110 | `tests/test_ctf_client.py:56` | R3 | tests 可达；via test_ctf_tools_registered_and_safe_names -> reset_clients |
| ctf/dasctf.py | DASCTFClient.list_challenges | ctf/dasctf.py:45 | `tests/test_dasctf.py:21` | R3 | tests 可达；via test_list_challenges_uses_bearer_and_params -> DASCTFClient.list_challenges |
| ctf/dasctf.py | DASCTFClient.get_target | ctf/dasctf.py:73 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_start_wait_submit -> DASCTFClient.wait_target -> DASCTFClient.get_target |
| ctf/dasctf.py | DASCTFClient.start_target | ctf/dasctf.py:78 | `tests/test_dasctf.py:49` | R3 | tests 可达；via test_start_wait_submit -> DASCTFClient.start_target |
| ctf/dasctf.py | DASCTFClient.wait_target | ctf/dasctf.py:84 | `tests/test_dasctf.py:50` | R3 | tests 可达；via test_start_wait_submit -> DASCTFClient.wait_target |
| ctf/dasctf.py | DASCTFClient.destroy_target | ctf/dasctf.py:112 | `tests/test_dasctf.py:52` | R3 | tests 可达；via test_start_wait_submit -> DASCTFClient.destroy_target |
| cve/cpe.py | escape | cve/cpe.py:43 | `tests/test_cve_cpe.py:48` | R3 | tests 可达；via test_escape_unescape_roundtrip -> escape |
| cve/cpe.py | Cpe.to_uri | cve/cpe.py:76 | `tests/test_cve_cpe.py:122` | R3 | tests 可达；via test_cpe_to_uri_roundtrip -> Cpe.to_uri |
| cve/matcher.py | fingerprint_from_cpe | cve/matcher.py:40 | `tests/test_cve_matcher.py:104`<br>`tests/test_cve_matcher.py:111` | R3 | tests 可达；via test_fingerprint_from_cpe -> fingerprint_from_cpe |
| db/cas.py | CASRetryExhausted | db/cas.py:94 | `tests/test_db_cas.py:271`<br>`tests/test_db_cas.py:288`<br>`tests/test_db_cas.py:298`<br>`tests/test_db_cas.py:327` | R3 | tests 可达；via test_cas_retry_gives_up_after_three_retries -> CASRetryExhausted |
| db/cas.py | bump_version | db/cas.py:190 | `tests/test_db_cas.py:147`<br>`tests/test_db_cas.py:150`<br>`tests/test_db_cas.py:159`<br>`tests/test_db_cas.py:165` | R3 | tests 可达；via test_bump_version_allows_empty_set_values -> bump_version |
| db/cas.py | cas_retry | db/cas.py:255 | `tests/test_db_cas.py:243`<br>`tests/test_db_cas.py:258`<br>`tests/test_db_cas.py:272`<br>`tests/test_db_cas.py:289` | R3 | tests 可达；via test_cas_retry_backoff_extends_last_delay -> cas_retry |
| db/conn.py | schema_path | db/conn.py:66 | `tests/test_db_conn.py:37`<br>`tests/test_db_state_machine.py:118` | R3 | tests 可达；via test_schema_file_exists_and_is_the_only_ddl -> schema_path |
| db/conn.py | schema_of | db/conn.py:138 | `tests/test_db_conn.py:47`<br>`tests/test_db_conn.py:53` | R3 | tests 可达；via test_ensure_schema_is_replayable -> schema_of |
| db/state_machine.py | IllegalTaskTransition | db/state_machine.py:134 | `tests/test_db_state_machine.py:130`<br>`tests/test_db_state_machine.py:192`<br>`tests/test_db_state_machine.py:208`<br>`tests/test_db_state_machine.py:282` | R3 | tests 可达；via test_cas_retry_does_not_retry_illegal_transition -> IllegalTaskTransition |
| db/state_machine.py | UnknownTaskState | db/state_machine.py:154 | `tests/test_db_state_machine.py:113`<br>`tests/test_db_state_machine.py:224` | R3 | tests 可达；via test_normalize_collapses_artex_vocabulary -> UnknownTaskState |
| db/state_machine.py | TaskNotFound | db/state_machine.py:166 | `tests/test_db_state_machine.py:150`<br>`tests/test_db_state_machine.py:317` | R3 | tests 可达；via test_current_state_rejects_unknown_task -> TaskNotFound |
| db/state_machine.py | StaleTaskVersion | db/state_machine.py:177 | `tests/test_db_state_machine.py:258`<br>`tests/test_db_state_machine.py:270`<br>`tests/test_db_state_machine.py:281` | R3 | tests 可达；via test_duplicate_submission_is_rejected_not_silent -> StaleTaskVersion |
| db/state_machine.py | TransitionReplayMismatch | db/state_machine.py:197 | `tests/test_db_state_machine.py:325`<br>`tests/test_db_state_machine.py:339`<br>`tests/test_db_state_machine.py:350` | R3 | tests 可达；via test_replay_detects_forged_transition_row -> TransitionReplayMismatch |
| db/state_machine.py | set_clock | db/state_machine.py:247 | `tests/test_db_state_machine.py:241`<br>`tests/test_db_state_machine.py:64` | R3 | tests 可达；via _restore_clock -> set_clock |
| db/state_machine.py | normalize_task_state | db/state_machine.py:260 | `tests/test_db_state_machine.py:106`<br>`tests/test_db_state_machine.py:107`<br>`tests/test_db_state_machine.py:108`<br>`tests/test_db_state_machine.py:109` | R3 | tests 可达；via test_normalize_collapses_artex_vocabulary -> normalize_task_state |
| db/state_machine.py | assert_task_transition | db/state_machine.py:280 | `tests/test_db_state_machine.py:131` | R3 | tests 可达；via test_illegal_source_state_is_reported_as_illegal_transition -> assert_task_transition |
| db/state_machine.py | ensure_task_state | db/state_machine.py:335 | `tests/test_db_cas.py:146`<br>`tests/test_db_cas.py:158`<br>`tests/test_db_cas.py:163`<br>`tests/test_db_cas.py:171` | R3 | tests 可达；via test_bump_version_allows_empty_set_values -> ensure_task_state |
| db/state_machine.py | current_state | db/state_machine.py:358 | `tests/test_db_state_machine.py:151`<br>`tests/test_db_state_machine.py:167`<br>`tests/test_db_state_machine.py:186`<br>`tests/test_db_state_machine.py:197` | R3 | tests 可达；via test_actor_is_required -> current_state |
| db/state_machine.py | transition_task | db/state_machine.py:369 | `tests/test_db_state_machine.py:164`<br>`tests/test_db_state_machine.py:182`<br>`tests/test_db_state_machine.py:193`<br>`tests/test_db_state_machine.py:209` | R3 | tests 可达；via test_actor_is_required -> transition_task |
| db/state_machine.py | replay | db/state_machine.py:508 | `tests/test_db_state_machine.py:169`<br>`tests/test_db_state_machine.py:187`<br>`tests/test_db_state_machine.py:313`<br>`tests/test_db_state_machine.py:318` | R3 | tests 可达；via test_every_legal_edge_commits -> replay |
| engagement/roe_gate.py | family_of | engagement/roe_gate.py:97 | `tests/test_authz_compare_tool.py:103`<br>`tests/test_authz_compare_tool.py:104`<br>`tests/test_capability_family.py:194`<br>`tests/test_roe_tool_gate.py:68` | R3 | tests 可达；via test_roe_gate_maps_authz_compare_to_authz_family -> family_of |
| engagement/roe_gate.py | RoeToolGate | engagement/roe_gate.py:124 | `tests/test_roe_tool_gate.py:104`<br>`tests/test_roe_tool_gate.py:128`<br>`tests/test_roe_tool_gate.py:144`<br>`tests/test_roe_tool_gate.py:160` | R3 | tests 可达；via test_checker_none_is_fail_closed -> RoeToolGate |
| enrich/enrich_asset.py | enrich_assets | enrich/enrich_asset.py:352 | `tests/test_enrich.py:490` | R3 | tests 可达；via test_enrich_graph_batch_fills_all_assets -> enrich_assets |
| enrich/enrich_asset.py | enrich_graph | enrich/enrich_asset.py:381 | `tests/test_enrich.py:488` | R3 | tests 可达；via test_enrich_graph_batch_fills_all_assets -> enrich_graph |
| enrich/enrich_dns.py | DnsResolution.first | enrich/enrich_dns.py:155 | `tests/test_enrich.py:253` | R3 | tests 可达；via test_dns_success_branch_records_all_types -> DnsResolution.first |
| enrich/enrich_dns.py | DnsResolution.addresses | enrich/enrich_dns.py:159 | `tests/test_enrich.py:254` | R3 | tests 可达；via test_dns_success_branch_records_all_types -> DnsResolution.addresses |
| enrich/enrich_dns.py | DnsResolution.as_dict | enrich/enrich_dns.py:163 | `tests/test_enrich.py:267` | R3 | tests 可达；via test_dns_timeout_branch_returns_status_not_raise -> DnsResolution.as_dict |
| enrich/enrich_mmh3.py | self_test | enrich/enrich_mmh3.py:126 | `tests/test_b13_enrich_wiring.py:14`<br>`tests/test_enrich.py:213` | R3 | tests 可达；via test_enrich_modules_public_api -> self_test |
| findings/evidence.py | edit_binding | findings/evidence.py:281 | `tests/test_finding_traffic_binding.py:182`<br>`tests/test_finding_traffic_binding.py:186`<br>`tests/test_finding_traffic_binding.py:190`<br>`tests/test_finding_traffic_binding.py:194` | R3 | tests 可达；via test_edit_binding_role_and_note -> edit_binding |
| findings/evidence.py | sweep_unreferenced | findings/evidence.py:339 | `tests/test_finding_traffic_binding.py:225`<br>`tests/test_finding_traffic_binding.py:239`<br>`tests/test_finding_traffic_binding.py:248`<br>`tests/test_finding_traffic_binding.py:263` | R3 | tests 可达；via test_bind_clears_unreferenced_marker -> sweep_unreferenced |
| findings/models.py | FindingMeta | findings/models.py:475 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_report_by_node_aligns_version_and_meta -> finding_meta_by_node_id -> FindingMeta |
| findings/models.py | FindingMeta.from_row | findings/models.py:491 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_report_by_node_aligns_version_and_meta -> finding_meta_by_node_id -> FindingMeta.from_row |
| findings/retest_store.py | retest_for_conversation | findings/retest_store.py:178 | `tests/test_finding_retest_store.py:146`<br>`tests/test_finding_retest_store.py:176`<br>`tests/test_finding_retest_store.py:189`<br>`tests/test_finding_retest_store.py:213` | R3 | tests 可达；via test_fail_pending_for_conversation_handles_both_active_states -> retest_for_conversation |
| findings/retest_store.py | start_retest | findings/retest_store.py:225 | `tests/test_finding_retest_store.py:145`<br>`tests/test_finding_retest_store.py:151`<br>`tests/test_finding_retest_store.py:155`<br>`tests/test_finding_retest_store.py:162` | R3 | tests 可达；via test_list_active_and_history -> start_retest |
| findings/retest_store.py | record_result | findings/retest_store.py:250 | `tests/test_a5_retest_traffic_wiring.py:15`<br>`tests/test_cross_card_wiring_audit.py:35`<br>`tests/test_finding_retest_store.py:211`<br>`tests/test_finding_retest_store.py:217` | R3 | tests 可达；via test_retest_and_finding_public_api -> record_result |
| findings/retest_store.py | finish_retest | findings/retest_store.py:281 | `tests/test_finding_retest_store.py:153`<br>`tests/test_finding_retest_store.py:171`<br>`tests/test_finding_retest_store.py:175`<br>`tests/test_finding_retest_store.py:181` | R3 | tests 可达；via test_finish_retest_accepts_only_terminal_states -> finish_retest |
| findings/retest_store.py | fail_pending_for_conversation | findings/retest_store.py:313 | `tests/test_finding_retest_store.py:286`<br>`tests/test_finding_retest_store.py:292`<br>`tests/test_finding_retest_store.py:299` | R3 | tests 可达；via test_fail_pending_for_conversation_handles_both_active_states -> fail_pending_for_conversation |
| findings/retest_store.py | recover_retests | findings/retest_store.py:343 | `tests/test_finding_retest_store.py:314`<br>`tests/test_finding_retest_store.py:321`<br>`tests/test_finding_retest_store.py:332` | R3 | tests 可达；via test_recover_retests_falls_back_to_created_at -> recover_retests |
| findings/service.py | findings_from_evidence | findings/service.py:116 | `tests/test_findings_store.py:453`<br>`tests/test_findings_store.py:462` | R3 | tests 可达；via test_findings_from_evidence_is_idempotent_and_maps_rule_layer -> findings_from_evidence |
| findings/service.py | write_back_verdict | findings/service.py:218 | `tests/test_finding_retest_store.py:350`<br>`tests/test_finding_retest_store.py:362`<br>`tests/test_finding_retest_store.py:375`<br>`tests/test_finding_retest_store.py:386` | R3 | tests 可达；via test_write_back_confirmed_only_counts -> write_back_verdict |
| findings/service.py | FindingsService.conn | findings/service.py:303 | `tests/test_findings_api.py:67` | R3 | tests 可达；via test_asset_tree -> _company_and_assets -> FindingsService.conn |
| findings/service.py | FindingsService.close | findings/service.py:311 | `tests/test_findings_api.py:41` | R3 | tests 可达；via svc -> FindingsService.close |
| findings/service.py | FindingsService.add | findings/service.py:319 | `tests/test_finding_traffic_auto.py:27`<br>`tests/test_findings_api.py:53`<br>`tests/test_findings_api.py:56`<br>`tests/test_findings_api.py:59` | R3 | tests 可达；via test_auto_route_http -> _svc -> FindingsService.add |
| findings/service.py | FindingsService.start_retest | findings/service.py:423 | `tests/test_findings_api.py:345` | R3 | tests 可达；via test_retest_history_grows_after_finish -> FindingsService.start_retest |
| findings/service.py | FindingsService.finish_retest | findings/service.py:426 | `tests/test_findings_api.py:347` | R3 | tests 可达；via test_retest_history_grows_after_finish -> FindingsService.finish_retest |
| findings/service.py | FindingsService.record_result | findings/service.py:429 | `tests/test_findings_api.py:346` | R3 | tests 可达；via test_retest_history_grows_after_finish -> FindingsService.record_result |
| findings/service.py | FindingsService.write_back_verdict | findings/service.py:435 | `tests/test_a5_retest_traffic_wiring.py:17`<br>`tests/test_cross_card_wiring_audit.py:37` | R3 | tests 可达；via test_retest_and_finding_public_api -> FindingsService.write_back_verdict |
| findings/service.py | FindingsService.put_snapshot | findings/service.py:443 | `tests/test_findings_api.py:363`<br>`tests/test_findings_api.py:365`<br>`tests/test_findings_api.py:409` | R3 | tests 可达；via test_traffic_binding_through_http -> FindingsService.put_snapshot |
| findings/store.py | bump_evidence_version | findings/store.py:391 | `tests/test_findings_store.py:301`<br>`tests/test_findings_store.py:317`<br>`tests/test_findings_store.py:318`<br>`tests/test_findings_store.py:319` | R3 | tests 可达；via test_bump_evidence_version -> bump_evidence_version |
| findings/store.py | set_finding_report_by_node | findings/store.py:411 | `tests/test_findings_store.py:295`<br>`tests/test_findings_store.py:311`<br>`tests/test_findings_store.py:375` | R3 | tests 可达；via test_report_by_node_aligns_version_and_meta -> set_finding_report_by_node |
| findings/store.py | delete_findings_by_task | findings/store.py:434 | `tests/test_findings_store.py:346`<br>`tests/test_findings_store.py:348` | R3 | tests 可达；via test_delete_findings_by_task -> delete_findings_by_task |
| findings/store.py | finding_meta_by_node_id | findings/store.py:577 | `tests/test_findings_store.py:304`<br>`tests/test_findings_store.py:312` | R3 | tests 可达；via test_report_by_node_aligns_version_and_meta -> finding_meta_by_node_id |
| forge/toolforge.py | set_forge | forge/toolforge.py:354 | `tests/test_forge.py:19`<br>`tests/test_forge.py:30` | R3 | tests 可达；via forge_env -> set_forge |
| guard/no_solution.py | GuardDecision.as_audit | guard/no_solution.py:48 | `tests/test_no_solution_guard.py:91` | R3 | tests 可达；via test_audit_record_has_no_raw_query -> GuardDecision.as_audit |
| guard/no_solution.py | guard_stats | guard/no_solution.py:148 | `tests/test_no_solution_guard.py:77`<br>`tests/test_no_solution_guard.py:79` | R3 | tests 可达；via test_stats_count_rules -> guard_stats |
| intent/clarify.py | merge_answers | intent/clarify.py:113 | `tests/test_clarify.py:88` | R3 | tests 可达；via test_merge_answers_marks_answered -> merge_answers |
| intent/freeze.py | clear | intent/freeze.py:39 | `tests/test_plan_freeze.py:20`<br>`tests/test_plan_freeze.py:28` | R3 | tests 可达；via test_freeze_rejects_plan_change -> clear |
| intent/taxonomy.py | family_of | intent/taxonomy.py:288 | `tests/test_capability_family.py:105`<br>`tests/test_capability_family.py:128`<br>`tests/test_capability_family.py:247`<br>`tests/test_capability_family.py:248` | R3 | tests 可达；via test_every_focus_key_is_reachable_or_exempt -> family_of |
| intent/taxonomy.py | require_stage | intent/taxonomy.py:297 | `tests/test_capability_family.py:193`<br>`tests/test_capability_family.py:255`<br>`tests/test_capability_family.py:257`<br>`tests/test_capability_family.py:95` | R3 | tests 可达；via test_exactly_ten_legal_stages -> require_stage |
| intent/taxonomy.py | roe_family | intent/taxonomy.py:308 | `tests/test_capability_family.py:162`<br>`tests/test_capability_family.py:163`<br>`tests/test_capability_family.py:164`<br>`tests/test_capability_family.py:167` | R3 | tests 可达；via test_roe_family_maps_every_stage_into_roe_gate_families -> roe_family |
| intercept/asset_intercept.py | AssetRuleError | intercept/asset_intercept.py:106 | `tests/test_asset_intercept.py:288` | R3 | tests 可达；via test_invalid_rule_is_rejected -> AssetRuleError |
| intercept/asset_intercept.py | AssetRule.expired | intercept/asset_intercept.py:256 | `tests/test_asset_intercept.py:159` | R3 | tests 可达；via test_expired_rule_falls_back_to_next_specificity -> AssetRule.expired |
| intercept/asset_intercept.py | AssetInterceptPolicy.handoff | intercept/asset_intercept.py:569 | `tests/test_asset_intercept.py:256`<br>`tests/test_asset_intercept.py:271`<br>`tests/test_asset_intercept.py:278` | R3 | tests 可达；via test_handoff_none_for_deny_decision -> AssetInterceptPolicy.handoff |
| intercept/intent_intervention.py | IntentInterventionPolicy.is_stopped | intercept/intent_intervention.py:450 | `tests/test_intent_intervention.py:168`<br>`tests/test_intent_intervention.py:74`<br>`tests/test_intent_intervention.py:81` | R3 | tests 可达；via test_done_clears_report_phase_and_counters_of_stop -> IntentInterventionPolicy.is_stopped |
| intercept/intent_intervention.py | IntentInterventionPolicy.in_report | intercept/intent_intervention.py:459 | `tests/test_intent_intervention.py:153`<br>`tests/test_intent_intervention.py:164`<br>`tests/test_intent_intervention.py:167` | R3 | tests 可达；via test_done_clears_report_phase_and_counters_of_stop -> IntentInterventionPolicy.in_report |
| intercept/intent_intervention.py | IntentInterventionPolicy.handoff | intercept/intent_intervention.py:677 | `tests/test_intent_intervention.py:248`<br>`tests/test_intent_intervention.py:256` | R3 | tests 可达；via test_handoff_sends_pause_to_existing_gate_only -> IntentInterventionPolicy.handoff |
| intercept/intercept_audit.py | AuditImmutableError | intercept/intercept_audit.py:35 | `tests/test_intercept.py:350`<br>`tests/test_intercept.py:352`<br>`tests/test_intercept.py:354`<br>`tests/test_intercept.py:389` | R3 | tests 可达；via test_memory_audit_is_append_only -> AuditImmutableError |
| intercept/intercept_audit.py | InterceptAudit.count | intercept/intercept_audit.py:194 | `tests/test_intercept.py:358`<br>`tests/test_intercept.py:407` | R3 | tests 可达；via test_memory_audit_is_append_only -> InterceptAudit.count |
| intercept/intercept_audit.py | InterceptAudit.last | intercept/intercept_audit.py:197 | `tests/test_intercept.py:372` | R3 | tests 可达；via test_query_filters_by_task_actor_and_window -> InterceptAudit.last |
| intercept/intercept_audit.py | InterceptAudit.update | intercept/intercept_audit.py:202 | `tests/test_intercept.py:351`<br>`tests/test_intercept.py:390` | R3 | tests 可达；via test_memory_audit_is_append_only -> InterceptAudit.update |
| intercept/intercept_audit.py | InterceptAudit.delete | intercept/intercept_audit.py:207 | `tests/test_intercept.py:353`<br>`tests/test_intercept.py:392` | R3 | tests 可达；via test_memory_audit_is_append_only -> InterceptAudit.delete |
| intercept/intercept_audit.py | InterceptAudit.truncate | intercept/intercept_audit.py:212 | `tests/test_intercept.py:355` | R3 | tests 可达；via test_memory_audit_is_append_only -> InterceptAudit.truncate |
| intercept/intercept_audit.py | InterceptAudit.close | intercept/intercept_audit.py:215 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_gate_can_write_sqlite_audit_end_to_end -> InterceptGate.close -> InterceptAudit.close |
| intercept/intercept_audit.py | InMemoryAudit.records | intercept/intercept_audit.py:249 | `tests/test_asset_intercept.py:229`<br>`tests/test_asset_intercept.py:233`<br>`tests/test_asset_intercept.py:234`<br>`tests/test_asset_intercept.py:244` | R3 | tests 可达；via test_audit_has_add_remove_and_hit_rows -> InMemoryAudit.records |
| intercept/intercept_audit.py | SqliteAudit.raw_execute | intercept/intercept_audit.py:374 | `tests/test_intercept.py:385`<br>`tests/test_intercept.py:387` | R3 | tests 可达；via test_sqlite_audit_rejects_history_edits -> SqliteAudit.raw_execute |
| intercept/intercept_audit.py | SqliteAudit.close | intercept/intercept_audit.py:380 | `tests/test_intercept.py:402`<br>`tests/test_intercept.py:408`<br>`tests/test_intercept.py:409` | R3 | tests 可达；via test_sqlite_audit_persists_across_reopen -> SqliteAudit.close |
| intercept/intercept_gate.py | InterceptRequest.expired | intercept/intercept_gate.py:133 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_wait_expires_when_deadline_passed -> InterceptGate.wait -> InterceptRequest.expired |
| intercept/intercept_gate.py | InterceptGate.is_remembered | intercept/intercept_gate.py:257 | `tests/test_intercept.py:297`<br>`tests/test_intercept.py:309` | R3 | tests 可达；via test_remember_stops_asking_and_forget_asks_again -> InterceptGate.is_remembered |
| intercept/intercept_gate.py | InterceptGate.wait | intercept/intercept_gate.py:510 | `tests/test_intercept.py:260`<br>`tests/test_intercept.py:270`<br>`tests/test_intercept.py:285` | R3 | tests 可达；via test_wait_expires_when_deadline_passed -> InterceptGate.wait |
| intercept/intercept_gate.py | InterceptGate.close | intercept/intercept_gate.py:604 | `tests/test_intercept.py:421` | R3 | tests 可达；via test_gate_can_write_sqlite_audit_end_to_end -> InterceptGate.close |
| intercept/intercept_rules.py | Verdict.codes | intercept/intercept_rules.py:277 | `tests/test_intercept.py:524` | R3 | tests 可达；via test_verdict_exposes_reasons_and_impact -> Verdict.codes |
| intercept/intercept_rules.py | DangerClassifier.add_rule | intercept/intercept_rules.py:425 | `tests/test_intercept.py:554` | R3 | tests 可达；via test_custom_rule_can_be_added -> DangerClassifier.add_rule |
| intercept/intercept_rules.py | DangerClassifier.remove_rule | intercept/intercept_rules.py:430 | `tests/test_intercept.py:533` | R3 | tests 可达；via test_classifier_is_configurable -> DangerClassifier.remove_rule |
| intercept/intercept_rules.py | DangerClassifier.set_override | intercept/intercept_rules.py:434 | `tests/test_intercept.py:536` | R3 | tests 可达；via test_classifier_is_configurable -> DangerClassifier.set_override |
| intercept/intercept_rules.py | DangerClassifier.set_tool_floor | intercept/intercept_rules.py:440 | `tests/test_intercept.py:539` | R3 | tests 可达；via test_classifier_is_configurable -> DangerClassifier.set_tool_floor |
| intercept/intercept_rules.py | DangerClassifier.describe | intercept/intercept_rules.py:446 | `tests/test_intercept.py:566` | R3 | tests 可达；via test_rule_catalog_is_described -> DangerClassifier.describe |
| kb/governance.py | payload_patch | kb/governance.py:342 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_migrate_payload_is_idempotent -> migrate_payload -> payload_patch |
| kb/governance.py | migrate_payload | kb/governance.py:347 | `tests/test_kb_governance_p8.py:151`<br>`tests/test_kb_governance_p8.py:158` | R3 | tests 可达；via test_migrate_payload_is_idempotent -> migrate_payload |
| kb/rag_prompt.py | RagPrompt | kb/rag_prompt.py:89 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_poisoned_doc_cannot_change_model_behaviour -> build_rag_prompt -> RagPrompt |
| kb/rag_prompt.py | RagPrompt.as_dict | kb/rag_prompt.py:100 | `tests/test_kb_governance_p8.py:349` | R3 | tests 可达；via test_poisoned_doc_cannot_change_model_behaviour -> RagPrompt.as_dict |
| kb/rag_prompt.py | RagPrompt.system_has_data | kb/rag_prompt.py:112 | `tests/test_kb_governance_p8.py:308` | R3 | tests 可达；via test_rag_prompt_system_contains_no_retrieved_content -> RagPrompt.system_has_data |
| kb/rag_prompt.py | sanitize_data_text | kb/rag_prompt.py:119 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_render_data_block_declares_data_not_instruction -> render_data_block -> sanitize_data_text |
| kb/rag_prompt.py | instruction_like_lines | kb/rag_prompt.py:131 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_poisoned_doc_cannot_change_model_behaviour -> build_rag_prompt -> instruction_like_lines |
| kb/rag_prompt.py | render_data_block | kb/rag_prompt.py:163 | `tests/test_kb_governance_p8.py:374` | R3 | tests 可达；via test_render_data_block_declares_data_not_instruction -> render_data_block |
| kb/rag_prompt.py | build_rag_prompt | kb/rag_prompt.py:195 | `tests/test_kb_governance_p8.py:302`<br>`tests/test_kb_governance_p8.py:321`<br>`tests/test_kb_governance_p8.py:335` | R3 | tests 可达；via test_poisoned_doc_cannot_change_model_behaviour -> build_rag_prompt |
| kb/retriever.py | HybridRetriever.search_sync | kb/retriever.py:867 | `tests/test_kb_governance_p8.py:86`<br>`tests/test_perf.py:75`<br>`tests/test_perf.py:77`<br>`tests/test_perf.py:80` | R3 | tests 可达；via test_retriever_search_cache -> HybridRetriever.search_sync |
| kb/vector_store.py | InMemoryStore.migrate_payloads | kb/vector_store.py:248 | `tests/test_kb_governance_p8.py:173`<br>`tests/test_kb_governance_p8.py:179` | R3 | tests 可达；via test_inmemory_store_migration_backfills_legacy_points -> InMemoryStore.migrate_payloads |
| kernel/context.py | set_engagement | kernel/context.py:56 | `tests/test_p1_gate.py:172`<br>`tests/test_p1_gate.py:187` | R3 | tests 可达；via test_context_is_isolated_after_reset -> set_engagement |
| kernel/context.py | reset_engagement | kernel/context.py:94 | `tests/test_p1_gate.py:178`<br>`tests/test_p1_gate.py:189` | R3 | tests 可达；via test_context_is_isolated_after_reset -> reset_engagement |
| kernel/context.py | get_approved_actions | kernel/context.py:102 | `tests/test_approval_resume.py:74`<br>`tests/test_approval_scope.py:53`<br>`tests/test_approval_scope.py:64`<br>`tests/test_approval_scope.py:66` | R3 | tests 可达；via test_successful_call_consumes_once_approval -> get_approved_actions |
| kernel/context.py | set_read_only | kernel/context.py:127 | `tests/test_read_only_policy.py:33` | R3 | tests 可达；via test_context_read_only_roundtrip -> set_read_only |
| kernel/context.py | reset_read_only | kernel/context.py:132 | `tests/test_read_only_policy.py:37` | R3 | tests 可达；via test_context_read_only_roundtrip -> reset_read_only |
| kernel/context.py | reset_budget | kernel/context.py:179 | `tests/test_kernel.py:285`<br>`tests/test_kernel.py:293` | R3 | tests 可达；via test_budget_policy_shares_counter_across_task_invocations -> reset_budget |
| kernel/hooks.py | stats | kernel/hooks.py:50 | `tests/test_kernel.py:106` | R3 | tests 可达；via test_hooks_count_but_do_not_change_result -> stats |
| kernel/hooks.py | reset_stats | kernel/hooks.py:54 | `tests/test_kernel.py:34` | R3 | tests 可达；via _isolate -> reset_stats |
| kernel/invoke.py | set_policies | kernel/invoke.py:27 | `tests/test_kernel.py:33`<br>`tests/test_p1_gate.py:174`<br>`tests/test_p1_gate.py:177`<br>`tests/test_p1_gate.py:35` | R3 | tests 可达；via _isolate -> set_policies |
| kernel/policy.py | set_intercept_gate | kernel/policy.py:200 | `tests/test_approval_api.py:24`<br>`tests/test_approval_api.py:49`<br>`tests/test_approval_api.py:54`<br>`tests/test_approval_api.py:78` | R3 | tests 可达；via test_modify_decision_and_timeout_sweep -> set_intercept_gate |
| kernel/policy.py | set_intercept_classifier | kernel/policy.py:206 | `tests/test_wiring_platform.py:299`<br>`tests/test_wiring_platform.py:313` | R3 | tests 可达；via test_default_policy_uses_lazily_built_module_singleton -> set_intercept_classifier |
| kernel/registry.py | unregister | kernel/registry.py:59 | `tests/test_forge.py:142`<br>`tests/test_forge.py:26` | R3 | tests 可达；via forge_env -> unregister |
| kernel/registry.py | all_specs | kernel/registry.py:64 | `tests/test_approval_resume.py:36`<br>`tests/test_approval_scope.py:35`<br>`tests/test_kernel.py:271`<br>`tests/test_kernel.py:28` | R3 | tests 可达；via _isolate -> all_specs |
| kernel/registry.py | clear | kernel/registry.py:69 | `tests/test_approval_resume.py:38`<br>`tests/test_approval_scope.py:37`<br>`tests/test_kernel.py:30`<br>`tests/test_p1_gate.py:32` | R3 | tests 可达；via _isolate -> clear |
| kernel/tool_lock.py | ToolLockTimeout | kernel/tool_lock.py:33 | `tests/test_tool_lock.py:47`<br>`tests/test_tool_lock_redis.py:62` | R3 | tests 可达；via test_timeout_when_held -> ToolLockTimeout |
| kernel/tool_lock.py | LeaseBackend.acquire | kernel/tool_lock.py:52 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_acquire_release_real_redis -> ToolLock.acquire -> LeaseBackend.acquire |
| kernel/tool_lock.py | LeaseBackend.renew | kernel/tool_lock.py:54 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_acquire_release_real_redis -> ToolLock.acquire -> _renew_loop -> LeaseBackend.renew |
| kernel/tool_lock.py | RedisLeaseBackend.acquire | kernel/tool_lock.py:90 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_acquire_release_real_redis -> ToolLock.acquire -> RedisLeaseBackend.acquire |
| kernel/tool_lock.py | RedisLeaseBackend.renew | kernel/tool_lock.py:94 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_acquire_release_real_redis -> ToolLock.acquire -> _renew_loop -> RedisLeaseBackend.renew |
| kernel/tool_lock.py | FakeLeaseBackend | kernel/tool_lock.py:103 | `tests/test_tool_lock.py:100`<br>`tests/test_tool_lock.py:116`<br>`tests/test_tool_lock.py:134`<br>`tests/test_tool_lock.py:148` | R3 | tests 可达；via test_acquire_ok -> FakeLeaseBackend |
| kernel/tool_lock.py | Lease.release | kernel/tool_lock.py:158 | `tests/e2e_0_5_redis.py:31`<br>`tests/test_tool_lock_redis.py:108`<br>`tests/test_tool_lock_redis.py:122`<br>`tests/test_tool_lock_redis.py:48` | R3 | tests 可达；via test_acquire_release_real_redis -> Lease.release |
| kernel/tool_lock.py | ToolLock.acquire | kernel/tool_lock.py:208 | `tests/e2e_0_5_redis.py:19`<br>`tests/test_tool_lock_redis.py:104`<br>`tests/test_tool_lock_redis.py:117`<br>`tests/test_tool_lock_redis.py:42` | R3 | tests 可达；via test_acquire_release_real_redis -> ToolLock.acquire |
| knowledge/sources.py | Source.search | knowledge/sources.py:21 | `tests/test_knowledge.py:155` | R3 | tests 可达；via test_exploitdb_and_search_connectors -> Source.search |
| knowledge/sources.py | get_source | knowledge/sources.py:54 | `tests/test_knowledge.py:153`<br>`tests/test_knowledge.py:156` | R3 | tests 可达；via test_exploitdb_and_search_connectors -> get_source |
| knowledge/store.py | stats | knowledge/store.py:311 | `tests/test_knowledge_store.py:60` | R3 | tests 可达；via test_stats_counts_by_source -> stats |
| labs/lab_verifier.py | LabState | labs/lab_verifier.py:55 | `tests/test_lab_verifier.py:107` | R3 | tests 可达；via test_boundary_200_without_flag_shape_is_negative_not_success -> _state -> LabState |
| labs/lab_verifier.py | UnknownLabError | labs/lab_verifier.py:63 | `tests/test_lab_verifier.py:344`<br>`tests/test_lab_verifier.py:351` | R3 | tests 可达；via test_unknown_lab_id_raises -> UnknownLabError |
| labs/lab_verifier.py | flag_candidates | labs/lab_verifier.py:75 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_boundary_200_without_flag_shape_is_negative_not_success -> verify -> _judge -> flag_candidates |
| labs/lab_verifier.py | enumerate_labs | labs/lab_verifier.py:607 | `tests/test_lab_verifier.py:112`<br>`tests/test_lab_verifier.py:121`<br>`tests/test_lab_verifier.py:128`<br>`tests/test_lab_verifier.py:140` | R3 | tests 可达；via test_enumerate_labs_covers_the_twelve_plan_labs -> enumerate_labs |
| labs/lab_verifier.py | lab_by_id | labs/lab_verifier.py:612 | `tests/test_lab_verifier.py:144`<br>`tests/test_lab_verifier.py:347` | R3 | tests 可达；via test_enumerate_labs_returns_copies_not_the_registry -> lab_by_id |
| labs/lab_verifier.py | verify | labs/lab_verifier.py:620 | `tests/test_lab_verifier.py:204`<br>`tests/test_lab_verifier.py:240`<br>`tests/test_lab_verifier.py:248`<br>`tests/test_lab_verifier.py:253` | R3 | tests 可达；via test_boundary_200_without_flag_shape_is_negative_not_success -> verify |
| labs/lab_verifier.py | verify_all | labs/lab_verifier.py:633 | `tests/test_lab_verifier.py:352`<br>`tests/test_lab_verifier.py:357`<br>`tests/test_lab_verifier.py:364`<br>`tests/test_lab_verifier.py:378` | R3 | tests 可达；via test_coverage_accepts_verdicts_wrapper_and_plain_list -> verify_all |
| labs/lab_verifier.py | coverage | labs/lab_verifier.py:661 | `tests/test_lab_verifier.py:385`<br>`tests/test_lab_verifier.py:397`<br>`tests/test_lab_verifier.py:398`<br>`tests/test_lab_verifier.py:399` | R3 | tests 可达；via test_coverage_accepts_verdicts_wrapper_and_plain_list -> coverage |
| llm.py | LLMClient.attach_pool | llm.py:349 | `tests/test_pool_control.py:124`<br>`tests/test_pool_control.py:129`<br>`tests/test_pool_control.py:133`<br>`tests/test_wiring_llm.py:162` | R3 | tests 可达；via test_llm_client_attach_pool_registers_and_detaches -> LLMClient.attach_pool |
| llm.py | LLMClient.attach_recorder | llm.py:379 | `tests/test_wiring_llm.py:263`<br>`tests/test_wiring_llm.py:298`<br>`tests/test_wiring_llm.py:311`<br>`tests/test_wiring_llm.py:317` | R3 | tests 可达；via test_chat_json_records_too -> LLMClient.attach_recorder |
| llm.py | LLMClient.set_task_context_provider | llm.py:521 | `tests/test_task_llm_live.py:126`<br>`tests/test_task_llm_live.py:77` | R3 | tests 可达；via test_chain_exhausted_raises_and_marks_exhausted -> LLMClient.set_task_context_provider |
| llm.py | LLMClient.chat_text | llm.py:854 | `tests/test_wiring_llm.py:432` | R3 | tests 可达；via test_chat_text_uses_pool -> LLMClient.chat_text |
| llm.py | LLMClient.chat_with_tools | llm.py:1016 | `tests/test_wiring_llm.py:412` | R3 | tests 可达；via test_chat_with_tools_uses_pool_and_records -> LLMClient.chat_with_tools |
| llmrec/llm_record.py | ReplayMiss | llmrec/llm_record.py:86 | `tests/test_llm_record.py:171` | R3 | tests 可达；via test_replay_miss_without_fn_raises -> ReplayMiss |
| llmrec/llm_record.py | request_hash | llmrec/llm_record.py:144 | `tests/test_llm_record.py:84` | R3 | tests 可达；via test_same_messages_different_noise_same_hash -> request_hash |
| llmrec/llm_record.py | price_for | llmrec/llm_record.py:191 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_record_cost_helper -> LlmRecord.cost -> price_for |
| llmrec/llm_record.py | migrate_record_dict | llmrec/llm_record.py:228 | `tests/test_b9_llm_record_migration.py:16`<br>`tests/test_b9_llm_record_migration.py:22` | R3 | tests 可达；via test_legacy_fields_are_migrated_idempotently -> migrate_record_dict |
| llmrec/llm_record.py | LlmRecord.from_dict | llmrec/llm_record.py:293 | `tests/test_b9_llm_record_migration.py:27` | R3 | tests 可达；via test_llm_record_from_dict_migrates_legacy_prompt_json_string -> LlmRecord.from_dict |
| llmrec/llm_record.py | LlmRecord.cost | llmrec/llm_record.py:331 | `tests/test_llm_record.py:271` | R3 | tests 可达；via test_record_cost_helper -> LlmRecord.cost |
| llmrec/llm_record.py | RecordStore.count | llmrec/llm_record.py:380 | `tests/test_wiring_llm.py:269`<br>`tests/test_wiring_llm.py:323` | R3 | tests 可达；via test_one_chat_writes_one_record_with_hash_and_response -> RecordStore.count |
| llmrec/llm_record.py | RecordStore.close | llmrec/llm_record.py:390 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via recorder -> LlmRecorder.close -> RecordStore.close |
| llmrec/llm_record.py | SqliteStore.index_rows | llmrec/llm_record.py:491 | `tests/test_llm_record.py:342` | R3 | tests 可达；via test_sqlite_store_has_prompt_hash_index -> SqliteStore.index_rows |
| llmrec/llm_record.py | SqliteStore.close | llmrec/llm_record.py:512 | `tests/test_llm_record.py:327`<br>`tests/test_llm_record.py:350` | R3 | tests 可达；via test_jsonl_roundtrip_and_replay -> SqliteStore.close |
| llmrec/llm_record.py | ReplayResult | llmrec/llm_record.py:519 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_jsonl_roundtrip_and_replay -> LlmRecorder.replay -> ReplayResult |
| llmrec/llm_record.py | LlmRecorder.replay | llmrec/llm_record.py:652 | `tests/test_llm_record.py:323` | R3 | tests 可达；via test_jsonl_roundtrip_and_replay -> LlmRecorder.replay |
| llmrec/llm_record.py | LlmRecorder.cost_by_intent | llmrec/llm_record.py:734 | `tests/test_llm_record.py:318`<br>`tests/test_llm_record.py:319` | R3 | tests 可达；via test_jsonl_roundtrip_and_replay -> LlmRecorder.cost_by_intent |
| llmrec/llm_record.py | LlmRecorder.cost_by_provider | llmrec/llm_record.py:737 | `tests/test_llm_record.py:258`<br>`tests/test_llm_record.py:263` | R3 | tests 可达；via test_cost_by_provider_separates_and_uses_constructor_prices -> LlmRecorder.cost_by_provider |
| llmrec/llm_record.py | LlmRecorder.import_jsonl | llmrec/llm_record.py:755 | `tests/test_llm_record.py:334` | R3 | tests 可达；via test_import_jsonl_accepts_text -> LlmRecorder.import_jsonl |
| llmrec/llm_record.py | LlmRecorder.from_jsonl | llmrec/llm_record.py:768 | `tests/test_llm_record.py:316` | R3 | tests 可达；via test_jsonl_roundtrip_and_replay -> LlmRecorder.from_jsonl |
| llmrec/llm_record.py | LlmRecorder.close | llmrec/llm_record.py:775 | `tests/test_llm_record.py:265`<br>`tests/test_llm_record.py:301`<br>`tests/test_llm_record.py:357`<br>`tests/test_llm_record.py:364` | R3 | tests 可达；via recorder -> LlmRecorder.close |
| logsink.py | LogLine.to_dict | logsink.py:41 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_logs_http_and_sse_stream -> LogSink.emit -> LogLine.to_dict |
| logsink.py | LogSink.emit | logsink.py:61 | `tests/test_logsink.py:111`<br>`tests/test_logsink.py:32`<br>`tests/test_logsink.py:48`<br>`tests/test_logsink.py:49` | R3 | tests 可达；via test_logs_http_and_sse_stream -> LogSink.emit |
| logsink.py | LogSink.recent | logsink.py:103 | `tests/test_logsink.py:42` | R3 | tests 可达；via test_ring_seq_and_filters -> LogSink.recent |
| logsink.py | set_log_sink | logsink.py:145 | `tests/test_logsink.py:129`<br>`tests/test_logsink.py:66`<br>`tests/test_logsink.py:85`<br>`tests/test_logsink.py:92` | R3 | tests 可达；via test_install_is_idempotent_and_uninstall_cleans_up -> set_log_sink |
| logsink.py | uninstall_log_sink | logsink.py:167 | `tests/test_logsink.py:79` | R3 | tests 可达；via test_install_is_idempotent_and_uninstall_cleans_up -> uninstall_log_sink |
| logsink.py | log_sink_installed | logsink.py:182 | `tests/test_logsink.py:71`<br>`tests/test_logsink.py:74` | R3 | tests 可达；via test_install_is_idempotent_and_uninstall_cleans_up -> log_sink_installed |
| mcp/audit.py | recent | mcp/audit.py:155 | `tests/test_mcp_layers.py:281`<br>`tests/test_mcp_layers.py:297` | R3 | tests 可达；via test_client_denial_is_audited_as_mcp_denied -> recent |
| mcp/audit.py | clear | mcp/audit.py:162 | `tests/test_mcp_layers.py:324`<br>`tests/test_mcp_layers.py:47`<br>`tests/test_mcp_layers.py:49` | R3 | tests 可达；via env -> clear |
| mcp/catalog.py | as_servers | mcp/catalog.py:151 | `tests/test_b8_mcp_wiring.py:12`<br>`tests/test_cross_card_wiring_audit.py:23` | R3 | tests 可达；via test_mcp_layer_public_api -> as_servers |
| mcp/client.py | StdioMcpClient.call_tool | mcp/client.py:221 | `tests/test_mcp_layers.py:263`<br>`tests/test_mcp_layers.py:276` | R3 | tests 可达；via test_client_allows_read_tool_and_denies_write -> StdioMcpClient.call_tool |
| mcp/discover.py | set_tool_cache | mcp/discover.py:226 | `tests/test_mcp_discover.py:142`<br>`tests/test_mcp_discover.py:146` | R3 | tests 可达；via test_singleton_cache_injection -> set_tool_cache |
| mcp/enable.py | main | mcp/enable.py:54 | `tests/test_mcp_layers.py:114`<br>`tests/test_mcp_layers.py:118`<br>`tests/test_mcp_layers.py:125` | R3 | tests 可达；via test_cli_enable_and_list -> main |
| mcp/gate.py | decision_error | mcp/gate.py:165 | `tests/test_mcp_layers.py:232` | R3 | tests 可达；via test_governed_gate_reports_denial_as_tool_error -> decision_error |
| mcp/gate.py | async_decide_call | mcp/gate.py:317 | `tests/test_mcp_layers.py:349` | R3 | tests 可达；via test_async_decide_call_wrapper -> async_decide_call |
| mcp/state.py | enabled_names | mcp/state.py:91 | `tests/test_mcp_layers.py:100`<br>`tests/test_mcp_layers.py:98` | R3 | tests 可达；via test_enable_writes_user_state_not_repo -> enabled_names |
| models.py | OptimisticLockError | models.py:29 | `tests/test_models.py:174`<br>`tests/test_models.py:87` | R3 | tests 可达；via test_claim_is_cas -> OptimisticLockError |
| models.py | FindingStatus | models.py:65 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_candidate_to_confirmed -> Finding.transition -> FindingStatus |
| models.py | IllegalTransition | models.py:97 | `tests/test_models.py:137`<br>`tests/test_models.py:143`<br>`tests/test_models.py:148`<br>`tests/test_models.py:180` | R3 | tests 可达；via test_cannot_skip_review -> IllegalTransition |
| models.py | canonical_url | models.py:101 | `tests/test_models.py:36`<br>`tests/test_models.py:39`<br>`tests/test_models.py:48`<br>`tests/test_models.py:52` | R3 | tests 可达；via test_bad_url_raises -> canonical_url |
| models.py | target_hash | models.py:127 | `tests/test_models.py:30`<br>`tests/test_models.py:43`<br>`tests/test_models.py:44` | R3 | tests 可达；via test_hash_is_bare_hex64 -> target_hash |
| models.py | finding_fingerprint | models.py:139 | `tests/test_models.py:125`<br>`tests/test_models.py:57`<br>`tests/test_models.py:58`<br>`tests/test_models.py:63` | R3 | tests 可达；via test_fingerprint_autofilled -> finding_fingerprint |
| models.py | tech_fingerprint | models.py:159 | `tests/test_models.py:68`<br>`tests/test_models.py:69`<br>`tests/test_models.py:75` | R3 | tests 可达；via test_tech_fingerprint_ignores_target -> tech_fingerprint |
| models.py | TargetProfile | models.py:180 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_add_endpoint_dedupes -> TargetProfile.new -> TargetProfile |
| models.py | TargetProfile.new | models.py:206 | `tests/test_models.py:80`<br>`tests/test_models.py:86`<br>`tests/test_models.py:91`<br>`tests/test_models.py:98` | R3 | tests 可达；via test_add_endpoint_dedupes -> TargetProfile.new |
| models.py | TargetProfile.bump | models.py:210 | `tests/test_models.py:81`<br>`tests/test_models.py:88` | R3 | tests 可达；via test_bump_conflict_raises -> TargetProfile.bump |
| models.py | TargetProfile.add_endpoint | models.py:218 | `tests/test_models.py:92`<br>`tests/test_models.py:93`<br>`tests/test_models.py:94` | R3 | tests 可达；via test_add_endpoint_dedupes -> TargetProfile.add_endpoint |
| models.py | TargetProfile.to_row | models.py:227 | `tests/test_models.py:99` | R3 | tests 可达；via test_to_row_serializes_json_columns -> TargetProfile.to_row |
| models.py | Fact | models.py:237 | `tests/archive/test_slicer.py:18`<br>`tests/archive/test_slicer.py:20`<br>`tests/test_models.py:197` | R3 | tests 可达；via test_fact_requires_type_for_fact_node -> Fact |
| models.py | Fact.to_node_row | models.py:253 | `tests/test_models.py:199` | R3 | tests 可达；via test_fact_requires_type_for_fact_node -> Fact.to_node_row |
| models.py | Intent | models.py:271 | `tests/test_models.py:163`<br>`tests/test_models.py:171`<br>`tests/test_models.py:178`<br>`tests/test_models.py:184` | R3 | tests 可达；via test_claim_exhausted_raises -> Intent |
| models.py | Intent.can_claim | models.py:285 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_claim_exhausted_raises -> Intent.claim -> Intent.can_claim |
| models.py | Intent.claim | models.py:288 | `tests/test_models.py:165`<br>`tests/test_models.py:172`<br>`tests/test_models.py:175`<br>`tests/test_models.py:181` | R3 | tests 可达；via test_claim_exhausted_raises -> Intent.claim |
| models.py | Finding | models.py:298 | `tests/test_models.py:114`<br>`tests/test_models.py:205`<br>`tests/test_models.py:209` | R3 | tests 可达；via test_summary_counts_only_confirmed -> Finding |
| models.py | Finding.transition | models.py:333 | `tests/test_models.py:130`<br>`tests/test_models.py:135`<br>`tests/test_models.py:138`<br>`tests/test_models.py:142` | R3 | tests 可达；via test_candidate_to_confirmed -> Finding.transition |
| models.py | summarize_findings | models.py:348 | `tests/test_models.py:212` | R3 | tests 可达；via test_summary_counts_only_confirmed -> summarize_findings |
| models.py | next_pending | models.py:357 | `tests/test_models.py:187`<br>`tests/test_models.py:192` | R3 | tests 可达；via test_next_pending_prefers_pending -> next_pending |
| notify/notifier.py | DeliveryReport.merge | notify/notifier.py:123 | `tests/test_notify.py:850` | R3 | tests 可达；via test_three_failures_end_in_dead_letter -> DeliveryReport.merge |
| notify/notifier.py | SilenceWindow.prune | notify/notifier.py:180 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_silence_snapshot_and_prune -> Notifier.prune_silence -> SilenceWindow.prune |
| notify/notifier.py | SilenceWindow.snapshot | notify/notifier.py:189 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_silence_snapshot_and_prune -> Notifier.silence_snapshot -> SilenceWindow.snapshot |
| notify/notifier.py | Notifier.drain | notify/notifier.py:527 | `tests/test_notify.py:938` | R3 | tests 可达；via test_drain_stops_when_queue_is_empty -> Notifier.drain |
| notify/notifier.py | Notifier.recover | notify/notifier.py:539 | `tests/test_notify.py:927` | R3 | tests 可达；via test_notifier_recover_releases_own_leases -> Notifier.recover |
| notify/notifier.py | Notifier.silence_snapshot | notify/notifier.py:581 | `tests/test_notify.py:1022`<br>`tests/test_notify.py:1029` | R3 | tests 可达；via test_silence_snapshot_and_prune -> Notifier.silence_snapshot |
| notify/notifier.py | Notifier.prune_silence | notify/notifier.py:584 | `tests/test_notify.py:1028` | R3 | tests 可达；via test_silence_snapshot_and_prune -> Notifier.prune_silence |
| notify/notify_channels.py | Channel.body_template | notify/notify_channels.py:245 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_wecom_markdown_truncated_to_byte_limit_and_mentions -> WecomChannel.render -> Channel.body_template |
| notify/notify_channels.py | safe_filename | notify/notify_channels.py:299 | `tests/test_notify.py:511` | R3 | tests 可达；via test_email_dry_run_writes_eml_and_sends_nothing -> safe_filename |
| notify/notify_channels.py | webhook_signature | notify/notify_channels.py:315 | `tests/test_notify.py:342`<br>`tests/test_notify.py:370`<br>`tests/test_notify.py:970`<br>`tests/test_wiring_platform.py:415` | R3 | tests 可达；via test_end_to_end_two_events_reach_receiver -> webhook_signature |
| notify/notify_channels.py | WebhookChannel | notify/notify_channels.py:325 | `tests/test_notify.py:326`<br>`tests/test_notify.py:352`<br>`tests/test_notify.py:361`<br>`tests/test_notify.py:380` | R3 | tests 可达；via test_webhook_4xx_is_permanent -> WebhookChannel |
| notify/notify_channels.py | EmailChannel | notify/notify_channels.py:389 | `tests/test_notify.py:504`<br>`tests/test_notify.py:525` | R3 | tests 可达；via test_email_dry_run_writes_eml_and_sends_nothing -> EmailChannel |
| notify/notify_channels.py | WecomChannel | notify/notify_channels.py:505 | `tests/test_notify.py:413`<br>`tests/test_notify.py:425`<br>`tests/test_notify.py:429` | R3 | tests 可达；via test_wecom_errcode_45009_retryable_and_93000_permanent -> WecomChannel |
| notify/notify_channels.py | WecomChannel.render | notify/notify_channels.py:521 | `tests/test_notify.py:413` | R3 | tests 可达；via test_wecom_markdown_truncated_to_byte_limit_and_mentions -> WecomChannel.render |
| notify/notify_channels.py | dingtalk_signed_url | notify/notify_channels.py:575 | `tests/test_notify.py:486` | R3 | tests 可达；via test_feishu_sign_differs_from_dingtalk_algorithm -> dingtalk_signed_url |
| notify/notify_channels.py | DingtalkChannel | notify/notify_channels.py:592 | `tests/test_notify.py:439`<br>`tests/test_notify.py:459` | R3 | tests 可达；via test_dingtalk_errcode_sign_failure_is_permanent -> DingtalkChannel |
| notify/notify_channels.py | feishu_sign | notify/notify_channels.py:672 | `tests/test_notify.py:474`<br>`tests/test_notify.py:489` | R3 | tests 可达；via test_feishu_card_colors_by_severity_and_signs -> feishu_sign |
| notify/notify_channels.py | FeishuChannel | notify/notify_channels.py:684 | `tests/test_notify.py:468`<br>`tests/test_notify.py:495` | R3 | tests 可达；via test_feishu_card_colors_by_severity_and_signs -> FeishuChannel |
| notify/notify_priority.py | PriorityScheduler.reset | notify/notify_priority.py:340 | `tests/test_notify_priority.py:196`<br>`tests/test_notify_queue.py:422` | R3 | tests 可达；via test_scheduler_starvation_window_and_reset -> PriorityScheduler.reset |
| notify/notify_priority.py | PriorityScheduler.snapshot | notify/notify_priority.py:347 | `tests/test_notify_queue.py:423`<br>`tests/test_notify_queue.py:424` | R3 | tests 可达；via test_starve_window_is_configurable_and_resettable -> PriorityScheduler.snapshot |
| notify/notify_priority.py | PriorityScheduler.force_low_due | notify/notify_priority.py:359 | `tests/test_notify_priority.py:203`<br>`tests/test_notify_priority.py:207`<br>`tests/test_notify_priority.py:208` | R3 | tests 可达；via test_scheduler_force_low_due_probe -> PriorityScheduler.force_low_due |
| notify/notify_queue.py | QueueEntry.copy | notify/notify_queue.py:159 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_redis_unavailable_degrades_to_sqlite_without_raising -> MemoryNotifyQueue.enqueue -> QueueEntry.copy |
| notify/notify_queue.py | QueueEntry.to_record | notify/notify_queue.py:164 | `tests/test_notify_queue.py:540` | R3 | tests 可达；via test_queue_entry_record_roundtrip -> QueueEntry.to_record |
| notify/notify_queue.py | QueueEntry.to_json | notify/notify_queue.py:200 | `tests/test_notify_queue.py:539` | R3 | tests 可达；via test_queue_entry_record_roundtrip -> QueueEntry.to_json |
| notify/notify_queue.py | MemoryNotifyQueue.enqueue | notify/notify_queue.py:319 | `tests/test_notify_queue.py:258`<br>`tests/test_notify_queue.py:412`<br>`tests/test_notify_queue.py:414` | R3 | tests 可达；via test_redis_unavailable_degrades_to_sqlite_without_raising -> MemoryNotifyQueue.enqueue |
| notify/notify_queue.py | MemoryNotifyQueue.ack | notify/notify_queue.py:368 | `tests/test_notify_queue.py:262` | R3 | tests 可达；via test_redis_unavailable_degrades_to_sqlite_without_raising -> MemoryNotifyQueue.ack |
| notify/notify_queue.py | MemoryNotifyQueue.nack | notify/notify_queue.py:372 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_redis_backend_orders_and_leases_without_server -> ExternalNotifyQueue.nack -> MemoryNotifyQueue.nack |
| notify/notify_queue.py | MemoryNotifyQueue.depth | notify/notify_queue.py:384 | `tests/test_notify_queue.py:259`<br>`tests/test_notify_queue.py:263` | R3 | tests 可达；via test_redis_unavailable_degrades_to_sqlite_without_raising -> MemoryNotifyQueue.depth |
| notify/notify_queue.py | MemoryNotifyQueue.close | notify/notify_queue.py:421 | `tests/test_notify_queue.py:193`<br>`tests/test_notify_queue.py:227`<br>`tests/test_notify_queue.py:234`<br>`tests/test_notify_queue.py:264` | R3 | tests 可达；via queue -> MemoryNotifyQueue.close |
| notify/notify_queue.py | SqliteNotifyQueue.enqueue | notify/notify_queue.py:538 | `tests/test_notify_queue.py:258`<br>`tests/test_notify_queue.py:450` | R3 | tests 可达；via test_redis_unavailable_degrades_to_sqlite_without_raising -> SqliteNotifyQueue.enqueue |
| notify/notify_queue.py | SqliteNotifyQueue.ack | notify/notify_queue.py:658 | `tests/test_notify_queue.py:262`<br>`tests/test_notify_queue.py:465` | R3 | tests 可达；via test_redis_unavailable_degrades_to_sqlite_without_raising -> SqliteNotifyQueue.ack |
| notify/notify_queue.py | SqliteNotifyQueue.depth | notify/notify_queue.py:683 | `tests/test_notify_queue.py:259`<br>`tests/test_notify_queue.py:263` | R3 | tests 可达；via test_redis_unavailable_degrades_to_sqlite_without_raising -> SqliteNotifyQueue.depth |
| notify/notify_queue.py | SqliteNotifyQueue.close | notify/notify_queue.py:736 | `tests/test_notify_priority.py:397`<br>`tests/test_notify_queue.py:193`<br>`tests/test_notify_queue.py:227`<br>`tests/test_notify_queue.py:234` | R3 | tests 可达；via test_bound_sqlite_queue_claims_in_priority_order -> SqliteNotifyQueue.close |
| notify/notify_queue.py | ExternalNotifyQueue.impl | notify/notify_queue.py:839 | `tests/test_notify_queue.py:252` | R3 | tests 可达；via test_redis_unavailable_degrades_to_sqlite_without_raising -> ExternalNotifyQueue.impl |
| notify/notify_queue.py | ExternalNotifyQueue.enqueue | notify/notify_queue.py:872 | `tests/test_notify_queue.py:258` | R3 | tests 可达；via test_redis_unavailable_degrades_to_sqlite_without_raising -> ExternalNotifyQueue.enqueue |
| notify/notify_queue.py | ExternalNotifyQueue.ack | notify/notify_queue.py:958 | `tests/test_notify_queue.py:262`<br>`tests/test_notify_queue.py:529` | R3 | tests 可达；via test_redis_backend_orders_and_leases_without_server -> ExternalNotifyQueue.ack |
| notify/notify_queue.py | ExternalNotifyQueue.nack | notify/notify_queue.py:970 | `tests/test_notify_queue.py:530` | R3 | tests 可达；via test_redis_backend_orders_and_leases_without_server -> ExternalNotifyQueue.nack |
| notify/notify_queue.py | ExternalNotifyQueue.depth | notify/notify_queue.py:983 | `tests/test_notify_queue.py:259`<br>`tests/test_notify_queue.py:263`<br>`tests/test_notify_queue.py:518`<br>`tests/test_notify_queue.py:526` | R3 | tests 可达；via test_redis_backend_orders_and_leases_without_server -> ExternalNotifyQueue.depth |
| notify/notify_queue.py | ExternalNotifyQueue.close | notify/notify_queue.py:1021 | `tests/test_notify_queue.py:227`<br>`tests/test_notify_queue.py:234`<br>`tests/test_notify_queue.py:264`<br>`tests/test_notify_queue.py:533` | R3 | tests 可达；via test_factory_default_env_is_memory -> ExternalNotifyQueue.close |
| notify/notify_store.py | DeliveryStore.recover_crash | notify/notify_store.py:169 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_notifier_recover_releases_own_leases -> Notifier.recover -> DeliveryStore.recover_crash |
| notify/notify_store.py | MemoryDeliveryStore.recover_crash | notify/notify_store.py:362 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_notifier_recover_releases_own_leases -> Notifier.recover -> MemoryDeliveryStore.recover_crash |
| notify/notify_store.py | MemoryDeliveryStore.close | notify/notify_store.py:497 | `tests/test_notify.py:183`<br>`tests/test_notify_queue.py:479` | R3 | tests 可达；via store -> MemoryDeliveryStore.close |
| notify/notify_store.py | SQLiteDeliveryStore.get_event | notify/notify_store.py:676 | `tests/test_notify_queue.py:455` | R3 | tests 可达；via test_sqlite_queue_reuses_store_tables_and_lease -> SQLiteDeliveryStore.get_event |
| notify/notify_store.py | SQLiteDeliveryStore.recover_crash | notify/notify_store.py:794 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_notifier_recover_releases_own_leases -> Notifier.recover -> SQLiteDeliveryStore.recover_crash |
| notify/notify_store.py | SQLiteDeliveryStore.close | notify/notify_store.py:949 | `tests/test_notify.py:1012`<br>`tests/test_notify.py:183`<br>`tests/test_notify.py:979`<br>`tests/test_notify_priority.py:398` | R3 | tests 可达；via store -> SQLiteDeliveryStore.close |
| notify/notify_templates.py | vars_in | notify/notify_templates.py:65 | `tests/test_notify.py:246` | R3 | tests 可达；via test_vars_in_preserves_order_and_dedupes -> vars_in |
| notify/notify_templates.py | title_for | notify/notify_templates.py:294 | `tests/test_notify.py:267`<br>`tests/test_notify.py:297`<br>`tests/test_notify.py:298` | R3 | tests 可达；via test_every_channel_default_template_renders_clean -> title_for |
| notify/notify_templates.py | truncate_bytes | notify/notify_templates.py:305 | `tests/test_notify.py:288`<br>`tests/test_notify.py:292` | R3 | tests 可达；via test_truncate_bytes_never_splits_utf8_and_respects_limit -> truncate_bytes |
| oob/dns_server.py | parse_question | oob/dns_server.py:34 | `tests/test_oob.py:101`<br>`tests/test_oob.py:113`<br>`tests/test_oob.py:91`<br>`tests/test_oob.py:95` | R3 | tests 可达；via test_dns_nxdomain_when_no_token -> parse_question |
| oob/dns_server.py | build_response | oob/dns_server.py:61 | `tests/test_oob.py:102`<br>`tests/test_oob.py:114` | R3 | tests 可达；via test_dns_nxdomain_when_no_token -> build_response |
| oob/dns_server.py | extract_token | oob/dns_server.py:77 | `tests/test_oob.py:93`<br>`tests/test_oob.py:94` | R3 | tests 可达；via test_dns_parse_question -> extract_token |
| oob/dns_server.py | stop_dns_server | oob/dns_server.py:160 | `tests/test_oob.py:147` | R3 | tests 可达；via test_dns_listener_records_callback -> stop_dns_server |
| oob/routers.py | set_router_store | oob/routers.py:36 | `tests/test_oob.py:163`<br>`tests/test_oob.py:167` | R3 | tests 可达；via client -> set_router_store |
| oob/store.py | set_store | oob/store.py:229 | `tests/test_oob.py:36`<br>`tests/test_oob.py:38` | R3 | tests 可达；via memory_store -> set_store |
| payload/annotator.py | AnnotatorError | payload/annotator.py:208 | `tests/test_annotator.py:310`<br>`tests/test_annotator.py:312`<br>`tests/test_annotator.py:314`<br>`tests/test_annotator.py:316` | R3 | tests 可达；via test_agreement_rejects_illegal_dimension_empty_input_and_mismatch -> AnnotatorError |
| payload/annotator.py | detect_markers | payload/annotator.py:410 | `tests/test_annotator.py:111`<br>`tests/test_annotator.py:119`<br>`tests/test_annotator.py:124`<br>`tests/test_annotator.py:127` | R3 | tests 可达；via test_detect_markers_does_not_call_escape_letters_case_evidence -> detect_markers |
| payload/annotator.py | infer_precondition | payload/annotator.py:703 | `tests/test_annotator.py:132`<br>`tests/test_annotator.py:142`<br>`tests/test_annotator.py:151`<br>`tests/test_annotator.py:159` | R3 | tests 可达；via test_infer_precondition_encoding_and_unicode_samples -> infer_precondition |
| payload/annotator.py | annotate | payload/annotator.py:741 | `tests/test_annotator.py:161`<br>`tests/test_annotator.py:183`<br>`tests/test_annotator.py:184`<br>`tests/test_annotator.py:234` | R3 | tests 可达；via test_annotate_is_deterministic_and_does_not_mutate_items -> annotate |
| payload/annotator.py | label_state | payload/annotator.py:767 | `tests/test_annotator.py:100`<br>`tests/test_annotator.py:101`<br>`tests/test_annotator.py:102`<br>`tests/test_annotator.py:103` | R3 | tests 可达；via test_label_states_reuse_lab_verifier_vocabulary -> label_state |
| payload/annotator.py | agreement | payload/annotator.py:863 | `tests/test_annotator.py:236`<br>`tests/test_annotator.py:247`<br>`tests/test_annotator.py:274`<br>`tests/test_annotator.py:287` | R3 | tests 可达；via test_agreement_bypass_hint_is_set_equality_not_jaccard -> agreement |
| payload/annotator.py | disagreements | payload/annotator.py:944 | `tests/test_annotator.py:249`<br>`tests/test_annotator.py:317`<br>`tests/test_annotator.py:371`<br>`tests/test_annotator.py:374` | R3 | tests 可达；via test_agreement_rejects_illegal_dimension_empty_input_and_mismatch -> disagreements |
| payload/annotator.py | coverage | payload/annotator.py:994 | `tests/test_annotator.py:354`<br>`tests/test_annotator.py:364` | R3 | tests 可达；via test_coverage_counts_bypass_hint_as_its_own_dimension -> coverage |
| payload/payload_dict.py | evidence_group_fields | payload/payload_dict.py:215 | `tests/test_payload_dict.py:45` | R3 | tests 可达；via test_recipe_matches_schema_against_live_model_fields -> evidence_group_fields |
| payload/payload_dict.py | recipe_matches_schema | payload/payload_dict.py:220 | `tests/test_payload_dict.py:105`<br>`tests/test_payload_dict.py:108`<br>`tests/test_payload_dict.py:114`<br>`tests/test_payload_dict.py:120` | R3 | tests 可达；via test_empty_step_copy_raises -> recipe_matches_schema |
| payload/payload_dict.py | build_index | payload/payload_dict.py:297 | `tests/test_payload_dict.py:172`<br>`tests/test_payload_dict.py:179`<br>`tests/test_payload_dict.py:192`<br>`tests/test_payload_dict.py:203` | R3 | tests 可达；via test_bad_inputs_raise -> build_index |
| payload/payload_dict.py | hint_when_empty | payload/payload_dict.py:352 | `tests/test_payload_dict.py:198`<br>`tests/test_payload_dict.py:199` | R3 | tests 可达；via test_lookup_miss_returns_empty_and_carries_fallback_hint -> hint_when_empty |
| payload/payload_dict.py | coverage_by_class | payload/payload_dict.py:357 | `tests/test_payload_dict.py:172` | R3 | tests 可达；via test_payload_classes_cover_the_attack_surface -> coverage_by_class |
| payload/payload_dict.py | is_ammo_only | payload/payload_dict.py:370 | `tests/test_payload_dict.py:231` | R3 | tests 可达；via test_docstring_holds_the_three_positioning_lines -> is_ammo_only |
| planner/autoplan.py | StepEvidence | planner/autoplan.py:27 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via run_chain -> _run_chain_inner -> _execute_step -> StepEvidence |
| planner/autoplan.py | ChainRun | planner/autoplan.py:53 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_breakpoint_passes_when_preapproved -> run_chain -> ChainRun |
| planner/autoplan.py | run_chain | planner/autoplan.py:100 | `tests/archive/manual_chain_smoke.py:35`<br>`tests/archive/manual_chain_smoke.py:44`<br>`tests/archive/manual_chain_smoke.py:52`<br>`tests/archive/manual_chain_smoke.py:59` | R3 | tests 可达；via test_breakpoint_passes_when_preapproved -> run_chain |
| planner/facts.py | FactRecord | planner/facts.py:32 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_dedupe_survives_roundtrip -> __init__ -> FactRecord |
| planner/facts.py | FactRecord.key | planner/facts.py:41 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_dedupe_survives_roundtrip -> FactStore.add -> _upsert -> FactRecord.key |
| planner/facts.py | FactRecord.to_fact | planner/facts.py:44 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_dedupe_survives_roundtrip -> FactStore.positive -> FactRecord.to_fact |
| planner/facts.py | FactStore | planner/facts.py:58 | `tests/test_facts_normalize.py:17`<br>`tests/test_facts_normalize.py:26`<br>`tests/test_facts_normalize.py:33`<br>`tests/test_facts_normalize.py:41` | R3 | tests 可达；via test_dedupe_survives_roundtrip -> FactStore |
| planner/facts.py | FactStore.add | planner/facts.py:66 | `tests/test_facts_normalize.py:10`<br>`tests/test_facts_normalize.py:18`<br>`tests/test_facts_normalize.py:19`<br>`tests/test_facts_normalize.py:27` | R3 | tests 可达；via test_dedupe_survives_roundtrip -> FactStore.add |
| planner/facts.py | FactStore.negate | planner/facts.py:73 | `tests/test_facts_normalize.py:49`<br>`tests/test_planner_loop.py:28`<br>`tests/test_planner_loop.py:36` | R3 | tests 可达；via test_negative_facts_stay_exact -> FactStore.negate |
| planner/facts.py | FactStore.positive | planner/facts.py:123 | `tests/test_facts_normalize.py:11`<br>`tests/test_facts_normalize.py:20`<br>`tests/test_facts_normalize.py:29`<br>`tests/test_facts_normalize.py:36` | R3 | tests 可达；via test_dedupe_survives_roundtrip -> FactStore.positive |
| planner/facts.py | FactStore.negative | planner/facts.py:126 | `tests/test_facts_normalize.py:51`<br>`tests/test_planner_loop.py:30` | R3 | tests 可达；via test_negative_facts_stay_exact -> FactStore.negative |
| planner/facts.py | FactStore.is_negated | planner/facts.py:129 | `tests/test_planner_loop.py:39` | R3 | tests 可达；via test_store_round_trip_json -> FactStore.is_negated |
| planner/facts.py | FactStore.all | planner/facts.py:133 | `tests/test_facts_normalize.py:37` | R3 | tests 可达；via test_equal_value_higher_confidence_wins -> FactStore.all |
| planner/facts.py | FactStore.as_list | planner/facts.py:141 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_dedupe_survives_roundtrip -> FactStore.dump -> FactStore.as_list |
| planner/facts.py | FactStore.dump | planner/facts.py:144 | `tests/test_facts_normalize.py:58`<br>`tests/test_planner_loop.py:37` | R3 | tests 可达；via test_dedupe_survives_roundtrip -> FactStore.dump |
| planner/facts.py | FactStore.load | planner/facts.py:148 | `tests/test_facts_normalize.py:58`<br>`tests/test_planner_loop.py:37` | R3 | tests 可达；via test_dedupe_survives_roundtrip -> FactStore.load |
| planner/graph.py | Fact.args_dict | planner/graph.py:38 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_advise_returns_next_primitive_after_grounding -> LoopAdvisor.observe -> Fact.args_dict |
| planner/loop.py | Advice | planner/loop.py:26 | `tests/test_planner_loop.py:75` | R3 | tests 可达；via test_advise_without_goal_is_empty -> Advice |
| planner/loop.py | Advice.as_dict | planner/loop.py:40 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_breakpoint_passes_when_preapproved -> run_chain -> _run_chain_inner -> Advice.as_dict |
| planner/loop.py | Advice.to_prompt | planner/loop.py:55 | `tests/test_planner_astar_budget.py:41`<br>`tests/test_planner_loop.py:58`<br>`tests/test_planner_loop.py:84` | R3 | tests 可达；via test_loop_advisor_budget_blocks_further_steps -> Advice.to_prompt |
| planner/loop.py | LoopAdvisor | planner/loop.py:80 | `tests/archive/manual_chain_smoke.py:33`<br>`tests/archive/manual_chain_smoke.py:40`<br>`tests/archive/manual_chain_smoke.py:50`<br>`tests/archive/manual_chain_smoke.py:57` | R3 | tests 可达；via test_chain2_deser_to_rce_with_triad -> LoopAdvisor |
| planner/loop.py | LoopAdvisor.consume_step | planner/loop.py:97 | `tests/test_planner_astar_budget.py:36`<br>`tests/test_planner_astar_budget.py:37`<br>`tests/test_planner_astar_budget.py:46` | R3 | tests 可达；via test_loop_advisor_budget_blocks_further_steps -> LoopAdvisor.consume_step |
| planner/loop.py | LoopAdvisor.observe | planner/loop.py:106 | `tests/test_planner_loop.py:44` | R3 | tests 可达；via test_advise_returns_next_primitive_after_grounding -> LoopAdvisor.observe |
| planner/loop.py | LoopAdvisor.add_fact | planner/loop.py:123 | `tests/archive/manual_chain_smoke.py:34`<br>`tests/archive/manual_chain_smoke.py:42`<br>`tests/archive/manual_chain_smoke.py:43`<br>`tests/archive/manual_chain_smoke.py:51` | R3 | tests 可达；via test_chain2_deser_to_rce_with_triad -> LoopAdvisor.add_fact |
| planner/loop.py | LoopAdvisor.mark_failed | planner/loop.py:126 | `tests/test_planner_loop.py:67` | R3 | tests 可达；via test_mark_failed_creates_negative_facts_and_prunes_search -> LoopAdvisor.mark_failed |
| planner/loop.py | LoopAdvisor.advise | planner/loop.py:143 | `tests/test_planner_astar_budget.py:38`<br>`tests/test_planner_loop.py:46`<br>`tests/test_planner_loop.py:55`<br>`tests/test_planner_loop.py:65` | R3 | tests 可达；via test_loop_advisor_budget_blocks_further_steps -> LoopAdvisor.advise |
| planner/loop.py | LoopAdvisor.snapshot | planner/loop.py:197 | `tests/test_planner_astar_budget.py:47` | R3 | tests 可达；via test_snapshot_keeps_budget -> LoopAdvisor.snapshot |
| planner/loop.py | LoopAdvisor.restore | planner/loop.py:208 | `tests/test_autoplan.py:252`<br>`tests/test_autoplan.py:277`<br>`tests/test_planner_astar_budget.py:47` | R3 | tests 可达；via test_breakpoint_snapshot_can_resume -> LoopAdvisor.restore |
| planner/loop.py | LoopAdvisor.default_goal | planner/loop.py:220 | `tests/test_planner_loop.py:103`<br>`tests/test_planner_loop.py:90`<br>`tests/test_planner_loop.py:91`<br>`tests/test_planner_loop.py:92` | R3 | tests 可达；via test_default_goal_selection -> LoopAdvisor.default_goal |
| planner/realize.py | Realization | planner/realize.py:24 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_new_realizers_have_control_and_signal -> realize -> Realization |
| planner/realize.py | Realization.as_dict | planner/realize.py:36 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_breakpoint_passes_when_preapproved -> run_chain -> _run_chain_inner -> Realization.as_dict |
| planner/realize.py | realize | planner/realize.py:346 | `tests/manual_realizers.py:34`<br>`tests/test_autoplan.py:200`<br>`tests/test_autoplan.py:284` | R3 | tests 可达；via test_new_realizers_have_control_and_signal -> realize |
| planner/realize.py | has_realizer | planner/realize.py:356 | `tests/test_autoplan.py:170`<br>`tests/test_autoplan.py:171`<br>`tests/test_autoplan.py:172`<br>`tests/test_autoplan.py:173` | R3 | tests 可达；via test_realizers_cover_expected_primitives -> has_realizer |
| planner/search.py | explain_gap | planner/search.py:245 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_loop_advisor_budget_blocks_further_steps -> LoopAdvisor.advise -> explain_gap |
| providers/pool_control.py | PoolControl.register_pool | providers/pool_control.py:42 | `tests/test_pool_control.py:100`<br>`tests/test_pool_control.py:101`<br>`tests/test_pool_control.py:161`<br>`tests/test_pool_control.py:42` | R3 | tests 可达；via test_pool_control_http_routes -> PoolControl.register_pool |
| providers/pool_control.py | PoolControl.unregister_pool | providers/pool_control.py:54 | `tests/test_pool_control.py:45`<br>`tests/test_pool_control.py:47` | R3 | tests 可达；via test_register_unregister_owner_lifecycle -> PoolControl.unregister_pool |
| providers/pool_control.py | set_pool_control | providers/pool_control.py:212 | `tests/test_pool_control.py:121`<br>`tests/test_pool_control.py:136`<br>`tests/test_pool_control.py:164`<br>`tests/test_pool_control.py:190` | R3 | tests 可达；via test_llm_client_attach_pool_registers_and_detaches -> set_pool_control |
| providers/pool_control.py | register_pool | providers/pool_control.py:226 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_llm_client_attach_pool_registers_and_detaches -> LLMClient.attach_pool -> register_pool |
| providers/pool_control.py | unregister_pool | providers/pool_control.py:230 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_llm_client_attach_pool_registers_and_detaches -> LLMClient.attach_pool -> unregister_pool |
| providers/provider_pool.py | KeyHealth | providers/provider_pool.py:38 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_snapshot_restores_auth_quarantine -> ProviderPool.from_dict -> KeyHealth |
| providers/provider_pool.py | ProviderConflict | providers/provider_pool.py:63 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_pool_exhausted_keeps_existing_error_semantics_and_sends_nothing -> ProviderPool.register_provider -> ProviderConflict |
| providers/provider_pool.py | ProviderEntry | providers/provider_pool.py:147 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_snapshot_restores_auth_quarantine -> ProviderPool.from_dict -> ProviderEntry |
| providers/provider_pool.py | ProviderPool.register_provider | providers/provider_pool.py:235 | `tests/test_pool_control.py:30`<br>`tests/test_wiring_llm.py:148`<br>`tests/test_wiring_llm.py:149`<br>`tests/test_wiring_llm.py:223` | R3 | tests 可达；via test_pool_exhausted_keeps_existing_error_semantics_and_sends_nothing -> ProviderPool.register_provider |
| providers/provider_pool.py | ProviderPool.add_key | providers/provider_pool.py:260 | `tests/test_b10_shared_quota.py:9` | R3 | tests 可达；via test_shared_token_usage_after_report_success -> _pool -> ProviderPool.add_key |
| providers/provider_pool.py | ProviderPool.keys | providers/provider_pool.py:281 | `tests/test_provider_pool.py:388`<br>`tests/test_provider_pool.py:393`<br>`tests/test_wiring_llm.py:154` | R3 | tests 可达；via test_snapshot_roundtrip_keeps_state -> ProviderPool.keys |
| providers/provider_pool.py | ProviderPool.usage_by_intent | providers/provider_pool.py:447 | `tests/test_provider_pool.py:390`<br>`tests/test_wiring_llm.py:181`<br>`tests/test_wiring_llm.py:216` | R3 | tests 可达；via test_snapshot_roundtrip_keeps_state -> ProviderPool.usage_by_intent |
| providers/provider_pool.py | ProviderPool.from_dict | providers/provider_pool.py:476 | `tests/test_provider_pool.py:387`<br>`tests/test_provider_pool.py:412` | R3 | tests 可达；via test_snapshot_restores_auth_quarantine -> ProviderPool.from_dict |
| providers/retry_policy.py | RetryPolicy.is_retryable | providers/retry_policy.py:98 | `tests/test_llm_retry_policy.py:33`<br>`tests/test_llm_retry_policy.py:34`<br>`tests/test_llm_retry_policy.py:74` | R3 | tests 可达；via test_get_retry_policy_reads_runtime_settings -> RetryPolicy.is_retryable |
| providers/shared_quota.py | SharedQuotaLedger | providers/shared_quota.py:22 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_shared_token_usage_after_report_success -> _pool -> __init__ -> SharedQuotaLedger |
| report/pdf.py | weasyprint_available | report/pdf.py:151 | `tests/test_report_pdf.py:76`<br>`tests/test_report_pdf.py:84`<br>`tests/test_report_router.py:84` | R3 | tests 可达；via test_render_pdf_produces_chinese_pdf_bytes -> weasyprint_available |
| retest/retest_service.py | RetestService.register_candidate | retest/retest_service.py:360 | `tests/test_retest.py:104`<br>`tests/test_retest.py:130`<br>`tests/test_retest.py:144`<br>`tests/test_retest.py:157` | R3 | tests 可达；via test_active_retests_dedupe_by_finding -> RetestService.register_candidate |
| retest/retest_service.py | reset_service | retest/retest_service.py:615 | `tests/test_retest.py:85`<br>`tests/test_retest.py:89` | R3 | tests 可达；via service -> reset_service |
| retest/retest_service.py | register_retest_candidate | retest/retest_service.py:623 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_verifier_write_back_registers_retest_candidate -> Verifier.write_back -> register_retest_candidate |
| retest/retest_service.py | retest_finding | retest/retest_service.py:658 | `tests/test_retest.py:111`<br>`tests/test_retest.py:131`<br>`tests/test_retest.py:145`<br>`tests/test_retest.py:160` | R3 | tests 可达；via test_retest_confirmed_counts_and_keeps_status -> retest_finding |
| routers/archive_api.py | reset_service | routers/archive_api.py:94 | `tests/test_wiring_wave3.py:196`<br>`tests/test_wiring_wave3.py:205` | R3 | tests 可达；via test_readonly_endpoints_are_live -> reset_service |
| routers/asset_intercept_api.py | set_policy | routers/asset_intercept_api.py:53 | `tests/test_a4_wired_into_policy.py:397`<br>`tests/test_a4_wired_into_policy.py:403`<br>`tests/test_a4_wired_into_policy.py:527`<br>`tests/test_a4_wired_into_policy.py:534` | R3 | tests 可达；via asset_api -> set_policy |
| routers/asset_intercept_api.py | reset_policy | routers/asset_intercept_api.py:61 | `tests/test_a4_default_chain.py:38`<br>`tests/test_a4_default_chain.py:62` | R3 | tests 可达；via test_approval_flag_on_injects_asset_and_intent_singletons -> reset_policy |
| routers/auth_session_api.py | set_service | routers/auth_session_api.py:103 | `tests/test_auth_session_api.py:63` | R3 | tests 可达；via store -> set_service |
| routers/auth_session_api.py | reset_service | routers/auth_session_api.py:111 | `tests/test_auth_session_api.py:259`<br>`tests/test_auth_session_api.py:67` | R3 | tests 可达；via store -> reset_service |
| routers/b1_tables_api.py | set_conn | routers/b1_tables_api.py:32 | `tests/test_b1_tables.py:69`<br>`tests/test_b1_tables.py:88` | R3 | tests 可达；via test_b1_tables_http_routes -> set_conn |
| routers/company_api.py | set_service | routers/company_api.py:88 | `tests/test_company_api.py:71`<br>`tests/test_company_api.py:83` | R3 | tests 可达；via _reset_service -> set_service |
| routers/conversations_api.py | configure_store | routers/conversations_api.py:115 | `tests/test_conversations.py:473` | R3 | tests 可达；via client -> configure_store |
| routers/conversations_api.py | reset_store | routers/conversations_api.py:123 | `tests/test_conversations.py:481` | R3 | tests 可达；via client -> reset_store |
| routers/conversations_api.py | configure_answer_fn | routers/conversations_api.py:128 | `tests/test_conversations.py:474`<br>`tests/test_conversations.py:482`<br>`tests/test_conversations.py:579`<br>`tests/test_conversations.py:613` | R3 | tests 可达；via client -> configure_answer_fn |
| routers/customtool_api.py | configure | routers/customtool_api.py:72 | `tests/test_custom_tools.py:809`<br>`tests/test_custom_tools.py:854`<br>`tests/test_wiring_wave3.py:116`<br>`tests/test_wiring_wave3.py:138` | R3 | tests 可达；via test_api_custom_tool_lifecycle_and_usage -> configure |
| routers/findings_api.py | set_service | routers/findings_api.py:89 | `tests/test_finding_traffic_auto.py:104`<br>`tests/test_finding_traffic_auto.py:82`<br>`tests/test_findings_api.py:38`<br>`tests/test_findings_api.py:40` | R3 | tests 可达；via test_auto_route_http -> set_service |
| routers/intent_intervention_api.py | set_policy | routers/intent_intervention_api.py:52 | `tests/test_a4_wired_into_policy.py:408`<br>`tests/test_a4_wired_into_policy.py:414`<br>`tests/test_a4_wired_into_policy.py:674`<br>`tests/test_a4_wired_into_policy.py:681` | R3 | tests 可达；via intent_api -> set_policy |
| routers/intent_intervention_api.py | reset_policy | routers/intent_intervention_api.py:60 | `tests/test_a4_default_chain.py:39`<br>`tests/test_a4_default_chain.py:63` | R3 | tests 可达；via test_approval_flag_on_injects_asset_and_intent_singletons -> reset_policy |
| routers/notify_api.py | configure | routers/notify_api.py:87 | `tests/test_notify_channel_api.py:15`<br>`tests/test_wiring_platform.py:368` | R3 | tests 可达；via notify_client -> configure |
| routers/notify_api.py | reset_notifier | routers/notify_api.py:115 | `tests/test_notify_channel_api.py:49`<br>`tests/test_notify_channel_api.py:84`<br>`tests/test_wiring_platform.py:372` | R3 | tests 可达；via test_toggle_delete_and_validation_errors -> reset_notifier |
| routers/notify_api.py | subscribe | routers/notify_api.py:123 | `tests/test_wiring_platform.py:452` | R3 | tests 可达；via test_event_bus_publish_reaches_subscribers -> subscribe |
| routers/scopesentry_api.py | set_service | routers/scopesentry_api.py:65 | `tests/test_scopesentry_sync.py:737` | R3 | tests 可达；via router_client -> set_service |
| routers/scopesentry_api.py | reset_service | routers/scopesentry_api.py:73 | `tests/test_scopesentry_sync.py:743` | R3 | tests 可达；via router_client -> reset_service |
| routers/sidequestion_api.py | default_answer_fn | routers/sidequestion_api.py:44 | `tests/test_wiring_platform.py:728` | R3 | tests 可达；via test_unconfigured_answer_fn_returns_stub_not_error -> default_answer_fn |
| routers/sidequestion_api.py | default_context_provider | routers/sidequestion_api.py:49 | `tests/test_wiring_platform.py:728`<br>`tests/test_wiring_platform.py:749` | R3 | tests 可达；via test_quota_rejection_is_a_record_not_a_crash -> default_context_provider |
| routers/sidequestion_api.py | configure | routers/sidequestion_api.py:70 | `tests/test_wiring_platform.py:635`<br>`tests/test_wiring_platform.py:728`<br>`tests/test_wiring_platform.py:749` | R3 | tests 可达；via sidequestion_client -> configure |
| routers/sidequestion_api.py | reset | routers/sidequestion_api.py:101 | `tests/test_wiring_platform.py:645`<br>`tests/test_wiring_platform.py:727`<br>`tests/test_wiring_platform.py:744`<br>`tests/test_wiring_platform.py:768` | R3 | tests 可达；via sidequestion_client -> reset |
| routers/skillpkg_api.py | reset_service | routers/skillpkg_api.py:91 | `tests/test_skill_install_online.py:194`<br>`tests/test_wiring_wave3.py:197`<br>`tests/test_wiring_wave3.py:206` | R3 | tests 可达；via skill_root -> reset_service |
| routers/trigger_api.py | reset_service | routers/trigger_api.py:91 | `tests/test_wiring_wave3.py:147`<br>`tests/test_wiring_wave3.py:161` | R3 | tests 可达；via test_trigger_create_list_fire_through_http -> reset_service |
| routers/update_api.py | configure | routers/update_api.py:81 | `tests/test_wiring_platform.py:518`<br>`tests/test_wiring_platform.py:600` | R3 | tests 可达；via test_update_check_without_fetcher_is_503 -> configure |
| routers/update_api.py | reset_service | routers/update_api.py:89 | `tests/test_wiring_platform.py:525`<br>`tests/test_wiring_platform.py:606` | R3 | tests 可达；via test_update_check_without_fetcher_is_503 -> reset_service |
| routers/workspace_api.py | reset_store | routers/workspace_api.py:98 | `tests/test_wiring_wave3.py:107`<br>`tests/test_wiring_wave3.py:93` | R3 | tests 可达；via test_workspace_write_list_delete_through_http -> reset_store |
| runtime/action_memory.py | prompt_items | runtime/action_memory.py:291 | `tests/test_action_memory.py:52` | R3 | tests 可达；via test_dedupes_by_fingerprint_and_keeps_first_step -> prompt_items |
| runtime/agent_registry.py | set_agent_registry | runtime/agent_registry.py:673 | `tests/test_a2_taskmeta_resolution.py:30`<br>`tests/test_a2_taskmeta_resolution.py:44`<br>`tests/test_agent_registry.py:187`<br>`tests/test_agent_registry.py:197` | R3 | tests 可达；via test_task_llm_resolution_http_uses_registry -> set_agent_registry |
| runtime/asset_dsl.py | count_dsl | runtime/asset_dsl.py:588 | `tests/test_asset_dsl.py:237`<br>`tests/test_asset_dsl.py:370` | R3 | tests 可达；via test_bare_text_searches_all_text_columns -> count_dsl |
| runtime/asset_dsl.py | query_dsl | runtime/asset_dsl.py:600 | `tests/test_asset_dsl.py:140`<br>`tests/test_asset_dsl.py:159`<br>`tests/test_asset_dsl.py:167`<br>`tests/test_asset_dsl.py:171` | R3 | tests 可达；via test_alias_normalises_in_ast_sql_and_validation -> query_dsl |
| runtime/asset_graph.py | Asset.layer | runtime/asset_graph.py:387 | `tests/test_asset_graph.py:137`<br>`tests/test_asset_graph.py:247` | R3 | tests 可达；via test_upsert_endpoint_merges_params_by_location_and_name -> Asset.layer |
| runtime/asset_graph.py | Asset.host | runtime/asset_graph.py:428 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_build_relations_edges_and_direction -> AssetGraph.build_relations -> Asset.host |
| runtime/asset_graph.py | Asset.from_dict | runtime/asset_graph.py:544 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_serialization_roundtrip_keeps_assets_and_dedupe -> AssetGraph.from_dict -> Asset.from_dict |
| runtime/asset_graph.py | Company.from_dict | runtime/asset_graph.py:614 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_serialization_roundtrip_keeps_assets_and_dedupe -> AssetGraph.from_dict -> Company.from_dict |
| runtime/asset_graph.py | Relation | runtime/asset_graph.py:626 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_build_relations_edges_and_direction -> AssetGraph.build_relations -> Relation |
| runtime/asset_graph.py | AssetGraph.resolve_company | runtime/asset_graph.py:817 | `tests/test_asset_graph.py:287`<br>`tests/test_asset_graph.py:300`<br>`tests/test_asset_graph.py:308`<br>`tests/test_asset_graph.py:309` | R3 | tests 可达；via test_company_merge_by_same_c_segment -> AssetGraph.resolve_company |
| runtime/asset_graph.py | AssetGraph.upsert_many | runtime/asset_graph.py:1063 | `tests/test_asset_graph.py:466`<br>`tests/test_asset_graph.py:475` | R3 | tests 可达；via test_attach_evidence_and_upsert_many -> AssetGraph.upsert_many |
| runtime/asset_graph.py | AssetGraph.attach_evidence | runtime/asset_graph.py:1086 | `tests/test_asset_graph.py:459`<br>`tests/test_asset_graph.py:461`<br>`tests/test_asset_graph.py:486` | R3 | tests 可达；via test_attach_evidence_and_upsert_many -> AssetGraph.attach_evidence |
| runtime/asset_graph.py | AssetGraph.delete_by_task | runtime/asset_graph.py:1113 | `tests/test_asset_graph.py:383` | R3 | tests 可达；via test_delete_by_task_keeps_shared_asset -> AssetGraph.delete_by_task |
| runtime/asset_graph.py | AssetGraph.delete_by_company | runtime/asset_graph.py:1132 | `tests/test_asset_graph.py:367`<br>`tests/test_asset_graph.py:398` | R3 | tests 可达；via test_delete_by_company_removes_only_that_subject -> AssetGraph.delete_by_company |
| runtime/asset_graph.py | AssetGraph.delete_by_host | runtime/asset_graph.py:1144 | `tests/test_asset_graph.py:363`<br>`tests/test_asset_graph.py:406`<br>`tests/test_asset_graph.py:414` | R3 | tests 可达；via test_delete_by_host_counts_by_type -> AssetGraph.delete_by_host |
| runtime/asset_graph.py | AssetGraph.delete_by_ids | runtime/asset_graph.py:1160 | `tests/test_asset_graph.py:421` | R3 | tests 可达；via test_delete_by_ids_removes_exact_rows -> AssetGraph.delete_by_ids |
| runtime/asset_graph.py | AssetGraph.build_relations | runtime/asset_graph.py:1167 | `tests/test_asset_graph.py:326`<br>`tests/test_asset_graph.py:356`<br>`tests/test_asset_graph.py:362`<br>`tests/test_asset_graph.py:364` | R3 | tests 可达；via test_build_relations_edges_and_direction -> AssetGraph.build_relations |
| runtime/asset_graph.py | AssetGraph.to_dict | runtime/asset_graph.py:1273 | `tests/test_asset_graph.py:281`<br>`tests/test_asset_graph.py:367`<br>`tests/test_asset_graph.py:488`<br>`tests/test_asset_graph.py:493` | R3 | tests 可达；via test_company_merge_by_same_icp -> AssetGraph.to_dict |
| runtime/asset_graph.py | AssetGraph.from_dict | runtime/asset_graph.py:1281 | `tests/test_asset_graph.py:489`<br>`tests/test_asset_graph.py:499`<br>`tests/test_attack_matrix.py:437` | R3 | tests 可达；via test_serialization_roundtrip_keeps_assets_and_dedupe -> AssetGraph.from_dict |
| runtime/asset_graph.py | MatrixBridge | runtime/asset_graph.py:1329 | `tests/test_attack_matrix.py:408` | R3 | tests 可达；via test_bridge_feeds_asset_graph_and_writes_back -> MatrixBridge |
| runtime/asset_graph.py | MatrixBridge.sync | runtime/asset_graph.py:1351 | `tests/test_attack_matrix.py:412`<br>`tests/test_attack_matrix.py:422` | R3 | tests 可达；via test_bridge_feeds_asset_graph_and_writes_back -> MatrixBridge.sync |
| runtime/asset_graph.py | MatrixBridge.next_cell | runtime/asset_graph.py:1362 | `tests/test_attack_matrix.py:441` | R3 | tests 可达；via test_bridge_feeds_asset_graph_and_writes_back -> MatrixBridge.next_cell |
| runtime/asset_graph.py | MatrixBridge.state_counts | runtime/asset_graph.py:1370 | `tests/test_attack_matrix.py:444` | R3 | tests 可达；via test_bridge_feeds_asset_graph_and_writes_back -> MatrixBridge.state_counts |
| runtime/asset_graph.py | MatrixBridge.cells_for | runtime/asset_graph.py:1373 | `tests/test_attack_matrix.py:434` | R3 | tests 可达；via test_bridge_feeds_asset_graph_and_writes_back -> MatrixBridge.cells_for |
| runtime/asset_graph.py | assets_to_ledger | runtime/asset_graph.py:1378 | `tests/test_attack_matrix.py:447`<br>`tests/test_attack_matrix.py:450` | R3 | tests 可达；via test_bridge_feeds_asset_graph_and_writes_back -> assets_to_ledger |
| runtime/asset_service.py | set_asset_graph | runtime/asset_service.py:77 | `tests/test_chat_mentions_upload.py:494`<br>`tests/test_chat_mentions_upload.py:508`<br>`tests/test_task_assets_view.py:50`<br>`tests/test_task_assets_view.py:67` | R3 | tests 可达；via test_default_registry_really_reads_asset_graph -> set_asset_graph |
| runtime/asset_service.py | set_enrich_defaults | runtime/asset_service.py:91 | `tests/test_wiring_assets.py:224`<br>`tests/test_wiring_assets.py:354`<br>`tests/test_wiring_assets.py:397`<br>`tests/test_wiring_assets.py:455` | R3 | tests 可达；via _clean_globals -> set_enrich_defaults |
| runtime/attack_matrix.py | MatrixError | runtime/attack_matrix.py:46 | `tests/test_attack_matrix.py:124`<br>`tests/test_attack_matrix.py:161`<br>`tests/test_attack_matrix.py:163`<br>`tests/test_attack_matrix.py:246` | R3 | tests 可达；via test_cell_eligible_reports_missing_prereq -> MatrixError |
| runtime/attack_matrix.py | IllegalCellTransition | runtime/attack_matrix.py:50 | `tests/test_attack_matrix.py:194`<br>`tests/test_attack_matrix.py:213`<br>`tests/test_attack_matrix.py:232`<br>`tests/test_attack_matrix.py:234` | R3 | tests 可达；via test_abandoned_requires_reason -> IllegalCellTransition |
| runtime/attack_matrix.py | CellState | runtime/attack_matrix.py:59 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_abandoned_requires_reason -> MatrixLedger.add_cells -> MatrixCell.from_dict -> CellState |
| runtime/attack_matrix.py | TestKind | runtime/attack_matrix.py:76 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_cell_eligible_reports_missing_prereq -> cell_eligible -> coerce_kind -> TestKind |
| runtime/attack_matrix.py | coerce_kind | runtime/attack_matrix.py:135 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_cell_eligible_reports_missing_prereq -> cell_eligible -> coerce_kind |
| runtime/attack_matrix.py | cell_key | runtime/attack_matrix.py:175 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_frontier_empty_after_all_closed -> generate_cells -> cell_key |
| runtime/attack_matrix.py | cell_eligible | runtime/attack_matrix.py:265 | `tests/test_attack_matrix.py:100`<br>`tests/test_attack_matrix.py:103`<br>`tests/test_attack_matrix.py:106`<br>`tests/test_attack_matrix.py:110` | R3 | tests 可达；via test_cell_eligible_reports_missing_prereq -> cell_eligible |
| runtime/attack_matrix.py | MatrixCell | runtime/attack_matrix.py:286 | `tests/test_attack_matrix.py:192`<br>`tests/test_attack_matrix.py:210`<br>`tests/test_attack_matrix.py:226`<br>`tests/test_attack_matrix.py:227` | R3 | tests 可达；via test_abandoned_requires_reason -> MatrixCell |
| runtime/attack_matrix.py | MatrixCell.key | runtime/attack_matrix.py:312 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_abandoned_requires_reason -> MatrixLedger.add_cells -> MatrixCell.key |
| runtime/attack_matrix.py | MatrixCell.as_dict | runtime/attack_matrix.py:318 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_abandoned_requires_reason -> MatrixLedger.add_cells -> MatrixCell.as_dict |
| runtime/attack_matrix.py | MatrixCell.from_dict | runtime/attack_matrix.py:328 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_abandoned_requires_reason -> MatrixLedger.add_cells -> MatrixCell.from_dict |
| runtime/attack_matrix.py | generate_cells | runtime/attack_matrix.py:360 | `tests/test_attack_matrix.py:130`<br>`tests/test_attack_matrix.py:140`<br>`tests/test_attack_matrix.py:148`<br>`tests/test_attack_matrix.py:170` | R3 | tests 可达；via test_frontier_empty_after_all_closed -> generate_cells |
| runtime/attack_matrix.py | matrix_budget | runtime/attack_matrix.py:392 | `tests/test_attack_matrix.py:156`<br>`tests/test_attack_matrix.py:157`<br>`tests/test_attack_matrix.py:158`<br>`tests/test_attack_matrix.py:162` | R3 | tests 可达；via test_bridge_feeds_asset_graph_and_writes_back -> matrix_budget |
| runtime/attack_matrix.py | fallback_budget | runtime/attack_matrix.py:407 | `tests/test_attack_matrix.py:159`<br>`tests/test_attack_matrix.py:160` | R3 | tests 可达；via test_matrix_budget_is_twenty_percent -> fallback_budget |
| runtime/attack_matrix.py | MatrixLedger | runtime/attack_matrix.py:417 | `tests/test_attack_matrix.py:146`<br>`tests/test_attack_matrix.py:183`<br>`tests/test_attack_matrix.py:185`<br>`tests/test_attack_matrix.py:191` | R3 | tests 可达；via test_abandoned_requires_reason -> MatrixLedger |
| runtime/attack_matrix.py | MatrixLedger.add_cells | runtime/attack_matrix.py:440 | `tests/test_attack_matrix.py:147`<br>`tests/test_attack_matrix.py:148`<br>`tests/test_attack_matrix.py:192`<br>`tests/test_attack_matrix.py:210` | R3 | tests 可达；via test_abandoned_requires_reason -> MatrixLedger.add_cells |
| runtime/attack_matrix.py | MatrixLedger.from_assets | runtime/attack_matrix.py:461 | `tests/test_attack_matrix.py:87` | R3 | tests 可达；via test_no_assets_no_cells -> MatrixLedger.from_assets |
| runtime/attack_matrix.py | MatrixLedger.get | runtime/attack_matrix.py:474 | `tests/test_attack_matrix.py:196`<br>`tests/test_attack_matrix.py:202`<br>`tests/test_attack_matrix.py:215`<br>`tests/test_attack_matrix.py:218` | R3 | tests 可达；via test_abandoned_requires_reason -> MatrixLedger.get |
| runtime/attack_matrix.py | MatrixLedger.cells | runtime/attack_matrix.py:477 | `tests/test_attack_matrix.py:332`<br>`tests/test_attack_matrix.py:341` | R3 | tests 可达；via test_json_roundtrip_keeps_state_and_budget -> MatrixLedger.cells |
| runtime/attack_matrix.py | MatrixLedger.cell_ids_for | runtime/attack_matrix.py:480 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_bridge_feeds_asset_graph_and_writes_back -> MatrixBridge.cells_for -> MatrixLedger.cell_ids_for |
| runtime/attack_matrix.py | MatrixLedger.counts | runtime/attack_matrix.py:483 | `tests/test_attack_matrix.py:281` | R3 | tests 可达；via test_frontier_empty_after_all_closed -> MatrixLedger.counts |
| runtime/attack_matrix.py | MatrixLedger.remaining | runtime/attack_matrix.py:490 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_bridge_feeds_asset_graph_and_writes_back -> MatrixBridge.sync -> MatrixLedger.remaining |
| runtime/attack_matrix.py | MatrixLedger.next_cell | runtime/attack_matrix.py:529 | `tests/test_attack_matrix.py:198`<br>`tests/test_attack_matrix.py:262`<br>`tests/test_attack_matrix.py:285`<br>`tests/test_attack_matrix.py:295` | R3 | tests 可达；via test_blocked_can_be_requeued -> MatrixLedger.next_cell |
| runtime/attack_matrix.py | MatrixLedger.claim | runtime/attack_matrix.py:547 | `tests/test_attack_matrix.py:212`<br>`tests/test_attack_matrix.py:230`<br>`tests/test_attack_matrix.py:241`<br>`tests/test_attack_matrix.py:254` | R3 | tests 可达；via test_abandoned_requires_reason -> MatrixLedger.claim |
| runtime/attack_matrix.py | MatrixLedger.mark_done | runtime/attack_matrix.py:566 | `tests/test_attack_matrix.py:195`<br>`tests/test_attack_matrix.py:201`<br>`tests/test_attack_matrix.py:231`<br>`tests/test_attack_matrix.py:233` | R3 | tests 可达；via test_budget_exhaustion_does_not_fake_done -> MatrixLedger.mark_done |
| runtime/attack_matrix.py | MatrixLedger.mark_blocked | runtime/attack_matrix.py:586 | `tests/test_attack_matrix.py:235`<br>`tests/test_attack_matrix.py:242`<br>`tests/test_attack_matrix.py:255`<br>`tests/test_attack_matrix.py:280` | R3 | tests 可达；via test_blocked_can_be_requeued -> MatrixLedger.mark_blocked |
| runtime/attack_matrix.py | MatrixLedger.mark_abandoned | runtime/attack_matrix.py:599 | `tests/test_attack_matrix.py:214`<br>`tests/test_attack_matrix.py:217`<br>`tests/test_attack_matrix.py:237`<br>`tests/test_attack_matrix.py:278` | R3 | tests 可达；via test_abandoned_requires_reason -> MatrixLedger.mark_abandoned |
| runtime/attack_matrix.py | MatrixLedger.requeue | runtime/attack_matrix.py:616 | `tests/test_attack_matrix.py:239`<br>`tests/test_attack_matrix.py:257` | R3 | tests 可达；via test_blocked_can_be_requeued -> MatrixLedger.requeue |
| runtime/attack_matrix.py | MatrixLedger.to_dict | runtime/attack_matrix.py:631 | `tests/test_attack_matrix.py:325`<br>`tests/test_attack_matrix.py:329` | R3 | tests 可达；via test_json_roundtrip_keeps_state_and_budget -> MatrixLedger.to_dict |
| runtime/attack_matrix.py | MatrixLedger.from_dict | runtime/attack_matrix.py:639 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_json_roundtrip_keeps_state_and_budget -> MatrixLedger.from_json -> MatrixLedger.from_dict |
| runtime/attack_matrix.py | MatrixLedger.from_json | runtime/attack_matrix.py:661 | `tests/test_attack_matrix.py:327` | R3 | tests 可达；via test_json_roundtrip_keeps_state_and_budget -> MatrixLedger.from_json |
| runtime/authz_compare.py | DictResolver | runtime/authz_compare.py:125 | `tests/test_authz_compare.py:244` | R3 | tests 可达；via test_compare_without_sessions_is_inconclusive -> DictResolver |
| runtime/business_rules.py | Step | runtime/business_rules.py:50 | `tests/test_business_rules.py:129`<br>`tests/test_business_rules.py:132`<br>`tests/test_business_rules.py:134`<br>`tests/test_business_rules.py:136` | R3 | tests 可达；via test_4xx_is_not_a_violation -> Step |
| runtime/business_rules.py | Step.as_dict | runtime/business_rules.py:60 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_4xx_is_not_a_violation -> check_sequence -> _make_hit -> Step.as_dict |
| runtime/business_rules.py | Hit | runtime/business_rules.py:72 | `tests/test_business_rules.py:211` | R3 | tests 可达；via test_hit_carries_request_response_invariant_and_events -> Hit |
| runtime/business_rules.py | check_sequence | runtime/business_rules.py:240 | `tests/test_business_rules.py:147`<br>`tests/test_business_rules.py:155`<br>`tests/test_business_rules.py:166`<br>`tests/test_business_rules.py:180` | R3 | tests 可达；via test_4xx_is_not_a_violation -> check_sequence |
| runtime/business_rules.py | summarize | runtime/business_rules.py:397 | `tests/test_business_rules.py:230` | R3 | tests 可达；via test_summary_groups_by_invariant -> summarize |
| runtime/business_rules.py | to_events | runtime/business_rules.py:411 | `tests/test_business_rules.py:219` | R3 | tests 可达；via test_hit_carries_request_response_invariant_and_events -> to_events |
| runtime/coldgraph.py | is_cold | runtime/coldgraph.py:646 | `tests/test_coldgraph.py:100`<br>`tests/test_coldgraph.py:106`<br>`tests/test_coldgraph.py:111`<br>`tests/test_coldgraph.py:112` | R3 | tests 可达；via test_illegal_arguments_raise -> is_cold |
| runtime/coldgraph.py | stamp_ops | runtime/coldgraph.py:700 | `tests/test_coldgraph.py:179` | R3 | tests 可达；via test_stamp_ops_stamps_once_and_clears_revived_nodes -> stamp_ops |
| runtime/coldgraph.py | cold_nodes | runtime/coldgraph.py:806 | `tests/test_coldgraph.py:123`<br>`tests/test_coldgraph.py:144`<br>`tests/test_coldgraph.py:150`<br>`tests/test_coldgraph.py:155` | R3 | tests 可达；via test_cold_nodes_keeps_live_chain_hot_and_picks_settled_branches -> cold_nodes |
| runtime/compaction.py | empty_state | runtime/compaction.py:313 | `tests/test_b2_worker_compaction_wiring.py:16` | R3 | tests 可达；via test_compaction_and_coldgraph_public_api -> empty_state |
| runtime/compaction.py | apply_compaction | runtime/compaction.py:971 | `tests/test_compaction.py:469`<br>`tests/test_compaction.py:479`<br>`tests/test_compaction.py:492` | R3 | tests 可达；via test_apply_compaction_bookkeeping -> apply_compaction |
| runtime/dispatch.py | DispatchConfig.as_dict | runtime/dispatch.py:223 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_stagnation_marks_task_and_hands_off_to_timeout_chain -> TickScheduler.stats -> DispatchConfig.as_dict |
| runtime/dispatch.py | DispatchStateStore.records | runtime/dispatch.py:533 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_sqlite_dispatch_state_survives_reopen_without_duplicate -> DispatchStateStore.dispatched_ids -> DispatchStateStore.records |
| runtime/dispatch.py | DispatchStateStore.dispatched_ids | runtime/dispatch.py:536 | `tests/test_engine_timeout.py:563` | R3 | tests 可达；via test_sqlite_dispatch_state_survives_reopen_without_duplicate -> DispatchStateStore.dispatched_ids |
| runtime/dispatch.py | DispatchStateStore.reset_stale | runtime/dispatch.py:540 | `tests/test_engine_timeout.py:567` | R3 | tests 可达；via test_sqlite_dispatch_state_survives_reopen_without_duplicate -> DispatchStateStore.reset_stale |
| runtime/dispatch.py | DispatchStateStore.close | runtime/dispatch.py:554 | `tests/test_engine_timeout.py:588` | R3 | tests 可达；via test_dispatch_store_implementations_agree -> DispatchStateStore.close |
| runtime/dispatch.py | MemoryDispatchStateStore.records | runtime/dispatch.py:609 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_stagnation_marks_task_and_hands_off_to_timeout_chain -> TickScheduler.stats -> MemoryDispatchStateStore.records |
| runtime/dispatch.py | SQLiteDispatchStateStore.records | runtime/dispatch.py:734 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_stagnation_marks_task_and_hands_off_to_timeout_chain -> TickScheduler.stats -> SQLiteDispatchStateStore.records |
| runtime/dispatch.py | SQLiteDispatchStateStore.close | runtime/dispatch.py:739 | `tests/test_engine_timeout.py:560`<br>`tests/test_engine_timeout.py:570`<br>`tests/test_engine_timeout.py:588` | R3 | tests 可达；via test_dispatch_store_implementations_agree -> SQLiteDispatchStateStore.close |
| runtime/dispatch.py | StagnationState.as_dict | runtime/dispatch.py:1047 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_tick_reports_heartbeat_dispatch_and_timeouts_together -> TickScheduler.tick -> StagnationState.as_dict |
| runtime/dispatch.py | DispatchStats.as_dict | runtime/dispatch.py:1074 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_stagnation_marks_task_and_hands_off_to_timeout_chain -> TickScheduler.stats -> DispatchStats.as_dict |
| runtime/dispatch.py | TickReport | runtime/dispatch.py:1087 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_tick_reports_heartbeat_dispatch_and_timeouts_together -> TickScheduler.tick -> TickReport |
| runtime/dispatch.py | TickScheduler.drain_events | runtime/dispatch.py:1147 | `tests/test_engine_timeout.py:694` | R3 | tests 可达；via test_stagnation_marks_task_and_hands_off_to_timeout_chain -> TickScheduler.drain_events |
| runtime/dispatch.py | TickScheduler.heartbeat_stale | runtime/dispatch.py:1166 | `tests/test_engine_timeout.py:710`<br>`tests/test_engine_timeout.py:714` | R3 | tests 可达；via test_heartbeat_respects_interval_and_reports_stale -> TickScheduler.heartbeat_stale |
| runtime/dispatch.py | TickScheduler.tick | runtime/dispatch.py:1270 | `tests/test_engine_timeout.py:731` | R3 | tests 可达；via test_tick_reports_heartbeat_dispatch_and_timeouts_together -> TickScheduler.tick |
| runtime/dispatch.py | TickScheduler.stats | runtime/dispatch.py:1301 | `tests/test_engine_timeout.py:696`<br>`tests/test_engine_timeout.py:739` | R3 | tests 可达；via test_stagnation_marks_task_and_hands_off_to_timeout_chain -> TickScheduler.stats |
| runtime/engine_control.py | drop_reason | runtime/engine_control.py:167 | `tests/test_engine_control.py:52`<br>`tests/test_engine_control.py:53`<br>`tests/test_engine_control.py:54`<br>`tests/test_engine_control.py:55` | R3 | tests 可达；via test_drop_reason_groups_by_cause -> drop_reason |
| runtime/engine_control.py | EngineControl.start | runtime/engine_control.py:418 | `tests/test_a1_engine_residual_wiring.py:20` | R3 | tests 可达；via test_engine_control_and_orchestrator_public_api -> EngineControl.start |
| runtime/engine_control.py | EngineControl.begin_delete | runtime/engine_control.py:476 | `tests/test_engine_control.py:121`<br>`tests/test_task_control_llm.py:96` | R3 | tests 可达；via test_pause_resume_delete_barrier_and_cancel -> EngineControl.begin_delete |
| runtime/engine_control.py | EngineControl.abort_delete | runtime/engine_control.py:491 | `tests/test_engine_control.py:126` | R3 | tests 可达；via test_pause_resume_delete_barrier_and_cancel -> EngineControl.abort_delete |
| runtime/engine_control.py | EngineControl.is_paused | runtime/engine_control.py:503 | `tests/test_a1_engine_residual_wiring.py:22`<br>`tests/test_engine_control.py:115`<br>`tests/test_task_control_llm.py:199`<br>`tests/test_task_control_llm.py:76` | R3 | tests 可达；via test_engine_control_and_orchestrator_public_api -> EngineControl.is_paused |
| runtime/engine_control.py | EngineControl.last_activity | runtime/engine_control.py:525 | `tests/test_engine_control.py:111` | R3 | tests 可达；via test_pause_resume_delete_barrier_and_cancel -> EngineControl.last_activity |
| runtime/engine_control.py | EngineControl.idle_seconds | runtime/engine_control.py:530 | `tests/test_engine_control.py:130` | R3 | tests 可达；via test_pause_resume_delete_barrier_and_cancel -> EngineControl.idle_seconds |
| runtime/engine_control.py | EngineControl.heartbeat_stale | runtime/engine_control.py:537 | `tests/test_engine_control.py:131`<br>`tests/test_engine_control.py:150` | R3 | tests 可达；via test_llm_call_tracking_and_rounds_and_drops -> EngineControl.heartbeat_stale |
| runtime/engine_control.py | EngineControl.active_llm_calls | runtime/engine_control.py:558 | `tests/test_engine_control.py:139` | R3 | tests 可达；via test_llm_call_tracking_and_rounds_and_drops -> EngineControl.active_llm_calls |
| runtime/engine_control.py | EngineControl.next_planner_round | runtime/engine_control.py:563 | `tests/test_engine_control.py:143`<br>`tests/test_engine_control.py:144` | R3 | tests 可达；via test_llm_call_tracking_and_rounds_and_drops -> EngineControl.next_planner_round |
| runtime/engine_control.py | EngineControl.register_exec | runtime/engine_control.py:571 | `tests/test_engine_control.py:109`<br>`tests/test_engine_control.py:156`<br>`tests/test_engine_control.py:157` | R3 | tests 可达；via test_cancel_generation_prevents_stale_clear -> EngineControl.register_exec |
| runtime/engine_control.py | EngineControl.clear_exec | runtime/engine_control.py:584 | `tests/test_engine_control.py:159`<br>`tests/test_engine_control.py:162` | R3 | tests 可达；via test_cancel_generation_prevents_stale_clear -> EngineControl.clear_exec |
| runtime/engine_control.py | EngineControl.cancel_exec | runtime/engine_control.py:595 | `tests/test_engine_control.py:160` | R3 | tests 可达；via test_cancel_generation_prevents_stale_clear -> EngineControl.cancel_exec |
| runtime/engine_control.py | EngineControl.bump_drop | runtime/engine_control.py:612 | `tests/test_engine_control.py:145`<br>`tests/test_engine_control.py:146` | R3 | tests 可达；via test_llm_call_tracking_and_rounds_and_drops -> EngineControl.bump_drop |
| runtime/engine_control.py | EngineControl.drop_counts | runtime/engine_control.py:622 | `tests/test_engine_control.py:147` | R3 | tests 可达；via test_llm_call_tracking_and_rounds_and_drops -> EngineControl.drop_counts |
| runtime/engine_control.py | EngineControl.empty_turn_stats | runtime/engine_control.py:649 | `tests/test_engine_control.py:100`<br>`tests/test_engine_control.py:98` | R3 | tests 可达；via test_observe_empty_turn_limit_and_reset -> EngineControl.empty_turn_stats |
| runtime/engine_control.py | set_engine_control | runtime/engine_control.py:689 | `tests/test_engine_control.py:212`<br>`tests/test_engine_control.py:219`<br>`tests/test_pool_control.py:166`<br>`tests/test_pool_control.py:192` | R3 | tests 可达；via test_reasoner_retries_thinking_only_turn_with_nudge -> set_engine_control |
| runtime/engine_timeout.py | DeadlineConfig.as_dict | runtime/engine_timeout.py:262 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_drain_timeout_forces_settle_and_counts_late_results -> TimeoutChain.stats -> DeadlineConfig.as_dict |
| runtime/engine_timeout.py | TaskDeadline.active | runtime/engine_timeout.py:375 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_expired_deadline_remaining_is_zero_never_negative -> TaskDeadline.expired -> TaskDeadline.active |
| runtime/engine_timeout.py | TaskDeadline.expired | runtime/engine_timeout.py:384 | `tests/test_engine_timeout.py:297`<br>`tests/test_engine_timeout.py:308` | R3 | tests 可达；via test_expired_deadline_remaining_is_zero_never_negative -> TaskDeadline.expired |
| runtime/engine_timeout.py | TerminalStore.all | runtime/engine_timeout.py:586 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_drain_timeout_forces_settle_and_counts_late_results -> TimeoutChain.stats -> TerminalStore.all |
| runtime/engine_timeout.py | MemoryTerminalStore.all | runtime/engine_timeout.py:618 | `tests/test_engine_timeout.py:202` | R3 | tests 可达；via test_repeated_timeout_finalizes_exactly_once -> MemoryTerminalStore.all |
| runtime/engine_timeout.py | SQLiteTerminalStore.forget | runtime/engine_timeout.py:696 | `tests/test_engine_timeout.py:407` | R3 | tests 可达；via test_sqlite_terminal_store_claims_once_across_reopen -> SQLiteTerminalStore.forget |
| runtime/engine_timeout.py | SQLiteTerminalStore.all | runtime/engine_timeout.py:701 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_drain_timeout_forces_settle_and_counts_late_results -> TimeoutChain.stats -> SQLiteTerminalStore.all |
| runtime/engine_timeout.py | SQLiteTerminalStore.close | runtime/engine_timeout.py:706 | `tests/test_engine_timeout.py:401`<br>`tests/test_engine_timeout.py:409` | R3 | tests 可达；via test_sqlite_terminal_store_claims_once_across_reopen -> SQLiteTerminalStore.close |
| runtime/engine_timeout.py | ResultAccount | runtime/engine_timeout.py:841 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_drain_timeout_forces_settle_and_counts_late_results -> TimeoutChain.record_result -> ResultAccount |
| runtime/engine_timeout.py | TimeoutChain.drain_events | runtime/engine_timeout.py:1006 | `tests/test_engine_timeout.py:253`<br>`tests/test_engine_timeout.py:695` | R3 | tests 可达；via test_drain_timeout_forces_settle_and_counts_late_results -> TimeoutChain.drain_events |
| runtime/engine_timeout.py | TimeoutChain.begin_operation | runtime/engine_timeout.py:1112 | `tests/test_engine_timeout.py:274` | R3 | tests 可达；via test_settling_stops_further_dispatch -> TimeoutChain.begin_operation |
| runtime/engine_timeout.py | TimeoutChain.can_dispatch | runtime/engine_timeout.py:1146 | `tests/test_engine_timeout.py:268`<br>`tests/test_engine_timeout.py:273` | R3 | tests 可达；via test_settling_stops_further_dispatch -> TimeoutChain.can_dispatch |
| runtime/engine_timeout.py | TimeoutChain.record_result | runtime/engine_timeout.py:1157 | `tests/test_engine_timeout.py:247` | R3 | tests 可达；via test_drain_timeout_forces_settle_and_counts_late_results -> TimeoutChain.record_result |
| runtime/engine_timeout.py | TimeoutChain.stats | runtime/engine_timeout.py:1399 | `tests/test_engine_timeout.py:126`<br>`tests/test_engine_timeout.py:251`<br>`tests/test_engine_timeout.py:697` | R3 | tests 可达；via test_drain_timeout_forces_settle_and_counts_late_results -> TimeoutChain.stats |
| runtime/exploration.py | GraphNode.summary | runtime/exploration.py:255 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_every_state_is_reachable -> ExplorationGraph.soft_delete_intent -> GraphNode.summary |
| runtime/exploration.py | ActivityRecord.as_dict | runtime/exploration.py:303 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_activity_export_import_roundtrip -> ExplorationGraph.activity_export -> ActivityRecord.as_dict |
| runtime/exploration.py | SessionRecord.is_open | runtime/exploration.py:333 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_cancel_intent_keeps_facts_and_closes_session -> ExplorationGraph.session_open -> SessionRecord.as_dict -> SessionRecord.is_open |
| runtime/exploration.py | SessionRecord.as_dict | runtime/exploration.py:337 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_cancel_intent_keeps_facts_and_closes_session -> ExplorationGraph.session_open -> SessionRecord.as_dict |
| runtime/exploration.py | MainSegment.as_dict | runtime/exploration.py:356 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_segment_switch_routes_new_activities -> ExplorationGraph.segment_close -> MainSegment.as_dict |
| runtime/exploration.py | IntentCleanup | runtime/exploration.py:382 | `tests/test_exploration.py:147` | R3 | tests 可达；via test_cancel_intent_keeps_facts_and_closes_session -> IntentCleanup |
| runtime/exploration.py | FindingLineage | runtime/exploration.py:395 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_extremes_do_not_blow_up -> ExplorationGraph.finding_lineage -> FindingLineage |
| runtime/exploration.py | state_rank | runtime/exploration.py:424 | `tests/test_exploration.py:780`<br>`tests/test_exploration.py:781`<br>`tests/test_exploration.py:782` | R3 | tests 可达；via test_state_machine_helpers_are_consistent -> state_rank |
| runtime/exploration.py | describe_transitions | runtime/exploration.py:432 | `tests/test_exploration.py:772` | R3 | tests 可达；via test_state_machine_helpers_are_consistent -> describe_transitions |
| runtime/exploration.py | summarize_activity | runtime/exploration.py:438 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_activity_export_import_roundtrip -> ExplorationGraph.activity_digest -> summarize_activity |
| runtime/exploration.py | format_lineage | runtime/exploration.py:463 | `tests/test_exploration.py:671`<br>`tests/test_exploration.py:690` | R3 | tests 可达；via test_lineage_backtracks_evidence_attempt_intent_asset -> format_lineage |
| runtime/exploration.py | build_finding_lineage | runtime/exploration.py:468 | `tests/test_exploration.py:658`<br>`tests/test_exploration.py:691` | R3 | tests 可达；via test_lineage_backtracks_evidence_attempt_intent_asset -> build_finding_lineage |
| runtime/exploration.py | ExplorationGraph.add_goal | runtime/exploration.py:733 | `tests/test_exploration.py:748` | R3 | tests 可达；via test_graph_topology_records_every_fact_family -> ExplorationGraph.add_goal |
| runtime/exploration.py | ExplorationGraph.add_attempt | runtime/exploration.py:741 | `tests/test_exploration.py:62` | R3 | tests 可达；via test_cancel_intent_keeps_facts_and_closes_session -> build_finding -> ExplorationGraph.add_attempt |
| runtime/exploration.py | ExplorationGraph.add_evidence | runtime/exploration.py:749 | `tests/test_exploration.py:63` | R3 | tests 可达；via test_cancel_intent_keeps_facts_and_closes_session -> build_finding -> ExplorationGraph.add_evidence |
| runtime/exploration.py | ExplorationGraph.add_asset | runtime/exploration.py:761 | `tests/test_exploration.py:59` | R3 | tests 可达；via test_cancel_intent_keeps_facts_and_closes_session -> build_finding -> ExplorationGraph.add_asset |
| runtime/exploration.py | ExplorationGraph.add_finding | runtime/exploration.py:768 | `tests/test_exploration.py:64`<br>`tests/test_rerun_asset_refs.py:39` | R3 | tests 可达；via test_cancel_intent_keeps_facts_and_closes_session -> build_finding -> ExplorationGraph.add_finding |
| runtime/exploration.py | ExplorationGraph.add_hypothesis | runtime/exploration.py:785 | `tests/test_exploration.py:729` | R3 | tests 可达；via test_graph_topology_records_every_fact_family -> ExplorationGraph.add_hypothesis |
| runtime/exploration.py | ExplorationGraph.get_node | runtime/exploration.py:804 | `tests/test_exploration.py:120`<br>`tests/test_exploration.py:314`<br>`tests/test_exploration.py:745`<br>`tests/test_exploration.py:766` | R3 | tests 可达；via test_block_intent_records_reason_and_blocker_fact -> ExplorationGraph.get_node |
| runtime/exploration.py | ExplorationGraph.edges | runtime/exploration.py:812 | `tests/test_exploration.py:750` | R3 | tests 可达；via test_graph_topology_records_every_fact_family -> ExplorationGraph.edges |
| runtime/exploration.py | ExplorationGraph.link | runtime/exploration.py:824 | `tests/test_exploration.py:751` | R3 | tests 可达；via test_graph_topology_records_every_fact_family -> ExplorationGraph.link |
| runtime/exploration.py | ExplorationGraph.anchor | runtime/exploration.py:831 | `tests/test_exploration.py:746`<br>`tests/test_exploration.py:747` | R3 | tests 可达；via test_graph_topology_records_every_fact_family -> ExplorationGraph.anchor |
| runtime/exploration.py | ExplorationGraph.stats | runtime/exploration.py:844 | `tests/test_exploration.py:744`<br>`tests/test_exploration.py:797` | R3 | tests 可达；via test_extremes_do_not_blow_up -> ExplorationGraph.stats |
| runtime/exploration.py | ExplorationGraph.edge_kinds_used | runtime/exploration.py:852 | `tests/test_exploration.py:122`<br>`tests/test_exploration.py:135`<br>`tests/test_exploration.py:156`<br>`tests/test_exploration.py:205` | R3 | tests 可达；via test_abandon_intent_from_queued -> ExplorationGraph.edge_kinds_used |
| runtime/exploration.py | ExplorationGraph.list_intents | runtime/exploration.py:865 | `tests/test_exploration.py:792`<br>`tests/test_exploration.py:90`<br>`tests/test_topology.py:87` | R3 | tests 可达；via test_extremes_do_not_blow_up -> ExplorationGraph.list_intents |
| runtime/exploration.py | ExplorationGraph.intent_count | runtime/exploration.py:875 | `tests/test_exploration.py:123`<br>`tests/test_exploration.py:134`<br>`tests/test_exploration.py:168`<br>`tests/test_exploration.py:216` | R3 | tests 可达；via test_abandon_intent_from_queued -> ExplorationGraph.intent_count |
| runtime/exploration.py | ExplorationGraph.facts_yielded | runtime/exploration.py:882 | `tests/test_exploration.py:120` | R3 | tests 可达；via test_block_intent_records_reason_and_blocker_fact -> ExplorationGraph.facts_yielded |
| runtime/exploration.py | ExplorationGraph.findings_for_intent | runtime/exploration.py:889 | `tests/test_exploration.py:153` | R3 | tests 可达；via test_cancel_intent_keeps_facts_and_closes_session -> ExplorationGraph.findings_for_intent |
| runtime/exploration.py | ExplorationGraph.finding_intents | runtime/exploration.py:896 | `tests/test_exploration.py:677` | R3 | tests 可达；via test_lineage_backtracks_evidence_attempt_intent_asset -> ExplorationGraph.finding_intents |
| runtime/exploration.py | ExplorationGraph.has_open_goal | runtime/exploration.py:908 | `tests/test_exploration.py:749` | R3 | tests 可达；via test_graph_topology_records_every_fact_family -> ExplorationGraph.has_open_goal |
| runtime/exploration.py | ExplorationGraph.can_transition | runtime/exploration.py:915 | `tests/test_exploration.py:777`<br>`tests/test_exploration.py:778`<br>`tests/test_exploration.py:779` | R3 | tests 可达；via test_state_machine_helpers_are_consistent -> ExplorationGraph.can_transition |
| runtime/exploration.py | ExplorationGraph.set_intent_state | runtime/exploration.py:923 | `tests/test_exploration.py:258`<br>`tests/test_exploration.py:267`<br>`tests/test_exploration.py:310`<br>`tests/test_exploration.py:432` | R3 | tests 可达；via test_done_intent_cannot_restart -> ExplorationGraph.set_intent_state |
| runtime/exploration.py | ExplorationGraph.reset_running_intents | runtime/exploration.py:949 | `tests/test_exploration.py:435` | R3 | tests 可达；via test_reset_running_intents_recovers_zombies -> ExplorationGraph.reset_running_intents |
| runtime/exploration.py | ExplorationGraph.reopen_intent | runtime/exploration.py:972 | `tests/test_exploration.py:198`<br>`tests/test_exploration.py:199`<br>`tests/test_exploration.py:200`<br>`tests/test_exploration.py:279` | R3 | tests 可达；via test_graph_topology_records_every_fact_family -> ExplorationGraph.reopen_intent |
| runtime/exploration.py | ExplorationGraph.reopen_blocked_intents | runtime/exploration.py:987 | `tests/test_exploration.py:204`<br>`tests/test_exploration.py:214`<br>`tests/test_exploration.py:215` | R3 | tests 可达；via test_reopen_blocked_intents_is_a_batch -> ExplorationGraph.reopen_blocked_intents |
| runtime/exploration.py | ExplorationGraph.soft_delete_intent | runtime/exploration.py:999 | `tests/test_exploration.py:174`<br>`tests/test_exploration.py:238`<br>`tests/test_exploration.py:303` | R3 | tests 可达；via test_every_state_is_reachable -> ExplorationGraph.soft_delete_intent |
| runtime/exploration.py | ExplorationGraph.restore_intent | runtime/exploration.py:1018 | `tests/test_exploration.py:182`<br>`tests/test_exploration.py:281` | R3 | tests 可达；via test_reopen_rejects_running_and_restore_rejects_live -> ExplorationGraph.restore_intent |
| runtime/exploration.py | ExplorationGraph.cancel_intent | runtime/exploration.py:1029 | `tests/test_exploration.py:145`<br>`tests/test_exploration.py:196`<br>`tests/test_exploration.py:234`<br>`tests/test_exploration.py:289` | R3 | tests 可达；via test_cancel_intent_keeps_facts_and_closes_session -> ExplorationGraph.cancel_intent |
| runtime/exploration.py | ExplorationGraph.renew_lease | runtime/exploration.py:1083 | `tests/test_exploration.py:408`<br>`tests/test_exploration.py:410`<br>`tests/test_exploration.py:414` | R3 | tests 可达；via test_renew_lease_requires_the_holder -> ExplorationGraph.renew_lease |
| runtime/exploration.py | ExplorationGraph.release_lease | runtime/exploration.py:1101 | `tests/test_exploration.py:448`<br>`tests/test_exploration.py:455`<br>`tests/test_exploration.py:812`<br>`tests/test_topology.py:433` | R3 | tests 可达；via test_extremes_do_not_blow_up -> ExplorationGraph.release_lease |
| runtime/exploration.py | ExplorationGraph.lease_expired | runtime/exploration.py:1122 | `tests/test_exploration.py:164` | R3 | tests 可达；via test_stale_after_lease_expiry -> ExplorationGraph.lease_expired |
| runtime/exploration.py | ExplorationGraph.expire_stale_intents | runtime/exploration.py:1126 | `tests/test_exploration.py:165`<br>`tests/test_exploration.py:166`<br>`tests/test_exploration.py:237`<br>`tests/test_exploration.py:699` | R3 | tests 可达；via test_every_state_is_reachable -> ExplorationGraph.expire_stale_intents |
| runtime/exploration.py | ExplorationGraph.block_intent | runtime/exploration.py:1144 | `tests/test_exploration.py:114`<br>`tests/test_exploration.py:192`<br>`tests/test_exploration.py:211`<br>`tests/test_exploration.py:212` | R3 | tests 可达；via test_block_intent_records_reason_and_blocker_fact -> ExplorationGraph.block_intent |
| runtime/exploration.py | ExplorationGraph.abandon_intent | runtime/exploration.py:1159 | `tests/test_exploration.py:129`<br>`tests/test_exploration.py:131`<br>`tests/test_exploration.py:194`<br>`tests/test_exploration.py:233` | R3 | tests 可达；via test_abandon_intent_from_queued -> ExplorationGraph.abandon_intent |
| runtime/exploration.py | ExplorationGraph.complete_intent | runtime/exploration.py:1173 | `tests/test_exploration.py:231`<br>`tests/test_exploration.py:255`<br>`tests/test_exploration.py:287`<br>`tests/test_exploration.py:300` | R3 | tests 可达；via test_cancel_rejects_done_and_cancelled -> ExplorationGraph.complete_intent |
| runtime/exploration.py | ExplorationGraph.purge_intent | runtime/exploration.py:1191 | `tests/test_exploration.py:757` | R3 | tests 可达；via test_purge_removes_exclusive_descendants_but_keeps_assets -> ExplorationGraph.purge_intent |
| runtime/exploration.py | ExplorationGraph.activity_since | runtime/exploration.py:1303 | `tests/test_exploration.py:488`<br>`tests/test_exploration.py:489`<br>`tests/test_exploration.py:643` | R3 | tests 可达；via test_activity_lifecycle_and_digest -> ExplorationGraph.activity_since |
| runtime/exploration.py | ExplorationGraph.activity_by_intent | runtime/exploration.py:1315 | `tests/test_exploration.py:485` | R3 | tests 可达；via test_activity_lifecycle_and_digest -> ExplorationGraph.activity_by_intent |
| runtime/exploration.py | ExplorationGraph.activity_digest | runtime/exploration.py:1323 | `tests/test_exploration.py:478`<br>`tests/test_exploration.py:484`<br>`tests/test_exploration.py:548`<br>`tests/test_exploration.py:810` | R3 | tests 可达；via test_activity_export_import_roundtrip -> ExplorationGraph.activity_digest |
| runtime/exploration.py | ExplorationGraph.activity_timeline | runtime/exploration.py:1331 | `tests/test_exploration.py:486` | R3 | tests 可达；via test_activity_lifecycle_and_digest -> ExplorationGraph.activity_timeline |
| runtime/exploration.py | ExplorationGraph.activity_rate | runtime/exploration.py:1341 | `tests/test_exploration.py:491`<br>`tests/test_exploration.py:492`<br>`tests/test_exploration.py:493`<br>`tests/test_exploration.py:794` | R3 | tests 可达；via test_activity_lifecycle_and_digest -> ExplorationGraph.activity_rate |
| runtime/exploration.py | ExplorationGraph.activity_last | runtime/exploration.py:1356 | `tests/test_exploration.py:487`<br>`tests/test_exploration.py:544` | R3 | tests 可达；via test_activity_export_import_roundtrip -> ExplorationGraph.activity_last |
| runtime/exploration.py | ExplorationGraph.activity_merge | runtime/exploration.py:1364 | `tests/test_exploration.py:503` | R3 | tests 可达；via test_activity_merge_folds_duplicates -> ExplorationGraph.activity_merge |
| runtime/exploration.py | ExplorationGraph.activity_export | runtime/exploration.py:1414 | `tests/test_exploration.py:538` | R3 | tests 可达；via test_activity_export_import_roundtrip -> ExplorationGraph.activity_export |
| runtime/exploration.py | ExplorationGraph.activity_import | runtime/exploration.py:1425 | `tests/test_exploration.py:542`<br>`tests/test_exploration.py:801` | R3 | tests 可达；via test_activity_export_import_roundtrip -> ExplorationGraph.activity_import |
| runtime/exploration.py | ExplorationGraph.activity_trace | runtime/exploration.py:1457 | `tests/test_exploration.py:490`<br>`tests/test_exploration.py:509`<br>`tests/test_exploration.py:528` | R3 | tests 可达；via test_activity_lifecycle_and_digest -> ExplorationGraph.activity_trace |
| runtime/exploration.py | ExplorationGraph.token_budget_set | runtime/exploration.py:1469 | `tests/test_exploration.py:561`<br>`tests/test_exploration.py:577`<br>`tests/test_exploration.py:584`<br>`tests/test_exploration.py:594` | R3 | tests 可达；via test_negative_token_amounts_are_rejected -> ExplorationGraph.token_budget_set |
| runtime/exploration.py | ExplorationGraph.token_rollup | runtime/exploration.py:1531 | `tests/test_exploration.py:571`<br>`tests/test_exploration.py:572`<br>`tests/test_exploration.py:811` | R3 | tests 可达；via test_extremes_do_not_blow_up -> ExplorationGraph.token_rollup |
| runtime/exploration.py | ExplorationGraph.token_exhausted | runtime/exploration.py:1542 | `tests/test_exploration.py:559`<br>`tests/test_exploration.py:565`<br>`tests/test_exploration.py:589`<br>`tests/test_exploration.py:796` | R3 | tests 可达；via test_extremes_do_not_blow_up -> ExplorationGraph.token_exhausted |
| runtime/exploration.py | ExplorationGraph.token_stats_by_session | runtime/exploration.py:1547 | `tests/test_exploration.py:613` | R3 | tests 可达；via test_session_scope_collects_activities_and_tokens -> ExplorationGraph.token_stats_by_session |
| runtime/exploration.py | ExplorationGraph.token_ledger | runtime/exploration.py:1554 | `tests/test_exploration.py:106`<br>`tests/test_exploration.py:566` | R3 | tests 可达；via test_running_intent_completes_to_done -> ExplorationGraph.token_ledger |
| runtime/exploration.py | ExplorationGraph.session_open | runtime/exploration.py:1568 | `tests/test_exploration.py:140`<br>`tests/test_exploration.py:606`<br>`tests/test_exploration.py:628`<br>`tests/test_exploration.py:631` | R3 | tests 可达；via test_cancel_intent_keeps_facts_and_closes_session -> ExplorationGraph.session_open |
| runtime/exploration.py | ExplorationGraph.session_current | runtime/exploration.py:1585 | `tests/test_exploration.py:155`<br>`tests/test_exploration.py:612`<br>`tests/test_exploration.py:622` | R3 | tests 可达；via test_cancel_intent_keeps_facts_and_closes_session -> ExplorationGraph.session_current |
| runtime/exploration.py | ExplorationGraph.session_close | runtime/exploration.py:1589 | `tests/test_exploration.py:617`<br>`tests/test_exploration.py:624` | R3 | tests 可达；via test_session_scope_collects_activities_and_tokens -> ExplorationGraph.session_close |
| runtime/exploration.py | ExplorationGraph.segment_new | runtime/exploration.py:1605 | `tests/test_exploration.py:639`<br>`tests/test_exploration.py:647` | R3 | tests 可达；via test_segment_switch_routes_new_activities -> ExplorationGraph.segment_new |
| runtime/exploration.py | ExplorationGraph.segment_current | runtime/exploration.py:1616 | `tests/test_exploration.py:636`<br>`tests/test_exploration.py:640` | R3 | tests 可达；via test_segment_switch_routes_new_activities -> ExplorationGraph.segment_current |
| runtime/exploration.py | ExplorationGraph.segment_close | runtime/exploration.py:1620 | `tests/test_exploration.py:646` | R3 | tests 可达；via test_segment_switch_routes_new_activities -> ExplorationGraph.segment_close |
| runtime/exploration.py | ExplorationGraph.finding_lineage | runtime/exploration.py:1637 | `tests/test_exploration.py:683`<br>`tests/test_exploration.py:701`<br>`tests/test_exploration.py:799` | R3 | tests 可达；via test_extremes_do_not_blow_up -> ExplorationGraph.finding_lineage |
| runtime/exploration.py | ExplorationGraph.intent_lineage | runtime/exploration.py:1681 | `tests/test_exploration.py:676` | R3 | tests 可达；via test_lineage_backtracks_evidence_attempt_intent_asset -> ExplorationGraph.intent_lineage |
| runtime/exploration.py | ExplorationGraph.lineage_path | runtime/exploration.py:1685 | `tests/test_exploration.py:675` | R3 | tests 可达；via test_lineage_backtracks_evidence_attempt_intent_asset -> ExplorationGraph.lineage_path |
| runtime/graph_registry.py | GraphRegistry.has | runtime/graph_registry.py:44 | `tests/test_rerun_asset_refs.py:50` | R3 | tests 可达；via test_graph_registry_roundtrip -> GraphRegistry.has |
| runtime/graph_registry.py | GraphRegistry.unregister | runtime/graph_registry.py:48 | `tests/test_rerun_asset_refs.py:57`<br>`tests/test_rerun_asset_refs.py:58` | R3 | tests 可达；via test_graph_registry_roundtrip -> GraphRegistry.unregister |
| runtime/graph_registry.py | GraphRegistry.task_ids | runtime/graph_registry.py:52 | `tests/test_rerun_asset_refs.py:56` | R3 | tests 可达；via test_graph_registry_roundtrip -> GraphRegistry.task_ids |
| runtime/graph_registry.py | reset_graph_registry | runtime/graph_registry.py:101 | `tests/test_rerun_asset_refs.py:101`<br>`tests/test_rerun_asset_refs.py:110`<br>`tests/test_rerun_asset_refs.py:114`<br>`tests/test_rerun_asset_refs.py:127` | R3 | tests 可达；via test_asset_refs_groups_nodes_by_kind -> reset_graph_registry |
| runtime/hypotheses.py | is_exhausted | runtime/hypotheses.py:148 | `tests/test_runtime_p3_contract.py:703`<br>`tests/test_runtime_p4_contract.py:183`<br>`tests/test_semantics_contract.py:171`<br>`tests/test_semantics_contract.py:182` | R3 | tests 可达；via test_three_unknown_rounds_do_not_kill_the_branch -> is_exhausted |
| runtime/hypotheses.py | apply_attempt | runtime/hypotheses.py:152 | `tests/test_runtime_p3_contract.py:698`<br>`tests/test_runtime_p3_contract.py:709`<br>`tests/test_runtime_p3_contract.py:714`<br>`tests/test_runtime_p3_contract.py:719` | R3 | tests 可达；via test_three_failures_or_three_evidence_free_rounds_kill_the_branch -> apply_attempt |
| runtime/hypotheses.py | pivot_hypothesis | runtime/hypotheses.py:205 | `tests/test_runtime_p4_contract.py:198` | R3 | tests 可达；via test_pivot_helpers_are_contract_complete -> pivot_hypothesis |
| runtime/hypotheses.py | pivot_edge | runtime/hypotheses.py:223 | `tests/test_runtime_p4_contract.py:201`<br>`tests/test_runtime_p4_contract.py:413` | R3 | tests 可达；via test_ai_side_edges_from_seeding_stay_candidate -> pivot_edge |
| runtime/hypotheses.py | apply_pivot | runtime/hypotheses.py:236 | `tests/test_runtime_p4_contract.py:185` | R3 | tests 可达；via test_three_evidence_free_rounds_exhausted_then_pivot_open -> apply_pivot |
| runtime/hypotheses.py | frontier | runtime/hypotheses.py:255 | `tests/test_runtime_p4_contract.py:219`<br>`tests/test_semantics_contract.py:170`<br>`tests/test_semantics_contract.py:188`<br>`tests/test_semantics_contract.py:236` | R3 | tests 可达；via test_reasoner_frontier_excludes_exhausted_and_rejected -> frontier |
| runtime/intent_lease.py | intent_key | runtime/intent_lease.py:36 | `tests/test_intent_lease.py:109`<br>`tests/test_intent_lease.py:148`<br>`tests/test_intent_lease.py:55`<br>`tests/test_intent_lease.py:56` | R3 | tests 可达；via test_expired_lease_can_be_preempted -> intent_key |
| runtime/intent_lease.py | IntentLease.lease_holder | runtime/intent_lease.py:294 | `tests/test_engine_timeout.py:507` | R3 | tests 可达；via test_two_owners_race_and_only_one_gets_the_task -> IntentLease.lease_holder |
| runtime/intent_parallel.py | RecordingClock | runtime/intent_parallel.py:125 | `tests/test_intent_parallel.py:182`<br>`tests/test_intent_parallel.py:291`<br>`tests/test_intent_parallel.py:305`<br>`tests/test_intent_parallel.py:326` | R3 | tests 可达；via test_append_does_not_retry_semantic_rejections -> RecordingClock |
| runtime/intent_parallel.py | write_kind | runtime/intent_parallel.py:172 | `tests/test_intent_parallel.py:358`<br>`tests/test_intent_parallel.py:359`<br>`tests/test_intent_parallel.py:360`<br>`tests/test_intent_parallel.py:361` | R3 | tests 可达；via test_write_kind_classifies_append_and_structural_ops -> write_kind |
| runtime/intent_parallel.py | graph_version | runtime/intent_parallel.py:182 | `tests/test_intent_parallel.py:422`<br>`tests/test_intent_parallel.py:425`<br>`tests/test_intent_parallel.py:427`<br>`tests/test_intent_parallel.py:432` | R3 | tests 可达；via test_two_add_intent_calls_advance_graph_version_by_exactly_two -> graph_version |
| runtime/intent_parallel.py | WorkerBudget.remaining | runtime/intent_parallel.py:271 | `tests/test_intent_parallel.py:262` | R3 | tests 可达；via test_worker_budget_stops_only_itself_and_budget_book_reports_the_overspent_cell -> WorkerBudget.remaining |
| runtime/intent_parallel.py | TaskLockRegistry.forget | runtime/intent_parallel.py:350 | `tests/test_intent_parallel.py:411` | R3 | tests 可达；via test_task_lock_registry_is_per_task_and_prunes_unlocked_locks -> TaskLockRegistry.forget |
| runtime/intent_parallel.py | TaskLockRegistry.size | runtime/intent_parallel.py:359 | `tests/test_intent_parallel.py:408`<br>`tests/test_intent_parallel.py:410` | R3 | tests 可达；via test_task_lock_registry_is_per_task_and_prunes_unlocked_locks -> TaskLockRegistry.size |
| runtime/intent_parallel.py | IntentPlan.as_dict | runtime/intent_parallel.py:876 | `tests/test_intent_parallel.py:593` | R3 | tests 可达；via test_build_plan_serial_reasons_and_degraded_causes -> IntentPlan.as_dict |
| runtime/intent_rollup.py | IntentScopeError | runtime/intent_rollup.py:31 | `tests/test_intent_rollup.py:37`<br>`tests/test_intent_rollup.py:39` | R3 | tests 可达；via test_record_requires_intent_not_just_task -> IntentScopeError |
| runtime/intent_rollup.py | TokenBucket | runtime/intent_rollup.py:45 | `tests/test_intent_rollup.py:136` | R3 | tests 可达；via test_token_bucket_dict_round_trip -> TokenBucket |
| runtime/intent_rollup.py | TokenBucket.add | runtime/intent_rollup.py:60 | `tests/test_intent_rollup.py:137` | R3 | tests 可达；via test_token_bucket_dict_round_trip -> TokenBucket.add |
| runtime/intent_rollup.py | TokenBucket.to_dict | runtime/intent_rollup.py:68 | `tests/test_intent_rollup.py:138` | R3 | tests 可达；via test_token_bucket_dict_round_trip -> TokenBucket.to_dict |
| runtime/intent_rollup.py | TokenBucket.from_dict | runtime/intent_rollup.py:75 | `tests/test_intent_rollup.py:138` | R3 | tests 可达；via test_token_bucket_dict_round_trip -> TokenBucket.from_dict |
| runtime/intent_rollup.py | InMemoryTokenLedger | runtime/intent_rollup.py:85 | `tests/test_intent_rollup.py:33` | R3 | tests 可达；via ledger -> InMemoryTokenLedger |
| runtime/intent_rollup.py | InMemoryTokenLedger.add | runtime/intent_rollup.py:93 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_audit_trail_keeps_provider_and_model -> IntentRollup.record -> InMemoryTokenLedger.add |
| runtime/intent_rollup.py | InMemoryTokenLedger.buckets | runtime/intent_rollup.py:112 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_snapshot_round_trip -> IntentRollup.by_intent -> InMemoryTokenLedger.buckets |
| runtime/intent_rollup.py | InMemoryTokenLedger.audit | runtime/intent_rollup.py:116 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_audit_trail_keeps_provider_and_model -> IntentRollup.audit_trail -> InMemoryTokenLedger.audit |
| runtime/intent_rollup.py | InMemoryTokenLedger.to_dict | runtime/intent_rollup.py:120 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_snapshot_round_trip -> IntentRollup.to_dict -> InMemoryTokenLedger.to_dict |
| runtime/intent_rollup.py | InMemoryTokenLedger.load | runtime/intent_rollup.py:125 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_snapshot_round_trip -> IntentRollup.from_dict -> InMemoryTokenLedger.load |
| runtime/intent_rollup.py | IntentRollup | runtime/intent_rollup.py:143 | `tests/test_intent_rollup.py:107`<br>`tests/test_intent_rollup.py:114`<br>`tests/test_intent_rollup.py:120`<br>`tests/test_intent_rollup.py:144` | R3 | tests 可达；via test_audit_trail_keeps_provider_and_model -> IntentRollup |
| runtime/intent_rollup.py | IntentRollup.ledger | runtime/intent_rollup.py:153 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_snapshot_round_trip -> IntentRollup.from_dict -> IntentRollup.ledger |
| runtime/intent_rollup.py | IntentRollup.for_intent | runtime/intent_rollup.py:156 | `tests/test_intent_rollup.py:102`<br>`tests/test_intent_rollup.py:122`<br>`tests/test_intent_rollup.py:131`<br>`tests/test_intent_rollup.py:57` | R3 | tests 可达；via test_audit_trail_keeps_provider_and_model -> IntentRollup.for_intent |
| runtime/intent_rollup.py | IntentRollup.record | runtime/intent_rollup.py:160 | `tests/test_intent_rollup.py:109`<br>`tests/test_intent_rollup.py:114`<br>`tests/test_intent_rollup.py:121`<br>`tests/test_intent_rollup.py:122` | R3 | tests 可达；via test_audit_trail_keeps_provider_and_model -> IntentRollup.record |
| runtime/intent_rollup.py | IntentRollup.by_intent | runtime/intent_rollup.py:178 | `tests/test_intent_rollup.py:126`<br>`tests/test_intent_rollup.py:132`<br>`tests/test_intent_rollup.py:60` | R3 | tests 可达；via test_snapshot_round_trip -> IntentRollup.by_intent |
| runtime/intent_rollup.py | IntentRollup.by_task | runtime/intent_rollup.py:183 | `tests/test_intent_rollup.py:127`<br>`tests/test_intent_rollup.py:64` | R3 | tests 可达；via test_snapshot_round_trip -> IntentRollup.by_task |
| runtime/intent_rollup.py | IntentRollup.top_intents | runtime/intent_rollup.py:197 | `tests/test_intent_rollup.py:129`<br>`tests/test_intent_rollup.py:78`<br>`tests/test_intent_rollup.py:79`<br>`tests/test_intent_rollup.py:80` | R3 | tests 可达；via test_snapshot_round_trip -> IntentRollup.top_intents |
| runtime/intent_rollup.py | IntentRollup.total | runtime/intent_rollup.py:204 | `tests/test_intent_rollup.py:89` | R3 | tests 可达；via test_total_sums_bound_scope -> IntentRollup.total |
| runtime/intent_rollup.py | IntentRollup.audit_trail | runtime/intent_rollup.py:211 | `tests/test_intent_rollup.py:102`<br>`tests/test_intent_rollup.py:128`<br>`tests/test_intent_rollup.py:98` | R3 | tests 可达；via test_audit_trail_keeps_provider_and_model -> IntentRollup.audit_trail |
| runtime/intent_rollup.py | IntentRollup.to_dict | runtime/intent_rollup.py:217 | `tests/test_intent_rollup.py:124` | R3 | tests 可达；via test_snapshot_round_trip -> IntentRollup.to_dict |
| runtime/intent_rollup.py | IntentRollup.from_dict | runtime/intent_rollup.py:222 | `tests/test_intent_rollup.py:124` | R3 | tests 可达；via test_snapshot_round_trip -> IntentRollup.from_dict |
| runtime/intent_rollup.py | intent_token_rollup | runtime/intent_rollup.py:230 | `tests/test_intent_rollup.py:147`<br>`tests/test_intent_rollup.py:150`<br>`tests/test_intent_rollup.py:157` | R3 | tests 可达；via test_module_level_rollup_reads_shared_ledger -> intent_token_rollup |
| runtime/intent_session.py | IntentSessionError | runtime/intent_session.py:42 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_closed_session_is_unusable_and_reopen_takes_new_number -> SessionClosedError -> IntentSessionError |
| runtime/intent_session.py | IsolationError | runtime/intent_session.py:46 | `tests/test_intent_session.py:113`<br>`tests/test_intent_session.py:123`<br>`tests/test_intent_session.py:155`<br>`tests/test_intent_session.py:190` | R3 | tests 可达；via test_credential_cannot_be_claimed_by_two_intents -> IsolationError |
| runtime/intent_session.py | PathEscapeError | runtime/intent_session.py:50 | `tests/test_intent_session.py:130`<br>`tests/test_intent_session.py:144` | R3 | tests 可达；via test_safe_join_rejects_escape -> PathEscapeError |
| runtime/intent_session.py | SessionClosedError | runtime/intent_session.py:54 | `tests/test_intent_session.py:92`<br>`tests/test_intent_session.py:94` | R3 | tests 可达；via test_closed_session_is_unusable_and_reopen_takes_new_number -> SessionClosedError |
| runtime/intent_session.py | safe_join | runtime/intent_session.py:58 | `tests/test_intent_session.py:131`<br>`tests/test_intent_session.py:135`<br>`tests/test_intent_session.py:137` | R3 | tests 可达；via test_safe_join_keeps_work_inside_root -> safe_join |
| runtime/intent_session.py | IntentIdentity | runtime/intent_session.py:98 | `tests/test_intent_session.py:109`<br>`tests/test_intent_session.py:111`<br>`tests/test_intent_session.py:119`<br>`tests/test_intent_session.py:121` | R3 | tests 可达；via test_shared_credential_is_caught_even_for_sessions -> IntentIdentity |
| runtime/intent_session.py | IntentSession | runtime/intent_session.py:118 | `tests/test_intent_session.py:108`<br>`tests/test_intent_session.py:110`<br>`tests/test_intent_session.py:119`<br>`tests/test_intent_session.py:121` | R3 | tests 可达；via test_shared_credential_is_caught_even_for_sessions -> IntentSession |
| runtime/intent_session.py | IntentSessionRegistry | runtime/intent_session.py:173 | `tests/test_intent_session.py:34` | R3 | tests 可达；via registry -> IntentSessionRegistry |
| runtime/llm_config.py | set_llm_config_manager | runtime/llm_config.py:316 | `tests/test_llm_config.py:133`<br>`tests/test_llm_config.py:141`<br>`tests/test_llm_config.py:147`<br>`tests/test_llm_config.py:178` | R3 | tests 可达；via test_llm_client_applies_runtime_config -> set_llm_config_manager |
| runtime/models.py | intent_budget_remaining | runtime/models.py:194 | `tests/test_intent_profile_attach.py:137`<br>`tests/test_intent_profile_attach.py:143`<br>`tests/test_intent_profile_attach.py:149`<br>`tests/test_intent_profile_attach.py:214` | R3 | tests 可达；via test_build_context_attaches_real_profile_ref_and_slice -> intent_budget_remaining |
| runtime/models.py | EdgeRecord | runtime/models.py:324 | `tests/test_runtime_p4_contract.py:192`<br>`tests/test_runtime_p4_contract.py:202`<br>`tests/test_runtime_p4_contract.py:383`<br>`tests/test_runtime_p4_contract.py:402` | R3 | tests 可达；via test_ai_side_edges_from_seeding_stay_candidate -> EdgeRecord |
| runtime/optimistic.py | ApplyOutcome | runtime/optimistic.py:43 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_apply_commits_and_bumps_version -> VersionedTree.apply -> ApplyOutcome |
| runtime/optimistic.py | VersionedTree | runtime/optimistic.py:67 | `tests/test_optimistic.py:102`<br>`tests/test_optimistic.py:108`<br>`tests/test_optimistic.py:128`<br>`tests/test_optimistic.py:34` | R3 | tests 可达；via test_apply_commits_and_bumps_version -> VersionedTree |
| runtime/optimistic.py | VersionedTree.state | runtime/optimistic.py:88 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_apply_commits_and_bumps_version -> __init__ -> VersionedTree.state |
| runtime/optimistic.py | VersionedTree.commit | runtime/optimistic.py:108 | `tests/test_optimistic.py:54`<br>`tests/test_optimistic.py:67`<br>`tests/test_optimistic.py:85` | R3 | tests 可达；via test_conflict_retries_three_times_then_requires_requeue -> VersionedTree.commit |
| runtime/optimistic.py | VersionedTree.apply | runtime/optimistic.py:117 | `tests/test_optimistic.py:103`<br>`tests/test_optimistic.py:113`<br>`tests/test_optimistic.py:133`<br>`tests/test_optimistic.py:39` | R3 | tests 可达；via test_apply_commits_and_bumps_version -> VersionedTree.apply |
| runtime/optimistic.py | InMemoryEvidenceStore | runtime/optimistic.py:212 | `tests/test_optimistic.py:195` | R3 | tests 可达；via test_injectable_store_shares_dedup_across_instances -> InMemoryEvidenceStore |
| runtime/optimistic.py | InMemoryEvidenceStore.get | runtime/optimistic.py:223 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_concurrent_put_creates_exactly_one -> EvidenceDeduper.put -> InMemoryEvidenceStore.get |
| runtime/optimistic.py | InMemoryEvidenceStore.set_if_absent | runtime/optimistic.py:227 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_concurrent_put_creates_exactly_one -> EvidenceDeduper.put -> InMemoryEvidenceStore.set_if_absent |
| runtime/optimistic.py | InMemoryEvidenceStore.items | runtime/optimistic.py:234 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_concurrent_put_creates_exactly_one -> EvidenceDeduper.put -> InMemoryEvidenceStore.items |
| runtime/optimistic.py | PutOutcome | runtime/optimistic.py:244 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_concurrent_put_creates_exactly_one -> EvidenceDeduper.put -> PutOutcome |
| runtime/optimistic.py | EvidenceDeduper | runtime/optimistic.py:257 | `tests/test_optimistic.py:175`<br>`tests/test_optimistic.py:187`<br>`tests/test_optimistic.py:196`<br>`tests/test_optimistic.py:197` | R3 | tests 可达；via test_concurrent_put_creates_exactly_one -> EvidenceDeduper |
| runtime/optimistic.py | EvidenceDeduper.put | runtime/optimistic.py:278 | `tests/test_optimistic.py:176`<br>`tests/test_optimistic.py:177`<br>`tests/test_optimistic.py:188`<br>`tests/test_optimistic.py:189` | R3 | tests 可达；via test_concurrent_put_creates_exactly_one -> EvidenceDeduper.put |
| runtime/payload_index.py | EvidenceIdRequired | runtime/payload_index.py:101 | `tests/test_payload_index.py:508` | R3 | tests 可达；via test_module_positioning_and_constants -> EvidenceIdRequired |
| runtime/payload_index.py | PayloadIndex.coverage | runtime/payload_index.py:290 | `tests/test_payload_index.py:117` | R3 | tests 可达；via test_build_accepts_another_index -> PayloadIndex.coverage |
| runtime/payload_index.py | PayloadIndex.reflux_stats | runtime/payload_index.py:418 | `tests/test_payload_index.py:107`<br>`tests/test_payload_index.py:425` | R3 | tests 可达；via test_build_accepts_payload_dict_index -> PayloadIndex.reflux_stats |
| runtime/payload_index.py | PayloadIndex.export | runtime/payload_index.py:441 | `tests/test_payload_index.py:430` | R3 | tests 可达；via test_export_load_roundtrip -> PayloadIndex.export |
| runtime/payload_index.py | PayloadIndex.load | runtime/payload_index.py:449 | `tests/test_payload_index.py:423`<br>`tests/test_payload_index.py:436`<br>`tests/test_payload_index.py:438`<br>`tests/test_payload_index.py:442` | R3 | tests 可达；via test_export_load_roundtrip -> PayloadIndex.load |
| runtime/payload_index.py | PayloadIndex.rows | runtime/payload_index.py:481 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_build_accepts_payload_dict_index -> PayloadIndex.reflux_stats -> PayloadIndex.rows |
| runtime/payload_index.py | PayloadIndex.seeds | runtime/payload_index.py:485 | `tests/test_payload_index.py:426` | R3 | tests 可达；via test_export_load_roundtrip -> PayloadIndex.seeds |
| runtime/pivot.py | list_channels | runtime/pivot.py:112 | `tests/test_pivot_tools.py:202` | R3 | tests 可达；via test_open_channel_succeeds_and_registers_channel -> list_channels |
| runtime/pivot.py | reset_channels | runtime/pivot.py:118 | `tests/test_pivot_post.py:66`<br>`tests/test_pivot_post.py:92`<br>`tests/test_pivot_tools.py:66`<br>`tests/test_pivot_tools.py:72` | R3 | tests 可达；via channel -> reset_channels |
| runtime/prompt_registry.py | PromptRegistry.register_agent | runtime/prompt_registry.py:211 | `tests/test_prompt_registry.py:158`<br>`tests/test_prompt_registry.py:243`<br>`tests/test_prompt_registry.py:28`<br>`tests/test_prompt_registry.py:39` | R3 | tests 可达；via test_global_variables_are_authoritative_and_deduplicated -> PromptRegistry.register_agent |
| runtime/prompt_registry.py | PromptRegistry.current_prompt | runtime/prompt_registry.py:348 | `tests/test_prompt_registry.py:142`<br>`tests/test_prompt_registry.py:165`<br>`tests/test_prompt_registry.py:46`<br>`tests/test_prompt_registry.py:55` | R3 | tests 可达；via test_json_persistence_roundtrip -> PromptRegistry.current_prompt |
| runtime/prompt_registry.py | PromptRegistry.current_version | runtime/prompt_registry.py:353 | `tests/test_prompt_registry.py:164`<br>`tests/test_prompt_registry.py:41`<br>`tests/test_prompt_registry.py:70` | R3 | tests 可达；via test_json_persistence_roundtrip -> PromptRegistry.current_version |
| runtime/prompt_registry.py | PromptRegistry.list_versions | runtime/prompt_registry.py:358 | `tests/test_prompt_registry.py:169`<br>`tests/test_prompt_registry.py:42`<br>`tests/test_prompt_registry.py:56`<br>`tests/test_prompt_registry.py:57` | R3 | tests 可达；via test_json_persistence_roundtrip -> PromptRegistry.list_versions |
| runtime/prompt_registry.py | PromptRegistry.get_wrapup | runtime/prompt_registry.py:438 | `tests/test_prompt_registry.py:114`<br>`tests/test_prompt_registry.py:134`<br>`tests/test_prompt_registry.py:166`<br>`tests/test_prompt_registry.py:167` | R3 | tests 可达；via test_json_persistence_roundtrip -> PromptRegistry.get_wrapup |
| runtime/prompt_registry.py | PromptRegistry.get_task_timeout_wrapup | runtime/prompt_registry.py:442 | `tests/test_prompt_registry.py:130`<br>`tests/test_prompt_registry.py:168` | R3 | tests 可达；via test_json_persistence_roundtrip -> PromptRegistry.get_task_timeout_wrapup |
| runtime/prompt_registry.py | set_prompt_registry | runtime/prompt_registry.py:504 | `tests/test_prompt_registry.py:177`<br>`tests/test_prompt_registry.py:215`<br>`tests/test_prompt_registry.py:246`<br>`tests/test_prompt_registry.py:256` | R3 | tests 可达；via test_http_prompt_routes_crud_preview_and_wrapups -> set_prompt_registry |
| runtime/runtime_settings.py | RuntimeSettings.get_secret | runtime/runtime_settings.py:349 | `tests/test_runtime_settings.py:61` | R3 | tests 可达；via test_proxy_validation_normalization_and_redaction -> RuntimeSettings.get_secret |
| runtime/runtime_settings.py | RuntimeSettings.retry_max | runtime/runtime_settings.py:398 | `tests/test_runtime_settings.py:67`<br>`tests/test_runtime_settings.py:70`<br>`tests/test_runtime_settings.py:73` | R3 | tests 可达；via test_retry_policy_is_validated_and_can_be_cleared -> RuntimeSettings.retry_max |
| runtime/runtime_settings.py | RuntimeSettings.proxy_env | runtime/runtime_settings.py:405 | `tests/test_runtime_settings.py:84`<br>`tests/test_runtime_settings.py:86`<br>`tests/test_runtime_settings.py:90` | R3 | tests 可达；via test_proxy_env_toggle -> RuntimeSettings.proxy_env |
| runtime/runtime_settings.py | set_runtime_settings | runtime/runtime_settings.py:443 | `tests/test_llm_retry_policy.py:115`<br>`tests/test_llm_retry_policy.py:145`<br>`tests/test_llm_retry_policy.py:68`<br>`tests/test_llm_retry_policy.py:76` | R3 | tests 可达；via test_get_retry_policy_reads_runtime_settings -> set_runtime_settings |
| runtime/scheduler.py | SchedulerConfig | runtime/scheduler.py:114 | `tests/test_parallel_scheduler.py:107`<br>`tests/test_parallel_scheduler.py:124`<br>`tests/test_parallel_scheduler.py:150`<br>`tests/test_parallel_scheduler.py:167` | R3 | tests 可达；via test_claim_conflict_is_skipped_not_retried -> SchedulerConfig |
| runtime/scheduler.py | ScheduledIntent | runtime/scheduler.py:156 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via __init__ -> ParallelScheduler.submit -> _as_intent -> ScheduledIntent |
| runtime/scheduler.py | WorkerStat | runtime/scheduler.py:167 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_claim_conflict_is_skipped_not_retried -> __init__ -> WorkerStat |
| runtime/scheduler.py | ParallelScheduler | runtime/scheduler.py:243 | `tests/test_parallel_scheduler.py:106`<br>`tests/test_parallel_scheduler.py:123`<br>`tests/test_parallel_scheduler.py:149`<br>`tests/test_parallel_scheduler.py:166` | R3 | tests 可达；via test_claim_conflict_is_skipped_not_retried -> ParallelScheduler |
| runtime/scheduler.py | ParallelScheduler.submit | runtime/scheduler.py:279 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_claim_conflict_is_skipped_not_retried -> __init__ -> ParallelScheduler.submit |
| runtime/scope.py | ProfilePolicy.declared | runtime/scope.py:96 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_approval_auto_pass_records_train -> approval_decision -> ProfilePolicy.declared |
| runtime/scope.py | is_train | runtime/scope.py:206 | `tests/test_scope_profile.py:70`<br>`tests/test_scope_profile.py:73` | R3 | tests 可达；via test_env_is_read_per_call_not_frozen -> is_train |
| runtime/scope.py | profile_declarations | runtime/scope.py:215 | `tests/test_scope_profile.py:239`<br>`tests/test_scope_profile.py:245` | R3 | tests 可达；via test_train_declares_exactly_four_categories -> profile_declarations |
| runtime/scope.py | profile_delta | runtime/scope.py:222 | `tests/test_scope_profile.py:246`<br>`tests/test_scope_profile.py:252` | R3 | tests 可达；via test_train_declares_exactly_four_categories -> profile_delta |
| runtime/scope.py | egress_limits | runtime/scope.py:238 | `tests/test_scope_profile.py:57`<br>`tests/test_scope_profile.py:78`<br>`tests/test_scope_profile.py:79`<br>`tests/test_scope_profile.py:89` | R3 | tests 可达；via test_egress_relaxation_is_declared -> egress_limits |
| runtime/scope.py | profile_summary | runtime/scope.py:251 | `tests/test_scope_profile.py:256`<br>`tests/test_scope_profile.py:263`<br>`tests/test_scope_profile.py:264` | R3 | tests 可达；via test_profile_summary_covers_four_categories -> profile_summary |
| runtime/scope.py | risk_policy | runtime/scope.py:337 | `tests/test_scope_profile.py:133`<br>`tests/test_scope_profile.py:137` | R3 | tests 可达；via test_risk_ceiling_grading -> risk_policy |
| runtime/scope.py | write_allowed | runtime/scope.py:420 | `tests/test_scope_profile.py:110`<br>`tests/test_scope_profile.py:115`<br>`tests/test_scope_profile.py:119`<br>`tests/test_scope_profile.py:147` | R3 | tests 可达；via test_prod_negative_delete_raises -> write_allowed |
| runtime/scope.py | approval_decision | runtime/scope.py:457 | `tests/test_scope_profile.py:187`<br>`tests/test_scope_profile.py:209`<br>`tests/test_scope_profile.py:215`<br>`tests/test_scope_profile.py:229` | R3 | tests 可达；via test_approval_auto_pass_records_train -> approval_decision |
| runtime/scope.py | approval_log | runtime/scope.py:512 | `tests/test_scope_profile.py:201`<br>`tests/test_scope_profile.py:211`<br>`tests/test_scope_profile.py:224`<br>`tests/test_scope_profile.py:234` | R3 | tests 可达；via test_approval_auto_pass_records_train -> approval_log |
| runtime/scope.py | reset_approval_log | runtime/scope.py:517 | `tests/test_scope_profile.py:38`<br>`tests/test_scope_profile.py:40` | R3 | tests 可达；via _isolated -> reset_approval_log |
| runtime/scope.py | domain_denied | runtime/scope.py:527 | `tests/test_scope_profile.py:292`<br>`tests/test_scope_profile.py:293` | R3 | tests 可达；via test_legacy_scope_functions_unchanged_in_prod -> domain_denied |
| runtime/target_model.py | validate_target_model | runtime/target_model.py:282 | `tests/test_runtime_p4_contract.py:127`<br>`tests/test_runtime_p4_contract.py:140`<br>`tests/test_runtime_p4_contract.py:75` | R3 | tests 可达；via test_target_model_contract_detects_missing_provenance -> validate_target_model |
| runtime/task_assets.py | set_task_asset_store | runtime/task_assets.py:161 | `tests/test_task_asset_bindings.py:40`<br>`tests/test_task_asset_bindings.py:65` | R3 | tests 可达；via test_manual_bindings_visible_in_asset_view_and_http -> set_task_asset_store |
| runtime/task_constraints.py | set_task_constraint_store | runtime/task_constraints.py:275 | `tests/test_planner_constraints.py:23`<br>`tests/test_planner_constraints.py:48`<br>`tests/test_task_constraints.py:139`<br>`tests/test_task_constraints.py:149` | R3 | tests 可达；via test_planner_constraints_message_uses_planner_switch -> set_task_constraint_store |
| runtime/task_goals.py | set_task_goal_store | runtime/task_goals.py:225 | `tests/test_task_goals_api.py:46`<br>`tests/test_task_goals_api.py:71` | R3 | tests 可达；via test_goal_http_crud -> set_task_goal_store |
| runtime/task_intercept_rules.py | set_task_intercept_rule_store | runtime/task_intercept_rules.py:292 | `tests/test_task_intercept_rules_api.py:54`<br>`tests/test_task_intercept_rules_api.py:76`<br>`tests/test_task_intercept_rules_api.py:82`<br>`tests/test_task_intercept_rules_api.py:98` | R3 | tests 可达；via test_rule_http_crud_and_toggle -> set_task_intercept_rule_store |
| runtime/task_llm.py | is_task_llm_chain_exhausted | runtime/task_llm.py:258 | `tests/test_task_control_llm.py:156` | R3 | tests 可达；via test_failover_advances_automatic_then_exhausts_chain -> is_task_llm_chain_exhausted |
| runtime/task_orchestrator.py | TaskFileStageError | runtime/task_orchestrator.py:70 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_engine_control_and_orchestrator_public_api -> TaskOrchestrator.delete_task -> TaskFileStageError |
| runtime/task_orchestrator.py | TaskStore.delete | runtime/task_orchestrator.py:249 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_engine_control_and_orchestrator_public_api -> TaskOrchestrator.delete_task -> TaskStore.delete |
| runtime/task_orchestrator.py | MemoryTaskStore.delete | runtime/task_orchestrator.py:267 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_engine_control_and_orchestrator_public_api -> TaskOrchestrator.delete_task -> MemoryTaskStore.delete |
| runtime/task_orchestrator.py | SQLiteTaskStore.delete | runtime/task_orchestrator.py:312 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_engine_control_and_orchestrator_public_api -> TaskOrchestrator.delete_task -> SQLiteTaskStore.delete |
| runtime/task_orchestrator.py | StagedMove | runtime/task_orchestrator.py:333 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_stage_task_files_commit_removes_only_owned_transcripts -> stage_task_files -> StagedMove |
| runtime/task_orchestrator.py | TaskFileStage | runtime/task_orchestrator.py:339 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_engine_control_and_orchestrator_public_api -> TaskOrchestrator.delete_task -> TaskFileStage |
| runtime/task_orchestrator.py | TaskFileStage.commit | runtime/task_orchestrator.py:348 | `tests/test_task_orchestrator.py:235`<br>`tests/test_task_orchestrator.py:252` | R3 | tests 可达；via test_stage_task_files_commit_removes_only_owned_transcripts -> TaskFileStage.commit |
| runtime/task_orchestrator.py | TaskFileStage.rollback | runtime/task_orchestrator.py:365 | `tests/test_task_orchestrator.py:243` | R3 | tests 可达；via test_stage_task_files_rollback_restores_everything -> TaskFileStage.rollback |
| runtime/task_orchestrator.py | stage_task_files | runtime/task_orchestrator.py:407 | `tests/test_task_orchestrator.py:229`<br>`tests/test_task_orchestrator.py:241`<br>`tests/test_task_orchestrator.py:251`<br>`tests/test_task_orchestrator.py:254` | R3 | tests 可达；via test_stage_task_files_commit_removes_only_owned_transcripts -> stage_task_files |
| runtime/task_orchestrator.py | delete_task_files | runtime/task_orchestrator.py:444 | `tests/test_task_orchestrator.py:268` | R3 | tests 可达；via test_delete_task_files_one_shot -> delete_task_files |
| runtime/task_orchestrator.py | TaskOrchestrator.set_active | runtime/task_orchestrator.py:525 | `tests/test_task_orchestrator.py:70` | R3 | tests 可达；via test_from_view_sync_preserves_local_control_bits_and_list_order -> TaskOrchestrator.set_active |
| runtime/task_orchestrator.py | TaskOrchestrator.resolve_task | runtime/task_orchestrator.py:532 | `tests/test_task_orchestrator.py:68`<br>`tests/test_task_orchestrator.py:69` | R3 | tests 可达；via test_from_view_sync_preserves_local_control_bits_and_list_order -> TaskOrchestrator.resolve_task |
| runtime/task_orchestrator.py | TaskOrchestrator.update_metadata | runtime/task_orchestrator.py:650 | `tests/test_task_orchestrator.py:66` | R3 | tests 可达；via test_from_view_sync_preserves_local_control_bits_and_list_order -> TaskOrchestrator.update_metadata |
| runtime/task_orchestrator.py | TaskOrchestrator.set_category | runtime/task_orchestrator.py:666 | `tests/test_task_orchestrator.py:77`<br>`tests/test_task_orchestrator.py:78` | R3 | tests 可达；via test_metadata_and_category_updates_apply_to_all_records -> TaskOrchestrator.set_category |
| runtime/task_orchestrator.py | TaskOrchestrator.rename_category | runtime/task_orchestrator.py:674 | `tests/test_task_orchestrator.py:79` | R3 | tests 可达；via test_metadata_and_category_updates_apply_to_all_records -> TaskOrchestrator.rename_category |
| runtime/task_orchestrator.py | TaskOrchestrator.delete_category | runtime/task_orchestrator.py:684 | `tests/test_task_orchestrator.py:81` | R3 | tests 可达；via test_metadata_and_category_updates_apply_to_all_records -> TaskOrchestrator.delete_category |
| runtime/task_orchestrator.py | TaskOrchestrator.apply_admission | runtime/task_orchestrator.py:717 | `tests/test_task_orchestrator.py:101`<br>`tests/test_task_orchestrator.py:105`<br>`tests/test_task_orchestrator.py:107`<br>`tests/test_task_orchestrator.py:90` | R3 | tests 可达；via test_apply_admission_cas_and_fifo_preserve_position -> TaskOrchestrator.apply_admission |
| runtime/task_orchestrator.py | TaskOrchestrator.queue_order | runtime/task_orchestrator.py:775 | `tests/test_task_orchestrator.py:117`<br>`tests/test_task_orchestrator.py:123`<br>`tests/test_task_orchestrator.py:129` | R3 | tests 可达；via test_queue_fifo_order_and_pause_clears_queue_position -> TaskOrchestrator.queue_order |
| runtime/task_orchestrator.py | TaskOrchestrator.set_status_guarded | runtime/task_orchestrator.py:817 | `tests/test_task_orchestrator.py:153`<br>`tests/test_task_orchestrator.py:155`<br>`tests/test_task_orchestrator.py:162` | R3 | tests 可达；via test_first_run_stamp_and_guarded_terminal_first_writer_wins -> TaskOrchestrator.set_status_guarded |
| runtime/task_orchestrator.py | TaskOrchestrator.note_llm_failover | runtime/task_orchestrator.py:878 | `tests/test_task_orchestrator.py:173`<br>`tests/test_task_orchestrator.py:179` | R3 | tests 可达；via test_llm_chain_revision_and_failover_state -> TaskOrchestrator.note_llm_failover |
| runtime/task_orchestrator.py | TaskOrchestrator.notify_done | runtime/task_orchestrator.py:919 | `tests/test_broadcast.py:84`<br>`tests/test_pool_control.py:145`<br>`tests/test_task_orchestrator.py:192`<br>`tests/test_task_orchestrator.py:206` | R3 | tests 可达；via test_orchestrator_trigger_publishes_same_event -> TaskOrchestrator.notify_done |
| runtime/task_orchestrator.py | TaskOrchestrator.notify_finding | runtime/task_orchestrator.py:924 | `tests/test_task_orchestrator.py:193` | R3 | tests 可达；via test_trigger_events_debounce_drain_and_terminal_cleanup -> TaskOrchestrator.notify_finding |
| runtime/task_orchestrator.py | TaskOrchestrator.notify_goal | runtime/task_orchestrator.py:927 | `tests/test_task_orchestrator.py:194`<br>`tests/test_task_orchestrator.py:207` | R3 | tests 可达；via test_trigger_events_debounce_drain_and_terminal_cleanup -> TaskOrchestrator.notify_goal |
| runtime/task_orchestrator.py | TaskOrchestrator.notify_hint | runtime/task_orchestrator.py:932 | `tests/test_task_orchestrator.py:195` | R3 | tests 可达；via test_trigger_events_debounce_drain_and_terminal_cleanup -> TaskOrchestrator.notify_hint |
| runtime/task_orchestrator.py | TaskOrchestrator.notify_goal_deleted | runtime/task_orchestrator.py:937 | `tests/test_task_orchestrator.py:197` | R3 | tests 可达；via test_trigger_events_debounce_drain_and_terminal_cleanup -> TaskOrchestrator.notify_goal_deleted |
| runtime/task_orchestrator.py | TaskOrchestrator.notify_goal_edited | runtime/task_orchestrator.py:942 | `tests/test_task_orchestrator.py:196` | R3 | tests 可达；via test_trigger_events_debounce_drain_and_terminal_cleanup -> TaskOrchestrator.notify_goal_edited |
| runtime/task_orchestrator.py | TaskOrchestrator.notify_cancelled | runtime/task_orchestrator.py:948 | `tests/test_task_orchestrator.py:198` | R3 | tests 可达；via test_trigger_events_debounce_drain_and_terminal_cleanup -> TaskOrchestrator.notify_cancelled |
| runtime/task_orchestrator.py | TaskOrchestrator.pending_triggers | runtime/task_orchestrator.py:955 | `tests/test_task_orchestrator.py:199`<br>`tests/test_task_orchestrator.py:204`<br>`tests/test_task_orchestrator.py:208` | R3 | tests 可达；via test_trigger_events_debounce_drain_and_terminal_cleanup -> TaskOrchestrator.pending_triggers |
| runtime/task_orchestrator.py | TaskOrchestrator.drain_triggers | runtime/task_orchestrator.py:959 | `tests/test_broadcast.py:89`<br>`tests/test_task_orchestrator.py:200` | R3 | tests 可达；via test_orchestrator_trigger_publishes_same_event -> TaskOrchestrator.drain_triggers |
| runtime/task_orchestrator.py | TaskOrchestrator.delete_task | runtime/task_orchestrator.py:964 | `tests/test_a1_engine_residual_wiring.py:29`<br>`tests/test_task_orchestrator.py:211`<br>`tests/test_task_orchestrator.py:262` | R3 | tests 可达；via test_engine_control_and_orchestrator_public_api -> TaskOrchestrator.delete_task |
| runtime/task_orchestrator.py | set_task_orchestrator | runtime/task_orchestrator.py:1017 | `tests/test_a2_taskmeta_resolution.py:33`<br>`tests/test_a2_taskmeta_resolution.py:45`<br>`tests/test_agent_registry.py:243`<br>`tests/test_agent_registry.py:300` | R3 | tests 可达；via test_task_llm_resolution_http_uses_registry -> set_task_orchestrator |
| runtime/task_views.py | set_task_scope_store | runtime/task_views.py:424 | `tests/test_task_assets_view.py:52`<br>`tests/test_task_assets_view.py:68`<br>`tests/test_task_views.py:113`<br>`tests/test_task_views.py:143` | R3 | tests 可达；via test_task_assets_http_route -> set_task_scope_store |
| runtime/tool_custom.py | render_template | runtime/tool_custom.py:241 | `tests/test_custom_tools.py:218`<br>`tests/test_custom_tools.py:219`<br>`tests/test_custom_tools.py:220`<br>`tests/test_custom_tools.py:221` | R3 | tests 可达；via test_render_template_handles_scalars_and_containers -> render_template |
| runtime/tool_custom.py | run_command_executor | runtime/tool_custom.py:317 | `tests/test_custom_tools.py:230`<br>`tests/test_custom_tools.py:247`<br>`tests/test_custom_tools.py:264`<br>`tests/test_custom_tools.py:271` | R3 | tests 可达；via test_command_executor_missing_executable -> run_command_executor |
| runtime/tool_custom.py | resolve_interpreter | runtime/tool_custom.py:379 | `tests/test_custom_tools.py:340`<br>`tests/test_custom_tools.py:341` | R3 | tests 可达；via test_resolve_interpreter_returns_empty_for_unknown -> resolve_interpreter |
| runtime/tool_custom.py | run_script_executor | runtime/tool_custom.py:394 | `tests/test_custom_tools.py:309`<br>`tests/test_custom_tools.py:320`<br>`tests/test_custom_tools.py:326`<br>`tests/test_custom_tools.py:333` | R3 | tests 可达；via test_script_executor_passes_params_on_stdin_and_env -> run_script_executor |
| runtime/tool_custom.py | run_http_executor | runtime/tool_custom.py:461 | `tests/test_custom_tools.py:354`<br>`tests/test_custom_tools.py:371`<br>`tests/test_custom_tools.py:379`<br>`tests/test_custom_tools.py:396` | R3 | tests 可达；via test_http_executor_rejects_bad_scheme_and_method -> run_http_executor |
| runtime/tool_custom.py | CustomToolStore.close | runtime/tool_custom.py:675 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via _clean_registries -> reset_registry -> configure -> CustomToolStore.close |
| runtime/tool_custom.py | MemoryCustomToolStore.close | runtime/tool_custom.py:708 | `tests/test_custom_tools.py:92` | R3 | tests 可达；via tool_store -> MemoryCustomToolStore.close |
| runtime/tool_custom.py | SQLiteCustomToolStore.close | runtime/tool_custom.py:837 | `tests/test_custom_tools.py:92` | R3 | tests 可达；via tool_store -> SQLiteCustomToolStore.close |
| runtime/tool_custom.py | configure | runtime/tool_custom.py:868 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via _clean_registries -> reset_registry -> configure |
| runtime/tool_custom.py | reset_registry | runtime/tool_custom.py:879 | `tests/test_custom_tools.py:73`<br>`tests/test_custom_tools.py:78` | R3 | tests 可达；via _clean_registries -> reset_registry |
| runtime/tool_router.py | stage_capabilities | runtime/tool_router.py:325 | `tests/test_capability_family.py:101`<br>`tests/test_capability_family.py:108`<br>`tests/test_capability_family.py:253` | R3 | tests 可达；via test_every_stage_has_at_least_one_capability -> stage_capabilities |
| runtime/tool_router.py | ToolRouter.route | runtime/tool_router.py:457 | `tests/test_runtime_p3.py:75`<br>`tests/test_runtime_p3.py:85`<br>`tests/test_runtime_p3.py:92`<br>`tests/test_runtime_p3_contract.py:607` | R3 | tests 可达；via test_router_hard_filters_and_top_k -> ToolRouter.route |
| runtime/tool_router.py | route_tools | runtime/tool_router.py:615 | `tests/test_capability_oob.py:101`<br>`tests/test_capability_oob.py:102`<br>`tests/test_capability_oob.py:85`<br>`tests/test_capability_oob.py:94` | R3 | tests 可达；via test_oob_dns_routes_to_oob_probe -> route_tools |
| runtime/tool_usage.py | ToolUsageStore.close | runtime/tool_usage.py:91 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via _clean_registries -> reset_usage -> configure -> ToolUsageStore.close |
| runtime/tool_usage.py | MemoryToolUsageStore.close | runtime/tool_usage.py:123 | `tests/test_custom_tools.py:105`<br>`tests/test_custom_tools.py:726` | R3 | tests 可达；via test_tool_usage_stats_identical_across_stores -> MemoryToolUsageStore.close |
| runtime/tool_usage.py | SQLiteToolUsageStore.close | runtime/tool_usage.py:207 | `tests/test_custom_tools.py:105`<br>`tests/test_custom_tools.py:727` | R3 | tests 可达；via test_tool_usage_stats_identical_across_stores -> SQLiteToolUsageStore.close |
| runtime/tool_usage.py | configure | runtime/tool_usage.py:238 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via _clean_registries -> reset_usage -> configure |
| runtime/tool_usage.py | reset_usage | runtime/tool_usage.py:249 | `tests/test_custom_tools.py:74`<br>`tests/test_custom_tools.py:79` | R3 | tests 可达；via _clean_registries -> reset_usage |
| runtime/tool_usage.py | tool_usage_rows | runtime/tool_usage.py:368 | `tests/test_custom_tools.py:756`<br>`tests/test_custom_tools.py:759`<br>`tests/test_custom_tools.py:761` | R3 | tests 可达；via test_tool_usage_rows_are_append_only -> tool_usage_rows |
| runtime/topology.py | enabled | runtime/topology.py:192 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_switch_off_keeps_the_legacy_strategy_and_never_calls_topology -> _next_step_expansion -> enabled |
| runtime/topology.py | fanout_width | runtime/topology.py:225 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via _next_step_expansion -> _expand_next_step_topology -> expand_tree -> fanout_width |
| runtime/topology.py | expand_tree | runtime/topology.py:761 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_switch_off_keeps_the_legacy_strategy_and_never_calls_topology -> _next_step_expansion -> _expand_next_step_topology -> expand_tree |
| runtime/tree_feedback.py | node_id | runtime/tree_feedback.py:63 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_confirmed_creates_edge_with_evidence -> apply_verdict -> node_id |
| runtime/tree_feedback.py | normalize_verdict | runtime/tree_feedback.py:83 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_confirmed_creates_edge_with_evidence -> apply_verdict -> normalize_verdict |
| runtime/tree_feedback.py | evidence_of | runtime/tree_feedback.py:94 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_confirmed_creates_edge_with_evidence -> apply_verdict -> evidence_of |
| runtime/tree_feedback.py | update_target_model | runtime/tree_feedback.py:154 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_confirmed_creates_edge_with_evidence -> apply_verdict -> update_target_model |
| runtime/tree_feedback.py | apply_verdict | runtime/tree_feedback.py:195 | `tests/test_tree_feedback.py:100`<br>`tests/test_tree_feedback.py:110`<br>`tests/test_tree_feedback.py:117`<br>`tests/test_tree_feedback.py:128` | R3 | tests 可达；via test_confirmed_creates_edge_with_evidence -> apply_verdict |
| runtime/tree_feedback.py | summarize | runtime/tree_feedback.py:312 | `tests/test_tree_feedback.py:157` | R3 | tests 可达；via test_summarize_only_keeps_edges_with_evidence -> summarize |
| runtime/trivy_db.py | db_ready | runtime/trivy_db.py:143 | `tests/test_trivy_db_state.py:134`<br>`tests/test_trivy_db_state.py:136` | R3 | tests 可达；via test_db_ready_helper -> db_ready |
| runtime/trivy_db.py | startup_check | runtime/trivy_db.py:147 | `tests/test_trivy_db_state.py:145`<br>`tests/test_trivy_db_state.py:156` | R3 | tests 可达；via test_startup_check_records_missing_db -> startup_check |
| runtime/trivy_db.py | scan | runtime/trivy_db.py:258 | `tests/test_trivy_db_state.py:165` | R3 | tests 可达；via test_scan_refuses_image_scan_without_db -> scan |
| runtime/verifier.py | NotReadOnlyError | runtime/verifier.py:96 | `tests/test_verifier.py:185`<br>`tests/test_verifier.py:193`<br>`tests/test_verifier.py:354` | R3 | tests 可达；via test_assert_read_only_rejects_bad_names -> NotReadOnlyError |
| runtime/verifier.py | VerificationError | runtime/verifier.py:99 | `tests/test_verifier.py:428`<br>`tests/test_verifier.py:430`<br>`tests/test_verifier.py:433`<br>`tests/test_verifier.py:436` | R3 | tests 可达；via test_invalid_request_rejected -> VerificationError |
| runtime/verifier.py | BudgetExceededError | runtime/verifier.py:102 | `tests/test_verifier.py:376`<br>`tests/test_verifier.py:379` | R3 | tests 可达；via test_budget_exceeded_before_calls -> BudgetExceededError |
| runtime/verifier.py | ContextLeakError | runtime/verifier.py:105 | `tests/test_verifier.py:231`<br>`tests/test_verifier.py:233`<br>`tests/test_verifier.py:237`<br>`tests/test_verifier.py:245` | R3 | tests 可达；via test_assert_clean_context_rejects_dirty_context -> ContextLeakError |
| runtime/verifier.py | is_read_only | runtime/verifier.py:108 | `tests/test_verifier.py:163`<br>`tests/test_verifier.py:167` | R3 | tests 可达；via test_read_only_whitelist_contains_observation_tools_only -> is_read_only |
| runtime/verifier.py | assert_read_only | runtime/verifier.py:112 | `tests/test_verifier.py:175`<br>`tests/test_verifier.py:186`<br>`tests/test_verifier.py:194` | R3 | tests 可达；via test_assert_read_only_allows_whitelisted_tools -> assert_read_only |
| runtime/verifier.py | Observation | runtime/verifier.py:134 | `tests/test_verifier.py:257`<br>`tests/test_verifier.py:258`<br>`tests/test_verifier.py:322`<br>`tests/test_verifier.py:349` | R3 | tests 可达；via test_budget_exceeded_before_calls -> Observation |
| runtime/verifier.py | Observation.as_args | runtime/verifier.py:157 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_audit_trail_records_every_run_in_order -> Verifier.verify -> Observation.as_args |
| runtime/verifier.py | observations_for_group | runtime/verifier.py:161 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_assert_clean_context_rejects_dirty_context -> Verifier.clean_context -> observations_for_group |
| runtime/verifier.py | VerificationRequest | runtime/verifier.py:169 | `tests/test_verifier.py:145`<br>`tests/test_verifier.py:146`<br>`tests/test_verifier.py:377`<br>`tests/test_verifier.py:380` | R3 | tests 可达；via test_budget_exceeded_before_calls -> VerificationRequest |
| runtime/verifier.py | assert_clean_context | runtime/verifier.py:248 | `tests/test_verifier.py:232`<br>`tests/test_verifier.py:234`<br>`tests/test_verifier.py:238` | R3 | tests 可达；via test_assert_clean_context_rejects_dirty_context -> assert_clean_context |
| runtime/verifier.py | assert_no_foreign_findings | runtime/verifier.py:260 | `tests/test_verifier.py:246`<br>`tests/test_verifier.py:249` | R3 | tests 可达；via test_assert_no_foreign_findings_rejects_leak -> assert_no_foreign_findings |
| runtime/verifier.py | Verifier | runtime/verifier.py:301 | `tests/test_retest.py:291`<br>`tests/test_verifier.py:202`<br>`tests/test_verifier.py:222`<br>`tests/test_verifier.py:230` | R3 | tests 可达；via test_verifier_write_back_registers_retest_candidate -> Verifier |
| runtime/verifier.py | Verifier.audit_trail | runtime/verifier.py:328 | `tests/test_verifier.py:357`<br>`tests/test_verifier.py:454`<br>`tests/test_verifier.py:463` | R3 | tests 可达；via test_audit_trail_records_every_run_in_order -> Verifier.audit_trail |
| runtime/verifier.py | Verifier.clean_context | runtime/verifier.py:332 | `tests/test_verifier.py:202`<br>`tests/test_verifier.py:222`<br>`tests/test_verifier.py:230`<br>`tests/test_verifier.py:244` | R3 | tests 可达；via test_assert_clean_context_rejects_dirty_context -> Verifier.clean_context |
| runtime/verifier.py | Verifier.verify | runtime/verifier.py:352 | `tests/test_verifier.py:261`<br>`tests/test_verifier.py:280`<br>`tests/test_verifier.py:291`<br>`tests/test_verifier.py:310` | R3 | tests 可达；via test_audit_trail_records_every_run_in_order -> Verifier.verify |
| runtime/verifier.py | Verifier.write_back | runtime/verifier.py:430 | `tests/test_retest.py:295`<br>`tests/test_retest.py:302`<br>`tests/test_verifier.py:397`<br>`tests/test_verifier.py:398` | R3 | tests 可达；via test_verifier_write_back_registers_retest_candidate -> Verifier.write_back |
| runtime/worker.py | TokenDaily.spent | runtime/worker.py:209 | `tests/test_cost_wall.py:165`<br>`tests/test_cost_wall.py:169`<br>`tests/test_cost_wall.py:170`<br>`tests/test_cost_wall.py:181` | R3 | tests 可达；via test_daily_pool_accumulates_then_flags_today_exhausted -> TokenDaily.spent |
| runtime/worker.py | TokenDaily.exhausted | runtime/worker.py:217 | `tests/test_cost_wall.py:165`<br>`tests/test_cost_wall.py:170`<br>`tests/test_cost_wall.py:181`<br>`tests/test_cost_wall.py:188` | R3 | tests 可达；via test_daily_pool_accumulates_then_flags_today_exhausted -> TokenDaily.exhausted |
| sandbox/bwrap.py | find_bwrap | sandbox/bwrap.py:30 | `tests/test_task_sandbox.py:243` | R3 | tests 可达；via test_manager_health_reports_root -> find_bwrap |
| sandbox/bwrap.py | sandbox_env | sandbox/bwrap.py:52 | `tests/test_task_sandbox.py:167`<br>`tests/test_task_sandbox.py:198`<br>`tests/test_task_sandbox.py:207` | R3 | tests 可达；via test_argv_env_has_no_secrets -> sandbox_env |
| sandbox/bwrap.py | build_argv | sandbox/bwrap.py:80 | `tests/test_task_sandbox.py:149` | R3 | tests 可达；via test_argv_clearenv_before_setenv -> _argv -> build_argv |
| sandbox/client.py | RunnerClient.health | sandbox/client.py:164 | `tests/test_task_sandbox.py:478` | R3 | tests 可达；via test_runner_client_unauthorized -> RunnerClient.health |
| sandbox/client.py | set_runner_client | sandbox/client.py:187 | `tests/test_task_sandbox.py:436`<br>`tests/test_task_sandbox.py:442` | R3 | tests 可达；via test_execute_code_runner_backend -> set_runner_client |
| sandbox/egress_proxy.py | host_allowed | sandbox/egress_proxy.py:35 | `tests/test_p4_egress.py:18`<br>`tests/test_p4_egress.py:19`<br>`tests/test_p4_egress.py:20`<br>`tests/test_p4_egress.py:21` | R3 | tests 可达；via test_host_allowed_exact_and_suffix -> host_allowed |
| sandbox/egress_proxy.py | EgressProxy | sandbox/egress_proxy.py:59 | `tests/test_p4_egress.py:64` | R3 | tests 可达；via test_proxy_denies_host_outside_allowlist -> _with_proxy -> EgressProxy |
| sandbox/egress_proxy.py | EgressProxy.handle | sandbox/egress_proxy.py:81 | `tests/test_p4_egress.py:65` | R3 | tests 可达；via test_proxy_denies_host_outside_allowlist -> _with_proxy -> EgressProxy.handle |
| sandbox/manager.py | language_plan | sandbox/manager.py:54 | `tests/test_sandbox_multilang.py:32`<br>`tests/test_sandbox_multilang.py:40`<br>`tests/test_sandbox_multilang.py:48`<br>`tests/test_sandbox_multilang.py:49` | R3 | tests 可达；via test_java_command_bounds_virtual_memory -> language_plan |
| sandbox/manager.py | TaskSandboxManager | sandbox/manager.py:195 | `tests/test_p4_sandbox_http.py:12`<br>`tests/test_p4_sandbox_http.py:43`<br>`tests/test_p4_sandbox_http.py:49`<br>`tests/test_task_sandbox.py:217` | R3 | tests 可达；via test_manager_http_parses_script_output -> TaskSandboxManager |
| sandbox/manager.py | TaskSandboxManager.ensure_root | sandbox/manager.py:255 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_runner_api_exec_and_destroy -> _api_client -> create_app -> TaskSandboxManager.ensure_root |
| sandbox/manager.py | TaskSandboxManager.limit_values | sandbox/manager.py:292 | `tests/test_task_sandbox.py:400`<br>`tests/test_task_sandbox.py:405` | R3 | tests 可达；via test_profile_limit_values -> TaskSandboxManager.limit_values |
| sandbox/manager.py | TaskSandboxManager.quota_status | sandbox/manager.py:302 | `tests/test_task_sandbox.py:413`<br>`tests/test_task_sandbox.py:414` | R3 | tests 可达；via test_quota_status -> TaskSandboxManager.quota_status |
| sandbox/manager.py | TaskSandboxManager.classify_failure | sandbox/manager.py:314 | `tests/test_task_sandbox.py:422`<br>`tests/test_task_sandbox.py:423`<br>`tests/test_task_sandbox.py:424`<br>`tests/test_task_sandbox.py:425` | R3 | tests 可达；via test_classify_failure -> TaskSandboxManager.classify_failure |
| sandbox/manager.py | TaskSandboxManager.setup_egress | sandbox/manager.py:373 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_runner_api_exec_and_destroy -> _api_client -> create_app -> TaskSandboxManager.setup_egress |
| sandbox/manager.py | TaskSandboxManager.http_request | sandbox/manager.py:549 | `tests/test_p4_sandbox_http.py:27`<br>`tests/test_p4_sandbox_http.py:44`<br>`tests/test_p4_sandbox_http.py:55` | R3 | tests 可达；via test_manager_http_parses_script_output -> TaskSandboxManager.http_request |
| sandbox/manager.py | TaskSandboxManager.egress_events | sandbox/manager.py:618 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_runner_api_exec_and_destroy -> _api_client -> create_app -> TaskSandboxManager.egress_events |
| sandbox/manager.py | TaskSandboxManager.snapshot | sandbox/manager.py:702 | `tests/test_task_sandbox.py:387` | R3 | tests 可达；via test_manager_snapshot_missing_task -> TaskSandboxManager.snapshot |
| sandbox/manager.py | TaskSandboxManager.list_snapshots | sandbox/manager.py:726 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_runner_api_exec_and_destroy -> _api_client -> create_app -> TaskSandboxManager.list_snapshots |
| sandbox/manager.py | TaskSandboxManager.restore | sandbox/manager.py:741 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_runner_api_exec_and_destroy -> _api_client -> create_app -> TaskSandboxManager.restore |
| sandbox/manager.py | TaskSandboxManager.delete_snapshot | sandbox/manager.py:777 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_runner_api_exec_and_destroy -> _api_client -> create_app -> TaskSandboxManager.delete_snapshot |
| sandbox/manager.py | TaskSandboxManager.exec | sandbox/manager.py:788 | `tests/test_task_sandbox.py:218`<br>`tests/test_task_sandbox.py:225`<br>`tests/test_task_sandbox.py:227`<br>`tests/test_task_sandbox.py:229` | R3 | tests 可达；via test_manager_rejects_bad_input -> TaskSandboxManager.exec |
| sandbox/manager.py | TaskSandboxManager.destroy | sandbox/manager.py:1056 | `tests/test_task_sandbox.py:237` | R3 | tests 可达；via test_manager_info_and_destroy_unknown -> TaskSandboxManager.destroy |
| sandbox/manager.py | TaskSandboxManager.reset | sandbox/manager.py:1065 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_runner_api_exec_and_destroy -> _api_client -> create_app -> TaskSandboxManager.reset |
| sandbox/manager.py | TaskSandboxManager.info | sandbox/manager.py:1071 | `tests/test_task_sandbox.py:235`<br>`tests/test_task_sandbox.py:389` | R3 | tests 可达；via test_manager_info_and_destroy_unknown -> TaskSandboxManager.info |
| sandbox/manager.py | TaskSandboxManager.list_tasks | sandbox/manager.py:1103 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_runner_api_exec_and_destroy -> _api_client -> create_app -> TaskSandboxManager.list_tasks |
| sandbox/manager.py | TaskSandboxManager.sweep | sandbox/manager.py:1139 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_manager_rejects_bad_input -> TaskSandboxManager.exec -> _ensure_state -> TaskSandboxManager.sweep |
| sandbox/manager.py | TaskSandboxManager.shutdown | sandbox/manager.py:1179 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_runner_api_exec_and_destroy -> _api_client -> create_app -> TaskSandboxManager.shutdown |
| sandbox/manager.py | TaskSandboxManager.health | sandbox/manager.py:1198 | `tests/test_task_sandbox.py:244` | R3 | tests 可达；via test_manager_health_reports_root -> TaskSandboxManager.health |
| sandbox/overlay.py | OverlayError | sandbox/overlay.py:20 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via TaskSandboxManager.info -> _ensure_state_if_exists -> OverlayRoot.mount -> OverlayError |
| sandbox/overlay.py | is_mounted | sandbox/overlay.py:32 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_overlay_destroy_does_not_delete_cwd -> OverlayRoot.destroy -> OverlayRoot.unmount -> is_mounted |
| sandbox/overlay.py | OverlayRoot | sandbox/overlay.py:43 | `tests/test_common_fs_safe_rmtree.py:133`<br>`tests/test_common_fs_safe_rmtree.py:149`<br>`tests/test_common_fs_safe_rmtree.py:163` | R3 | tests 可达；via test_overlay_destroy_does_not_delete_cwd -> OverlayRoot |
| sandbox/overlay.py | OverlayRoot.prepare | sandbox/overlay.py:65 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via TaskSandboxManager.info -> _ensure_state_if_exists -> OverlayRoot.mount -> OverlayRoot.prepare |
| sandbox/overlay.py | OverlayRoot.exists | sandbox/overlay.py:70 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_overlay_destroy_does_not_delete_cwd -> OverlayRoot.destroy -> OverlayRoot.exists |
| sandbox/overlay.py | OverlayRoot.mount | sandbox/overlay.py:73 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_manager_info_and_destroy_unknown -> TaskSandboxManager.info -> _ensure_state_if_exists -> OverlayRoot.mount |
| sandbox/overlay.py | OverlayRoot.unmount | sandbox/overlay.py:96 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_overlay_destroy_does_not_delete_cwd -> OverlayRoot.destroy -> OverlayRoot.unmount |
| sandbox/overlay.py | OverlayRoot.destroy | sandbox/overlay.py:107 | `tests/test_common_fs_safe_rmtree.py:134`<br>`tests/test_common_fs_safe_rmtree.py:150`<br>`tests/test_common_fs_safe_rmtree.py:164` | R3 | tests 可达；via test_overlay_destroy_does_not_delete_cwd -> OverlayRoot.destroy |
| sandbox/runner_api.py | require_token | sandbox/runner_api.py:33 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_runner_api_exec_and_destroy -> _api_client -> create_app -> require_token |
| sandbox/runner_api.py | create_app | sandbox/runner_api.py:132 | `tests/test_task_sandbox.py:315` | R3 | tests 可达；via test_runner_api_exec_and_destroy -> _api_client -> create_app |
| sandbox/snapshots.py | SnapshotError | sandbox/snapshots.py:38 | `tests/test_task_sandbox.py:85`<br>`tests/test_task_sandbox.py:87`<br>`tests/test_task_sandbox.py:89` | R3 | tests 可达；via test_snapshot_rejects_bad_scope_and_missing -> SnapshotError |
| sandbox/snapshots.py | SnapshotMeta | sandbox/snapshots.py:43 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_manager_info_and_destroy_unknown -> TaskSandboxManager.info -> SnapshotStore.list -> SnapshotMeta |
| sandbox/snapshots.py | SnapshotStore | sandbox/snapshots.py:57 | `tests/test_common_fs_safe_rmtree.py:173`<br>`tests/test_task_sandbox.py:20`<br>`tests/test_task_sandbox.py:27` | R3 | tests 可达；via test_snapshots_rm_guards_task_dir -> SnapshotStore |
| sandbox/snapshots.py | SnapshotStore.get | sandbox/snapshots.py:91 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_manager_info_and_destroy_unknown -> TaskSandboxManager.info -> SnapshotStore.list -> SnapshotStore.get |
| sandbox/snapshots.py | SnapshotStore.list | sandbox/snapshots.py:101 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_manager_info_and_destroy_unknown -> TaskSandboxManager.info -> SnapshotStore.list |
| sandbox/snapshots.py | SnapshotStore.create | sandbox/snapshots.py:115 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_manager_rejects_bad_input -> TaskSandboxManager.exec -> SnapshotStore.create |
| sandbox/snapshots.py | SnapshotStore.restore | sandbox/snapshots.py:152 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via _api_client -> create_app -> TaskSandboxManager.restore -> SnapshotStore.restore |
| sandbox/snapshots.py | SnapshotStore.resolve | sandbox/snapshots.py:178 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via _api_client -> create_app -> TaskSandboxManager.restore -> SnapshotStore.resolve |
| sandbox/snapshots.py | SnapshotStore.delete | sandbox/snapshots.py:217 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via TaskSandboxManager.exec -> SnapshotStore.create -> SnapshotStore.prune -> SnapshotStore.delete |
| sandbox/snapshots.py | SnapshotStore.prune | sandbox/snapshots.py:223 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_manager_rejects_bad_input -> TaskSandboxManager.exec -> SnapshotStore.create -> SnapshotStore.prune |
| scopesentry.py | ScopeSentryClient | scopesentry.py:306 | `tests/test_scopesentry_sync.py:274`<br>`tests/test_scopesentry_sync.py:60` | R3 | tests 可达；via test_client_requires_url -> ScopeSentryClient |
| scopesentry.py | ScopeSentryClient.aclose | scopesentry.py:334 | `tests/test_scopesentry_sync.py:65` | R3 | tests 可达；via test_client_is_error_becomes_tool_error -> _with_client -> ScopeSentryClient.aclose |
| scopesentry.py | DataSourceStore.update | scopesentry.py:485 | `tests/test_scopesentry_sync.py:306` | R3 | tests 可达；via test_json_store_is_atomic_and_tolerates_bad_file -> DataSourceStore.update |
| security/audit.py | read_events | security/audit.py:64 | `tests/test_forge.py:124`<br>`tests/test_forge.py:164`<br>`tests/test_forge.py:70`<br>`tests/test_forge.py:91` | R3 | tests 可达；via test_forge_registers_after_regression_passes -> read_events |
| security/credentials.py | resolve | security/credentials.py:36 | `tests/test_credentials_client.py:46`<br>`tests/test_credentials_client.py:53`<br>`tests/test_credentials_client.py:61`<br>`tests/test_credentials_client.py:66` | R3 | tests 可达；via test_resolve_returns_fields -> resolve |
| security/credentials.py | resolve_stats | security/credentials.py:60 | `tests/test_credentials_client.py:54` | R3 | tests 可达；via test_resolve_returns_none_when_backend_down -> resolve_stats |
| security/credentials.py | mask | security/credentials.py:65 | `tests/test_credentials_client.py:70`<br>`tests/test_credentials_client.py:71`<br>`tests/test_credentials_client.py:72` | R3 | tests 可达；via test_mask_hides_most_of_secret -> mask |
| security/egress.py | clear_task_targets | security/egress.py:73 | `tests/manual_credential_use.py:45`<br>`tests/manual_realizers.py:54`<br>`tests/manual_task_sandbox.py:346` | R3 | tests 可达；via test_breakpoint_passes_when_preapproved -> run_chain -> clear_task_targets |
| security/untrusted.py | wrap_tool_result | security/untrusted.py:33 | `tests/test_untrusted_output.py:19`<br>`tests/test_untrusted_output.py:28`<br>`tests/test_untrusted_output.py:33`<br>`tests/test_untrusted_output.py:8` | R3 | tests 可达；via test_benign_json_is_wrapped_as_data -> wrap_tool_result |
| selfupdate/selfupdate_service.py | SelfUpdateService.note_start_attempt | selfupdate/selfupdate_service.py:498 | `tests/test_selfupdate.py:477`<br>`tests/test_selfupdate.py:478`<br>`tests/test_selfupdate.py:483` | R3 | tests 可达；via test_three_failed_starts_trigger_auto_rollback -> SelfUpdateService.note_start_attempt |
| selfupdate/selfupdate_service.py | SelfUpdateService.mark_stable | selfupdate/selfupdate_service.py:507 | `tests/test_selfupdate.py:514` | R3 | tests 可达；via test_mark_stable_clears_pending -> SelfUpdateService.mark_stable |
| selfupdate/selfupdate_service.py | SelfUpdateService.api_update | selfupdate/selfupdate_service.py:535 | `tests/test_selfupdate.py:563`<br>`tests/test_selfupdate.py:567` | R3 | tests 可达；via test_api_three_actions_are_independently_callable -> SelfUpdateService.api_update |
| selfupdate/selfupdate_service.py | SelfUpdateService.api_rollback | selfupdate/selfupdate_service.py:538 | `tests/test_selfupdate.py:570` | R3 | tests 可达；via test_api_three_actions_are_independently_callable -> SelfUpdateService.api_rollback |
| selfupdate/selfupdate_swap.py | StartAttemptOutcome | selfupdate/selfupdate_swap.py:181 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_start_attempt_budget_is_noop_without_pending -> enforce_start_budget -> StartAttemptOutcome |
| selfupdate/selfupdate_swap.py | record_start_attempt | selfupdate/selfupdate_swap.py:573 | `tests/test_selfupdate.py:513` | R3 | tests 可达；via test_mark_stable_clears_pending -> record_start_attempt |
| selfupdate/selfupdate_swap.py | reset_start_attempts | selfupdate/selfupdate_swap.py:595 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_mark_stable_clears_pending -> SelfUpdateService.mark_stable -> reset_start_attempts |
| selfupdate/selfupdate_swap.py | enforce_start_budget | selfupdate/selfupdate_swap.py:614 | `tests/test_selfupdate.py:500` | R3 | tests 可达；via test_start_attempt_budget_is_noop_without_pending -> enforce_start_budget |
| selfupdate/selfupdate_version.py | sort_versions | selfupdate/selfupdate_version.py:227 | `tests/test_selfupdate.py:198` | R3 | tests 可达；via test_sort_and_pick_latest -> sort_versions |
| selfupdate/selfupdate_version.py | pick_latest | selfupdate/selfupdate_version.py:240 | `tests/test_selfupdate.py:199` | R3 | tests 可达；via test_sort_and_pick_latest -> pick_latest |
| services/business_model.py | as_int | services/business_model.py:114 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_predicates -> qty_ok -> as_int |
| services/business_model.py | qty_ok | services/business_model.py:129 | `tests/test_business_rules.py:90`<br>`tests/test_business_rules.py:91` | R3 | tests 可达；via test_predicates -> qty_ok |
| services/business_model.py | price_ok | services/business_model.py:134 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_4xx_is_not_a_violation -> check_sequence -> price_ok |
| services/business_model.py | price_matches | services/business_model.py:139 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_4xx_is_not_a_violation -> check_sequence -> price_matches |
| services/business_model.py | transition_ok | services/business_model.py:147 | `tests/test_business_rules.py:94`<br>`tests/test_business_rules.py:95` | R3 | tests 可达；via test_predicates -> transition_ok |
| services/business_model.py | refund_once_ok | services/business_model.py:151 | `tests/test_business_rules.py:92` | R3 | tests 可达；via test_predicates -> refund_once_ok |
| services/business_model.py | refund_within_paid_ok | services/business_model.py:158 | `tests/test_business_rules.py:93` | R3 | tests 可达；via test_predicates -> refund_within_paid_ok |
| services/business_model.py | expected_total | services/business_model.py:166 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_reference_model_rejects_negative_qty -> BusinessModel.cart_total -> expected_total |
| services/business_model.py | Cart | services/business_model.py:192 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_reference_model_rejects_double_refund -> __init__ -> Cart |
| services/business_model.py | Cart.add | services/business_model.py:195 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_reference_model_rejects_double_refund -> BusinessModel.add_to_cart -> Cart.add |
| services/business_model.py | Cart.clear | services/business_model.py:198 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_reference_model_rejects_double_refund -> BusinessModel.checkout -> Cart.clear |
| services/business_model.py | Cart.to_list | services/business_model.py:201 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_reference_model_rejects_double_refund -> BusinessModel.checkout -> Cart.to_list |
| services/business_model.py | OrderRecord | services/business_model.py:214 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_reference_model_rejects_double_refund -> __init__ -> OrderRecord |
| services/business_model.py | BusinessModel | services/business_model.py:235 | `tests/test_business_rules.py:100`<br>`tests/test_business_rules.py:108`<br>`tests/test_business_rules.py:117` | R3 | tests 可达；via test_reference_model_rejects_double_refund -> BusinessModel |
| services/business_model.py | BusinessModel.add_to_cart | services/business_model.py:245 | `tests/test_business_rules.py:102`<br>`tests/test_business_rules.py:103`<br>`tests/test_business_rules.py:109`<br>`tests/test_business_rules.py:118` | R3 | tests 可达；via test_reference_model_rejects_double_refund -> BusinessModel.add_to_cart |
| services/business_model.py | BusinessModel.cart_total | services/business_model.py:253 | `tests/test_business_rules.py:104` | R3 | tests 可达；via test_reference_model_rejects_negative_qty -> BusinessModel.cart_total |
| services/business_model.py | BusinessModel.checkout | services/business_model.py:258 | `tests/test_business_rules.py:111`<br>`tests/test_business_rules.py:112`<br>`tests/test_business_rules.py:119` | R3 | tests 可达；via test_reference_model_rejects_double_refund -> BusinessModel.checkout |
| services/business_model.py | BusinessModel.refund | services/business_model.py:282 | `tests/test_business_rules.py:120`<br>`tests/test_business_rules.py:122` | R3 | tests 可达；via test_reference_model_rejects_double_refund -> BusinessModel.refund |
| services/business_model.py | invariant_names | services/business_model.py:309 | `tests/test_business_rules.py:80` | R3 | tests 可达；via test_invariant_catalogue_covers_the_four_spec_items -> invariant_names |
| services/cmdi_hunter.py | Attempt | services/cmdi_hunter.py:37 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_cmdi_blind_hits_the_sink -> __init__ -> Attempt |
| services/cmdi_hunter.py | CmdiHunter | services/cmdi_hunter.py:58 | `tests/test_phar_cmdi_tools.py:218`<br>`tests/test_phar_cmdi_tools.py:235` | R3 | tests 可达；via test_cmdi_blind_hits_the_sink -> CmdiHunter |
| services/cmdi_hunter.py | CmdiHunter.to_events | services/cmdi_hunter.py:263 | `tests/test_phar_cmdi_tools.py:248`<br>`tests/test_phar_cmdi_tools.py:250` | R3 | tests 可达；via test_cmdi_events_shape -> CmdiHunter.to_events |
| services/data_anonymizer.py | anonymize_url | services/data_anonymizer.py:68 | `tests/test_contribution.py:40` | R3 | tests 可达；via test_anonymize_domain -> anonymize_url |
| services/evidence_schema.py | normalize_legacy_evidence | services/evidence_schema.py:219 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_invalid_normalize -> normalize_evidence -> normalize_legacy_evidence |
| services/evidence_schema.py | normalize_evidence | services/evidence_schema.py:289 | `tests/test_evidence_v4.py:230`<br>`tests/test_evidence_v4.py:90` | R3 | tests 可达；via test_invalid_normalize -> normalize_evidence |
| services/finding_rules.py | FindingRuleError | services/finding_rules.py:188 | `tests/test_finding_rules.py:274`<br>`tests/test_finding_rules.py:278`<br>`tests/test_finding_rules.py:281`<br>`tests/test_finding_rules.py:285` | R3 | tests 可达；via test_classify_covers_all_three_sections -> FindingRuleError |
| services/finding_rules.py | Finding | services/finding_rules.py:194 | `tests/test_finding_rules.py:326` | R3 | tests 可达；via test_finding_rejects_out_of_domain_values -> Finding |
| services/finding_rules.py | Finding.as_dict | services/finding_rules.py:236 | `tests/test_finding_rules.py:216`<br>`tests/test_finding_rules.py:343`<br>`tests/test_semantics_contract.py:323`<br>`tests/test_semantics_contract.py:336` | R3 | tests 可达；via test_classify_covers_all_three_sections -> Finding.as_dict |
| services/finding_rules.py | confidence_of | services/finding_rules.py:390 | `tests/test_finding_rules.py:217`<br>`tests/test_verifier.py:296` | R3 | tests 可达；via test_same_input_twice_yields_identical_finding -> confidence_of |
| services/finding_rules.py | evidence_to_finding | services/finding_rules.py:556 | `tests/test_finding_rules.py:141`<br>`tests/test_finding_rules.py:165`<br>`tests/test_finding_rules.py:166`<br>`tests/test_finding_rules.py:182` | R3 | tests 可达；via test_classify_covers_all_three_sections -> evidence_to_finding |
| services/finding_rules.py | evidence_to_findings | services/finding_rules.py:635 | `tests/test_finding_rules.py:222`<br>`tests/test_finding_rules.py:229`<br>`tests/test_finding_rules.py:258`<br>`tests/test_finding_rules.py:283` | R3 | tests 可达；via test_conflicting_verdicts_are_merged_but_the_conflict_is_recorded -> evidence_to_findings |
| services/finding_rules.py | classify | services/finding_rules.py:666 | `tests/test_finding_rules.py:146`<br>`tests/test_finding_rules.py:187`<br>`tests/test_finding_rules.py:199`<br>`tests/test_finding_rules.py:339` | R3 | tests 可达；via test_classify_covers_all_three_sections -> classify |
| services/finding_rules.py | group_by_section | services/finding_rules.py:680 | `tests/test_finding_rules.py:347` | R3 | tests 可达；via test_classify_covers_all_three_sections -> group_by_section |
| services/flag_probe.py | find_flag | services/flag_probe.py:89 | `tests/test_flag_probe.py:101`<br>`tests/test_flag_probe.py:94` | R3 | tests 可达；via test_strong_text_is_found -> find_flag |
| services/flag_probe.py | looks_like_flag | services/flag_probe.py:103 | `tests/test_flag_probe.py:105`<br>`tests/test_flag_probe.py:106`<br>`tests/test_flag_probe.py:107`<br>`tests/test_flag_probe.py:108` | R3 | tests 可达；via test_looks_like_flag_for_header_and_env_values -> looks_like_flag |
| services/flag_probe.py | extract_comments | services/flag_probe.py:115 | `tests/test_flag_probe.py:117` | R3 | tests 可达；via test_extract_comments -> extract_comments |
| services/flag_probe.py | ProbeResult | services/flag_probe.py:130 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_comment_probe_hit -> FlagProbe.run -> ProbeResult |
| services/flag_probe.py | ProbeResult.as_dict | services/flag_probe.py:138 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_comment_probe_hit -> FlagProbe.run -> ProbeResult.as_dict |
| services/flag_probe.py | FlagProbe | services/flag_probe.py:149 | `tests/test_flag_probe.py:288`<br>`tests/test_flag_probe.py:292`<br>`tests/test_flag_probe.py:308`<br>`tests/test_flag_probe.py:83` | R3 | tests 可达；via test_lab_flag_found_after_login_within_three_steps -> FlagProbe |
| services/flag_probe.py | FlagProbe.run | services/flag_probe.py:368 | `tests/test_flag_probe.py:131`<br>`tests/test_flag_probe.py:150`<br>`tests/test_flag_probe.py:168`<br>`tests/test_flag_probe.py:177` | R3 | tests 可达；via test_comment_probe_hit -> FlagProbe.run |
| services/flag_probe.py | FlagProbe.to_events | services/flag_probe.py:417 | `tests/test_flag_probe.py:259`<br>`tests/test_flag_probe.py:264` | R3 | tests 可达；via test_events_and_finding_shape -> FlagProbe.to_events |
| services/flag_probe.py | FlagProbe.to_finding | services/flag_probe.py:448 | `tests/test_flag_probe.py:262` | R3 | tests 可达；via test_events_and_finding_shape -> FlagProbe.to_finding |
| services/phar_hunter.py | php_serialize | services/phar_hunter.py:61 | `tests/test_phar_cmdi_tools.py:106`<br>`tests/test_phar_cmdi_tools.py:88`<br>`tests/test_phar_cmdi_tools.py:93` | R3 | tests 可达；via test_extract_serialized_from_binary_blob -> php_serialize |
| services/phar_hunter.py | PhpUnserializeError | services/phar_hunter.py:96 | `tests/test_phar_cmdi_tools.py:101` | R3 | tests 可达；via test_php_unserialize_rejects_garbage -> PhpUnserializeError |
| services/phar_hunter.py | php_unserialize | services/phar_hunter.py:182 | `tests/test_phar_cmdi_tools.py:102`<br>`tests/test_phar_cmdi_tools.py:89`<br>`tests/test_phar_cmdi_tools.py:97` | R3 | tests 可达；via test_php_serialize_roundtrip -> php_unserialize |
| services/phar_hunter.py | extract_serialized | services/phar_hunter.py:190 | `tests/test_phar_cmdi_tools.py:108`<br>`tests/test_phar_cmdi_tools.py:109` | R3 | tests 可达；via test_extract_serialized_from_binary_blob -> extract_serialized |
| services/phar_hunter.py | build_phar | services/phar_hunter.py:222 | `tests/test_phar_cmdi_tools.py:116`<br>`tests/test_phar_cmdi_tools.py:130`<br>`tests/test_phar_cmdi_tools.py:143` | R3 | tests 可达；via test_build_phar_is_a_real_container -> build_phar |
| services/phar_hunter.py | parse_phar | services/phar_hunter.py:286 | `tests/test_phar_cmdi_tools.py:119`<br>`tests/test_phar_cmdi_tools.py:132`<br>`tests/test_phar_cmdi_tools.py:138` | R3 | tests 可达；via test_build_phar_is_a_real_container -> parse_phar |
| services/phar_hunter.py | gadget_payload | services/phar_hunter.py:389 | `tests/test_phar_cmdi_tools.py:106`<br>`tests/test_phar_cmdi_tools.py:116` | R3 | tests 可达；via test_build_phar_is_a_real_container -> gadget_payload |
| services/phar_hunter.py | make_hit_path | services/phar_hunter.py:394 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_phar_lab_upload_then_trigger -> __init__ -> make_hit_path |
| services/phar_hunter.py | PharHunter | services/phar_hunter.py:424 | `tests/test_phar_cmdi_tools.py:154`<br>`tests/test_phar_cmdi_tools.py:170` | R3 | tests 可达；via test_phar_lab_upload_then_trigger -> PharHunter |
| services/rate_limiter.py | reset_llm_bucket | services/rate_limiter.py:98 | `tests/test_rate_limiter.py:91`<br>`tests/test_rate_limiter.py:95` | R3 | tests 可达；via test_singleton_reused -> reset_llm_bucket |
| services/source_audit.py | Hit | services/source_audit.py:65 | `tests/test_source_audit.py:196` | R3 | tests 可达；via test_language_detection_and_hit_shape -> Hit |
| services/source_audit.py | Hit.as_dict | services/source_audit.py:74 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_expected_json_is_fully_matched -> audit_project -> Hit.as_dict |
| services/source_audit.py | detect_language | services/source_audit.py:307 | `tests/test_source_audit.py:191`<br>`tests/test_source_audit.py:192`<br>`tests/test_source_audit.py:193`<br>`tests/test_source_audit.py:194` | R3 | tests 可达；via test_language_detection_and_hit_shape -> detect_language |
| services/source_audit.py | audit_text | services/source_audit.py:311 | `tests/test_source_audit.py:125`<br>`tests/test_source_audit.py:134`<br>`tests/test_source_audit.py:144`<br>`tests/test_source_audit.py:153` | R3 | tests 可达；via test_comments_are_stripped_before_matching -> audit_text |
| services/source_audit.py | audit_file | services/source_audit.py:338 | `tests/test_source_audit.py:195` | R3 | tests 可达；via test_language_detection_and_hit_shape -> audit_file |
| services/source_audit.py | audit_project | services/source_audit.py:359 | `tests/test_source_audit.py:41`<br>`tests/test_source_audit.py:55` | R3 | tests 可达；via test_expected_json_is_fully_matched -> audit_project |
| services/source_audit.py | load_expected | services/source_audit.py:392 | `tests/test_source_audit.py:56` | R3 | tests 可达；via test_expected_json_is_fully_matched -> load_expected |
| services/source_audit.py | match_expected | services/source_audit.py:399 | `tests/test_source_audit.py:57` | R3 | tests 可达；via test_expected_json_is_fully_matched -> match_expected |
| sidequestion/chat_mentions.py | mention_kind_or_raise | sidequestion/chat_mentions.py:205 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_mention_registry_search_is_bounded_and_offline_by_default -> MentionRegistry.register -> mention_kind_or_raise |
| sidequestion/chat_mentions.py | MentionRegistry | sidequestion/chat_mentions.py:488 | `tests/test_chat_mentions_upload.py:220` | R3 | tests 可达；via test_mention_registry_search_is_bounded_and_offline_by_default -> MentionRegistry |
| sidequestion/chat_mentions.py | MentionRegistry.register | sidequestion/chat_mentions.py:504 | `tests/test_chat_mentions_upload.py:230` | R3 | tests 可达；via test_mention_registry_search_is_bounded_and_offline_by_default -> MentionRegistry.register |
| sidequestion/chat_mentions.py | MentionRegistry.searcher_for | sidequestion/chat_mentions.py:541 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_mention_registry_search_is_bounded_and_offline_by_default -> MentionRegistry.search -> MentionRegistry.searcher_for |
| sidequestion/chat_mentions.py | MentionRegistry.kinds | sidequestion/chat_mentions.py:551 | `tests/test_chat_mentions_upload.py:242` | R3 | tests 可达；via test_mention_registry_search_is_bounded_and_offline_by_default -> MentionRegistry.kinds |
| sidequestion/chat_mentions.py | MentionRegistry.search | sidequestion/chat_mentions.py:557 | `tests/test_chat_mentions_upload.py:223`<br>`tests/test_chat_mentions_upload.py:224`<br>`tests/test_chat_mentions_upload.py:227`<br>`tests/test_chat_mentions_upload.py:236` | R3 | tests 可达；via test_mention_registry_search_is_bounded_and_offline_by_default -> MentionRegistry.search |
| sidequestion/chat_upload.py | ChatUploadStore.list_uploads | sidequestion/chat_upload.py:352 | `tests/test_chat_mentions_upload.py:312` | R3 | tests 可达；via test_upload_store_dedups_names_and_never_overwrites -> ChatUploadStore.list_uploads |
| sidequestion/chat_upload.py | compose_agent_message | sidequestion/chat_upload.py:424 | `tests/test_chat_mentions_upload.py:342`<br>`tests/test_chat_mentions_upload.py:352`<br>`tests/test_chat_mentions_upload.py:353`<br>`tests/test_chat_mentions_upload.py:356` | R3 | tests 可达；via test_compose_agent_message_manifest_has_abs_paths_and_human_sizes -> compose_agent_message |
| sidequestion/side_question.py | MainContextLeakError | sidequestion/side_question.py:63 | `tests/test_side_question.py:495` | R3 | tests 可达；via test_assert_isolated_detects_a_leaked_answer -> MainContextLeakError |
| sidequestion/side_question.py | build_side_prompt | sidequestion/side_question.py:290 | `tests/test_side_question.py:436`<br>`tests/test_sidequestion_history.py:59` | R3 | tests 可达；via test_prompt_is_built_from_the_snapshot_only -> build_side_prompt |
| sidequestion/side_question.py | SideStore.get | sidequestion/side_question.py:388 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_two_askers_are_mutually_invisible -> SideQuestionManager.get -> SideStore.get |
| sidequestion/side_question.py | SideStore.all | sidequestion/side_question.py:392 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_answer_fn_failure_is_recorded_and_main_context_stays_clean -> SideQuestionManager.main_context_untouched -> SideStore.all |
| sidequestion/side_question.py | SideQuestionManager.main_context_untouched | sidequestion/side_question.py:725 | `tests/test_side_question.py:159`<br>`tests/test_side_question.py:268`<br>`tests/test_side_question.py:342`<br>`tests/test_side_question.py:367` | R3 | tests 可达；via test_answer_fn_failure_is_recorded_and_main_context_stays_clean -> SideQuestionManager.main_context_untouched |
| sidequestion/side_question.py | SideQuestionManager.assert_untouched | sidequestion/side_question.py:757 | `tests/test_side_question.py:496` | R3 | tests 可达；via test_assert_isolated_detects_a_leaked_answer -> SideQuestionManager.assert_untouched |
| sidequestion/side_question.py | SideQuestionManager.assert_isolated | sidequestion/side_question.py:770 | `tests/test_side_question.py:160`<br>`tests/test_side_question.py:269`<br>`tests/test_side_question.py:368`<br>`tests/test_side_question.py:488` | R3 | tests 可达；via test_assert_isolated_detects_a_leaked_answer -> SideQuestionManager.assert_isolated |
| sidequestion/side_question.py | SideQuestionManager.get | sidequestion/side_question.py:808 | `tests/test_side_question.py:202`<br>`tests/test_side_question.py:204` | R3 | tests 可达；via test_two_askers_are_mutually_invisible -> SideQuestionManager.get |
| sidequestion/side_question.py | SideQuestionManager.rejections | sidequestion/side_question.py:864 | `tests/test_side_question.py:297` | R3 | tests 可达；via test_quota_exceeded_is_rejected_with_reason -> SideQuestionManager.rejections |
| skillpkg/skill_service.py | SkillService.now | skillpkg/skill_service.py:137 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_service_records_use_and_miss -> SkillService.record_use -> SkillService.now |
| skillpkg/skill_service.py | SkillService.exists | skillpkg/skill_service.py:267 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_service_records_use_and_miss -> SkillService.record_use -> SkillService.exists |
| skillpkg/skill_service.py | SkillService.visible_skills | skillpkg/skill_service.py:286 | `tests/test_skill_packages.py:292`<br>`tests/test_skillpkg.py:283`<br>`tests/test_skillpkg.py:285` | R3 | tests 可达；via test_visibility_file_is_writable -> SkillService.visible_skills |
| skillpkg/skill_service.py | SkillService.record_use | skillpkg/skill_service.py:394 | `tests/test_skillpkg.py:346`<br>`tests/test_skillpkg.py:347` | R3 | tests 可达；via test_service_records_use_and_miss -> SkillService.record_use |
| skillpkg/skill_service.py | SkillService.metered | skillpkg/skill_service.py:409 | `tests/test_skillpkg.py:359` | R3 | tests 可达；via test_service_metered_context_records_even_on_error -> SkillService.metered |
| skillpkg/skill_usage.py | now_or | skillpkg/skill_usage.py:42 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_service_records_use_and_miss -> SkillService.record_use -> SkillUsageStore.record -> now_or |
| skillpkg/skill_usage.py | SkillUsageStore.record | skillpkg/skill_usage.py:200 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_service_records_use_and_miss -> SkillService.record_use -> SkillUsageStore.record |
| skillpkg/skill_zip.py | SkillPackage.file_list | skillpkg/skill_zip.py:500 | `tests/test_skillpkg.py:174` | R3 | tests 可达；via test_parse_skips_archiver_junk -> SkillPackage.file_list |
| skillpkg/skill_zip.py | build_skill_zip | skillpkg/skill_zip.py:646 | `tests/test_a9_platform_residual_wiring.py:39`<br>`tests/test_skill_install_online.py:101`<br>`tests/test_skill_packages.py:104`<br>`tests/test_skillpkg.py:62` | R3 | tests 可达；via test_residual_platform_services_importable -> build_skill_zip |
| taskmeta/task_categories.py | TaskCategory.decode | taskmeta/task_categories.py:163 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_dump_and_load_roundtrip_preserves_tree_and_references -> TaskCategoryStore.load -> TaskCategory.decode |
| taskmeta/task_categories.py | BatchItem | taskmeta/task_categories.py:207 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_move_tasks_batch_dedupes_keeps_order_and_reports_bad_ids -> TaskCategoryStore.move_tasks -> BatchItem |
| taskmeta/task_categories.py | BatchResult | taskmeta/task_categories.py:222 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_move_tasks_batch_dedupes_keeps_order_and_reports_bad_ids -> TaskCategoryStore.move_tasks -> BatchResult |
| taskmeta/task_categories.py | TaskCategoryStore.detach_task | taskmeta/task_categories.py:590 | `tests/test_task_categories.py:227` | R3 | tests 可达；via test_attach_detach_and_recursive_task_filtering -> TaskCategoryStore.detach_task |
| taskmeta/task_categories.py | TaskCategoryStore.category_of_task | taskmeta/task_categories.py:601 | `tests/test_task_categories.py:118`<br>`tests/test_task_categories.py:228` | R3 | tests 可达；via test_attach_detach_and_recursive_task_filtering -> TaskCategoryStore.category_of_task |
| taskmeta/task_categories.py | TaskCategoryStore.count_tasks | taskmeta/task_categories.py:620 | `tests/test_task_categories.py:214` | R3 | tests 可达；via test_attach_detach_and_recursive_task_filtering -> TaskCategoryStore.count_tasks |
| taskmeta/task_categories.py | TaskCategoryStore.filter_tasks | taskmeta/task_categories.py:624 | `tests/test_task_categories.py:222`<br>`tests/test_task_categories.py:224` | R3 | tests 可达；via test_attach_detach_and_recursive_task_filtering -> TaskCategoryStore.filter_tasks |
| taskmeta/task_categories.py | TaskCategoryStore.move_tasks | taskmeta/task_categories.py:637 | `tests/test_task_categories.py:235`<br>`tests/test_task_categories.py:247`<br>`tests/test_task_categories.py:255`<br>`tests/test_task_categories.py:260` | R3 | tests 可达；via test_move_tasks_batch_dedupes_keeps_order_and_reports_bad_ids -> TaskCategoryStore.move_tasks |
| taskmeta/task_categories.py | TaskCategoryStore.stats | taskmeta/task_categories.py:716 | `tests/test_task_categories.py:279` | R3 | tests 可达；via test_dump_and_load_roundtrip_preserves_tree_and_references -> TaskCategoryStore.stats |
| taskmeta/task_categories.py | TaskCategoryStore.dump | taskmeta/task_categories.py:726 | `tests/test_task_categories.py:273`<br>`tests/test_task_categories.py:284` | R3 | tests 可达；via test_dump_and_load_roundtrip_preserves_tree_and_references -> TaskCategoryStore.dump |
| taskmeta/task_categories.py | TaskCategoryStore.load | taskmeta/task_categories.py:735 | `tests/test_task_categories.py:276`<br>`tests/test_task_categories.py:289` | R3 | tests 可达；via test_dump_and_load_roundtrip_preserves_tree_and_references -> TaskCategoryStore.load |
| taskmeta/task_metadata.py | MergeResult.source_of | taskmeta/task_metadata.py:342 | `tests/test_task_metadata.py:111`<br>`tests/test_task_metadata.py:112`<br>`tests/test_task_metadata.py:113`<br>`tests/test_task_metadata.py:153` | R3 | tests 可达；via test_schema_defaults_are_labelled_and_required_is_enforced -> MergeResult.source_of |
| taskmeta/task_metadata.py | apply_pin | taskmeta/task_metadata.py:487 | `tests/test_task_metadata.py:229`<br>`tests/test_task_metadata.py:233`<br>`tests/test_task_metadata.py:236` | R3 | tests 可达；via test_apply_pin_preserves_first_pin_time_and_clears_on_unpin -> apply_pin |
| taskmeta/task_metadata.py | apply_task_metadata | taskmeta/task_metadata.py:504 | `tests/test_task_metadata.py:240`<br>`tests/test_task_metadata.py:243` | R3 | tests 可达；via test_apply_pin_preserves_first_pin_time_and_clears_on_unpin -> apply_task_metadata |
| taskmeta/task_metadata.py | task_order_key | taskmeta/task_metadata.py:519 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_sort_tasks_pins_newest_first_then_creation_time -> sort_tasks -> task_order_key |
| taskmeta/task_metadata.py | sort_tasks | taskmeta/task_metadata.py:530 | `tests/test_task_metadata.py:254` | R3 | tests 可达；via test_sort_tasks_pins_newest_first_then_creation_time -> sort_tasks |
| taskmeta/task_service.py | configure | taskmeta/task_service.py:405 | `tests/test_task_templates.py:326`<br>`tests/test_task_templates.py:391` | R3 | tests 可达；via client -> configure |
| taskmeta/task_service.py | reset_service | taskmeta/task_service.py:435 | `tests/test_task_templates.py:333`<br>`tests/test_task_templates.py:440` | R3 | tests 可达；via client -> reset_service |
| taskmeta/task_templates.py | ParamSchema.names | taskmeta/task_templates.py:237 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_param_schema_applies_defaults_and_keeps_declared_order -> ParamSchema.validate -> ParamSchema.names |
| taskmeta/task_templates.py | ParamSchema.validate | taskmeta/task_templates.py:246 | `tests/test_task_templates.py:203`<br>`tests/test_task_templates.py:210` | R3 | tests 可达；via test_param_schema_applies_defaults_and_keeps_declared_order -> ParamSchema.validate |
| taskmeta/task_templates.py | ParamSchema.to_dict | taskmeta/task_templates.py:275 | `tests/test_task_templates.py:220` | R3 | tests 可达；via test_param_schema_roundtrip_and_invalid_declarations -> ParamSchema.to_dict |
| taskmeta/task_templates.py | template_placeholders | taskmeta/task_templates.py:328 | `tests/test_task_templates.py:241` | R3 | tests 可达；via test_render_replaces_placeholders_and_bool_uses_lowercase -> template_placeholders |
| taskmeta/task_templates.py | TaskTemplate.nkey | taskmeta/task_templates.py:407 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_repository_dump_and_load_restores_templates_and_sequence -> TaskTemplateRepository.load -> TaskTemplate.nkey |
| taskmeta/task_templates.py | TaskTemplate.decode | taskmeta/task_templates.py:441 | `tests/test_task_templates.py:288` | R3 | tests 可达；via test_template_dict_roundtrip_preserves_every_field -> TaskTemplate.decode |
| taskmeta/task_templates.py | TaskTemplateRepository.count | taskmeta/task_templates.py:733 | `tests/test_task_templates.py:77` | R3 | tests 可达；via test_create_normalizes_whitespace_and_rejects_duplicate_name_ignoring_case -> TaskTemplateRepository.count |
| taskmeta/task_templates.py | TaskTemplateRepository.dump | taskmeta/task_templates.py:738 | `tests/test_task_templates.py:298` | R3 | tests 可达；via test_repository_dump_and_load_restores_templates_and_sequence -> TaskTemplateRepository.dump |
| taskmeta/task_templates.py | TaskTemplateRepository.load | taskmeta/task_templates.py:747 | `tests/test_task_templates.py:301`<br>`tests/test_task_templates.py:317` | R3 | tests 可达；via test_repository_dump_and_load_restores_templates_and_sequence -> TaskTemplateRepository.load |
| traffic/traffic_boot.py | traffic_status | traffic/traffic_boot.py:249 | `tests/test_wiring_assets.py:594` | R3 | tests 可达；via test_recorder_records_exchange_and_publishes_endpoint -> traffic_status |
| traffic/traffic_ca.py | cert_validity | traffic/traffic_ca.py:129 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_ca_pem_roundtrip_keeps_identity -> CertificateAuthority.load -> cert_validity |
| traffic/traffic_ca.py | CertificateAuthority.load | traffic/traffic_ca.py:281 | `tests/test_traffic.py:259`<br>`tests/test_traffic.py:263` | R3 | tests 可达；via test_ca_pem_roundtrip_keeps_identity -> CertificateAuthority.load |
| traffic/traffic_ca.py | CertificateAuthority.cache_stats | traffic/traffic_ca.py:409 | `tests/test_traffic.py:221`<br>`tests/test_traffic.py:224`<br>`tests/test_traffic.py:492` | R3 | tests 可达；via test_leaf_cache_returns_same_certificate -> CertificateAuthority.cache_stats |
| traffic/traffic_extract.py | get_enrich_hook | traffic/traffic_extract.py:66 | `tests/test_wiring_assets.py:479`<br>`tests/test_wiring_assets.py:548`<br>`tests/test_wiring_assets.py:640` | R3 | tests 可达；via test_recorder_enrich_hook_fires_when_enabled -> get_enrich_hook |
| traffic/traffic_extract.py | enrich_errors | traffic/traffic_extract.py:71 | `tests/test_wiring_assets.py:482`<br>`tests/test_wiring_assets.py:524` | R3 | tests 可达；via test_hook_failure_does_not_break_recording -> enrich_errors |
| traffic/traffic_extract.py | EndpointCandidate.key | traffic/traffic_extract.py:286 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_randomized_requests_merge_into_one_endpoint -> derive_endpoints -> EndpointCandidate.key |
| traffic/traffic_extract.py | derive_endpoints | traffic/traffic_extract.py:355 | `tests/test_traffic.py:565` | R3 | tests 可达；via test_randomized_requests_merge_into_one_endpoint -> derive_endpoints |
| traffic/traffic_extract.py | sync_task | traffic/traffic_extract.py:425 | `tests/test_traffic.py:662` | R3 | tests 可达；via test_sync_task_publishes_all_endpoints -> sync_task |
| traffic/traffic_record.py | normalize_body_text | traffic/traffic_record.py:184 | `tests/test_traffic.py:579`<br>`tests/test_traffic.py:582` | R3 | tests 可达；via test_normalization_strips_timestamps_and_hashes -> normalize_body_text |
| traffic/traffic_record.py | exchange_key | traffic/traffic_record.py:229 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via TrafficStore.group_by_endpoint -> group_exchanges -> HttpExchange.key -> exchange_key |
| traffic/traffic_record.py | HttpExchange.stable_query | traffic/traffic_record.py:306 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via TrafficStore.group_by_endpoint -> group_exchanges -> HttpExchange.key -> HttpExchange.stable_query |
| traffic/traffic_record.py | HttpExchange.key | traffic/traffic_record.py:309 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_store_groups_same_endpoint -> TrafficStore.group_by_endpoint -> group_exchanges -> HttpExchange.key |
| traffic/traffic_record.py | TrafficStore.list | traffic/traffic_record.py:526 | `tests/test_traffic.py:284`<br>`tests/test_traffic.py:285`<br>`tests/test_traffic.py:326`<br>`tests/test_traffic.py:376` | R3 | tests 可达；via test_chunked_response_body_recorded -> TrafficStore.list |
| traffic/traffic_record.py | TrafficStore.group_by_endpoint | traffic/traffic_record.py:565 | `tests/test_traffic.py:782` | R3 | tests 可达；via test_store_groups_same_endpoint -> TrafficStore.group_by_endpoint |
| traffic/traffic_record.py | TrafficStore.endpoint_count | traffic/traffic_record.py:569 | `tests/test_traffic.py:781` | R3 | tests 可达；via test_store_groups_same_endpoint -> TrafficStore.endpoint_count |
| traffic/traffic_record.py | TrafficStore.clear | traffic/traffic_record.py:576 | `tests/test_traffic.py:711` | R3 | tests 可达；via test_store_blocks_cross_task_reads -> TrafficStore.clear |
| traffic/traffic_record.py | TrafficStore.load_task | traffic/traffic_record.py:591 | `tests/test_traffic.py:729`<br>`tests/test_traffic.py:735`<br>`tests/test_traffic.py:736` | R3 | tests 可达；via test_store_sqlite_persistence -> TrafficStore.load_task |
| traffic/traffic_record.py | group_exchanges | traffic/traffic_record.py:621 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_store_groups_same_endpoint -> TrafficStore.group_by_endpoint -> group_exchanges |
| triggers/trigger_service.py | TriggerService.evaluate_and_fire | triggers/trigger_service.py:500 | `tests/test_triggers.py:306`<br>`tests/test_triggers.py:307`<br>`tests/test_triggers.py:312`<br>`tests/test_triggers.py:314` | R3 | tests 可达；via test_service_cooldown_window -> TriggerService.evaluate_and_fire |
| triggers/trigger_service.py | get_service | triggers/trigger_service.py:558 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_run_agent_publishes_filtered_plan_from_recent_intents -> run_agent -> _s806_step_triggers -> get_service |
| triggers/trigger_store.py | TriggerStore.close | triggers/trigger_store.py:248 | `tests/test_triggers.py:276`<br>`tests/test_triggers.py:281` | R3 | tests 可达；via test_fired_set_survives_reopen -> TriggerStore.close |
| triggers/trigger_store.py | SQLiteTriggerStore.close | triggers/trigger_store.py:511 | `tests/test_triggers.py:276`<br>`tests/test_triggers.py:281` | R3 | tests 可达；via test_fired_set_survives_reopen -> SQLiteTriggerStore.close |
| vector/qdrant_compat.py | installed_version | vector/qdrant_compat.py:20 | `tests/test_qdrant_compat.py:32` | R3 | tests 可达；via test_installed_version_is_readable -> installed_version |
| vector/qdrant_compat.py | is_compatible | vector/qdrant_compat.py:27 | `tests/test_qdrant_compat.py:21`<br>`tests/test_qdrant_compat.py:22`<br>`tests/test_qdrant_compat.py:23`<br>`tests/test_qdrant_compat.py:24` | R3 | tests 可达；via test_compatible_versions -> is_compatible |
| vector/qdrant_compat.py | check_compatible | vector/qdrant_compat.py:39 | `tests/test_qdrant_compat.py:36` | R3 | tests 可达；via test_check_compatible_never_raises -> check_compatible |
| workspace/workspace_models.py | resolve_inside | workspace/workspace_models.py:215 | `tests/test_workspace.py:108` | R3 | tests 可达；via test_resolve_inside_blocks_symlink_escape -> resolve_inside |
| workspace/workspace_store.py | DiskWorkspaceStore.task_root | workspace/workspace_store.py:406 | 无直接 test 调用（经 tests 链） | R3 | tests 可达；via test_workspace_clear_task_refuses_outside_root -> DiskWorkspaceStore.clear_task -> DiskWorkspaceStore.task_root |
| workspace/workspace_store.py | DiskWorkspaceStore.clear_task | workspace/workspace_store.py:523 | `tests/test_common_fs_safe_rmtree.py:199` | R3 | tests 可达；via test_workspace_clear_task_refuses_outside_root -> DiskWorkspaceStore.clear_task |

### 3.4 R4 全表（无 R1/R2/R3 可达路径）

共 939 个；其中严格零直接生产/测试调用 801 个，其余 138 个只有其他 R4 死代码调用。

| 模块 | 符号 | 实现(file:line) | 调用方(file:line) | 判定 | 证据 |
|---|---|---|---|---|---|
| agent/planner.py | push_intervention | agent/planner.py:410 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| agent/planner.py | run_agent_in_background | agent/planner.py:1367 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| agent/report.py | section_for_b_metric | agent/report.py:969 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| agent/task_registry.py | TaskRegistry.cleanup_loop | agent/task_registry.py:187 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| agent/task_registry.py | TaskRegistry.list_by_user | agent/task_registry.py:248 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| agent/task_registry.py | TaskRegistry.mark_running | agent/task_registry.py:341 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| agent/task_registry.py | TaskRegistry.mark_done | agent/task_registry.py:349 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=7/12 |
| agent/task_registry.py | TaskRegistry.mark_finalizing | agent/task_registry.py:374 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=4/0 |
| agent/task_registry.py | TaskRegistry.mark_stopped | agent/task_registry.py:413 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=4/0 |
| agent/task_registry.py | TaskRegistry.set_tree | agent/task_registry.py:445 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| agent/task_registry.py | TaskRegistry.get_tree | agent/task_registry.py:452 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=4/10 |
| agent/task_registry.py | TaskRegistry.set_stop_requested | agent/task_registry.py:456 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| agent/task_registry.py | TaskRegistry.cancel_task | agent/task_registry.py:464 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| agent/task_registry.py | TaskRegistry.push_intervention | agent/task_registry.py:518 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| agent/task_registry.py | TaskRegistry.pause_info | agent/task_registry.py:578 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=9/4 |
| agent/task_registry.py | TaskRegistry.restart_task | agent/task_registry.py:591 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/4 |
| agent/task_registry.py | TaskRegistry.get_resume_context | agent/task_registry.py:617 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/1 |
| agent/task_registry.py | init_registry | agent/task_registry.py:655 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| agent/tree.py | ensure_tree | agent/tree.py:77 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| agent/utility_tools.py | tree_update | agent/utility_tools.py:547 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=21/7 |
| archive/archive_models.py | ArchiveState.is_terminal | archive/archive_models.py:194 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=8/1 |
| archive/archive_models.py | ArchiveState.is_deletable | archive/archive_models.py:199 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| archive/archive_models.py | ArchiveState.is_restorable | archive/archive_models.py:205 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| archive/archive_models.py | ArchiveEntry.to_dict | archive/archive_models.py:473 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=312/57 |
| archive/archive_models.py | ArchiveManifest.paths | archive/archive_models.py:555 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=60/52 |
| archive/archive_models.py | ArchiveManifest.summary | archive/archive_models.py:566 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=560/381 |
| archive/archive_package.py | PackageStats.to_dict | archive/archive_package.py:130 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=312/57 |
| archive/archive_package.py | PackageContent.task_id | archive/archive_package.py:153 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=3521/1417 |
| archive/archive_package.py | PackageContent.summary | archive/archive_package.py:160 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=560/381 |
| archive/archive_package.py | StagedFile.to_dict | archive/archive_package.py:851 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=312/57 |
| archive/archive_service.py | BatchItem.to_dict | archive/archive_service.py:214 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=312/57 |
| archive/archive_service.py | ArchiveService.delete_many | archive/archive_service.py:864 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| archive/archive_store.py | ArchiveStore.close | archive/archive_store.py:233 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=204/165 |
| archive/archive_store.py | MemoryArchiveStore.close | archive/archive_store.py:307 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=204/165 |
| archive/archive_store.py | total_bytes | archive/archive_store.py:482 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=27/1 |
| auth/discover.py | discover_or_fallback | auth/discover.py:480 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| auth/redact.py | redact_event | auth/redact.py:100 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| auth/session_vault.py | AuthSessionVault.key | auth/session_vault.py:406 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2776/445 |
| auth/sessions.py | Session.done | auth/sessions.py:99 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=120/183 |
| auth/sessions.py | Session.public | auth/sessions.py:102 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=61/29 |
| auth/sessions.py | SessionStore.drop | auth/sessions.py:159 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=13/8 |
| auth/sessions.py | SessionStore.clear | auth/sessions.py:163 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=66/19 |
| auth/sessions.py | SessionStore.count | auth/sessions.py:167 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=406/240 |
| bench/b01.py | b01_cases | bench/b01.py:273 | `app/bench/b01.py:293` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=2/0 |
| bench/b01.py | run_b01 | bench/b01.py:292 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=3/0 |
| bench/b02.py | b02_cases | bench/b02.py:240 | `app/bench/b02.py:260` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=2/0 |
| bench/b02.py | run_b02 | bench/b02.py:259 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| bench/b03.py | b03_cases | bench/b03.py:326 | `app/bench/b03.py:346` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=2/0 |
| bench/b03.py | run_b03 | bench/b03.py:345 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| bench/b04.py | b04_cases | bench/b04.py:275 | `app/bench/b04.py:295` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=2/0 |
| bench/b04.py | run_b04 | bench/b04.py:294 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| bench/b05.py | b05_cases | bench/b05.py:529 | `app/bench/b05.py:549` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=2/0 |
| bench/b05.py | run_b05 | bench/b05.py:548 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| bench/b06.py | b06_cases | bench/b06.py:458 | `app/bench/b06.py:478` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=2/0 |
| bench/b06.py | run_b06 | bench/b06.py:477 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| bench/b07.py | b07_cases | bench/b07.py:441 | `app/bench/b07.py:461` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=2/0 |
| bench/b07.py | run_b07 | bench/b07.py:460 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| bench/b08.py | b08_cases | bench/b08.py:596 | `app/bench/b08.py:619` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=2/0 |
| bench/b08.py | run_b08 | bench/b08.py:618 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| bench/b09b.py | run_b09b | bench/b09b.py:52 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=3/0 |
| bench/b_series.py | register | bench/b_series.py:73 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=35/54 |
| bench/b_series.py | run_all | bench/b_series.py:87 | `app/bench/run_baseline.py:139` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=8/0 |
| bench/b_series.py | metrics_of | bench/b_series.py:129 | `app/bench/run_baseline.py:140` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=6/0 |
| bench/b_series.py | five_metric_summary | bench/b_series.py:162 | `app/bench/run_baseline.py:165` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=5/0 |
| bench/failure_taxonomy.py | Failure.as_dict | bench/failure_taxonomy.py:38 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| bench/p5_ad_real.py | ad_cases | bench/p5_ad_real.py:37 | `app/bench/p5_ad_real.py:53` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=4/0 |
| bench/p5_ad_real.py | run_ad_real_lab | bench/p5_ad_real.py:52 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=3/0 |
| bench/p5_social_real.py | run_social_real_lab | bench/p5_social_real.py:58 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=3/0 |
| bench/p5_web3_real.py | web3_cases | bench/p5_web3_real.py:33 | `app/bench/p5_web3_real.py:49` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=4/0 |
| bench/p5_web3_real.py | run_web3_real_lab | bench/p5_web3_real.py:48 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=3/0 |
| bench/regression_gate.py | GateResult.as_dict | bench/regression_gate.py:19 | `app/bench/regression_gate.py:68` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=242/35 |
| bench/regression_gate.py | compare_files | bench/regression_gate.py:58 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=3/0 |
| bench/regression_gate.py | enforce | bench/regression_gate.py:66 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=3/0 |
| bench/run_baseline.py | collect | bench/run_baseline.py:137 | `app/bench/run_baseline.py:526` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=2/1 |
| bench/run_baseline.py | collect_fp_candidates | bench/run_baseline.py:285 | `app/bench/run_baseline.py:536` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=3/0 |
| bench/run_baseline.py | render_fp_md | bench/run_baseline.py:376 | `app/bench/run_baseline.py:539` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=2/0 |
| bench/run_baseline.py | main | bench/run_baseline.py:505 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=47/93 |
| bench/runner.py | CaseResult.as_dict | bench/runner.py:46 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| bench/runner.py | BenchmarkReport.save | bench/runner.py:81 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=44/4 |
| bench/suites.py | B10Case | bench/suites.py:33 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=0/0 |
| broadcast.py | Subscription.qsize | broadcast.py:48 | `app/broadcast.py:49`<br>`app/broadcast.py:65` | R4 | AST可达调用=0；direct_prod=2，direct_test=0；文本命中 prod/test=7/0 |
| broadcast.py | reset_broadcaster | broadcast.py:180 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| cache.py | LocalTTLCache | cache.py:43 | `app/cache.py:164` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=0/0 |
| cache.py | LocalTTLCache.get | cache.py:59 | `app/cache.py:304` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=6873/1021 |
| cache.py | LocalTTLCache.set | cache.py:95 | `app/cache.py:357` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=556/371 |
| cache.py | LocalTTLCache.delete | cache.py:128 | `app/cache.py:394` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=114/74 |
| cache.py | LocalTTLCache.clear | cache.py:144 | `app/cache.py:420` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=66/19 |
| cache.py | CacheManager.get | cache.py:265 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=6873/1021 |
| cache.py | CacheManager.set | cache.py:311 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=556/371 |
| cache.py | CacheManager.delete | cache.py:371 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=114/74 |
| cache.py | CacheManager.close | cache.py:401 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=204/165 |
| cache.py | cache_get | cache.py:445 | `app/services/chat.py:486` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=5/0 |
| cache.py | cache_set | cache.py:456 | `app/services/chat.py:645` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=5/0 |
| cache.py | cache_delete | cache.py:475 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| captcha/helper_client.py | health | captcha/helper_client.py:128 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=72/48 |
| catalog/predicates.py | Predicate | catalog/predicates.py:21 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=0/0 |
| catalog/predicates.py | Predicate.as_seed | catalog/predicates.py:39 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| catalog/predicates.py | is_known_predicate | catalog/predicates.py:121 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=3/0 |
| catalog/primitives.py | Primitive.as_payload | catalog/primitives.py:36 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=7/3 |
| catalog/primitives.py | tools_of | catalog/primitives.py:194 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=3/0 |
| clients/backend.py | get_session | clients/backend.py:152 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=3/0 |
| clients/backend.py | get_task_status | clients/backend.py:162 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/4 |
| clients/backend.py | create_scan_task | clients/backend.py:173 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=3/6 |
| clients/backend.py | record_attack_experience | clients/backend.py:190 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/2 |
| clients/backend.py | recall_attack_experience | clients/backend.py:202 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/2 |
| clients/backend.py | report_stop | clients/backend.py:221 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/5 |
| clients/backend.py | report_token_usage | clients/backend.py:232 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/4 |
| clients/backend.py | get_engagement | clients/backend.py:257 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=6/0 |
| collector/browser_engine.py | close_browser_engine | collector/browser_engine.py:581 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| collector/exporter.py | to_har_json | collector/exporter.py:94 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| collector/http_engine.py | HttpEngine.close | collector/http_engine.py:117 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=204/165 |
| collector/http_engine.py | close_engine | collector/http_engine.py:342 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/1 |
| collector/session.py | SessionSpec.from_payload | collector/session.py:58 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=6/3 |
| collector/session.py | reset_store | collector/session.py:377 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=5/3 |
| collector/spec.py | RequestSpec.to_dict | collector/spec.py:25 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=312/57 |
| collector/spec.py | ResponseSpec.ok | collector/spec.py:57 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=854/937 |
| company/models.py | ScopeRule.payload | company/models.py:100 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1830/1039 |
| company/models.py | ScopeRule.to_dict | company/models.py:114 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=312/57 |
| company/models.py | CompanyWithScope.scope | company/models.py:144 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=639/226 |
| company/models.py | ScopeInput.to_dict | company/models.py:165 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=312/57 |
| company/scope.py | ParsedScope.to_dict | company/scope.py:119 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=312/57 |
| company/service.py | CompanyService.store | company/service.py:60 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=698/1508 |
| company/service.py | CompanyService.graph | company/service.py:64 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=479/916 |
| company/store.py | CompanyStore.conn | company/store.py:243 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=335/193 |
| concurrency.py | ConcurrencyLimiter | concurrency.py:35 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=0/0 |
| concurrency.py | ConcurrencyLimiter.acquire | concurrency.py:61 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=35/82 |
| concurrency.py | ConcurrencyLimiter.status | concurrency.py:101 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1509/1170 |
| concurrency.py | concurrency_status | concurrency.py:242 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| concurrency.py | analyze_context | concurrency.py:269 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| concurrency.py | chat_context | concurrency.py:280 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| concurrency.py | batch_context | concurrency.py:291 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| concurrency.py | fusion_context | concurrency.py:302 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| config.py | Settings | config.py:25 | `app/config.py:286` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=0/0 |
| config.py | Settings.knowledge_dir | config.py:261 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=10/6 |
| config.py | get_settings | config.py:284 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| conversations.py | Conversation.message_count | conversations.py:392 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=15/13 |
| conversations.py | Conversation.last_seq | conversations.py:396 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| conversations.py | ConversationStore.snapshot | conversations.py:615 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=174/95 |
| ctf/cli.py | main | ctf/cli.py:48 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=47/93 |
| ctf/client.py | CTFClient.cookies | ctf/client.py:35 | `app/ctf/client.py:36` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=236/69 |
| cve/cpe.py | Cpe.is_wildcard_version | cve/cpe.py:73 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/2 |
| cve/cpe.py | Cpe.to_dict | cve/cpe.py:98 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=312/57 |
| cve/cpe.py | iter_cpe_strings | cve/cpe.py:278 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| cve/store.py | CveStore.available | cve/store.py:287 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=128/87 |
| engagement/client.py | list_approvals | engagement/client.py:126 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=5/1 |
| engagement/client.py | task_engagement_id | engagement/client.py:146 | `app/engagement/roe_gate.py:115` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=5/0 |
| engagement/roe_gate.py | roe_enabled | engagement/roe_gate.py:93 | `app/engagement/roe_gate.py:144` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=5/0 |
| engagement/roe_gate.py | RoeToolGate.enabled | engagement/roe_gate.py:143 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=302/122 |
| engagement/roe_gate.py | RoeToolGate.check | engagement/roe_gate.py:157 | `app/bench/b08.py:121`<br>`app/bench/b08.py:230` | R4 | AST可达调用=0；direct_prod=2，direct_test=0；文本命中 prod/test=104/135 |
| engagement/roe_gate.py | install_default_gate | engagement/roe_gate.py:201 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=4/0 |
| enrich/enrich_asset.py | EnrichOutcome.ok | enrich/enrich_asset.py:139 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=854/937 |
| enrich/enrich_dns.py | DnsResolution.ok | enrich/enrich_dns.py:135 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=854/937 |
| enrich/enrich_dns.py | DnsResolution.has_records | enrich/enrich_dns.py:140 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=3/2 |
| enrich/enrich_mmh3.py | same_favicon | enrich/enrich_mmh3.py:119 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| enrich/enrich_probe.py | TechRule | enrich/enrich_probe.py:56 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=0/0 |
| enrich/enrich_probe.py | TechRule.compiled | enrich/enrich_probe.py:66 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=7/0 |
| enrich/enrich_probe.py | TechHit.as_dict | enrich/enrich_probe.py:145 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| enrich/enrich_probe.py | ProbeResult.ok | enrich/enrich_probe.py:168 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=854/937 |
| enrich/enrich_probe.py | ProbeResult.as_dict | enrich/enrich_probe.py:176 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| enrich/enrich_probe.py | probe_host | enrich/enrich_probe.py:395 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| findings/evidence.py | EvidenceError.as_dict | findings/evidence.py:65 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| findings/models.py | DBFinding.report_stale | findings/models.py:158 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=3/4 |
| findings/models.py | FindingGroup.to_dict | findings/models.py:250 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=312/57 |
| findings/models.py | FindingAssetNode.to_dict | findings/models.py:312 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=312/57 |
| findings/models.py | Retest.active | findings/models.py:408 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=164/72 |
| findings/models.py | Retest.to_dict | findings/models.py:412 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=312/57 |
| findings/models.py | ActiveRetest.to_dict | findings/models.py:459 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=312/57 |
| findings/models.py | FindingMeta.to_dict | findings/models.py:505 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=312/57 |
| findings/service.py | FindingsService.delete_by_task | findings/service.py:406 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/1 |
| findings/service.py | FindingsService.meta_by_node_id | findings/service.py:409 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| findings/service.py | FindingsService.recover_retests | findings/service.py:438 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=4/3 |
| findings/service.py | FindingsService.edit_binding | findings/service.py:494 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=5/6 |
| findings/service.py | FindingsService.sweep_unreferenced | findings/service.py:503 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=6/8 |
| findings/store.py | FindingStoreError.as_dict | findings/store.py:116 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| forge/toolforge.py | ToolForge.remove | forge/toolforge.py:314 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=2；文本命中 prod/test=16/7 |
| forge/toolforge.py | ToolForge.list_tools | forge/toolforge.py:337 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=11/11 |
| forge/toolforge.py | ToolForge.get | forge/toolforge.py:340 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=6873/1021 |
| intercept/asset_intercept.py | Decision.allowed | intercept/asset_intercept.py:174 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=222/121 |
| intercept/asset_intercept.py | Decision.denied | intercept/asset_intercept.py:179 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=34/60 |
| intercept/asset_intercept.py | Decision.suspended | intercept/asset_intercept.py:184 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=9/16 |
| intercept/asset_intercept.py | Decision.asking | intercept/asset_intercept.py:189 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/1 |
| intercept/asset_intercept.py | Decision.to_dict | intercept/asset_intercept.py:193 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=312/57 |
| intercept/asset_intercept.py | AssetRule.specificity | intercept/asset_intercept.py:253 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=5/0 |
| intercept/asset_intercept.py | AssetInterceptPolicy.gate | intercept/asset_intercept.py:389 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=85/233 |
| intercept/asset_intercept.py | AssetInterceptPolicy.close | intercept/asset_intercept.py:656 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=204/165 |
| intercept/asset_intercept.py | install_asset_intercept | intercept/asset_intercept.py:660 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=4/0 |
| intercept/intent_intervention.py | IntentRule.specificity | intercept/intent_intervention.py:228 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=5/0 |
| intercept/intent_intervention.py | IntentRule.limit | intercept/intent_intervention.py:236 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=836/98 |
| intercept/intent_intervention.py | IntentRule.matches | intercept/intent_intervention.py:239 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=70/32 |
| intercept/intent_intervention.py | IntentInterventionPolicy.gate | intercept/intent_intervention.py:336 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=85/233 |
| intercept/intent_intervention.py | IntentInterventionPolicy.reset | intercept/intent_intervention.py:464 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=55/46 |
| intercept/intent_intervention.py | IntentInterventionPolicy.close | intercept/intent_intervention.py:804 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=204/165 |
| intercept/intent_intervention.py | install_intent_intervention | intercept/intent_intervention.py:808 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=4/0 |
| intercept/intercept_audit.py | AuditRecord.to_dict | intercept/intercept_audit.py:93 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=312/57 |
| intercept/intercept_audit.py | AuditRecord.changed | intercept/intercept_audit.py:113 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=135/35 |
| intercept/intercept_audit.py | InterceptAudit.record_decision | intercept/intercept_audit.py:159 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| intercept/intercept_audit.py | SqliteAudit.records | intercept/intercept_audit.py:348 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=100/92 |
| intercept/intercept_gate.py | InterceptRequest.pending | intercept/intercept_gate.py:122 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=109/82 |
| intercept/intercept_gate.py | InterceptRequest.approved | intercept/intercept_gate.py:126 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=46/62 |
| intercept/intercept_gate.py | InterceptRequest.rejected | intercept/intercept_gate.py:130 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=121/94 |
| intercept/intercept_gate.py | InterceptRequest.remaining | intercept/intercept_gate.py:137 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=97/29 |
| intercept/intercept_gate.py | GateOutcome.suspended | intercept/intercept_gate.py:189 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=9/16 |
| intercept/intercept_gate.py | InterceptGate.all_requests | intercept/intercept_gate.py:593 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| intercept/intercept_gate.py | InterceptGate.history | intercept/intercept_gate.py:600 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=182/112 |
| intercept/intercept_gate.py | install_gate | intercept/intercept_gate.py:622 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=4/0 |
| intercept/intercept_rules.py | surface | intercept/intercept_rules.py:183 | `app/intercept/intercept_rules.py:300`<br>`app/intercept/intercept_rules.py:308`<br>`app/intercept/intercept_rules.py:316`<br>`app/intercept/intercept_rules.py:326` | R4 | AST可达调用=0；direct_prod=5，direct_test=0；文本命中 prod/test=69/29 |
| intercept/intercept_rules.py | is_shell_tool | intercept/intercept_rules.py:196 | `app/intercept/intercept_rules.py:324`<br>`app/intercept/intercept_rules.py:351`<br>`app/intercept/intercept_rules.py:356`<br>`app/intercept/intercept_rules.py:365` | R4 | AST可达调用=0；direct_prod=4，direct_test=0；文本命中 prod/test=6/0 |
| intercept/intercept_rules.py | is_http_tool | intercept/intercept_rules.py:203 | `app/intercept/intercept_rules.py:334`<br>`app/intercept/intercept_rules.py:375` | R4 | AST可达调用=0；direct_prod=2，direct_test=0；文本命中 prod/test=4/0 |
| intercept/intercept_rules.py | is_write_tool | intercept/intercept_rules.py:210 | `app/intercept/intercept_rules.py:344`<br>`app/intercept/intercept_rules.py:351` | R4 | AST可达调用=0；direct_prod=2，direct_test=0；文本命中 prod/test=4/0 |
| intercept/intercept_rules.py | is_read_tool | intercept/intercept_rules.py:217 | `app/intercept/intercept_rules.py:324` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=3/0 |
| intercept/intercept_rules.py | Reason.to_dict | intercept/intercept_rules.py:231 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=312/57 |
| intercept/intercept_rules.py | Verdict.safe | intercept/intercept_rules.py:264 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=72/19 |
| intercept/intercept_rules.py | Verdict.dangerous | intercept/intercept_rules.py:268 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=12/2 |
| intercept/intercept_rules.py | Verdict.suspended | intercept/intercept_rules.py:272 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=9/16 |
| intercept/intercept_rules.py | Verdict.primary | intercept/intercept_rules.py:281 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=91/11 |
| intercept/intercept_rules.py | Verdict.to_dict | intercept/intercept_rules.py:289 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=312/57 |
| kb/embeddings.py | OpenAIEmbedding | kb/embeddings.py:196 | `app/kb/embeddings.py:292` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=0/0 |
| kb/embeddings.py | OpenAIEmbedding.signature | kb/embeddings.py:211 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=95/32 |
| kb/embeddings.py | OpenAIEmbedding.embed | kb/embeddings.py:220 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=5/2 |
| kb/embeddings.py | OpenAIEmbedding.encode | kb/embeddings.py:246 | `app/kb/embeddings.py:316` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=191/65 |
| kb/embeddings.py | EmbeddingService | kb/embeddings.py:282 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=0/0 |
| kb/embeddings.py | EmbeddingService.encode | kb/embeddings.py:300 | `app/kb/embeddings.py:357`<br>`app/kb/embeddings.py:432` | R4 | AST可达调用=0；direct_prod=2，direct_test=0；文本命中 prod/test=191/65 |
| kb/embeddings.py | EmbeddingService.encode_documents | kb/embeddings.py:344 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| kb/embeddings.py | EmbeddingService.encode_query | kb/embeddings.py:426 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| kb/governance.py | KnowledgeMeta.as_dict | kb/governance.py:280 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| kb/governance.py | KnowledgeMeta.patched | kb/governance.py:285 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=10/23 |
| kb/governance.py | TenantRequired.as_dict | kb/governance.py:403 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| kb/governance.py | default_actor | kb/governance.py:463 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| kb/governance.py | GovernanceDecision.as_dict | kb/governance.py:605 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| kb/loader.py | KnowledgeDocument.source | kb/loader.py:99 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=593/210 |
| kb/loader.py | parse_frontmatter | kb/loader.py:605 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=9/4 |
| kb/loader.py | detect_category | kb/loader.py:610 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=4/0 |
| kb/loader.py | load_file | kb/loader.py:620 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=6/0 |
| kb/loader.py | load_all | kb/loader.py:625 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=8/2 |
| kb/retriever.py | VectorRetriever.search | kb/retriever.py:222 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=259/45 |
| kb/retriever.py | VectorRetriever.cosine | kb/retriever.py:244 | `app/kb/retriever.py:297` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=2/0 |
| kb/retriever.py | VectorRetriever.local_search | kb/retriever.py:284 | `app/kb/retriever.py:237` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=2/0 |
| kb/retriever.py | VectorRetriever.qdrant_search | kb/retriever.py:327 | `app/kb/retriever.py:232` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=2/0 |
| kb/retriever.py | HybridRetriever.search_governed | kb/retriever.py:841 | `app/kb/retriever.py:993` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=3/2 |
| kb/retriever.py | hybrid_search_governed | kb/retriever.py:985 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| kb/vector_store.py | VectorStore.migrate_payloads | kb/vector_store.py:46 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=3/2 |
| kb/vector_store.py | QdrantStore.raw_payloads | kb/vector_store.py:116 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| kb/vector_store.py | QdrantStore.migrate_payloads | kb/vector_store.py:147 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=3/2 |
| kb/vector_store.py | InMemoryStore.raw_payloads | kb/vector_store.py:223 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| kb/vector_store.py | ensure_data_dir | kb/vector_store.py:296 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| kernel/context.py | set_phase | kernel/context.py:110 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| kernel/context.py | set_ctf | kernel/context.py:114 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| kernel/context.py | reset_ctf | kernel/context.py:123 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| kernel/context.py | is_read_only | kernel/context.py:136 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=7/6 |
| kernel/context.py | set_plan_hash | kernel/context.py:140 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| kernel/context.py | reset_plan_hash | kernel/context.py:144 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| kernel/context.py | current_plan_hash | kernel/context.py:148 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| kernel/invoke.py | invoke | kernel/invoke.py:92 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=12/7 |
| kernel/policy.py | Policy.enabled | kernel/policy.py:54 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=302/122 |
| kernel/policy.py | ReadOnlyPolicy.enabled | kernel/policy.py:140 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=302/122 |
| kernel/policy.py | ApprovalPolicy.gate | kernel/policy.py:321 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=85/233 |
| kernel/policy.py | ApprovalPolicy.classifier | kernel/policy.py:325 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=15/44 |
| kernel/policy.py | ApprovalPolicy.asset_policy | kernel/policy.py:333 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=6/22 |
| kernel/policy.py | ApprovalPolicy.intent_policy | kernel/policy.py:338 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=6/34 |
| kernel/tool_lock.py | LeaseLost | kernel/tool_lock.py:40 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=0/0 |
| kernel/tool_lock.py | LeaseBackendUnavailable | kernel/tool_lock.py:44 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=0/0 |
| kernel/tool_lock.py | LeaseBackend.release | kernel/tool_lock.py:56 | `app/kernel/tool_lock.py:263` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=36/72 |
| kernel/tool_lock.py | RedisLeaseBackend.release | kernel/tool_lock.py:98 | `app/kernel/tool_lock.py:263` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=36/72 |
| kernel/tool_lock.py | FakeLeaseBackend.acquire | kernel/tool_lock.py:114 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=35/82 |
| kernel/tool_lock.py | FakeLeaseBackend.renew | kernel/tool_lock.py:121 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=4/5 |
| kernel/tool_lock.py | FakeLeaseBackend.release | kernel/tool_lock.py:129 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=36/72 |
| kernel/tool_lock.py | Lease.lost_or_unavailable | kernel/tool_lock.py:152 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/2 |
| kernel/tool_lock.py | Lease.should_abort | kernel/tool_lock.py:155 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/3 |
| kernel/types.py | InvocationContext.bump | kernel/types.py:29 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=6/5 |
| kernel/types.py | Decision.denied | kernel/types.py:58 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=34/60 |
| knowledge/citation.py | Citation.as_dict | knowledge/citation.py:23 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| knowledge/fetcher.py | FetchResult.ok | knowledge/fetcher.py:49 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=854/937 |
| knowledge/fetcher.py | FetchResult.as_dict | knowledge/fetcher.py:52 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| knowledge/parser.py | ParsedDoc.as_dict | knowledge/parser.py:74 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| labs/lab_verifier.py | looks_like_flag | labs/lab_verifier.py:94 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=5/6 |
| llm.py | LLMClient.health_check | llm.py:246 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=3/0 |
| llm.py | chat | llm.py:1108 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=75/99 |
| llmrec/llm_record.py | default_record_id | llmrec/llm_record.py:207 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=5/0 |
| llmrec/llm_record.py | LlmRecord.to_dict | llmrec/llm_record.py:274 | `app/llmrec/llm_record.py:465` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=312/57 |
| llmrec/llm_record.py | LlmRecord.from_row | llmrec/llm_record.py:319 | `app/llmrec/llm_record.py:488` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=16/0 |
| llmrec/llm_record.py | LlmRecord.ok | llmrec/llm_record.py:324 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=854/937 |
| llmrec/llm_record.py | LlmRecord.tokens_total | llmrec/llm_record.py:328 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=16/5 |
| llmrec/llm_record.py | RecordStore.get | llmrec/llm_record.py:374 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=6873/1021 |
| llmrec/llm_record.py | RecordStore.clear | llmrec/llm_record.py:383 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=66/19 |
| llmrec/llm_record.py | RecordStore.delete | llmrec/llm_record.py:386 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=114/74 |
| llmrec/llm_record.py | MemoryStore.clear | llmrec/llm_record.py:411 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=66/19 |
| llmrec/llm_record.py | MemoryStore.delete | llmrec/llm_record.py:415 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=114/74 |
| llmrec/llm_record.py | SqliteStore.clear | llmrec/llm_record.py:500 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=66/19 |
| llmrec/llm_record.py | SqliteStore.delete | llmrec/llm_record.py:505 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=114/74 |
| llmrec/llm_record.py | LlmRecorder.lookup_all | llmrec/llm_record.py:638 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=5/1 |
| llmrec/llm_record.py | LlmRecorder.stats | llmrec/llm_record.py:641 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=327/425 |
| llmrec/llm_record.py | LlmRecorder.replay_messages | llmrec/llm_record.py:680 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| llmrec/llm_record.py | LlmRecorder.wrap | llmrec/llm_record.py:686 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=5/14 |
| llmrec/llm_record.py | LlmRecorder.total_cost | llmrec/llm_record.py:740 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/1 |
| llmrec/llm_record.py | LlmRecorder.export_jsonl | llmrec/llm_record.py:744 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=3/3 |
| llmrec/llm_record.py | reset_recorder | llmrec/llm_record.py:806 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=3/0 |
| logsink.py | LogSink.reset | logsink.py:123 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=55/46 |
| mcp/catalog.py | read_only_tools | mcp/catalog.py:126 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=7/2 |
| mcp/client.py | python_server | mcp/client.py:225 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=3/0 |
| mcp/discover.py | MCPToolCache.clear | mcp/discover.py:118 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=66/19 |
| mcp/discover.py | MCPToolCache.task_ids | mcp/discover.py:133 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=71/32 |
| mcp/discover.py | reset_tool_cache | mcp/discover.py:234 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| mcp/gate.py | set_scope_checker | mcp/gate.py:125 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| mcp/gate.py | Decision.as_dict | mcp/gate.py:144 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| mcp/state.py | reset_state | mcp/state.py:129 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| mechanisms/catalog.py | Mechanism.to_dict | mechanisms/catalog.py:68 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=312/57 |
| metrics.py | cache_op | metrics.py:120 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| metrics.py | llm_call_outcome | metrics.py:125 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| models.py | Severity | models.py:38 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=0/0 |
| models.py | NodeType | models.py:46 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=0/0 |
| models.py | IntentStatus | models.py:51 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=0/0 |
| models.py | FactType | models.py:59 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=0/0 |
| models.py | EvidenceSource | models.py:73 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=0/0 |
| notify/notifier.py | SilenceWindow.suppressed_total | notify/notifier.py:192 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| notify/notifier.py | Notifier.queue | notify/notifier.py:295 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=53/116 |
| notify/notifier.py | Notifier.queue_backend | notify/notifier.py:300 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=5/7 |
| notify/notifier.py | Notifier.queue_bound | notify/notifier.py:310 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/4 |
| notify/notifier.py | Notifier.scheduler | notify/notifier.py:315 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=55/65 |
| notify/notifier.py | Notifier.priority_on | notify/notifier.py:319 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/3 |
| notify/notifier.py | build_notifier | notify/notifier.py:591 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=4/0 |
| notify/notify_channels.py | ChannelResult.to_audit | notify/notify_channels.py:108 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| notify/notify_channels.py | TransportError | notify/notify_channels.py:133 | `app/notify/notify_channels.py:182`<br>`app/notify/notify_channels.py:184`<br>`app/notify/notify_channels.py:186`<br>`app/notify/notify_channels.py:466` | R4 | AST可达调用=0；direct_prod=5，direct_test=0；文本命中 prod/test=0/0 |
| notify/notify_channels.py | encode_json | notify/notify_channels.py:141 | `app/notify/notify_channels.py:370`<br>`app/notify/notify_channels.py:376`<br>`app/notify/notify_channels.py:550`<br>`app/notify/notify_channels.py:653` | R4 | AST可达调用=0；direct_prod=5，direct_test=0；文本命中 prod/test=8/0 |
| notify/notify_channels.py | http_post_bytes | notify/notify_channels.py:159 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=4/0 |
| notify/notify_channels.py | WebhookChannel.validate | notify/notify_channels.py:336 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=41/13 |
| notify/notify_channels.py | WebhookChannel.render | notify/notify_channels.py:339 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=37/14 |
| notify/notify_channels.py | WebhookChannel.headers_for | notify/notify_channels.py:356 | `app/notify/notify_channels.py:371`<br>`app/notify/notify_channels.py:377` | R4 | AST可达调用=0；direct_prod=2，direct_test=0；文本命中 prod/test=9/1 |
| notify/notify_channels.py | WebhookChannel.dispatch | notify/notify_channels.py:369 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=39/27 |
| notify/notify_channels.py | WebhookChannel.dry_run_result | notify/notify_channels.py:374 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=4/0 |
| notify/notify_channels.py | EmailChannel.validate | notify/notify_channels.py:403 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=41/13 |
| notify/notify_channels.py | EmailChannel.render | notify/notify_channels.py:414 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=37/14 |
| notify/notify_channels.py | EmailChannel.build_message | notify/notify_channels.py:429 | `app/notify/notify_channels.py:444`<br>`app/notify/notify_channels.py:485` | R4 | AST可达调用=0；direct_prod=2，direct_test=0；文本命中 prod/test=3/0 |
| notify/notify_channels.py | EmailChannel.dispatch | notify/notify_channels.py:443 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=39/27 |
| notify/notify_channels.py | EmailChannel.parse | notify/notify_channels.py:475 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=132/63 |
| notify/notify_channels.py | EmailChannel.dry_run_result | notify/notify_channels.py:483 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=4/0 |
| notify/notify_channels.py | WecomChannel.validate | notify/notify_channels.py:518 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=41/13 |
| notify/notify_channels.py | WecomChannel.dispatch | notify/notify_channels.py:549 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=39/27 |
| notify/notify_channels.py | WecomChannel.parse | notify/notify_channels.py:557 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=132/63 |
| notify/notify_channels.py | DingtalkChannel.validate | notify/notify_channels.py:604 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=41/13 |
| notify/notify_channels.py | DingtalkChannel.render | notify/notify_channels.py:607 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=37/14 |
| notify/notify_channels.py | DingtalkChannel.dispatch | notify/notify_channels.py:647 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=39/27 |
| notify/notify_channels.py | DingtalkChannel.parse | notify/notify_channels.py:655 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=132/63 |
| notify/notify_channels.py | FeishuChannel.validate | notify/notify_channels.py:696 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=41/13 |
| notify/notify_channels.py | FeishuChannel.render | notify/notify_channels.py:699 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=37/14 |
| notify/notify_channels.py | FeishuChannel.dispatch | notify/notify_channels.py:731 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=39/27 |
| notify/notify_channels.py | FeishuChannel.parse | notify/notify_channels.py:738 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=132/63 |
| notify/notify_channels.py | channel_for | notify/notify_channels.py:803 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=3/0 |
| notify/notify_channels.py | ChannelRegistry.register | notify/notify_channels.py:822 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=35/54 |
| notify/notify_channels.py | ChannelRegistry.kinds | notify/notify_channels.py:826 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=24/58 |
| notify/notify_models.py | NotifyKind.title | notify/notify_models.py:76 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=353/190 |
| notify/notify_models.py | Severity.rank | notify/notify_models.py:114 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=18/1 |
| notify/notify_models.py | Severity.color | notify/notify_models.py:118 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=16/0 |
| notify/notify_models.py | Severity.label | notify/notify_models.py:123 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=632/246 |
| notify/notify_models.py | RetryPolicy.schedule | notify/notify_models.py:237 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/3 |
| notify/notify_models.py | RetryPolicy.to_record | notify/notify_models.py:241 | `app/notify/notify_models.py:460` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=29/2 |
| notify/notify_models.py | RetryPolicy.from_record | notify/notify_models.py:250 | `app/notify/notify_models.py:412`<br>`app/notify/notify_models.py:475` | R4 | AST可达调用=0；direct_prod=2，direct_test=0；文本命中 prod/test=27/1 |
| notify/notify_models.py | NotifyEvent.short | notify/notify_models.py:345 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=11/9 |
| notify/notify_models.py | ChannelConfig.to_record | notify/notify_models.py:451 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=29/2 |
| notify/notify_models.py | ChannelConfig.from_record | notify/notify_models.py:466 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=27/1 |
| notify/notify_models.py | ChannelConfig.clone | notify/notify_models.py:480 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=6/9 |
| notify/notify_models.py | DeliveryState.is_terminal | notify/notify_models.py:513 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=8/1 |
| notify/notify_models.py | DeliveryState.is_claimable | notify/notify_models.py:517 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=4/3 |
| notify/notify_models.py | DeliveryAttempt.to_record | notify/notify_models.py:540 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=29/2 |
| notify/notify_models.py | Delivery.lease_is_live | notify/notify_models.py:610 | `app/notify/notify_models.py:620`<br>`app/notify/notify_models.py:624` | R4 | AST可达调用=0；direct_prod=2，direct_test=0；文本命中 prod/test=3/0 |
| notify/notify_models.py | Delivery.lease_expired | notify/notify_models.py:618 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=8/2 |
| notify/notify_models.py | Delivery.held_by | notify/notify_models.py:622 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| notify/notify_models.py | Delivery.claimable | notify/notify_models.py:626 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| notify/notify_models.py | Delivery.with_attempt | notify/notify_models.py:632 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| notify/notify_models.py | Delivery.redacted | notify/notify_models.py:701 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=28/17 |
| notify/notify_priority.py | NotifyPriority.label | notify/notify_priority.py:102 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=632/246 |
| notify/notify_priority.py | priority_label | notify/notify_priority.py:250 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=4/0 |
| notify/notify_priority.py | PriorityScheduler.low_skipped | notify/notify_priority.py:328 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=3/9 |
| notify/notify_priority.py | PriorityScheduler.forced_low | notify/notify_priority.py:333 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=3/6 |
| notify/notify_priority.py | PriorityScheduler.selections | notify/notify_priority.py:337 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=3/1 |
| notify/notify_queue.py | QueueEntry.key | notify/notify_queue.py:155 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2776/445 |
| notify/notify_queue.py | NotifyQueue | notify/notify_queue.py:230 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=0/0 |
| notify/notify_queue.py | NotifyQueue.enqueue | notify/notify_queue.py:239 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=16/32 |
| notify/notify_queue.py | NotifyQueue.dequeue | notify/notify_queue.py:250 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=10/22 |
| notify/notify_queue.py | NotifyQueue.ack | notify/notify_queue.py:254 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=7/5 |
| notify/notify_queue.py | NotifyQueue.nack | notify/notify_queue.py:257 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=8/5 |
| notify/notify_queue.py | NotifyQueue.depth | notify/notify_queue.py:260 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=163/39 |
| notify/notify_queue.py | NotifyQueue.depth_by_priority | notify/notify_queue.py:263 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=14/9 |
| notify/notify_queue.py | NotifyQueue.purge_expired | notify/notify_queue.py:266 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=9/4 |
| notify/notify_queue.py | NotifyQueue.binds | notify/notify_queue.py:269 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=9/2 |
| notify/notify_queue.py | NotifyQueue.close | notify/notify_queue.py:272 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=204/165 |
| notify/notify_queue.py | MemoryNotifyQueue.purge_expired | notify/notify_queue.py:400 | `app/notify/notify_queue.py:998` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=9/4 |
| notify/notify_queue.py | MemoryNotifyQueue.snapshot | notify/notify_queue.py:413 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=174/95 |
| notify/notify_queue.py | SqliteNotifyQueue.nack | notify/notify_queue.py:669 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=8/5 |
| notify/notify_queue.py | SqliteNotifyQueue.purge_expired | notify/notify_queue.py:703 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=9/4 |
| notify/notify_queue.py | ExternalNotifyQueue.degraded | notify/notify_queue.py:831 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=194/65 |
| notify/notify_queue.py | ExternalNotifyQueue.degraded_reason | notify/notify_queue.py:835 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/1 |
| notify/notify_queue.py | ExternalNotifyQueue.purge_expired | notify/notify_queue.py:996 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=9/4 |
| notify/notify_store.py | DeliveryStore.get_event | notify/notify_store.py:131 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=3/1 |
| notify/notify_store.py | DeliveryStore.attempts | notify/notify_store.py:204 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=400/169 |
| notify/notify_store.py | DeliveryStore.close | notify/notify_store.py:219 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=204/165 |
| notify/notify_store.py | MemoryDeliveryStore.get_event | notify/notify_store.py:266 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=3/1 |
| notify/notify_store.py | MemoryDeliveryStore.attempts | notify/notify_store.py:467 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=400/169 |
| notify/notify_store.py | open_store | notify/notify_store.py:957 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=28/28 |
| notify/notify_templates.py | safe_render | notify/notify_templates.py:132 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=3/0 |
| notify/notify_templates.py | truncate_chars | notify/notify_templates.py:326 | `app/notify/notify_channels.py:351`<br>`app/notify/notify_channels.py:422` | R4 | AST可达调用=0；direct_prod=2，direct_test=0；文本命中 prod/test=6/0 |
| notify/notify_templates.py | severity_hint | notify/notify_templates.py:334 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=3/0 |
| notify/notify_templates.py | bullet_lines | notify/notify_templates.py:346 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| oob/dns_server.py | OobDnsProtocol.connection_made | oob/dns_server.py:91 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| oob/dns_server.py | OobDnsProtocol.datagram_received | oob/dns_server.py:94 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| oob/store.py | OobStore.delete_token | oob/store.py:134 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| oob/store.py | OobStore.count_callbacks | oob/store.py:183 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/1 |
| payload/annotator.py | infer_precondition_lexicon | payload/annotator.py:708 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| planner/autoplan.py | StepEvidence.as_dict | planner/autoplan.py:38 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| planner/autoplan.py | ChainRun.as_dict | planner/autoplan.py:61 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=1；文本命中 prod/test=242/35 |
| planner/facts.py | FactRecord.as_dict | planner/facts.py:47 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| planner/facts.py | FactStore.extend | planner/facts.py:112 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=120/5 |
| planner/loop.py | LoopAdvisor.remaining_steps | planner/loop.py:94 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/1 |
| planner/search.py | Step.as_dict | planner/search.py:35 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| providers/base.py | ProviderError | providers/base.py:16 | `app/providers/base.py:61`<br>`app/providers/base.py:69`<br>`app/providers/openai.py:112`<br>`app/providers/openai.py:49` | R4 | AST可达调用=0；direct_prod=9，direct_test=0；文本命中 prod/test=0/0 |
| providers/base.py | ProviderSpec | providers/base.py:21 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=0/0 |
| providers/base.py | ProviderUsage | providers/base.py:31 | `app/providers/base.py:83`<br>`app/providers/base.py:85` | R4 | AST可达调用=0；direct_prod=2，direct_test=0；文本命中 prod/test=0/0 |
| providers/base.py | ProviderUsage.as_dict | providers/base.py:37 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| providers/base.py | AIProvider | providers/base.py:44 | `app/providers/openai.py:22`<br>`app/providers/registry.py:22`<br>`app/providers/registry.py:29` | R4 | AST可达调用=0；direct_prod=3，direct_test=0；文本命中 prod/test=0/0 |
| providers/base.py | AIProvider.chat | providers/base.py:65 | `app/providers/base.py:73`<br>`app/services/chat.py:552` | R4 | AST可达调用=0；direct_prod=2，direct_test=0；文本命中 prod/test=75/99 |
| providers/base.py | AIProvider.embedding | providers/base.py:68 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=46/0 |
| providers/base.py | AIProvider.analyze | providers/base.py:71 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=37/51 |
| providers/base.py | parse_loose_json | providers/base.py:91 | `app/providers/base.py:74` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=2/0 |
| providers/claude.py | ClaudeProvider | providers/claude.py:9 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=0/0 |
| providers/context.py | UserCredentials.is_empty | providers/context.py:23 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=3/0 |
| providers/deepseek.py | DeepSeekProvider | providers/deepseek.py:5 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=0/0 |
| providers/local.py | LocalLLMProvider | providers/local.py:11 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=0/0 |
| providers/openai.py | OpenAICompatibleProvider | providers/openai.py:22 | `app/providers/claude.py:9`<br>`app/providers/deepseek.py:5`<br>`app/providers/local.py:11`<br>`app/providers/qwen.py:5` | R4 | AST可达调用=0；direct_prod=4，direct_test=0；文本命中 prod/test=0/0 |
| providers/openai.py | OpenAICompatibleProvider.chat | providers/openai.py:46 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=75/99 |
| providers/openai.py | OpenAICompatibleProvider.embedding | providers/openai.py:90 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=46/0 |
| providers/pool_control.py | PoolControl.reset_registry | providers/pool_control.py:67 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=3/2 |
| providers/pool_control.py | PoolControl.pool_ids | providers/pool_control.py:71 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| providers/pool_control.py | reset_pool_registry | providers/pool_control.py:220 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| providers/provider_pool.py | FailoverAction | providers/provider_pool.py:48 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=0/0 |
| providers/provider_pool.py | AcquireStatus | providers/provider_pool.py:56 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=0/0 |
| providers/provider_pool.py | Acquire.ok | providers/provider_pool.py:177 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=854/937 |
| providers/provider_pool.py | Acquire.queued | providers/provider_pool.py:181 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=131/81 |
| providers/provider_pool.py | ProviderPool.pick | providers/provider_pool.py:323 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=22/7 |
| providers/provider_pool.py | ProviderPool.to_dict | providers/provider_pool.py:458 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=312/57 |
| providers/qwen.py | QwenProvider | providers/qwen.py:5 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=0/0 |
| providers/registry.py | get_provider | providers/registry.py:22 | `app/services/chat.py:542` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=5/0 |
| providers/registry.py | list_providers | providers/registry.py:29 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=3/0 |
| providers/retry_policy.py | RetryStats | providers/retry_policy.py:26 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=0/0 |
| providers/retry_policy.py | RetryStats.reset | providers/retry_policy.py:31 | `app/providers/retry_policy.py:29` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=55/46 |
| providers/retry_policy.py | RetryStats.record | providers/retry_policy.py:39 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=957/285 |
| providers/retry_policy.py | RetryStats.snapshot | providers/retry_policy.py:53 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=174/95 |
| providers/shared_quota.py | SharedQuotaLedger.reset | providers/shared_quota.py:142 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=55/46 |
| providers/shared_quota.py | SharedQuotaLedger.close | providers/shared_quota.py:152 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=204/165 |
| report/__init__.py | render_pdf | report/__init__.py:33 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=9/5 |
| report/__init__.py | weasyprint_available | report/__init__.py:40 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=5/5 |
| report/poc.py | truncate | report/poc.py:58 | `app/report/nine_sections.py:133`<br>`app/report/nine_sections.py:160`<br>`app/report/nine_sections.py:378`<br>`app/report/nine_sections.py:505` | R4 | AST可达调用=0；direct_prod=7，direct_test=0；文本命中 prod/test=11/2 |
| report/poc.py | fence | report/poc.py:65 | `app/report/nine_sections.py:591`<br>`app/report/poc.py:221`<br>`app/report/poc.py:224` | R4 | AST可达调用=0；direct_prod=3，direct_test=0；文本命中 prod/test=9/0 |
| report/poc.py | summarize_request | report/poc.py:80 | `app/report/poc.py:221` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=4/0 |
| report/poc.py | summarize_response | report/poc.py:88 | `app/report/poc.py:224` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=4/0 |
| report/poc.py | build_poc_markdown | report/poc.py:202 | `app/report/nine_sections.py:467`<br>`app/report/nine_sections.py:486` | R4 | AST可达调用=0；direct_prod=2，direct_test=0；文本命中 prod/test=8/0 |
| research/fuzz.py | classify_payload_family | research/fuzz.py:284 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| research/oracle.py | baseline_fingerprint | research/oracle.py:201 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| research/surface.py | Param.to_dict | research/surface.py:101 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=312/57 |
| research/surface.py | Endpoint.key | research/surface.py:116 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2776/445 |
| research/surface.py | Endpoint.to_dict | research/surface.py:119 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=312/57 |
| retest/retest_service.py | RetestState | retest/retest_service.py:71 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=0/0 |
| retest/retest_service.py | RetestErrorCode | retest/retest_service.py:92 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=0/0 |
| retest/retest_service.py | default_executor | retest/retest_service.py:216 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=3/0 |
| retest/retest_service.py | Retest.active | retest/retest_service.py:267 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=164/72 |
| retest/retest_service.py | MemoryFindingStore.by_fingerprint | retest/retest_service.py:313 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=3/3 |
| retest/retest_service.py | RetestService.findings | retest/retest_service.py:355 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=546/141 |
| retest/retest_service.py | start_retest | retest/retest_service.py:638 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=15/21 |
| retest/retest_service.py | finish_retest | retest/retest_service.py:643 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=16/12 |
| retest/retest_service.py | active_retests | retest/retest_service.py:648 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=9/5 |
| retest/retest_service.py | retests_for_finding | retest/retest_service.py:653 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=7/2 |
| routers/archive_api.py | configure | routers/archive_api.py:77 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=47/24 |
| routers/archive_api.py | error_codes | routers/archive_api.py:326 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| routers/chat.py | set_mention_registry | routers/chat.py:220 | `app/routers/chat.py:231` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=3/0 |
| routers/chat.py | reset_mention_registry | routers/chat.py:229 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/2 |
| routers/chat.py | register_mention | routers/chat.py:234 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/2 |
| routers/chat.py | ChatSource | routers/chat.py:283 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=0/0 |
| routers/chat.py | ChatUsage | routers/chat.py:290 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=0/0 |
| routers/company_api.py | reset_service | routers/company_api.py:96 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=32/17 |
| routers/cve.py | FingerprintIn | routers/cve.py:34 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=0/0 |
| routers/dataflow.py | KeywordItem | routers/dataflow.py:19 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=0/0 |
| routers/dataflow.py | DataflowRequestItem | routers/dataflow.py:42 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=0/0 |
| routers/dataflow.py | RiskFinding | routers/dataflow.py:62 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=0/0 |
| routers/dev_mindset.py | DevMindsetItem | routers/dev_mindset.py:12 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=0/0 |
| routers/dev_mindset.py | MatchedPattern | routers/dev_mindset.py:23 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=0/0 |
| routers/expert_signal.py | AttackChainStep | routers/expert_signal.py:12 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=0/0 |
| routers/expert_signal.py | KeyParam | routers/expert_signal.py:18 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=0/0 |
| routers/expert_signal.py | KeyEvidence | routers/expert_signal.py:24 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=0/0 |
| routers/intel.py | ScanVulnItem | routers/intel.py:52 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=0/0 |
| routers/intel.py | AuthzResponseCapture | routers/intel.py:87 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=0/0 |
| routers/intel.py | EvidenceItem | routers/intel.py:123 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=0/0 |
| routers/psychology.py | AiEvidenceItem | routers/psychology.py:18 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=0/0 |
| routers/psychology.py | ProfileDimension | routers/psychology.py:45 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=0/0 |
| routers/psychology.py | VulnPriority | routers/psychology.py:50 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=0/0 |
| routers/retest_api.py | configure | routers/retest_api.py:56 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=47/24 |
| routers/sidequestion_api.py | set_manager | routers/sidequestion_api.py:92 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/1 |
| routers/trigger_api.py | configure | routers/trigger_api.py:63 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=47/24 |
| routers/workspace_api.py | configure | routers/workspace_api.py:81 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=47/24 |
| runtime/agent_registry.py | reset_agent_registry | runtime/agent_registry.py:681 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| runtime/asset_dsl.py | DslError.as_dict | runtime/asset_dsl.py:51 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| runtime/asset_graph.py | AuthItem.key | runtime/asset_graph.py:221 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2776/445 |
| runtime/asset_graph.py | AuthItem.merge_from | runtime/asset_graph.py:227 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=8/0 |
| runtime/asset_graph.py | AuthItem.as_dict | runtime/asset_graph.py:240 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| runtime/asset_graph.py | ParamItem.key | runtime/asset_graph.py:272 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2776/445 |
| runtime/asset_graph.py | ParamItem.merge_from | runtime/asset_graph.py:276 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=8/0 |
| runtime/asset_graph.py | ParamItem.as_dict | runtime/asset_graph.py:286 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| runtime/asset_graph.py | Asset.merge_from | runtime/asset_graph.py:440 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=8/0 |
| runtime/asset_graph.py | Company.merge_from | runtime/asset_graph.py:591 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=8/0 |
| runtime/asset_graph.py | Company.as_dict | runtime/asset_graph.py:610 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| runtime/asset_graph.py | MatrixBridge.budget | runtime/asset_graph.py:1347 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=384/177 |
| runtime/asset_graph.py | MatrixBridge.eligible | runtime/asset_graph.py:1366 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=5/0 |
| runtime/asset_service.py | reset_asset_graph | runtime/asset_service.py:85 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| runtime/asset_service.py | evaluate_asset | runtime/asset_service.py:211 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| runtime/asset_service.py | upsert_and_enrich_many | runtime/asset_service.py:536 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| runtime/attack_matrix.py | BudgetExhausted | runtime/attack_matrix.py:54 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=0/0 |
| runtime/attack_matrix.py | CellState.is_terminal | runtime/attack_matrix.py:72 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=8/1 |
| runtime/attack_matrix.py | MatrixCell.is_terminal | runtime/attack_matrix.py:315 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=8/1 |
| runtime/attack_matrix.py | MatrixLedger.frontier_empty | runtime/attack_matrix.py:494 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=8/10 |
| runtime/attack_matrix.py | MatrixLedger.budget_exhausted | runtime/attack_matrix.py:500 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=17/5 |
| runtime/attack_matrix.py | MatrixLedger.stop_reason | runtime/attack_matrix.py:508 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=4/17 |
| runtime/attack_matrix.py | MatrixLedger.to_json | runtime/attack_matrix.py:655 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=3/1 |
| runtime/authz_compare.py | Probe.ok | runtime/authz_compare.py:68 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=854/937 |
| runtime/authz_compare.py | Probe.denied | runtime/authz_compare.py:72 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=34/60 |
| runtime/authz_compare.py | Probe.broken | runtime/authz_compare.py:76 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=14/65 |
| runtime/business_rules.py | Hit.as_dict | runtime/business_rules.py:82 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| runtime/client.py | TaskRuntimeClient.get_attack_chain | runtime/client.py:198 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| runtime/client.py | TaskRuntimeClient.get_evidence | runtime/client.py:201 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| runtime/coldgraph.py | attack_stage | runtime/coldgraph.py:293 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=3/0 |
| runtime/coldgraph.py | is_foldable | runtime/coldgraph.py:622 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=3/0 |
| runtime/dispatch.py | DispatchOutcome | runtime/dispatch.py:146 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=0/0 |
| runtime/dispatch.py | DispatchRecordState | runtime/dispatch.py:157 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=0/0 |
| runtime/dispatch.py | StoreErrorClass | runtime/dispatch.py:167 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=0/0 |
| runtime/dispatch.py | DispatchCandidate.budget_exhausted | runtime/dispatch.py:296 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=17/5 |
| runtime/dispatch.py | DispatchCandidate.as_dict | runtime/dispatch.py:311 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| runtime/dispatch.py | PickDecision.task_id | runtime/dispatch.py:328 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=3521/1417 |
| runtime/dispatch.py | PickDecision.picked | runtime/dispatch.py:332 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=21/11 |
| runtime/dispatch.py | PickDecision.skipped_ids | runtime/dispatch.py:335 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| runtime/dispatch.py | PickDecision.as_dict | runtime/dispatch.py:338 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| runtime/dispatch.py | DispatchResult.as_dict | runtime/dispatch.py:359 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| runtime/dispatch.py | is_retryable_store_error | runtime/dispatch.py:476 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| runtime/dispatch.py | DispatchRecord.running | runtime/dispatch.py:497 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=169/119 |
| runtime/dispatch.py | DispatchRecord.as_dict | runtime/dispatch.py:504 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| runtime/dispatch.py | TickReport.settled_ids | runtime/dispatch.py:1097 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=4/1 |
| runtime/dispatch.py | TickReport.as_dict | runtime/dispatch.py:1100 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| runtime/dispatch.py | TickScheduler.store | runtime/dispatch.py:1141 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=698/1508 |
| runtime/dispatch.py | TickScheduler.stagnation_state | runtime/dispatch.py:1230 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=11/0 |
| runtime/dispatch.py | EngineTick.record_result | runtime/dispatch.py:1430 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=12/13 |
| runtime/dispatch.py | EngineTick.stats | runtime/dispatch.py:1539 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=327/425 |
| runtime/engine_control.py | EngineControlError | runtime/engine_control.py:72 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=0/0 |
| runtime/engine_control.py | preview | runtime/engine_control.py:89 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=19/16 |
| runtime/engine_control.py | TaskEngineState.as_dict | runtime/engine_control.py:372 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| runtime/engine_control.py | EngineControl.stop_task | runtime/engine_control.py:430 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| runtime/engine_control.py | EngineControl.is_started | runtime/engine_control.py:513 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| runtime/engine_control.py | EngineControl.known_tasks | runtime/engine_control.py:666 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=3/0 |
| runtime/engine_control.py | EngineControl.reset | runtime/engine_control.py:670 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=55/46 |
| runtime/engine_timeout.py | TerminalStatus | runtime/engine_timeout.py:168 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=0/0 |
| runtime/engine_timeout.py | ReasonCode | runtime/engine_timeout.py:176 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=0/0 |
| runtime/engine_timeout.py | DeadlineConfig.enabled | runtime/engine_timeout.py:244 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=302/122 |
| runtime/engine_timeout.py | deadline_config_from_env | runtime/engine_timeout.py:271 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| runtime/engine_timeout.py | VerdictEvidence.has_evidence | runtime/engine_timeout.py:446 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=8/7 |
| runtime/engine_timeout.py | VerdictEvidence.as_dict | runtime/engine_timeout.py:449 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| runtime/engine_timeout.py | FinalVerdict.terminal | runtime/engine_timeout.py:494 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=14/13 |
| runtime/engine_timeout.py | FinalVerdict.as_dict | runtime/engine_timeout.py:497 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| runtime/engine_timeout.py | TerminalRecord.as_dict | runtime/engine_timeout.py:564 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| runtime/engine_timeout.py | TerminalStore.forget | runtime/engine_timeout.py:582 | `app/runtime/engine_timeout.py:1085` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=16/10 |
| runtime/engine_timeout.py | TerminalStore.close | runtime/engine_timeout.py:589 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=204/165 |
| runtime/engine_timeout.py | MemoryTerminalStore.forget | runtime/engine_timeout.py:614 | `app/runtime/engine_timeout.py:1085` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=16/10 |
| runtime/engine_timeout.py | SettleState.as_dict | runtime/engine_timeout.py:800 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| runtime/engine_timeout.py | DeadlineCheck.as_dict | runtime/engine_timeout.py:834 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| runtime/engine_timeout.py | ResultAccount.as_dict | runtime/engine_timeout.py:852 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| runtime/engine_timeout.py | DrainReport.as_dict | runtime/engine_timeout.py:869 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| runtime/engine_timeout.py | SettleReport.as_dict | runtime/engine_timeout.py:892 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| runtime/engine_timeout.py | WatchdogReport.as_dict | runtime/engine_timeout.py:917 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| runtime/engine_timeout.py | TimeoutChain.store | runtime/engine_timeout.py:980 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=698/1508 |
| runtime/engine_timeout.py | TimeoutChain.states | runtime/engine_timeout.py:996 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=44/27 |
| runtime/engine_timeout.py | TimeoutChain.reset | runtime/engine_timeout.py:1075 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=55/46 |
| runtime/engine_timeout.py | TimeoutChain.end_operation | runtime/engine_timeout.py:1122 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| runtime/exploration.py | IntentState.is_terminal | runtime/exploration.py:52 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=8/1 |
| runtime/exploration.py | IntentState.is_open | runtime/exploration.py:57 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=5/1 |
| runtime/exploration.py | IntentState.is_claimable | runtime/exploration.py:62 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=4/3 |
| runtime/exploration.py | IntentState.rank | runtime/exploration.py:66 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=18/1 |
| runtime/exploration.py | GraphNode.is_intent | runtime/exploration.py:251 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| runtime/fanout.py | FanOutRunner.last_results | runtime/fanout.py:302 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/2 |
| runtime/fanout.py | FanOutRunner.held | runtime/fanout.py:307 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=24/16 |
| runtime/graph_registry.py | GraphRegistry.reset | runtime/graph_registry.py:56 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=55/46 |
| runtime/graph_registry.py | set_graph_registry | runtime/graph_registry.py:73 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| runtime/graph_registry.py | has_graph | runtime/graph_registry.py:89 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| runtime/graph_registry.py | unregister_graph | runtime/graph_registry.py:93 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=3/1 |
| runtime/graph_registry.py | registered_task_ids | runtime/graph_registry.py:97 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| runtime/hypotheses.py | degrade_without_evidence | runtime/hypotheses.py:264 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| runtime/intent_lease.py | leader_key | runtime/intent_lease.py:44 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| runtime/intent_lease.py | LeaseRecord.remaining | runtime/intent_lease.py:80 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=97/29 |
| runtime/intent_lease.py | LeaseResult.granted | runtime/intent_lease.py:135 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=25/3 |
| runtime/intent_lease.py | IntentLease.lease_alive | runtime/intent_lease.py:287 | `app/runtime/intent_lease.py:322` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=2/4 |
| runtime/intent_lease.py | IntentLease.acquire_intent | runtime/intent_lease.py:302 | `app/runtime/scheduler.py:315` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=5/16 |
| runtime/intent_lease.py | IntentLease.renew_intent | runtime/intent_lease.py:307 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/3 |
| runtime/intent_lease.py | IntentLease.release_intent | runtime/intent_lease.py:311 | `app/runtime/scheduler.py:321` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=7/2 |
| runtime/intent_lease.py | IntentLease.is_leader | runtime/intent_lease.py:321 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| runtime/intent_parallel.py | Clock.now | runtime/intent_parallel.py:118 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1049/309 |
| runtime/intent_parallel.py | RecordingClock.now | runtime/intent_parallel.py:132 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1049/309 |
| runtime/intent_parallel.py | RecordingClock.total_slept | runtime/intent_parallel.py:141 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| runtime/intent_parallel.py | WorkerBudget.allows | runtime/intent_parallel.py:268 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=5/0 |
| runtime/intent_parallel.py | WorkerBudget.report | runtime/intent_parallel.py:274 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=283/321 |
| runtime/intent_parallel.py | AppendOutcome.as_dict | runtime/intent_parallel.py:377 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| runtime/intent_parallel.py | StructuralOutcome.outcome | runtime/intent_parallel.py:399 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=294/155 |
| runtime/intent_parallel.py | StructuralOutcome.as_dict | runtime/intent_parallel.py:404 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| runtime/intent_parallel.py | ClaimOutcome.claimed | runtime/intent_parallel.py:429 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=57/93 |
| runtime/intent_parallel.py | ClaimOutcome.outcome | runtime/intent_parallel.py:436 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=294/155 |
| runtime/intent_parallel.py | ClaimOutcome.as_dict | runtime/intent_parallel.py:441 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| runtime/intent_parallel.py | IntentWriter.version | runtime/intent_parallel.py:488 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=376/184 |
| runtime/intent_parallel.py | IntentWriter.append_event | runtime/intent_parallel.py:575 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=82/51 |
| runtime/intent_parallel.py | IntentWriter.add_evidence | runtime/intent_parallel.py:582 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=16/16 |
| runtime/intent_parallel.py | IntentWriter.add_graph_evidence | runtime/intent_parallel.py:590 | `app/runtime/intent_parallel.py:841` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=4/0 |
| runtime/intent_parallel.py | IntentWriter.add_intent | runtime/intent_parallel.py:668 | `app/runtime/intent_parallel.py:826` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=26/95 |
| runtime/intent_parallel.py | IntentWriter.set_state | runtime/intent_parallel.py:746 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=3/2 |
| runtime/intent_parallel.py | IntentWriter.delete | runtime/intent_parallel.py:756 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=114/74 |
| runtime/intent_parallel.py | SerializedGraph.add_intent | runtime/intent_parallel.py:823 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=26/95 |
| runtime/intent_parallel.py | SerializedGraph.add_evidence | runtime/intent_parallel.py:838 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=16/16 |
| runtime/intent_rollup.py | TokenBucket.total | runtime/intent_rollup.py:57 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=362/212 |
| runtime/intent_rollup.py | InMemoryTokenLedger.bucket | runtime/intent_rollup.py:107 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=251/28 |
| runtime/intent_rollup.py | shared_ledger | runtime/intent_rollup.py:138 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| runtime/intent_session.py | IntentIdentity.to_dict | runtime/intent_session.py:111 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=312/57 |
| runtime/intent_session.py | IntentSession.activate | runtime/intent_session.py:132 | `app/runtime/intent_session.py:222` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=8/4 |
| runtime/intent_session.py | IntentSession.close | runtime/intent_session.py:140 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=204/165 |
| runtime/intent_session.py | IntentSession.is_open | runtime/intent_session.py:147 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=5/1 |
| runtime/intent_session.py | IntentSession.is_closed | runtime/intent_session.py:151 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=5/2 |
| runtime/intent_session.py | IntentSession.require_open | runtime/intent_session.py:154 | `app/runtime/intent_session.py:162` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=2/1 |
| runtime/intent_session.py | IntentSession.path | runtime/intent_session.py:160 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1663/763 |
| runtime/intent_session.py | IntentSession.to_dict | runtime/intent_session.py:165 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=312/57 |
| runtime/intent_session.py | IntentSessionRegistry.open | runtime/intent_session.py:188 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=193/154 |
| runtime/intent_session.py | IntentSessionRegistry.get | runtime/intent_session.py:229 | `app/runtime/intent_session.py:253` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=6873/1021 |
| runtime/intent_session.py | IntentSessionRegistry.sessions_of_task | runtime/intent_session.py:233 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/1 |
| runtime/intent_session.py | IntentSessionRegistry.close | runtime/intent_session.py:238 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=204/165 |
| runtime/intent_session.py | IntentSessionRegistry.assert_isolated | runtime/intent_session.py:258 | `app/runtime/intent_session.py:274` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=6/11 |
| runtime/intent_session.py | IntentSessionRegistry.overlaps | runtime/intent_session.py:271 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/1 |
| runtime/intent_session.py | IntentSessionRegistry.leaks | runtime/intent_session.py:279 | `app/runtime/intent_session.py:286` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=7/2 |
| runtime/intent_session.py | IntentSessionRegistry.assert_no_leaks | runtime/intent_session.py:284 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/2 |
| runtime/llm_config.py | RuntimeLLMConfig.configured | runtime/llm_config.py:71 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=37/24 |
| runtime/llm_config.py | LLMConfigManager.get | runtime/llm_config.py:168 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=6873/1021 |
| runtime/llm_config.py | reset_llm_config_manager | runtime/llm_config.py:324 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| runtime/models.py | task_budget_limit | runtime/models.py:176 | `app/runtime/models.py:267` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=2/0 |
| runtime/optimistic.py | ApplyOutcome.to_dict | runtime/optimistic.py:61 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=312/57 |
| runtime/optimistic.py | VersionedTree.version | runtime/optimistic.py:83 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=376/184 |
| runtime/optimistic.py | VersionedTree.snapshot | runtime/optimistic.py:92 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=174/95 |
| runtime/optimistic.py | VersionedTree.conflicts | runtime/optimistic.py:98 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=19/2 |
| runtime/optimistic.py | VersionedTree.history | runtime/optimistic.py:103 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=182/112 |
| runtime/optimistic.py | EvidenceDeduper.store | runtime/optimistic.py:267 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=698/1508 |
| runtime/optimistic.py | EvidenceDeduper.created_count | runtime/optimistic.py:271 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/2 |
| runtime/optimistic.py | EvidenceDeduper.duplicate_count | runtime/optimistic.py:275 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/2 |
| runtime/optimistic.py | EvidenceDeduper.get | runtime/optimistic.py:298 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=6873/1021 |
| runtime/pause.py | is_captcha_wait | runtime/pause.py:53 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| runtime/payload_index.py | PayloadIndex.record_success | runtime/payload_index.py:311 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=3/36 |
| runtime/payload_index.py | PayloadIndex.merge_success | runtime/payload_index.py:328 | `app/runtime/payload_index.py:322` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=4/5 |
| runtime/payload_index.py | PayloadIndex.promote | runtime/payload_index.py:392 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=9/10 |
| runtime/payload_index.py | PayloadIndex.reset | runtime/payload_index.py:489 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=55/46 |
| runtime/payload_index.py | build | runtime/payload_index.py:630 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=28/29 |
| runtime/payload_index.py | lookup | runtime/payload_index.py:636 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=62/68 |
| runtime/pivot.py | PivotChannel.expired | runtime/pivot.py:84 | `app/runtime/pivot.py:88` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=51/31 |
| runtime/pivot.py | PivotChannel.open | runtime/pivot.py:87 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=193/154 |
| runtime/placeholder.py | PlaceholderError.payload | runtime/placeholder.py:84 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1830/1039 |
| runtime/placeholder.py | resolve_text | runtime/placeholder.py:529 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| runtime/prompt_registry.py | PromptVariable.to_dict | runtime/prompt_registry.py:81 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=312/57 |
| runtime/prompt_registry.py | PromptVersion.to_dict | runtime/prompt_registry.py:96 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=312/57 |
| runtime/prompt_registry.py | reset_prompt_registry | runtime/prompt_registry.py:512 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| runtime/proto_once.py | OnceConnection.closed | runtime/proto_once.py:89 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=143/62 |
| runtime/proto_once.py | main | runtime/proto_once.py:465 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=47/93 |
| runtime/runtime_settings.py | SQLiteSettingsStore.close | runtime/runtime_settings.py:309 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=204/165 |
| runtime/runtime_settings.py | RuntimeSettings.set | runtime/runtime_settings.py:371 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=556/371 |
| runtime/runtime_settings.py | RuntimeSettings.as_dict | runtime/runtime_settings.py:416 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| runtime/runtime_settings.py | reset_runtime_settings | runtime/runtime_settings.py:451 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| runtime/scheduler.py | WorkerPhase | runtime/scheduler.py:60 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=0/0 |
| runtime/scheduler.py | IntentOutcome | runtime/scheduler.py:68 | `app/runtime/scheduler.py:327` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=0/0 |
| runtime/scheduler.py | SchedulerConfig.from_env | runtime/scheduler.py:144 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=20/5 |
| runtime/scheduler.py | WorkerStat.as_dict | runtime/scheduler.py:178 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| runtime/scheduler.py | SchedulerStats | runtime/scheduler.py:185 | `app/runtime/scheduler.py:437`<br>`app/runtime/scheduler.py:466`<br>`app/runtime/scheduler.py:472` | R4 | AST可达调用=0；direct_prod=3，direct_test=0；文本命中 prod/test=0/0 |
| runtime/scheduler.py | SchedulerStats.processed | runtime/scheduler.py:198 | `app/runtime/scheduler.py:461`<br>`app/runtime/scheduler.py:468` | R4 | AST可达调用=0；direct_prod=2，direct_test=0；文本命中 prod/test=12/6 |
| runtime/scheduler.py | SchedulerStats.failed | runtime/scheduler.py:202 | `app/runtime/scheduler.py:461` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=464/161 |
| runtime/scheduler.py | SchedulerStats.skipped | runtime/scheduler.py:206 | `app/runtime/scheduler.py:461`<br>`app/runtime/scheduler.py:468` | R4 | AST可达调用=0；direct_prod=2，direct_test=0；文本命中 prod/test=128/28 |
| runtime/scheduler.py | SchedulerStats.lease_lost | runtime/scheduler.py:210 | `app/runtime/scheduler.py:468` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=25/9 |
| runtime/scheduler.py | SchedulerStats.as_dict | runtime/scheduler.py:213 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| runtime/scheduler.py | ParallelScheduler.pending | runtime/scheduler.py:289 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=109/82 |
| runtime/scheduler.py | ParallelScheduler.drain_events | runtime/scheduler.py:334 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=5/4 |
| runtime/scheduler.py | ParallelScheduler.start | runtime/scheduler.py:419 | `app/runtime/scheduler.py:439` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=203/126 |
| runtime/scheduler.py | ParallelScheduler.run | runtime/scheduler.py:437 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=188/839 |
| runtime/scheduler.py | ParallelScheduler.shutdown | runtime/scheduler.py:445 | `app/runtime/scheduler.py:442` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=13/17 |
| runtime/scheduler.py | ParallelScheduler.stats | runtime/scheduler.py:466 | `app/runtime/scheduler.py:443`<br>`app/runtime/scheduler.py:462`<br>`app/runtime/scheduler.py:463` | R4 | AST可达调用=0；direct_prod=3，direct_test=0；文本命中 prod/test=327/425 |
| runtime/scope.py | ProfilePolicy.methods | runtime/scope.py:92 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=33/6 |
| runtime/scope.py | ProfilePolicy.as_dict | runtime/scope.py:104 | `app/bench/b07.py:175`<br>`app/bench/b07.py:176` | R4 | AST可达调用=0；direct_prod=2，direct_test=0；文本命中 prod/test=242/35 |
| runtime/step_history.py | step_numbers | runtime/step_history.py:283 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| runtime/task_assets.py | reset_task_asset_store | runtime/task_assets.py:169 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| runtime/task_constraints.py | ConstraintStore.clear_task | runtime/task_constraints.py:231 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=7/3 |
| runtime/task_constraints.py | reset_task_constraint_store | runtime/task_constraints.py:283 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| runtime/task_control.py | ParsedTaskID.as_dict | runtime/task_control.py:37 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| runtime/task_goals.py | reset_task_goal_store | runtime/task_goals.py:233 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| runtime/task_intercept_rules.py | reset_task_intercept_rule_store | runtime/task_intercept_rules.py:301 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| runtime/task_orchestrator.py | SQLiteTaskStore.close | runtime/task_orchestrator.py:317 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=204/165 |
| runtime/task_orchestrator.py | TaskOrchestrator.set_concurrency | runtime/task_orchestrator.py:788 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| runtime/task_orchestrator.py | TaskOrchestrator.set_workers | runtime/task_orchestrator.py:796 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| runtime/task_orchestrator.py | reset_task_orchestrator | runtime/task_orchestrator.py:1025 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| runtime/task_views.py | TaskScopeStore.clear_task | runtime/task_views.py:214 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=7/3 |
| runtime/task_views.py | reset_task_scope_store | runtime/task_views.py:432 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| runtime/topology.py | max_depth | runtime/topology.py:202 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=66/7 |
| runtime/topology.py | TopologyDecision.expanded | runtime/topology.py:435 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=12/0 |
| runtime/trivy_db.py | main | runtime/trivy_db.py:318 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=47/93 |
| runtime/verifier.py | Observation.as_dict | runtime/verifier.py:154 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| sandbox/bwrap.py | bwrap_version | sandbox/bwrap.py:38 | `app/sandbox/manager.py:261` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=4/1 |
| sandbox/client.py | RunnerClient.egress_events | sandbox/client.py:118 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=1；文本命中 prod/test=5/1 |
| sandbox/client.py | RunnerClient.snapshot | sandbox/client.py:144 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=174/95 |
| sandbox/client.py | RunnerClient.snapshots | sandbox/client.py:150 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=14/14 |
| sandbox/client.py | RunnerClient.restore | sandbox/client.py:153 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=33/20 |
| sandbox/client.py | RunnerClient.delete_snapshot | sandbox/client.py:161 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=4/1 |
| sandbox/client.py | RunnerClient.info | sandbox/client.py:167 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=456/311 |
| sandbox/client.py | RunnerClient.reset | sandbox/client.py:170 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=55/46 |
| sandbox/client.py | RunnerClient.destroy | sandbox/client.py:173 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=3；文本命中 prod/test=10/15 |
| sandbox/egress_proxy.py | EgressProxy.serve | sandbox/egress_proxy.py:245 | `app/sandbox/egress_proxy.py:262` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=2/2 |
| sandbox/egress_proxy.py | main | sandbox/egress_proxy.py:253 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=47/93 |
| sandbox/manager.py | TaskSandboxManager.version | sandbox/manager.py:259 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=376/184 |
| sandbox/manager.py | TaskSandboxManager.count | sandbox/manager.py:1117 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=406/240 |
| sandbox/runner_api.py | ExecRequest | sandbox/runner_api.py:42 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=0/0 |
| sandbox/runner_api.py | SnapshotRequest | sandbox/runner_api.py:56 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=0/0 |
| sandbox/runner_api.py | RestoreRequest | sandbox/runner_api.py:61 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=0/0 |
| sandbox/runner_api.py | HttpRequest | sandbox/runner_api.py:66 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=0/0 |
| sandbox/snapshots.py | SnapshotMeta.dir_name | sandbox/snapshots.py:53 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| scopesentry.py | ScopeSentryClient.list_tools | scopesentry.py:403 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=11/11 |
| scopesentry.py | ScopeSentryClient.list_tool_specs | scopesentry.py:419 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| scopesentry.py | DataSourceStore.clear | scopesentry.py:492 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=66/19 |
| scopesentry.py | ScopeSentryService.store | scopesentry.py:678 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=698/1508 |
| security/ai_security/corpus.py | payloads_by_category | security/ai_security/corpus.py:320 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| security/ai_security/injection.py | is_system_prompt_leaked | security/ai_security/injection.py:539 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| security/ai_security/leakage.py | has_leakage | security/ai_security/leakage.py:331 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| security/redact.py | RedactionFilter.filter | security/redact.py:65 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=33/14 |
| selfupdate/selfupdate_manifest.py | read_sums | selfupdate/selfupdate_manifest.py:137 | `app/selfupdate/selfupdate_service.py:614` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=6/0 |
| selfupdate/selfupdate_manifest.py | sha256_matches | selfupdate/selfupdate_manifest.py:190 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=4/0 |
| selfupdate/selfupdate_manifest.py | asset_candidates | selfupdate/selfupdate_manifest.py:232 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| selfupdate/selfupdate_service.py | LocalDirFetcher.latest_version | selfupdate/selfupdate_service.py:222 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=3/1 |
| selfupdate/selfupdate_service.py | LocalDirFetcher.asset_names | selfupdate/selfupdate_service.py:245 | `app/selfupdate/selfupdate_service.py:230` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=4/1 |
| selfupdate/selfupdate_service.py | LocalDirFetcher.asset_url | selfupdate/selfupdate_service.py:248 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=3/1 |
| selfupdate/selfupdate_service.py | LocalDirFetcher.sums_url | selfupdate/selfupdate_service.py:252 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=16/2 |
| selfupdate/selfupdate_service.py | LocalDirFetcher.fetch_text | selfupdate/selfupdate_service.py:259 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=6/1 |
| selfupdate/selfupdate_service.py | LocalDirFetcher.fetch | selfupdate/selfupdate_service.py:267 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=56/47 |
| selfupdate/selfupdate_service.py | SelfUpdateService.api_check | selfupdate/selfupdate_service.py:532 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| selfupdate/selfupdate_service.py | ensure_state | selfupdate/selfupdate_service.py:593 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=3/0 |
| selfupdate/selfupdate_service.py | iter_events | selfupdate/selfupdate_service.py:602 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=3/0 |
| selfupdate/selfupdate_service.py | verify_archive_against_sums | selfupdate/selfupdate_service.py:607 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=3/0 |
| selfupdate/selfupdate_service.py | local_checksum_or_raise | selfupdate/selfupdate_service.py:618 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| selfupdate/selfupdate_swap.py | StateError | selfupdate/selfupdate_swap.py:112 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=0/0 |
| selfupdate/selfupdate_swap.py | SwapResult.as_dict | selfupdate/selfupdate_swap.py:146 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| selfupdate/selfupdate_swap.py | StartAttemptOutcome.as_dict | selfupdate/selfupdate_swap.py:190 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| selfupdate/selfupdate_version.py | Version.core | selfupdate/selfupdate_version.py:139 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=27/6 |
| selfupdate/selfupdate_version.py | Version.is_prerelease | selfupdate/selfupdate_version.py:143 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| selfupdate/selfupdate_version.py | Version.is_dev_build | selfupdate/selfupdate_version.py:147 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| selfupdate/selfupdate_version.py | Version.is_unknown | selfupdate/selfupdate_version.py:152 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/1 |
| selfupdate/selfupdate_version.py | Version.key | selfupdate/selfupdate_version.py:164 | `app/selfupdate/selfupdate_version.py:193` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=2776/445 |
| selfupdate/selfupdate_version.py | parse | selfupdate/selfupdate_version.py:200 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=132/63 |
| selfupdate/selfupdate_version.py | is_older | selfupdate/selfupdate_version.py:222 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=4/0 |
| services/analyzer.py | export_evidence_payload | services/analyzer.py:142 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| services/business_model.py | Invariant | services/business_model.py:52 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=0/0 |
| services/business_model.py | Invariant.as_dict | services/business_model.py:60 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| services/business_model.py | Cart.total | services/business_model.py:207 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=362/212 |
| services/business_model.py | OrderRecord.as_dict | services/business_model.py:223 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| services/business_model.py | BusinessModel.snapshot | services/business_model.py:302 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=174/95 |
| services/business_model.py | describe | services/business_model.py:313 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=23/1 |
| services/chat.py | chat | services/chat.py:447 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=75/99 |
| services/cmdi_hunter.py | Attempt.as_dict | services/cmdi_hunter.py:46 | `app/services/cmdi_hunter.py:220` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=242/35 |
| services/cmdi_hunter.py | CmdiHunter.client | services/cmdi_hunter.py:79 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=625/1792 |
| services/cmdi_hunter.py | CmdiHunter.close | services/cmdi_hunter.py:84 | `app/services/cmdi_hunter.py:93` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=204/165 |
| services/cmdi_hunter.py | CmdiHunter.check_reflected | services/cmdi_hunter.py:113 | `app/services/cmdi_hunter.py:230` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=2/1 |
| services/cmdi_hunter.py | CmdiHunter.check_blind | services/cmdi_hunter.py:187 | `app/services/cmdi_hunter.py:231` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=2/1 |
| services/cmdi_hunter.py | CmdiHunter.run | services/cmdi_hunter.py:224 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=188/839 |
| services/dev_mindset.py | invalidate_mindset_index | services/dev_mindset.py:107 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| services/flag_probe.py | FlagProbe.client | services/flag_probe.py:186 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=625/1792 |
| services/flag_probe.py | FlagProbe.close | services/flag_probe.py:196 | `app/services/flag_probe.py:205` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=204/165 |
| services/flag_probe.py | probe_flags | services/flag_probe.py:466 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| services/js_intelligence.py | JSIntelligenceEngine | services/js_intelligence.py:126 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=0/0 |
| services/js_intelligence.py | JSIntelligenceEngine.extract_keywords | services/js_intelligence.py:160 | `app/services/js_intelligence.py:207` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=8/0 |
| services/js_intelligence.py | JSIntelligenceEngine.analyze_pattern | services/js_intelligence.py:201 | `app/services/js_intelligence.py:301` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=2/0 |
| services/js_intelligence.py | JSIntelligenceEngine.analyze | services/js_intelligence.py:294 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=37/51 |
| services/js_intelligence.py | analyze_js_intelligence | services/js_intelligence.py:418 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| services/phar_hunter.py | assert_phar_format | services/phar_hunter.py:371 | `app/services/phar_hunter.py:519` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=3/0 |
| services/phar_hunter.py | UploadProbe | services/phar_hunter.py:407 | `app/services/phar_hunter.py:463`<br>`app/services/phar_hunter.py:465`<br>`app/services/phar_hunter.py:467`<br>`app/services/phar_hunter.py:498` | R4 | AST可达调用=0；direct_prod=4，direct_test=0；文本命中 prod/test=0/0 |
| services/phar_hunter.py | UploadProbe.as_dict | services/phar_hunter.py:414 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| services/phar_hunter.py | PharHunter.client | services/phar_hunter.py:446 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=625/1792 |
| services/phar_hunter.py | PharHunter.close | services/phar_hunter.py:451 | `app/services/phar_hunter.py:460` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=204/165 |
| services/phar_hunter.py | PharHunter.probe_upload_points | services/phar_hunter.py:463 | `app/services/phar_hunter.py:499`<br>`app/services/phar_hunter.py:506` | R4 | AST可达调用=0；direct_prod=2，direct_test=0；文本命中 prod/test=3/0 |
| services/phar_hunter.py | PharHunter.find_upload_point | services/phar_hunter.py:498 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| services/phar_hunter.py | PharHunter.run | services/phar_hunter.py:505 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=188/839 |
| services/phar_hunter.py | PharHunter.to_events | services/phar_hunter.py:601 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=4/6 |
| services/source_audit.py | Hit.location | services/source_audit.py:85 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=111/45 |
| services/vuln_analysis.py | analyze_batch | services/vuln_analysis.py:303 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| sidequestion/chat_mentions.py | ChatMentionError.as_dict | sidequestion/chat_mentions.py:124 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| sidequestion/chat_mentions.py | ChatMentionRef.label_text | sidequestion/chat_mentions.py:177 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=16/0 |
| sidequestion/chat_mentions.py | ChatMentionRef.as_dict | sidequestion/chat_mentions.py:191 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| sidequestion/chat_mentions.py | MentionRegistry.unregister | sidequestion/chat_mentions.py:520 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=8/6 |
| sidequestion/chat_mentions.py | MentionRegistry.clear | sidequestion/chat_mentions.py:528 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=66/19 |
| sidequestion/chat_mentions.py | MentionRegistry.has_kind | sidequestion/chat_mentions.py:548 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| sidequestion/chat_mentions.py | empty_mention_resolver | sidequestion/chat_mentions.py:601 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| sidequestion/chat_mentions.py | default_mention_registry | sidequestion/chat_mentions.py:606 | `app/routers/chat.py:202` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=3/0 |
| sidequestion/chat_upload.py | ChatUploadError.as_dict | sidequestion/chat_upload.py:89 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| sidequestion/chat_upload.py | user_activity_with_attachments | sidequestion/chat_upload.py:457 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=3/0 |
| sidequestion/side_question.py | QuotaExceededError | sidequestion/side_question.py:67 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=0/0 |
| sidequestion/side_question.py | SideQuestion.answered | sidequestion/side_question.py:346 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=9/8 |
| sidequestion/side_question.py | SideStore.tokens | sidequestion/side_question.py:450 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=291/128 |
| sidequestion/side_question.py | SideQuestionManager.baseline | sidequestion/side_question.py:547 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=163/76 |
| sidequestion/side_question.py | SideQuestionManager.reset_quota | sidequestion/side_question.py:847 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| sidequestion/side_question.py | SideQuestionManager.side_tokens | sidequestion/side_question.py:855 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/1 |
| sidequestion/side_question.py | SideQuestionManager.main_tokens_charged | sidequestion/side_question.py:860 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/5 |
| sidequestion/side_question.py | SideQuestionManager.audit_log | sidequestion/side_question.py:868 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=10/6 |
| skillpkg/skill_service.py | SkillService.close | skillpkg/skill_service.py:449 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=204/165 |
| skillpkg/skill_service.py | configure | skillpkg/skill_service.py:473 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=47/24 |
| skillpkg/skill_service.py | get_service | skillpkg/skill_service.py:485 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=84/1 |
| skillpkg/skill_service.py | reset_service | skillpkg/skill_service.py:495 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=32/17 |
| skillpkg/skill_usage.py | UsageRow.to_dict | skillpkg/skill_usage.py:65 | `app/skillpkg/skill_usage.py:415` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=312/57 |
| skillpkg/skill_usage.py | UsageRow.from_dict | skillpkg/skill_usage.py:77 | `app/skillpkg/skill_usage.py:366` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=104/36 |
| skillpkg/skill_usage.py | SkillUsageStore.stat | skillpkg/skill_usage.py:253 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=78/8 |
| skillpkg/skill_usage.py | SkillUsageStore.summary | skillpkg/skill_usage.py:258 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=560/381 |
| skillpkg/skill_usage.py | SkillUsageStore.close | skillpkg/skill_usage.py:275 | `app/skillpkg/skill_service.py:450` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=204/165 |
| skillpkg/skill_usage.py | SQLiteSkillUsageStore.close | skillpkg/skill_usage.py:379 | `app/skillpkg/skill_service.py:450` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=204/165 |
| skillpkg/skill_usage.py | SQLiteSkillUsageStore.daily | skillpkg/skill_usage.py:388 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=30/6 |
| skillpkg/skill_usage.py | row_to_json | skillpkg/skill_usage.py:413 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| skillpkg/skill_zip.py | SkillPackage.total_bytes | skillpkg/skill_zip.py:487 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=27/1 |
| skillpkg/skill_zip.py | SkillPackage.checksum | skillpkg/skill_zip.py:491 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=3/5 |
| skillpkg/skill_zip.py | SkillPackage.to_dict | skillpkg/skill_zip.py:510 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=312/57 |
| taskmeta/task_categories.py | CategoryError.to_dict | taskmeta/task_categories.py:69 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=312/57 |
| taskmeta/task_categories.py | TaskCategory.nkey | taskmeta/task_categories.py:149 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=45/15 |
| taskmeta/task_categories.py | CategoryNode.to_dict | taskmeta/task_categories.py:195 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=312/57 |
| taskmeta/task_categories.py | BatchItem.to_dict | taskmeta/task_categories.py:214 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=312/57 |
| taskmeta/task_categories.py | BatchResult.ok_ids | taskmeta/task_categories.py:230 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| taskmeta/task_categories.py | BatchResult.failed | taskmeta/task_categories.py:234 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=464/161 |
| taskmeta/task_categories.py | BatchResult.to_dict | taskmeta/task_categories.py:237 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=312/57 |
| taskmeta/task_categories.py | TaskCategoryStore.ancestors | taskmeta/task_categories.py:683 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=6/1 |
| taskmeta/task_categories.py | TaskCategoryStore.subtree_ids | taskmeta/task_categories.py:688 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| taskmeta/task_metadata.py | MetadataError.to_dict | taskmeta/task_metadata.py:76 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=312/57 |
| taskmeta/task_metadata.py | FieldSpec.has_default | taskmeta/task_metadata.py:108 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=9/0 |
| taskmeta/task_metadata.py | FieldSpec.to_dict | taskmeta/task_metadata.py:151 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=312/57 |
| taskmeta/task_metadata.py | MetadataSchema.protected_keys | taskmeta/task_metadata.py:218 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/1 |
| taskmeta/task_metadata.py | MetadataLayer.to_dict | taskmeta/task_metadata.py:310 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=312/57 |
| taskmeta/task_metadata.py | Override.to_dict | taskmeta/task_metadata.py:324 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=312/57 |
| taskmeta/task_metadata.py | MergeResult.to_dict | taskmeta/task_metadata.py:345 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=312/57 |
| taskmeta/task_service.py | ServiceError.to_dict | taskmeta/task_service.py:66 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=312/57 |
| taskmeta/task_service.py | TaskCreationDraft.as_task_fields | taskmeta/task_service.py:88 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| taskmeta/task_service.py | TaskCreationDraft.to_dict | taskmeta/task_service.py:97 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=312/57 |
| taskmeta/task_service.py | TaskMetaService.get_template | taskmeta/task_service.py:188 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| taskmeta/task_service.py | TaskMetaService.replace_template | taskmeta/task_service.py:205 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| taskmeta/task_service.py | TaskMetaService.filter_tasks | taskmeta/task_service.py:264 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=3/2 |
| taskmeta/task_service.py | TaskMetaService.move_tasks | taskmeta/task_service.py:268 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=3/5 |
| taskmeta/task_service.py | TaskMetaService.stats | taskmeta/task_service.py:372 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=327/425 |
| taskmeta/task_service.py | default_task_factory | taskmeta/task_service.py:382 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=10/0 |
| taskmeta/task_templates.py | TemplateError.to_dict | taskmeta/task_templates.py:84 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=312/57 |
| taskmeta/task_templates.py | ParamSpec.has_default | taskmeta/task_templates.py:117 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=9/0 |
| taskmeta/task_templates.py | ParamSpec.coerce | taskmeta/task_templates.py:120 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=68/3 |
| taskmeta/task_templates.py | ParamSpec.to_dict | taskmeta/task_templates.py:177 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=312/57 |
| taskmeta/task_templates.py | ParamSchema.get | taskmeta/task_templates.py:240 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=6873/1021 |
| taskmeta/task_templates.py | TaskTemplatePatch.supplied | taskmeta/task_templates.py:547 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=3/0 |
| taskmeta/task_templates.py | TaskTemplateRepository.replace | taskmeta/task_templates.py:707 | `app/taskmeta/task_service.py:207` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=380/29 |
| traffic/__init__.py | build_stack | traffic/__init__.py:79 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| traffic/traffic_ca.py | LeafCertificate.chain_file | traffic/traffic_ca.py:104 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| traffic/traffic_ca.py | LeafCertificate.as_dict | traffic/traffic_ca.py:112 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| traffic/traffic_ca.py | CertificateAuthority.ca_cert | traffic/traffic_ca.py:254 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/2 |
| traffic/traffic_ca.py | CertificateAuthority.ca_fingerprint | traffic/traffic_ca.py:266 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=5/2 |
| traffic/traffic_ca.py | CertificateAuthority.leaf_pem | traffic/traffic_ca.py:401 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| traffic/traffic_ca.py | CertificateAuthority.cached_hosts | traffic/traffic_ca.py:405 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| traffic/traffic_ca.py | CertificateAuthority.reset_cache | traffic/traffic_ca.py:413 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| traffic/traffic_ca.py | CertificateAuthority.sni_observed | traffic/traffic_ca.py:463 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| traffic/traffic_ca.py | CertificateAuthority.close | traffic/traffic_ca.py:516 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=204/165 |
| traffic/traffic_extract.py | ParamSample.as_dict | traffic/traffic_extract.py:185 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| traffic/traffic_extract.py | EndpointCandidate.count | traffic/traffic_extract.py:283 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=406/240 |
| traffic/traffic_extract.py | EndpointCandidate.merge | traffic/traffic_extract.py:302 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=22/6 |
| traffic/traffic_extract.py | EndpointCandidate.as_dict | traffic/traffic_extract.py:320 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| traffic/traffic_extract.py | find_endpoint | traffic/traffic_extract.py:464 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| traffic/traffic_extract.py | TrafficAssetPublisher.flush | traffic/traffic_extract.py:496 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=30/3 |
| traffic/traffic_extract.py | TrafficAssetPublisher.stats | traffic/traffic_extract.py:504 | `app/traffic/traffic_proxy.py:1032` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=327/425 |
| traffic/traffic_extract.py | TrafficAssetPublisher.endpoint_assets | traffic/traffic_extract.py:508 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| traffic/traffic_extract.py | describe_graph_delta | traffic/traffic_extract.py:512 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| traffic/traffic_extract.py | body_length | traffic/traffic_extract.py:520 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| traffic/traffic_proxy.py | TrafficProxy.exchanges | traffic/traffic_proxy.py:1010 | `app/traffic/traffic_proxy.py:1018` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=30/20 |
| traffic/traffic_proxy.py | TrafficProxy.endpoints | traffic/traffic_proxy.py:1014 | `app/traffic/traffic_proxy.py:1028` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=74/49 |
| traffic/traffic_proxy.py | TrafficProxy.summary | traffic/traffic_proxy.py:1020 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=560/381 |
| traffic/traffic_record.py | normalize_headers | traffic/traffic_record.py:156 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=2/0 |
| traffic/traffic_record.py | HttpExchange.parts | traffic/traffic_record.py:275 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=351/20 |
| traffic/traffic_record.py | HttpExchange.query_pairs | traffic/traffic_record.py:303 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=3/0 |
| traffic/traffic_record.py | HttpExchange.base_url | traffic/traffic_record.py:314 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=243/91 |
| traffic/traffic_record.py | HttpExchange.canonical_url | traffic/traffic_record.py:318 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=5/5 |
| traffic/traffic_record.py | HttpExchange.body_size | traffic/traffic_record.py:331 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| traffic/traffic_record.py | HttpExchange.content_type | traffic/traffic_record.py:334 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=62/7 |
| traffic/traffic_record.py | HttpExchange.summary | traffic/traffic_record.py:392 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=560/381 |
| traffic/traffic_record.py | TrafficStore.task_ids | traffic/traffic_record.py:560 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=71/32 |
| traffic/traffic_record.py | TrafficStore.last | traffic/traffic_record.py:572 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=65/32 |
| traffic/traffic_record.py | TrafficStore.to_dicts | traffic/traffic_record.py:588 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| traffic/traffic_record.py | new_exchange_id | traffic/traffic_record.py:629 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| triggers/trigger_models.py | severity_ordinal | triggers/trigger_models.py:367 | `app/triggers/trigger_models.py:420`<br>`app/triggers/trigger_models.py:435` | R4 | AST可达调用=0；direct_prod=2，direct_test=0；文本命中 prod/test=6/0 |
| triggers/trigger_models.py | FilterClause.matches | triggers/trigger_models.py:440 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=70/32 |
| triggers/trigger_models.py | FilterClause.as_dict | triggers/trigger_models.py:454 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| triggers/trigger_models.py | Trigger.validate | triggers/trigger_models.py:711 | `app/triggers/trigger_store.py:112`<br>`app/triggers/trigger_store.py:155` | R4 | AST可达调用=0；direct_prod=2，direct_test=0；文本命中 prod/test=41/13 |
| triggers/trigger_models.py | Trigger.from_dict | triggers/trigger_models.py:770 | `app/triggers/trigger_store.py:153`<br>`app/triggers/trigger_store.py:268`<br>`app/triggers/trigger_store.py:273`<br>`app/triggers/trigger_store.py:279` | R4 | AST可达调用=0；direct_prod=5，direct_test=0；文本命中 prod/test=104/36 |
| triggers/trigger_models.py | TriggerFiring.from_dict | triggers/trigger_models.py:859 | `app/triggers/trigger_store.py:509` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=104/36 |
| triggers/trigger_models.py | cron_weekday_name | triggers/trigger_models.py:888 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=4/0 |
| triggers/trigger_models.py | next_month_start | triggers/trigger_models.py:894 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=4/0 |
| triggers/trigger_models.py | days_in_month | triggers/trigger_models.py:902 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=4/0 |
| triggers/trigger_service.py | Candidate.to_dict | triggers/trigger_service.py:120 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=312/57 |
| triggers/trigger_service.py | DueEntry.to_dict | triggers/trigger_service.py:142 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=312/57 |
| triggers/trigger_service.py | default_task_factory | triggers/trigger_service.py:173 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=10/0 |
| triggers/trigger_service.py | TriggerService.close | triggers/trigger_service.py:524 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=204/165 |
| triggers/trigger_service.py | configure | triggers/trigger_service.py:534 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=47/24 |
| triggers/trigger_service.py | reset_service | triggers/trigger_service.py:567 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=32/17 |
| triggers/trigger_store.py | TriggerStore.create | triggers/trigger_store.py:110 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=54/165 |
| triggers/trigger_store.py | TriggerStore.find | triggers/trigger_store.py:129 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=31/25 |
| triggers/trigger_store.py | TriggerStore.update | triggers/trigger_store.py:134 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=166/138 |
| triggers/trigger_store.py | TriggerStore.delete | triggers/trigger_store.py:161 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=114/74 |
| triggers/trigger_store.py | TriggerStore.list_fired | triggers/trigger_store.py:207 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/1 |
| vector/collection_manager.py | CollectionSpec | vector/collection_manager.py:14 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=0/0 |
| vector/collection_manager.py | vector_dim | vector/collection_manager.py:33 | `app/vector/collection_manager.py:66`<br>`app/vector/collection_manager.py:70` | R4 | AST可达调用=0；direct_prod=2，direct_test=0；文本命中 prod/test=5/0 |
| vector/collection_manager.py | CollectionManager | vector/collection_manager.py:38 | `app/vector/vector_store.py:18`<br>`app/vector/vector_store.py:24` | R4 | AST可达调用=0；direct_prod=2，direct_test=0；文本命中 prod/test=0/0 |
| vector/collection_manager.py | CollectionManager.available | vector/collection_manager.py:45 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=128/87 |
| vector/collection_manager.py | CollectionManager.ensure_all | vector/collection_manager.py:48 | `app/vector/vector_store.py:32` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=2/0 |
| vector/collection_manager.py | CollectionManager.stats | vector/collection_manager.py:74 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=327/425 |
| vector/models.py | VectorPoint | vector/models.py:13 | `app/vector/vector_store.py:27`<br>`app/vector/vector_store.py:49`<br>`app/vector/vector_store.py:91` | R4 | AST可达调用=0；direct_prod=3，direct_test=0；文本命中 prod/test=0/0 |
| vector/models.py | VectorPoint.qdrant_id | vector/models.py:24 | `app/vector/vector_store.py:37`<br>`app/vector/vector_store.py:53`<br>`app/vector/vector_store.py:94` | R4 | AST可达调用=0；direct_prod=3，direct_test=0；文本命中 prod/test=4/0 |
| vector/models.py | VectorSearchHit | vector/models.py:29 | `app/vector/vector_store.py:58`<br>`app/vector/vector_store.py:77` | R4 | AST可达调用=0；direct_prod=2，direct_test=0；文本命中 prod/test=0/0 |
| vector/models.py | VectorSearchHit.as_dict | vector/models.py:35 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| vector/qdrant_client.py | get_qdrant_client | vector/qdrant_client.py:14 | `app/vector/collection_manager.py:42`<br>`app/vector/vector_store.py:17` | R4 | AST可达调用=0；direct_prod=2，direct_test=0；文本命中 prod/test=8/0 |
| vector/vector_store.py | BusinessVectorStore | vector/vector_store.py:13 | `app/vector/vector_store.py:103`<br>`app/vector/vector_store.py:107` | R4 | AST可达调用=0；direct_prod=2，direct_test=0；文本命中 prod/test=0/0 |
| vector/vector_store.py | BusinessVectorStore.available | vector/vector_store.py:21 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=128/87 |
| vector/vector_store.py | BusinessVectorStore.manager | vector/vector_store.py:24 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=79/145 |
| vector/vector_store.py | BusinessVectorStore.save | vector/vector_store.py:27 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=44/4 |
| vector/vector_store.py | BusinessVectorStore.update_payload | vector/vector_store.py:46 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |
| vector/vector_store.py | BusinessVectorStore.query | vector/vector_store.py:57 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=316/118 |
| vector/vector_store.py | BusinessVectorStore.delete | vector/vector_store.py:86 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=114/74 |
| vector/vector_store.py | get_business_vector_store | vector/vector_store.py:103 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=3/0 |
| workspace/workspace_models.py | relpath_of | workspace/workspace_models.py:242 | `app/workspace/workspace_store.py:434` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=6/0 |
| workspace/workspace_models.py | WorkspaceFile.from_dict | workspace/workspace_models.py:331 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=104/36 |
| workspace/workspace_models.py | QuotaPolicy.as_dict | workspace/workspace_models.py:370 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=242/35 |
| workspace/workspace_models.py | QuotaPolicy.from_dict | workspace/workspace_models.py:379 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=104/36 |
| workspace/workspace_models.py | quota_for | workspace/workspace_models.py:453 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=4/0 |
| workspace/workspace_store.py | WorkspaceStore.append_text | workspace/workspace_store.py:190 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/1 |
| workspace/workspace_store.py | WorkspaceStore.exists | workspace/workspace_store.py:240 | `app/workspace/workspace_store.py:201` | R4 | AST可达调用=0；direct_prod=1，direct_test=0；文本命中 prod/test=118/111 |
| workspace/workspace_store.py | WorkspaceStore.stat | workspace/workspace_store.py:250 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=78/8 |
| workspace/workspace_store.py | WorkspaceStore.clear_task | workspace/workspace_store.py:314 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=7/3 |
| workspace/workspace_store.py | WorkspaceStore.close | workspace/workspace_store.py:337 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=204/165 |
| workspace/workspace_store.py | DiskWorkspaceStore.resolve | workspace/workspace_store.py:410 | `app/workspace/workspace_store.py:442`<br>`app/workspace/workspace_store.py:454`<br>`app/workspace/workspace_store.py:493`<br>`app/workspace/workspace_store.py:516` | R4 | AST可达调用=0；direct_prod=4，direct_test=0；文本命中 prod/test=84/118 |
| workspace/workspace_store.py | DiskWorkspaceStore.task_ids | workspace/workspace_store.py:551 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=71/32 |
| workspace/workspace_store.py | DiskWorkspaceStore.disk_usage | workspace/workspace_store.py:561 | — | R4 | AST可达调用=0；direct_prod=0，direct_test=0；文本命中 prod/test=1/0 |

## 4. 26 行运行时可达率与重算完成度

行集合来自 `docs/ARTEX-COVERAGE-CHECKLIST.md` 的 AIAS 对应列加清单内明确复用的别名：A4/B5 共用 intercept+policy，A6/B4 共用 notify，A8/B7 共用 sidequestion/chat，A9/B6 共用 selfupdate，A7/B9 共用 llmrec，A7/B10 共用 providers，A5 同时纳入 traffic/enrich。同一符号可在多行计分，这与清单的 26 行分母一致。B16 权重为 0；B17 是 `skills/` 包而非 app Python 符号，按 26 行口径记 0% 并在敏感性口径中单列。

| 行 | 模块 | 权重 | 表内覆盖 | 符号数 | R1 | R2 | R3 | R4 | 运行时可达率 | 覆盖×可达率 | 加权点 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| A1 | 引擎核心 | 9426 | 100% | 941 | 400 | 221 | 209 | 111 | 42.51% | 42.51% | 4006.80 |
| A2 | 任务执行 | 3333 | 100% | 319 | 21 | 219 | 41 | 38 | 6.58% | 6.58% | 219.41 |
| A3 | 归档恢复 | 1439 | 100% | 135 | 0 | 111 | 7 | 17 | 0.00% | 0.00% | 0.00 |
| A4 | 人工干预 | 1063 | 100% | 225 | 70 | 76 | 33 | 46 | 31.11% | 31.11% | 330.71 |
| A5 | 资产发现 | 1689 | 100% | 450 | 46 | 201 | 111 | 92 | 10.22% | 10.22% | 172.65 |
| A6 | 通知 | 934 | 100% | 299 | 0 | 159 | 51 | 89 | 0.00% | 0.00% | 0.00 |
| A7 | LLM 工具 | 1318 | 100% | 355 | 128 | 70 | 78 | 79 | 36.06% | 36.06% | 475.22 |
| A8 | 旁路会话 | 950 | 100% | 114 | 0 | 69 | 21 | 24 | 0.00% | 0.00% | 0.00 |
| A9 | 平台其他 | 4420 | 100% | 1507 | 208 | 646 | 330 | 323 | 13.80% | 13.80% | 610.06 |
| B1 | db | 19566 | 100% | 369 | 18 | 199 | 98 | 54 | 4.88% | 4.88% | 954.44 |
| B2 | agent | 7437 | 100% | 458 | 280 | 25 | 101 | 52 | 61.14% | 61.14% | 4546.64 |
| B3 | traffic | 2493 | 100% | 129 | 0 | 75 | 19 | 35 | 0.00% | 0.00% | 0.00 |
| B4 | notify | 2561 | 100% | 299 | 0 | 159 | 51 | 89 | 0.00% | 0.00% | 0.00 |
| B5 | intercept | 1178 | 100% | 225 | 70 | 76 | 33 | 46 | 31.11% | 31.11% | 366.49 |
| B6 | selfupdate | 952 | 100% | 104 | 0 | 68 | 12 | 24 | 0.00% | 0.00% | 0.00 |
| B7 | sidequestion | 758 | 100% | 114 | 0 | 69 | 21 | 24 | 0.00% | 0.00% | 0.00 |
| B8 | mcphttp | 578 | 100% | 68 | 36 | 15 | 9 | 8 | 52.94% | 52.94% | 306.00 |
| B9 | llmrec | 550 | 100% | 56 | 19 | 1 | 17 | 19 | 33.93% | 33.93% | 186.61 |
| B10 | llmpool | 483 | 100% | 91 | 28 | 14 | 15 | 34 | 30.77% | 30.77% | 148.62 |
| B11 | evidence | 419 | 100% | 38 | 8 | 10 | 19 | 1 | 21.05% | 21.05% | 88.21 |
| B12 | report | 299 | 100% | 31 | 11 | 6 | 6 | 8 | 35.48% | 35.48% | 106.10 |
| B13 | enrich | 292 | 100% | 43 | 0 | 27 | 6 | 10 | 0.00% | 0.00% | 0.00 |
| B14 | guard | 197 | 100% | 55 | 12 | 33 | 6 | 4 | 21.82% | 21.82% | 42.98 |
| B15 | config | 192 | 100% | 4 | 0 | 0 | 1 | 3 | 0.00% | 0.00% | 0.00 |
| B16 | web | 0 | 100% | 0 | 0 | 0 | 0 | 0 | 0.00% | 0.00% | 0.00 |
| B17 | skills | 2443 | 100% | 0 | 0 | 0 | 0 | 0 | 0.00% | 0.00% | 0.00 |

- 权重合计 **64970**（与清单 C 行 64 970 一致）。
- 重算：**Σ(权重 × 表内覆盖 × 运行时可达率) = 12560.94 / 64970 = 19.33%**。
- 敏感性：排除 B17（skills 非 app Python）后为 20.09%（分母 62527）。
- 覆盖率口径不是 0%：如果只看「R1+R2」，公开符号有 3260/5280 = 61.74%；这恰好说明「有生产代码接入」不等于「AI 决策链读取」。

## 5. 最严重的 10 个缺口（按对 AI 能力的影响排序）

### 1. 资产图与 AI 实际读取的是两张图（最高优先级）

**代码事实**：`runtime/asset_graph.py` 的 `AssetGraph` 为 R1=4 / R2=35 / R3=21 / R4=11；`runtime/asset_service.py:69-74`
创建进程级内存图，`routers/assets.py:95,106,129`、`traffic_boot.py:105,140`、`scopesentry.py:602,604`
会写/读它。`worker.py`、`reasoner.py` 无任何可执行 asset 引用；`service.py` 仅有注释
`service.py:70-73,1296`。与此同时，LLM 工具 `asset_graph_get` 走
`agent/pivot_tools.py:207-213 -> runtime/pivot.py:175-181` 读取 backend
`/api/internal/v1/tasks/{task_id}/asset-graph`；backend 的写入口
`InternalPivotController.java:92-100` 只由 `runtime/pivot.py:710-715` 的 pivot 执行路径写。

**影响**：traffic/enrich/API 写进 `AssetGraph` 的资产不会出现在 AI 的资产图中；AI 只能看到
pivot 自己写进 task-tree 的那部分图。`AssetGraph.build_relations` 等关系推理也不在 AI 链。

### 2. ExplorationGraph 只接了意图/活动/token 的窄路径，资产-证据-发现血缘未接

**代码事实**：`ExplorationGraph` 共 R1=39 / R2=0 / R3=70 / R4=5。`service.py:1313-1323` 会调用
`add_intent/get_intent/claim_intent`；`fanout_merge.py:310` 通过 duck-typed
`getattr(graph, "add_fact")` 写事实，`token_spend` 也走并行归并。相反，
`add_asset`、`add_evidence`、`add_attempt`、`add_finding`、`link` 均为 R3（测试调用），
例如 `tests/test_exploration.py:59-64,751`；`add_intent` 虽为 R1，但
`service.py:1313` 的调用没有传 `anchors`（定义见 `exploration.py:722-731`），
`topology.py:559` 显式传的是 `None`，`intent_parallel.py:675,827` 只是形参透传；
生产代码没有给该参数非 None 的 anchors。

**影响**：主图能调度意图，却不能把资产、证据、尝试、finding 的 provenance 边连起来；
“资产锚定意图”和 lineage 查询在运行时缺失。

### 3. 攻击矩阵 / MatrixBridge 完全不在 AI 决策链

**代码事实**：`runtime/attack_matrix.py` 为 R1=0 / R2=0 / R3=31 / R4=7；`MatrixBridge` 为 R3（唯一测试调用
`tests/test_attack_matrix.py:408,412`）。`attack_matrix.py` 在生产代码只被
`asset_graph.py:1313-1315` 导入；`MatrixBridge` 定义于 `asset_graph.py:1329-1375`。
`worker.py` / `service.py` / `reasoner.py` 无调用。

**影响**：资产驱动的单元格生成、预算、领取/完成/放弃状态机都不会在当前 AI 主循环发生；
资产图再完整也不会驱动矩阵执行。

### 4. 独立 Verifier 只在测试里，运行时确认只有 critic

**代码事实**：`runtime/verifier.py` 为 R1=0 / R2=0 / R3=17 / R4=1；`Verifier` 及 `verify/write_back/audit_trail`
均为 R3/R4，测试调用如 `tests/test_verifier.py:202,261`。`service.py:713,958` 调用的是
`runtime.critic`，没有 verifier 导入/调用；`worker.py` / `reasoner.py` 也无。

**影响**：干净上下文、只读重放、证据一致性核验和写回这一层没有进入生产推理循环；
模型自述与 finding 证据质量仍由 critic 的轻量规则把关。

### 5. 自定义工具“能被路由到”但运行时执行链没有 custom 分支

**代码事实**：`manifest.py:46-56` 把 `custom_tool_manifests()` 合并进 `ToolRouter.manifests()`
（`tool_router.py:443-455`）；但 `runtime/executor.py:147` 直接
`invoke_tool(tool_name, args, ctx)`；`kernel/invoke.py:41-87` 只查 `get_spec`，没有 custom 分支，
非内置/未注册名会返回 `{"error": "unknown tool: ..."}`。处理 custom 的代码在
`agent/executor.py:75-84`，而运行时用的是 `runtime/executor.py`，不是
`agent/executor.execute_tool`。现有 custom 接线测试特意调用
`tests/test_custom_tools.py:766-779` 的 `agent.executor.execute_tool`。

**影响**：自定义工具会出现在 LLM 候选 manifest 中，却无法由当前 worker/service 执行；
`tool_custom.py` 为 R1=11 / R2=17 / R3=10 / R4=0，`run_custom_tool` 为 R2（API/legacy executor）。
另外 `ToolRouter.manifests()` 首次加载后缓存 `_manifests`，运行时注册可见性也不会自动刷新。

### 6. 任务目标与任务资产绑定是 API-only，不进入决策上下文

**代码事实**：`task_goals.py` 为 R1=0 / R2=13 / R3=1 / R4=1（`TaskGoalStore` R2，唯一生产入口
`routers/runtime.py:1227-1262`）；`task_assets.py` 为 R1=0 / R2=7 / R3=1 / R4=1（`TaskAssetStore` R2，
`routers/runtime.py:1206-1217` 与 `task_views.py:251-254`）。`worker.py` / `reasoner.py` /
`tool_router.py` 中没有这些 store 的调用。

**影响**：用户在 UI 里设置的目标和资产范围被持久化了，但 LLM 的计划与下一步动作看不到它们。

### 7. 工具用量计量不在 kernel/runtime 路径

**代码事实**：`tool_usage.py` 为 R1=0 / R2=16 / R3=6 / R4=0（无 R1）。`tool_usage_record` 的调用点只有
`agent/executor.py:82` 与 `routers/customtool_api.py:187`；`kernel/hooks.py` 的 after 只增加
进程内 `STATS`（`kernel/hooks.py:20-45`），不调用 `tool_usage_record`。

**影响**：主循环真实执行的内置工具调用没有进入 `tool_usage` 账本，UI 的 commands/usage
统计与按任务工具统计会与真实运行不一致。

### 8. legacy agent planner/executor 与生产 worker 不是一条链

**代码事实**：`agent/planner.py` 为 R1=0 / R2=0 / R3=16 / R4=2；`run_agent` 为 R3，测试调用
`tests/test_intent_memory.py:379,416`，`run_agent_in_background` 为 R4；`agent.planner`
在 app 内只被 `runtime/executor.py:32-59` 为了 `CORE_TOOL_NAMES` 导入，并非调用 run_agent。
`agent/executor.py` 的 `execute_tool` 为 R2（如 `routers/knowledge.py:52`）。
生产 worker 的规划器是 `service.py:34` 的 `app.intent.planner`，不是
`app.agent.planner`。

**影响**：文档中的 B2「planner constraints / 真实 agent planner」能力不能从该路径得出；
当前工具 handler 仍可经 kernel registry 进入 R1，但 agent planner/旧 executor 不是生产主链。

### 9. scheduler / intent_session / intent_rollup 等 A1/B1 组件停在测试层

**代码事实**：`runtime/scheduler.py` 为 R1=0 / R2=0 / R3=5 / R4=16，`ParallelScheduler` 无生产调用方；
`worker.py` 导入的是 `intent_parallel`、`topology`，调度由自身的 tick/_engine_tick 实现。
`runtime/intent_session.py` 为 R1=0 / R2=0 / R3=8 / R4=16，`runtime/intent_rollup.py` 为 R1=0 / R2=0 / R3=23 / R4=3；
二者均无 R1。`worker.py:744-785` 的 intent quota 是本文件内的记账，不是
`intent_rollup.IntentRollup`。

**影响**：意图会话隔离与意图级 token rollup 的已实现契约没有在生产循环生效；
如果依赖这些模块的隔离/配额语义，当前行为与测试证明的行为不一致。

### 10. Skills / MCP discovery 管理面未接进工具 manifest

**代码事实**：`skillpkg/skill_service.py` 为 R1=0 / R2=14 / R3=5 / R4=4（全部 R2/R3/R4），只由
`routers/skillpkg_api.py` 调用；`app.mcp.discover` 8 个 R2 符号，无 R1；`ToolRouter.manifests()`
只合并 `kernel` 注册表和 `custom_tool_manifests`（`agent/manifest.py:46-56`），没有读取
skill 目录或 `mcp.discover` cache。`agent_registry` 保存 skills 可见性字段，但 worker 没有消费它。

**影响**：安装/发现/缓存能力存在且可 API 管理，但不会自动成为当前 AI 可调用的工具；
B17 的权重为 2443，按本报告口径该行运行时可达率为 0%。


### 其他值得注意但不能挤进前十的项

- `runtime/tree_feedback.py` 6 个公开符号全部 R3；目标树反馈/verdict 写回未进入生产循环。
- `agent/report.py` 的 5 个符号 R3 + 1 个 R4，旧报告增强链未接；生产报告工具 `agent/report_tools.py` 是 R1，走 `app.report`。
- `runtime/task_views.py`、`runtime/rerun.py`、`runtime/task_control.py` 等 API 面多为 R2；它们提供人可操作的控制面，不属于 AI 读取。
- `runtime/intent_parallel.py` 的 64 个公开符号中仅 37 个 R1，不少状态机辅助/测试路径只在测试；但并行主路径与 `FanOutRunner` 已在 R1。
- 完整 R3/R4 明细见 §3.3/§3.4，不在这里重复。

## 6. 门禁盲区：`c_WIRING` 为什么没抓到

实现位于 `scripts/acceptance_gate.py`：

- `CORE_FILES` 631-687 与 `CORE_PACKAGES` 689-694 是固定清单；`runtime/scheduler.py`、`runtime/verifier.py`、`runtime/tree_feedback.py`、`runtime/intent_session.py`、`runtime/intent_rollup.py` 等不在文件清单。
- `_importers` 698-724 只用正则找 `import/from` 或 `mod.attr` 的文本；因此「被 import」就算有连线，不要求调用，更不要求从 AI 入口可达。
- `c_WIRING` 727-758 对 `CORE_FILES` 只检查有任意 importer；对 package 只要求包内任意一个文件被外部 import。它返回 PASS 只证明「N files + M packages wired」，不证明 call-site。
- 所以：`asset_graph.py` 被 `asset_service` import，`attack_matrix` 被 `asset_graph` 末尾 import，`tool_custom/tool_usage` 被 router/agent import，都会 PASS；`asset_graph_get` 读的是另一张 backend 图、custom tool 在 kernel 没有 handler、scheduler 完全没被 import，这些都不是 WIRING 的判定对象。
- `c_WIRING` 也刻意不检查测试（只扫 app 的 importer），因此测试能证明调用，不能给生产可达性背书。

`docs/ARTEX-COVERAGE-CHECKLIST.md:3` 把 WIRING 当作「模块没有任何生产代码 import/调用」的机器判定；但实现只能证明 import/属性文本，不能证明 call-site 或 AI 决策链读取。

## 7. 建议的 CALL-SITE 门禁设计（只设计，未改 gate）

建议新增独立门禁 `c_CALLSITE`，不要改写现有 `c_WIRING` 的既有语义：

1. **输入固定化**：入口清单（worker tick、`ReasoningRuntime.step/step_many`、`Reasoner.decide`、`ToolRouter.route_detailed`、`Executor.execute`、`kernel.invoke_tool`、`main.lifespan`）与核心能力契约表版本化，禁止以现有函数名模糊搜索代入口。
2. **复用真实调用图**：使用本脚本的 import/from-import、属性调用、类构造、`getattr` 字面量、`asyncio.create_task`、回调实参、lazy module getter、duck-typed `getattr(graph, ...)` 规则；动态注册表必须绑定到真实 handler 表，并断言 handler 函数被 kernel 注册与 `ToolRouter.manifests()` 看到。
3. **四类结果不混用**：每个 core symbol 输出 R1/R2/R3/R4 与最短证据路径；R1 只看 AI seed，R2 只看 HTTP/数据管道 seed，R3 只看 pytest seed。门禁阈值先按关键契约而非「所有名字都必须 R1」：例如要求资产图/矩阵/Verifier/custom dispatch/tool_usage/task_goals 至少存在一条 R1 路径，或明确登记为「仅 API，AI 不读」的设计决定。
4. **关键断点必须机器断言**：`ToolRouter` 选中 custom 名 -> `invoke_tool` 能解析到 custom executor 或返回配置错误而非 unknown；`tool_usage_record` 在 kernel post-hook 或等价 runtime 钩子；`asset_graph_get` 与 AssetGraph 写入共享同一数据源；`Verifier.verify` 在确认/finding 路径；`task_goals/task_assets` 被 `service._build_context`/reasoner 读取。每条断言绑定 file:line 与 owner。
5. **防止假绿**：WIRING 的 import 检查可作为二级卫生项；CALL-SITE 必须独立失败。任何只被测试调用的核心模块要输出 `R3` 失败并列出测试路径，不能以「单元全绿 + 被 router import」抵消。
6. **输出可复跑**：门禁产出 `reports/callsite.json`（或 JSONL）含代码路径、判定、最短路径、动态规则命中；与基线 diff，禁止仅写人工总结。对动态规则做 fixture 测试，避免解析盲区。

## 8. 之前「100% / 对等 / 更强」哪些说法被证伪

| 原说法/位置 | 代码事实 | 判断 |
|---|---|---|
| `docs/RELEASE-9.0.md:14,18`：`64 970 / 64 970 = 100%`；`docs/PROGRESS.md:11`：真实 100.0%；`docs/BUILD-LEDGER.md:2876`：26 行全部 100%。 | 这些是静态功能/测试/import 完成度口径；本审计以 AI 运行链口径重算为 19.33%，公开符号 R1 仅 23.26%。 | 作为「全部 AI 功能已接入运行链」的表述被证伪；作为功能实现覆盖分数本身不被否定。 |
| `docs/PROGRESS.md:109`：接线率口径是「模块在 WIRING 里不是孤儿 -> 1」。 | `acceptance_gate.py:698-758` 只做 import/属性文本扫描，且只覆盖固定 CORE 清单；scheduler/verifier/tree_feedback 等不在其中。 | 「接线 12/12 / 零孤儿」不能支持「AI 主循环已调用」；这是门禁定义限制，不是实现细节。 |
| `docs/ARTEX-COVERAGE-CHECKLIST.md` A5（第 14 行）把 `asset_graph` `attack_matrix` `traffic` `enrich` 计入 100%；A7（第 16 行）把 `customtool`/`tool_usage` 计入 100%。 | attack_matrix R1=0 / R2=0 / R3=31 / R4=7；asset_graph 的矩阵桥是 R3；custom run 是 R2、tool_usage：R1=0 / R2=16 / R3=6 / R4=0。 | A5/A7 的「对等 100%」只描述存在/测试/import；运行时调用不成立。 |
| `docs/ARTEX-COVERAGE-CHECKLIST.md` B2（第 25 行）声称 planner 约束注入/agent 对等，B11（第 34 行）把 evidence 计为 100%。 | agent.planner R1=0 / R2=0 / R3=16 / R4=2；runtime.verifier R1=0 / R2=0 / R3=17 / R4=1；service 用的是 runtime.critic。 | B2 planner 旧链与 B11 Verifier 运行链的「对等」不成立；agent tool handler 仍有 R1。 |
| `docs/RELEASE-9.0.md:114`：「是否强于 ARTEX 需 benchmark 对比」；`docs/ARTEX-PARITY-MATRIX.md:206` 定义「更强的功能 = 每个字段/方法都在并增加」；`docs/CUT-LIST-AUDIT.md:39` 对 evidence 写「AIAS 更强」。 | 本审计只证明实现存在与调用关系；evidence 的 Verifier 不在 AI 链、adapter 只在 API，不能推出端到端更强。 | 「强于 ARTEX」最多是字段/模块数量口径，未被运行链证据支持；其余「更强」仍需 benchmark，本次没有宣称。 |
| `docs/ARTEX-COVERAGE-CHECKLIST.md:51` C 行写 66.4%，而同一清单每行又写 100%。 | 该文件自身同时保留了之前的总账/分数；本次重算只以 26 行 AIAS 映射和代码调用图为准。 | 文档数字不是单一自洽证据；不能用 100% 行值覆盖 C 行或反向亦然。 |

严格地说：**「26 行功能实现覆盖 100%」这个静态口径没有被本报告否定；被否定的是把它解释成「真实 AI 运行链路 100%/对等/更强」的推论。**

## 9. 复跑与证据

```powershell
cd D:\projects\AIAS
$env:PYTHONIOENCODING='utf-8'
python scripts\audit_callsite.py --print-summary
```

脚本读取 `ai-platform/app` / `ai-platform/tests` 的 AST，构建调用图，写出 JSON、本报告和全量符号附卷；不会修改生产代码、不会 commit/push。本次审计的所有分类、路径与计数都可在 JSON 中复核。

附卷：`reports/audit-callsite-2026-12-15-symbols.md`（全部 5280 个公开符号）。
