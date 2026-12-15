# AIAS CALL-SITE 修复路线（2026-12-15）

依据：[全量 CALL-SITE 审计](AUDIT-CALLSITE-2026-12-15.md)、[全量符号附卷](../reports/audit-callsite-2026-12-15-symbols.md)、[机器可读结果](../reports/audit-callsite-2026-12-15.json)，以及对当前代码的复核。

状态：已实施清单 + 剩余部署边界。`c_CALLSITE` 门禁 20/20 PASS；下面清单之外只保留明确登记的单节点/非结构化验证边界。

## 已实施进度（2026-12-15 复核轮）

- 任务意图已贯通：后端 `TaskCreateRequest.hint` 写入 `scope.user_intent`，`TaskView.userIntent` 暴露；worker 优先级改为任务意图 → `RUNTIME_USER_INTENT` → 默认串；`service._build_context` 同步处理回退。
- 任务目标注入 reasoner：`TaskGoalStore.render_for_task` + `goals_inject_worker` 开关 + 有界截断；目标 store 在读取时按 mtime/size 重载。
- runtime `Executor` 开始把 `read_only` 与 `current_extra()`（engagement / approved / phase）传进 `InvocationContext`；策略 blocked/pending 会进入 observation 的 `blocked/pending_approval/rule` 字段并置 `ok=false`。
- 动态工具源落地 custom 切片：`kernel.catalog` + `runtime.tool_sources.CustomToolSource`；`manifest_for` / `all_manifests` / `invoke_tool` 共用同一来源，自定义工具经统一策略链、审批与 `tool_usage` 记账执行，删除旧 executor 旁路。
- `ToolRouter` 去掉默认路径的永久 manifest 缓存；同一实例能看到注册/注销。
- 动态源扩到 MCP 与 skill：MCP 发现缓存中的 allowlist 工具以确定性命名空间进入 manifest，执行统一经 `ToolPolicy` + catalog/state + 客户端闸门；工具描述/schema 有界。Skills 以单个只读 `skill_read` 加载器暴露（不是把 skill 当执行器），支持分页、可见性检查、`skill_usage` 计量。
- `MCPToolCache` 与 skill 可见性缓存增加磁盘 mtime/size 刷新；`tool_search` 过滤已停用工具，并与路由共用同一可解析清单。
- 测试：ai-platform 全量 `4074 passed, 39 skipped`（本轮新增 12 条回归）；backend `mvn -q -DskipTests compile` 通过。backend 任务集成测试被既有 Flyway V1 checksum mismatch 挡在 ApplicationContext 启动前（与本次改动无关）。
- 任务资产统一：`asset_service.get_task_asset_view` 从共享 runtime AssetGraph 读取任务别名视图，`asset_graph_get` 与 reasoner 的 `asset_digest` 同源；pivot/legacy host 节点同步/导入；`task_assets` 人工绑定进入 reasoner 上下文；AssetGraph 变更回调写入本地 SQLite 快照，`get_asset_graph` 冷启动恢复。
- 血缘与持久化：`ReasoningRuntime.step` 复用真实 frontier intent；attempt/evidence/finding 节点落真实后端 ID；匹配的任务资产节点被 anchor 到 intent，`finding_lineage.complete` 可验证；ExplorationGraph 全量快照落 SQLite，重启恢复 queued/running 意图、租约、活动与血缘。
- 攻击矩阵：`matrix_runtime` 基于任务资产视图生成/持久化 MatrixLedger（本地 SQLite，step 预算单位），worker 生成带资产锚点的 cell 意图，service 在 prompt 中给出当步指派、按后端证据落 done/blocked/abandoned，重启不重复认领。
- Verifier：`finding_create` 对带 `evidence_group`/`verify=true` 的结构化 finding 在确认前运行独立 Verifier（只读 observer、内核策略、线程桥接、写回与本地 SQLite 验证记录）；只有 `confirmed` 才允许向后端发 confirmed，否则降级 candidate。无结构化证据组的旧调用仍走 critic+证据存在性检查（明确保留的边界）。
- 门禁与文档：新增 `c_CALLSITE`（静态 R1/R2/R3/R4 + 行为测试映射 + 必需契约/过期/降级检查，无白名单），当前 20/20 PASS；`PROGRESS/RELEASE/FINAL` 顶部加口径修订；`task-assets` 拆成 API CRUD 与上下文 R1 两条契约。
- 当前测试：全量回归在最终改动后重跑；最近一次为 `4151 passed, 39 skipped`（见提交前复跑记录）。
- 2026-12-15 边界修复轮：工具结果生成并绑定服务端 EvidenceProof；`authz_compare` 与 `jwt_inspect` 产出合法 EvidenceGroup；Verifier 主确认路径不再信任调用方 `evidence_group`；backend 新增 `task_finding_verification` 事实表与高风险 confirmed 门禁（`V40__finding_verification.sql`）；机器生成 `reports/verifier-coverage.json`。
- 2026-12-15 边界修复轮：新增单机状态 health/backup/restore 工具与运维文档；矩阵支持 TTL 恢复、工具阴性 verdict → abandoned、显式预算 resize；MCP 增加真实 stdio fixture E2E 与 preflight；pivot 停止向后端旧资产图写入；五个退役模块及其测试迁入 `reference/legacy/`。

## 剩余边界（不是遗漏，是当前部署契约）

- 资产、探索图、矩阵、验证记录使用本地 SQLite 快照：部署契约为单机/单 ai-platform 进程；多副本并发写需后端每任务账本/outbox 或共享存储，不在 v9 单机部署范围。
- 后端 `task_tree.asset_graph` 已退役为**只读兼容镜像**：runtime/pivot.py 成功路径只写共享 runtime AssetGraph；内部旧 POST 返回 410；旧 GET 仅保留历史读取与首次导入来源。唯一写/读真源是 runtime AssetGraph。
- 独立 Verifier 已接入服务端 EvidenceProof 主路径：`authz_compare`（identities/sessions）与 `jwt_inspect` 生成合法 EvidenceGroup + 可重放计划，runtime 把 proof 绑定到真实 evidence id，finding_create 自动验证；high/critical confirmed 由 backend 的 verification_ref 门禁强制检查。没有生产器的普通工具证据仍是 `critic_only`，报告/API/UI 不再把它显示为 independent_verified。
- `scheduler`/`intent_session`/`intent_rollup`/`tree_feedback`/legacy planner 已物理移动到 `ai-platform/reference/legacy/` 及 `reference/legacy/tests/`；生产 `app/` 无 import，CORE_TOOL_NAMES 迁到 `app.runtime.core_tools`，调用点调查表继续为 REFERENCE_ONLY / RETIRED，不作为 AI 运行时证据。

## 0. 先给结论

审计发现的 10 个结构性断点基本成立，尤其资产图双源、自定义工具可路由不可执行、verifier 停在测试层、工具用量不在主链。这四类会直接改变 AI 的行为，应作为 P0/P1 修复对象。

但不要把审计给出的 **19.33%** 当成新的「真实完成度」，也不要把 5280 个公开符号全部追成 R1。这个数字混合了 AI 决策链、管理 API、通知、自更新、归档等不同性质的代码。它是「公开符号中 R1 的加权占比」这一敏感性口径，适合定位断点，不适合作为 KPI。否则会诱导团队把 notify、selfupdate、archive 之流硬塞进 LLM 工具表，制造更深的伪接线。

修复目标应改成：**凡是在设计上属于 AI 决策链的能力，都必须有从真实入口到真实执行的行为闭环；管理面能力明确登记为 API-only；重复实现明确退役。** 指标按第 4 节重建。

## 1. 审计之外先发现的 5 个高优先级问题

这些不在审计报告的 Top 10 里，但会直接影响上面的修复是否有效。

### 1.1 任务真实意图被 worker 覆盖

`worker._shared_user_intent()` 固定取 `RUNTIME_USER_INTENT`（缺省为 `intent_parallel.DEFAULT_USER_INTENT`），再填入 `plan.user_intent`，随后串行和并行路径都把它送进 `step()`。

- `ai-platform/app/runtime/worker.py:1345-1352`、`:1408`、`:1261-1262`、`:1484`、`:1517-1518`
- `ai-platform/app/runtime/service.py:1882-1886` 只有在传入 `user_intent` 为空时才回退到 `task.userIntent`，这条回退在 worker 路径永远到不了。
- `ai-platform/app/runtime/service.py:622-630` 构造 `TaskContext` 时也拿不到任务自己的意图。

结果：后端 `/tasks/{id}` 返回的真实任务意图没有进入推理 prompt，模型只看到环境默认串。修法是优先任务 `userIntent`，其次显式环境配置，最后才是默认串；串行与并行共用同一份。这个改动最小，优先级最高。

### 1.2 内核策略链拿不到 runtime 的只读/交战上下文

`runtime/executor.py:141-146` 构造 `InvocationContext` 时只填 `user_id/task_id/approved/phase`，没有调用 `current_extra()`，没有 `read_only`，没有 `engagement_id`。而：

- `ReadOnlyPolicy` 只在 `ctx.extra["read_only"]` 存在时干预（`kernel/policy.py:143-145`）；
- `ScopePolicy` 以 `ctx.extra["engagement_id"]` 判断是否挂交战（`kernel/policy.py:103-108`）；
- `set_read_only()` 全仓只有定义和导出，没有生产调用点（`kernel/context.py:127-137`）。

路由层仍会按 `TaskContext.read_only` 过滤候选（`tool_router.py:519-520`），因此常规路径有第一道闸；但内核策略链没有第二道，动态工具一旦接入执行器，只读/审批/范围语义会继续缺口。修工具平面前必须先补这一层：`Executor.execute()` 显式接收 `read_only`、approved、engagement 等上下文，统一组装 `InvocationContext`，并断言策略链能观察到它们。

### 1.3 任务 ID 类型不一致，是资产双图的更深根因

AI 任务对外只暴露 UUID（`backend/.../entity/TaskRecord.java:11`：「UUID is the only task id exposed to clients」）；旧 6.0 表使用 Long，有 `TaskIdAlias` 做别名映射。但当前：

- `AssetGraph` 的 `task_id`、`task_ids` 是 `int`（`runtime/asset_graph.py:1028`、`:869-871`）；
- 流量录制与提取也强制 `int(task_id)`（`traffic/traffic_record.py:458-464`、`traffic/traffic_extract.py:369-386`）；
- 资产绑定 ID 指向进程内图，AI 的 `asset_graph_get` 读的是后端按 UUID 存的另一张图。

所以资产图统一之前，必须先统一任务身份：新契约用字符串 `task_id`；旧数值任务通过现有的 `TaskIdAlias` 兼容，过渡期不得再把 UUID 直接 `int()`。否则即便加上同步，资产仍会对到另一条任务。

### 1.4 图、账本和注册表都只活在进程内

`ReasoningRuntime._exploration_graphs`（`service.py:587`）、`asset_service._GRAPH`（`asset_service.py:66`）、`MatrixLedger`、`graph_registry` 都是进程内对象，没有持久化或重建路径。worker 重启、换实例、多副本时，资产/探索图/矩阵/意图账本全部归零。当前 `step()` 每一步都新建 intent，frontier 只存在于内存，重启用并行调度也会退化。

接血缘、矩阵之前必须先确定持久化或从后端重建的方案。否则把 `add_asset/add_finding` 改成 R1，只是让「重启即丢」的图看起来更完整。

### 1.5 后端 task_tree 的读改写存在丢更新窗口

`AssetGraphService.upsertNode` 是 `get -> 修改内存树 -> save`（`AssetGraphService.java:54-55,115`）；`TaskTreeService.save(..., expectedOverride=null)` 会重新读取当前版本作为 expected 再更新（`TaskTreeService.java:560-575`）。两个并发写者都基于自己读到的旧树修改，后写者会用最新版本号提交旧树，先写者的修改被覆盖。

如果采用后端 `task_tree` 作为资产/血缘的权威，必须新增「按 section 原子 patch + CAS/行锁」的写入口，避免各功能各自 get/save 整棵树。

## 2. 目标架构（先定这 4 个决定，再写代码）

### 2.1 资产：后端每任务账本为唯一权威，Python AssetGraph 降为投影

- 权威存储：后端 `task_tree` 的 `asset_graph` 升级为 v2（保留 `hosts/services/credentials/edges` 兼容旧客户端，新增按 `asset_key` 键控的完整资产行、可追溯 `src`、`evidence_refs` 与关系）；或者单独建每任务资产表。二选一，以「按 section 原子写」为前提。
- `asset_key` 用稳定字符串（如 `Asset.ref()`），不用 Python 自增 int 跨进程传递。
- Python `AssetGraph` 保留 DSL、公司归因、关系计算、矩阵输入等读模型能力；写入统一走新 `TaskAssetLedger`：
  - `apply(observation)` 更新投影 + 写带 `op_id` 的 outbox；
  - `flush(task_id)` 批量提交后端，幂等重放；
  - `hydrate(task_id)` 从后端恢复；
  - 来源字段只由 runtime 写入，LLM 参数不得改 `src`。
- 写入口统一：`asset_service.upsert_and_enrich`、`traffic_extract.upsert_endpoint`、`scopesentry` sink、`pivot.exec_channel`、资产 HTTP API。
- 读入口统一：`asset_graph_get`、`task_views`、worker 的矩阵/规划输入、`service.step` 的上下文。
- 在 `step` 的 `get_tree()` 之前 flush；把有界的任务资产摘要放进 `TaskContext.tree_digest` 或新字段，并在 reasoner payload 的白名单里显式放行。`asset_graph_get` 返回同一批 `asset_key`。
- traffic 与 UUID 任务的关联通过显式任务绑定/别名解析完成，禁用 `int(UUID)`。

### 2.2 工具：在内核层建「动态工具源」，manifest 与执行同源

保留 `kernel.registry` 只放内置工具（现有测试断言注册名集合等于 `TOOL_NAMES`，不要往里面塞动态工具）。新增一层：

- `app/kernel/catalog.py`：`ToolSource` 协议，提供 `manifests()` 与 `resolve(public_name) -> ResolvedTool`；
- `ResolvedTool` 同时带 `ToolSpec`（risk、side_effects、requires_approval、domains、handler）和 manifest（schema 等），保证路由看到的就是执行器会跑的；
- 动态源：custom、MCP、skill（skill 见下）；
- `agent.manifest.manifest_for/all_manifests` 与 `kernel.invoke.invoke_tool` 都走同一 catalog：builtin 优先，动态源其次；同名冲突固定优先级并在冲突时拒绝生成；
- 执行统一走既有策略链；custom/MCP 的 handler 都要 `asyncio.to_thread` 包装阻塞调用；
- 修好 `runtime/executor.py` 的上下文传入后，只读/审批/范围策略同时对动态工具生效。

工具用量进内核：在 `kernel.invoke.invoke_tool` 计时，在成功和异常两条路径都在调用后记 `tool_usage_record`（`task_id`、耗时、错误、来源 kind），策略 `blocked/pending` 不计入 calls。删掉旧 custom 分支里的重复记账。若 API 与 worker 分进程，必须配置共享的 `AIAS_TOOL_USAGE_DB`。

去掉 ToolRouter 的长期 `_manifests` 快照缓存（至少按各源 revision/mtime 失效），否则运行中注册/停用 custom、MCP 启停、skill 可见性都要重启 worker 才生效；`tool_search` 也要读同一份过滤后的可解析清单。

MCP：发现、启用、策略、执行必须同源。当前 `mcp.discover` 走 `mcp.catalog`，而通用 `mcp_call` 走 `MCP_CONFIG`（`platform_tools.py:226-266,400-428`），两套白名单不一致。统一到 catalog + state + cache，逐个工具做 allow/deny、只读标记、风险/审批、公开名命名空间（`mcp__<server>__<tool>__<hash>`）；缓存中的工具描述与 schema 当不可信文本，限长，执行前重读配置并做本地校验。

Skills：skill 是 SKILL.md 指令包，不是可执行工具。把可见 skill 暴露为只读的「加载指令」能力（一个 `skill_read` 元工具，或每 skill 一个只读 manifest，二选一），读取受控目录、字节截断、记录 `skill_usage`；**不要**因为 skill 声明了权限就自动放行工具，也不要把它当普通命令工具执行。

### 2.3 血缘与矩阵：复用真实意图，外部 ID 映射，先持久化再接闭环

- worker 串行分支和 `step_many` 把 frontier/矩阵创建的真实 intent_id 传给 `step`；`step(intent_id=...)` 复用/claim 该意图，不再每步新建一个孤立意图。这是血缘和并行预算正确性的前提。
- 用 `asset_key -> ExplorationGraph ASSET 节点 id` 的映射；只有权威资产账本中查到的资产才建锚点，未知 key 不建边。`add_attempt/add_evidence/add_finding` 等节点创建前校验目标节点存在。
- `ProvenanceBridge` 在以下位置写入：执行前 attempt；service 拿到后端 evidence id 后 evidence；`verify_hypothesis` 成功或 `finding_create` 返回后 finding。evidence 节点 payload 保存后端字符串 ID（当前 `int` 字段尚不容纳 UUID 证据）。
- 图从后端 task_tree/evidence/finding 重建（hydrate）或存快照；冷启动/重启不伪造历史，已有外部 ID 幂等映射。
- MatrixLedger 是任务级工单队列，从统一资产账本生成，按 `(asset_key, kind)` 去重，持久化预算/状态/inflight。worker 负责取 cell、建带锚点的 intent、执行、按后端证据回写 done/blocked/abandoned；LLM 无权写状态，无后端证据不 done。预算单位统一成 step 或明确换算，避免把 token 数和 cell cost 混扣。
- 在 reasoner payload 增加有界的 `assigned_intent`（asset_key/test_kind/payload_ref/summary），不要依赖被全局串覆盖的 `user_intent`。

### 2.4 Verifier：先有结构化证据组，再做确认门

当前 `runtime/verifier.py` 的执行前提尚不具备：

- 它要求 `services.evidence_schema.EvidenceGroup`，生产工具没有稳定生产者；observation 只存 `_bounded_observation`（`service.py:940-946`）。
- 它的 `verify` 接受同步 `observer`，而工具 handler 是 async；`READ_ONLY_TOOLS` 24 个名字里有 19 个不在 kernel 注册表（实跑对比：仅 `http_request`、`sandbox_http`、`authz_compare`、`jwt_inspect`、`dns_lookup` 在册）。
- `observations_for_group()` 默认生成的 locator/params 不是可重放的请求；observer 返回任意 Mapping 都会被当成事实，包括 `{"error": ...}`。
- finding 没有地方持久化 verification/confidence；`write_back` 只回内存。

因此不要直接在 `service.py` import 一个 `Verifier.verify` 就算接线。顺序应是：

1. 定义 EvidenceGroup 的结构化生产者：让 `authz_compare` 等结论型工具输出冻结的基线/载荷引用与 `expected_delta`，由后端已存证据构造（LLM 入参保持原样）；
2. 补只读工具注册/别名，建立 `READ_ONLY_TOOLS ∩ registered_names` 的自检；
3. 增加异步 observer 适配，只走内核只读策略；遇到 `error/blocked/ok=false` 一律判 blocked，不得当事实；
4. 持久化验证记录（新后端表或 additive 列：verdict、confidence_before/after、evidence_ref、budget、calls 摘要），以 `(task_id, subject_digest)` 幂等；
5. 在 `finding_create` 的 confirmed 分支、`service.verify_hypothesis` 之前、`tree_update` 的 confirmed 状态处接 gate；验证失败/缺失时降级 candidate 并写事件，critic 保留为便宜预检；
6. `write_back` 结果落库；旧 confirmed finding 保持可读，不追溯降级。

只对「结构化证据 + 只读重放可判」的 finding 跑 verifier；普通工具结果不要强行套 `evaluate_group`，否则只会产出成批 blocked 假象。

## 3. 分批修复顺序与验收

不按 10 个缺口各开一条战线。按依赖拆成 5 批，每批带可执行验收。

### 批次 1：决策输入与策略上下文（P0，小）

改动：

- 修 `worker._shared_user_intent`：任务 `userIntent` > 显式环境值 > 默认串；串行/并行共用；同步已有测试期望。
- 在 `TaskContext` 注入 open goals（新 `TaskGoalStore.render_for_task`，只取 open，条数/字符上限，失败降级不阻断决策）；由 reasoner 像 `task_constraints` 一样加入 system prompt，沿用 `goals_inject_worker` 开关。API 与 worker 分进程时给 goal store 加 mtime 重载或改后端存储。
- `runtime/executor.py` 传递 `read_only/engagement_id/approved/phase` 等，让 `InvocationContext.extra` 与 worker 的 `task_context` 一致。
- 保持 `TaskContext` 既有字段/PAYLOAD_KEYS 不变时，也可以先用 system prompt 注入；资产摘要后续再进 payload。

验收：

- fake LLM 捕获 system prompt：任务真实 `userIntent` 出现，环境默认串不覆盖；open goal 出现、done/abandoned 不出现、超限截断、store 抛错仍可决策；
- `ReadOnlyPolicy` 在 `Executor.execute` 路径真实拦住 write/exec 工具（spy 记录 handler 未调用）；`ScopePolicy` 能收到 engagement；
- 测试证明 payload 的既有字段和字节上限未退化。

### 批次 2：工具执行面（P0，中）

改动：

- kernel catalog + custom source + `invoke_tool` 动态解析 + `manifest_for` 同源；
- 移除 `agent/executor.execute_tool` 的 custom 旁路与重复记账；自定义工具走统一策略链和用量；
- `hooks.after`/`invoke_tool` 计量，异常也记；blocked/pending 不记 calls；
- 去掉 ToolRouter 永久缓存，`display` 状态/禁用/可见性变化即时生效；`tool_search` 同步；
- MCP/skill 源在其后接入，先统一配置/授权源。

验收（全部要行为测试，不只 import）：

- 同一 `ToolRouter` 实例中注册/删除 custom，路由与执行跟随变化；
- `invoke_tool("custom_x", ...)` 成功，输出进 observation 的 `data/summary`，usage 恰好多一条带正确 task_id；
- custom tool 的 requires_approval/risk/side_effects 经策略链生效；只读测试确认 handler 子进程未启动；
- MCP discovery 缓存中的允许工具可被路由并调用，未启用/不在 allow/危险工具不出现在 manifest；description/schema 截断；
- skill 加载工具返回正文摘要并记录 skill_usage，可见性切换即时生效；
- `all_manifests()` 每个 name 都能 `resolve`，registry 内置集合不变。

### 批次 3：任务级资产唯一账本（P1，大）

改动：

- 后端 task_tree section 原子 patch/CAS（或新表）；任务 ID 用字符串，旧 Long 走 TaskIdAlias；
- 新增 Python `TaskAssetLedger`（outbox、flush、hydrate、幂等 op_id），所有写入者和读取者改走它；
- `asset_graph_get` 与内存读模型指向同一权威；`step` 前 flush，prompt 里出现有界资产摘要；
- traffic/enrich/API/pivot 的写入都经 ledger，UUID 任务显式绑定；legacy hosts/services 投影保留；
- 关闭多条路径直接改进程内 `_GRAPH` 的旁路。

验收：

- traffic 写入一条端点 → step 前 flush → reasoner prompt 与 `asset_graph_get` 看到同一 `asset_key`；
- API enrich 写入 → 同一任务可见，另一任务不可见；UUID 任务和旧 Long 任务都不报 int 转换错误；
- outbox 重放不增 version、不重复 history；并发资产写与 hypothesis 写交错后两者都在（后端集成测试）；
- 旧 task_tree 可读，旧字段兼容；多进程/重启后 hydrate 行一致。

### 批次 4：Verifier 与攻击矩阵闭环（P1，大）

改动：

- EvidenceGroupBuilder + 异步 observer + verification 持久化 + confirmed fail-closed gate（按 2.4）；
- `step` 复用 intent；ProvenanceBridge 写 attempt/evidence/finding，图持久化/重建；
- worker 的 matrix plan：统一资产账本 → MatrixBridge → cell intent → step → 证据回写；prompt 带 assigned_intent；矩阵预算/状态持久化；预算单位统一。

验收：

- 无有效 verification 时，confirmed 请求降为 candidate，后端确认调用未被触发；结构化证据复现成功才 confirmed，且有 verification 记录；
- 未注册的只读工具、写类工具、observer 返回 error → blocked 且 0 次真实调用；
- step 产生的 evidence/finding 在图里有 intent/attempt/evidence/finding/asset 边，`finding_lineage.complete` 为真；并行 step_many 的证据挂到各自的 frontier intent；
- 重启后 hydrate 仍能按后端 ID 找回血缘；
- 矩阵 cell 仅在后端有证据时 done；无证据不 done；串行路径也能被矩阵驱动；重复 sync 不新增 cell。

### 批次 5：退役、API-only 登记、门禁与文档（P2，中；门禁骨架可与批次 1 并行）

- **退役/冻结**（先登记决策，不接进 AI 链）：
  - `runtime/scheduler.py`：生产用 worker tick + FanOutRunner，`ParallelScheduler` 是重复调度器；
  - `runtime/intent_session.py`：与当前 task 级 sandbox/session 语义冲突，生产没有 per-intent 凭据传递；
  - `runtime/intent_rollup.py`：worker 已有 intent token 账本，避免双账本；
  - `runtime/tree_feedback.py`：没有后端写边/改 hypothesis 状态的 API，暂无落地出口；
  - `agent/planner.py`、`run_agent`：生产 worker 使用 `app.intent.planner`，旧 planner 只被测试和 `CORE_TOOL_NAMES` 导入引用。先把 `CORE_TOOL_NAMES` 迁到 runtime 自有目录，再删除和修订相关门禁/文档。
- **API-only**：task_assets 绑定等暂由 UI/API 管理的能力登记为 API_ONLY，带 owner 和复查条件；task_assets 的裸 int ID 等统一资产账本落地后再决定是否注入标签。
- **门禁**：
  - `c_WIRING` 仍保留为 import 卫生项，不再当运行链证据；
  - 新增 `c_CALLSITE`，读版本化契约表（每条：owner、expected=R1/API_ONLY/REFERENCE_ONLY/RETIRED、锚点、必须路径、行为测试、决策文件/复查日）。R1 契约必须从真实入口可达且行为测试通过；API_ONLY 必须非 R1 且有 R2 路径；REFERENCE/RETIRED 必须非 R1/R2；
  - 入口节点缺失、未解析 seed、动态规则缺失、未分类模块、未批准降级都直接 FAIL；
  - 复用 `audit_callsite.py` 的 AST 调用图，但拆出只读 analyze 接口，门禁运行不重写报告；动态边用正/负 fixture 测；
  - 运行态行为断言靠 pytest（fake LLM/backend + spy），静态图只防漂移，不替代行为测试。
- 修订 `docs/PROGRESS.md`、`RELEASE-9.0.md`、`FINAL-REPORT.md` 里「真实完成度 100%」「真实=覆盖×接线率」的表述：当前 100% 只表示静态功能实现+单测；「接线」是 import 级。不要删历史，改口径并说明审计发现。

## 4. 指标与报告

保留三本账，别合成一个数：

1. **功能实现台账**：原 26 行实现/测试口径，可继续记 100%，但标题改成「实现+测试覆盖」。
2. **AI 契约台账**：只列必须从 AI 入口真实调用的契约（先用 7 条：真实意图/goals、工具同源执行、资产单一事实源、证据血缘、verifier 确认门、矩阵驱动、动态工具策略）。每条给 owner、行为测试、契约状态；目标 100%，这才是「真实完成度」。
3. **支撑面台账**：notify、selfupdate、archive、traffic 管理等 API/后台能力按 R2/R3 验收，不要求 R1。

`audit_callsite.py` 可以继续输出 R1 占比作为诊断（当前 19.33%）。含义写成「5280 个公开符号中 R1 的加权占比」，不要写成「AIAS 真实完成度 19.33%」。B17 skills 是 prompt 资产而非 Python 符号，单独按「加载路径 + 使用计量 + 可见性」验收，不再用 Python R1 比例衡量。

## 5. 不建议做的事

- 不为拉高 R1 比例把 notify/selfupdate/archive/auth 硬接进工具表。
- 不在 `kernel.registry._SPECS` 里塞 custom/MCP/skill（破坏内置注册表契约，也会混淆授权元数据）。
- 只给 `invoke_tool` 加 custom 分支却不统一 manifest 来源；或反过来只在 `manifest_for` 加 custom。
- 在证据组协议、异步 observer、持久化没有到位前，直接把 `Verifier.verify` 塞进 `service.step`；这会制造「调用过=验证过」的假象。
- 给 `AgentRegistry`、tool store、goal store 加一次 import 就完事：API 与 worker 分进程、多副本时仍是旧快照。每个跨进程共享的 store 都要有共享存储或 mtime/revision 重载。
- 把 scheduler/intent_session/intent_rollup 硬接进主循环来补 R1，同时保留 worker 自己那套调度/记账。

## 6. 最小首日动作

1. 加行为测试：fake LLM 捕获 prompt，断言任务 `userIntent` 与 open goals 能到达 reasoner；修 `_shared_user_intent` 和 goals 注入。
2. 加行为测试：`Executor.execute` 下 `ReadOnlyPolicy` 真实拦截 write/exec；修 `InvocationContext.extra` 传递。
3. 写一份 ADR：任务 ID 用字符串、资产权威在后端、section 原子写；确定 `asset_key` 生成规则和旧数据兼容。
4. 在 `scripts/` 起草 `c_CALLSITE` 契约表，先放 7 条契约和第 3 节的行为测试文件名；不设置「已存在缺口白名单」。
5. 把 custom 工具从路由到执行打通作为第一个工具面切片（带 usage 与策略），验证 2.2 的动态工具源模型后再接 MCP/skill。

## 7. 完成判据

- 7 条 AI 契约各自有：真实入口 → 真实调用边 → behavior test → 持久化/审计记录；门禁为绿。
- 管理面能力有 expected 分类和 owner，未分类模块为 0。
- retired 模块不再是门禁对等证据，生产 import 为 0。
- 文档不再用静态覆盖/import 级接线宣称「AI 主循环 100%」。
- 资产、证据、矩阵在重启/多进程场景下仍可恢复；若某条暂只支持单机，明确写在部署边界里。
