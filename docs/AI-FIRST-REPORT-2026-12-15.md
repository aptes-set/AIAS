# AI-First 主循环改造验收报告（2026-12-15，历史资料）

> **已归档口径（2026-12-22）**：本报告记录的是旧 AI-first 改造快照。当前默认循环、证据账本、真实出网与子 agent 运行以 `docs/FULL-REPAIR-REPORT-2026-12-17.md` 为准；旧脚本已删除，不得作为当前验收依据。

## 0. 结论与基线

- 硬合同：`docs/acceptance/AI-FIRST-2026-12-15.md`（未改动、未降低标准）。
- 仓库：`D:\projects\AIAS`；HEAD 仍为 `82f094d docs: record GitHub upload in boundary repair report`，未 commit、未 push。
- 原有未提交改动已保留：`docs/PROMPT-NEXT-BOUNDARY-REPAIR-2026-12-15.md`、`docs/acceptance/NEXT-BOUNDARY-REPAIR-ACCEPTANCE-2026-12-15.md` 以及合同要求保留的历史文件均未 revert/reset/checkout。
- 模型 API/provider 配置未改；未切换模型伪造结果。所有 LLM 假替身只存在于 pytest 的外部模型 API 边界；任务循环、SQLite 消息存储、kernel 工具执行、证据查询、HTTP TaskRuntimeClient 均为真实代码。
- 总体结论：**合格（全部 40 个 M 项 PASS，无红旗）**。机器门禁输出见 `reports/ai-first/ai-first-gate.json`，逐项证据见第 2 节与门禁 JSON。

## 1. 实际完成内容

### W1 唯一控制面：AI-native AgentSession

- 新增 `ai-platform/app/runtime/agent_session.py`：单一 `AgentSession` 对话/驱动器，原生 `chat_with_tools()`，自由文本、原生 `tool_calls`、完整工具结果、会话原文全部持久化到 SQLite 会话存储。
- 取消默认路径的固定 `DecisionFrame`/one-JSON、chain-of-thought 禁令、`current_hypothesis`/`required_capability`/`next_action`/`expected_result` 填表结构、ToolRouter top-k/capability 域过滤和三次 invalid_args `disabled_tools`。
- 一轮可顺序执行任意多个原生工具调用；结果完整回填 `role=tool` 后继续由模型决定。模型纯文本、`ask_user`、`say_to_user`、`end_turn` 都会结束本轮并标记 `awaiting_user`；没有 frontier/matrix/预算自动续醒。
- `RuntimeWorker.__init__` 默认只构造 `AgentSession`；默认分支 `_process_agent_session` 仅在首次启动或出现未读用户消息时调用 `run_turn`，不再走旧 `_intent_plan`/矩阵/frontier/预算循环，也不调用 `_engine_tick`。`/api/v1/runtime/tasks/{id}/step` 同样改为调用 AgentSession，旧 `reasoner`/`tool_router` 自动推进不再在默认调用链。
- `app/llm.py::chat_with_tools` 新增 `preserve_context=True` 默认传播，不再静默裁掉 8k/12k 工具结果或只留最近 12 条；返回 `reasoning_content` 供界面显示真实推理文本。

### W2 全部工具向 AI 可见、可调用

- 新增 `agent_tools.py` 统一目录：`kernel.registry` 全部已注册工具 + custom/MCP 动态源清单 + `skill_read`，无排名、无 top-k、无域过滤、无静态白名单。当前未配置额外 custom/MCP 时目录共 **139** 个工具（含 14 个新增任务设施工具）；目录测试注入 custom 与 MCP 源后仍全量出现。
- 原生定义使用完整参数名/类型/必填项的压缩 schema；`tool_schema(name)` 返回未删节的完整 manifest。`ToolRouter` 不再参与默认工具选择。
- 执行统一经 `app/kernel/invoke.py::invoke_tool`（包括 custom/MCP/skill 动态解析）；仅过滤 Approval/Intercept 这类“模型行为审批”策略，保留真实范围/只读/预算/出网执行条件。工具错误/异常作为真实结果回到模型，由模型重试或换工具。
- 新增 kernel 设施工具：`say_to_user`、`ask_user`、`end_turn`、`tool_schema`、`task_state_get`、`task_transition`、`evidence_query`、`asset_query`、`asset_upsert`、`exploration_get`、`exploration_update`、`report_draft`、`attack_matrix_get`、`session_history_get`；增强 `evidence_get` 读取真实任务原始证据/事件。
- `finding_create` 默认路径重写为按 AI 的 `status`/`ai_verdict` 原样保存；高风险/严重级无 proof 的 `confirmed` 不再被 critic/verifier 降级。可选 `run_verifier=true` 只写 `optional_verifier` 旁路意见，不能改变状态。

### W3 任务对话框 + AI 主动说话 + 实时证据

- 后端新增任务消息持久化与 API：`TaskMessageService`、公共 `TaskMessageController`（归属校验）、内部 `InternalTaskMessageController`（供同一 AgentSession 使用）；表 `task_message` 由 `V41__ai_first_task_messages.sql`（与根镜像 `migration/V24__ai_first_task_messages.sql` 字节一致）创建。消息写入与 `task_event(type=message)` 同事务。
- 消息游标语义前后端/Python 对齐：`id > since`，`nextSince` 为最后一条消息 id（空页保持 since）；不丢不重。
- 前端新增独立聊天窗 `TaskConversation.vue`（`task-chat-window`，固定在任务详情右侧，宽屏自动给主内容留出空间；可收起/关闭并随时用“与 AI 对话”重开），不再是任务详情页签。它与左侧“事件/推理/工具轨迹”并排存在、切换任意事件页签时保持打开，支持发送、分页/3 秒轮询、SSE `message` 实时合并去重。聊天窗**只显示人与 AI 的直接对话**（user/assistant 的 `message/question/note/progress`，含 AI 主动发来的消息与问题）；`tool_call`、`tool_result`、`assistant_text` 执行旁白和原始 payload 留在任务事件/轨迹中，不混进聊天窗口。用户消息在 AI 运行时也可发送，下一次模型调用前被 AgentSession 纳入同一会话。
- `TaskRuntimeClient` 增加消息读写方法；`say_to_user`/`ask_user` 将 AI 消息持久化到同一任务消息表并回传下一次用户回复。证据查询工具直读真实 backend evidence/event、资产图、探索图和报告草稿，不依赖预裁剪摘要。

### W4 双图、上下文、树突、Verifier 降为记忆/兜底

- 默认 worker 不再自动 `claim_next`/扩张 frontier/强制 anchor/注入 matrix cell；`AssetGraph` 与 `ExplorationGraph` 仍可由 AI 通过 `asset_query`/`asset_upsert`/`exploration_get`/`exploration_update` 查询、写入、改写、合并；`attack_matrix_get` 只是基于真实资产的可选只读看板。
- 完整原始消息/工具结果始终保存在 SQLite 会话与任务事件里；仅在估算 token 接近 `AIAS_MODEL_CONTEXT_TOKENS` 比例阈值时压缩，压缩只生成带 index 范围的摘要/索引，原文可用 `session_history_get(from_index,to_index/query)` 回读；不预裁剪 frontier/evidence_digest。
- 后端 `TaskVerificationService.resolveGate` 不再改写 AI requestedStatus；`TaskTreeService` 不再以 verificationGate/PoC gate/evidence 数量拒绝或降级 confirmed；新增 `ai_verdict` 列（`V42__finding_ai_verdict.sql`），保留独立 Verifier 作为旁路 `verification_verdict`/`independent_verified` 记录。V40 `VERIFICATION_REQUIRED` 强制路径已旁路。
- LLM/上下文/资源技术错误时暂停会话、写 `runtime_paused` 事件并等待用户；不回退本地规则规划器。token/resource 上限仅作可见资源约束，不自动叫醒或改结论。

### W5 验收与文档

- 新增 `scripts/ai_first_acceptance.py`（可机器复跑）与 `docs/acceptance/ai-first-contracts.json`（40 个 M 项映射到真实测试、门禁、负向对照与报告审计）；旧 `callsite-contracts.json` 中 10 个冲突契约标 `RETIRED` + `superseded_by: AI-FIRST-2026-12-15`，不再拿旧 20/20 冒充本轮合格。
- 新增 Python 行为/协议测试、后端消息/SSE/验证测试、前端 parser/渲染/恢复/对话测试；旧冲突测试逐条改写（见第 5 节）。

### W6 前端 SSE 真实修复

**实际根因（协议级复现，不是猜 CSS）**：

1. 旧 `frontend/src/utils/taskStream.js::parseSseFrames` 只用 `indexOf('\n\n')` 切帧；后端/代理常见 CRLF 帧分隔 `\r\n\r\n` 永远匹配不到，整段一直留在 `rest`，页面只能显示缺失占位横线。
2. 旧 `consume` 用 `TextDecoder.decode(value)` 未在流结束 `decode()` flush，且未处理尾部无空行帧；UTF-8 多字节被 TCP/chunk 截断或尾帧会丢。
3. 旧 `onEvent` 只保留 `seq/type/payload/createdAt` 并丢失额外字段；`TaskEventStream.vue`/`TaskDetailView.vue` 在缺 `to/from` 或时间时用 `—`、`— → done` 等横线占位，真实 thinking/tool_call/tool_result 字段没有被完整展示。
4. 后端 SSE 之前缺少立即 flush 的初始/周期心跳与强健 Last-Event-ID/since 合并换算；现已在 `TaskRuntimeController` 补齐 UTF-8 `text/event-stream;charset=UTF-8`、`Cache-Control: no-cache,no-transform`、`X-Accel-Buffering: no`、立即/周期心跳 flush、done flush、since/Last-Event-ID 不重不漏；`nginx*.conf` 的 `/api/` 关闭代理缓冲/缓存/请求缓冲/压缩。
5. **真实部署错位（用户截图时仍在发生）**：用户访问的 Docker 栈由 `D:\projects\AIAS-docker` 提供；当时 `aias-frontend` / `aias-backend` 还是 7 小时前旧镜像（页面没有“对话”标签），`aias-ai` 虽挂载新源码但进程未重启仍加载旧 Reasoner（数据库最新事件仍是 `decision_frame/tool_route/stagnation`）。已备份数据库到 `backups/aias-pre-ai-first-20261215-204744.sql`，重建 `aias/backend:9.0` 与 `aias/frontend:9.0` 镜像并重建 `aias-ai` 容器；后端 Flyway 41/42 已应用到真实库，`/app/services` 补挂载/补进 Dockerfile，确认容器内 worker 运行时为 `app.runtime.agent_session.AgentSession`（`RUNTIME_BUDGET_MODE=ask`）。
6. **“已连接但满屏横线”的真实 CSS 根因**：部署新前端后仍复现同样的横线。Playwright 实测每个 `.event-card` 的 bounding box 高度只有 **2px**，而子节点 `.event-card__head` 高 36px、`.event-summary` 高 100px；原因是 `.event-list` 是 `display:flex; flex-direction:column; max-height:720px; overflow-y:auto`，166 个卡片默认 `flex-shrink:1` 被全部压成 2px 边框，再由 `.event-card { overflow:hidden }` 把真实文本裁掉，视觉上就是整屏等距横线。DOM `innerText` 仍有全文，所以旧组件测试没抓住布局压缩。修复：`TaskEventStream.vue` 的 `.event-card` 和 `TaskConversation.vue` 的 `.message-card` 加 `flex: 0 0 auto`（禁止在滚动 flex 列中压缩），并新增 `tests/task-scroll-layout.test.js` 回归守卫；重新构建并重建 `aias-frontend` 容器。真实浏览器复验：170 个事件可见，首卡高度 172.17px，summary 高 100.38px，页面真实显示“#1 状态变化 state_changed 12/15 20:45 / 新状态: planning ...”和完整原始载荷，不再出现横线占位。

**修复与证据**：

- `taskStream.js` 支持 LF/CRLF/CR、半帧/多帧粘包、多行 data、心跳注释、UTF-8 流式 decoder + flush、尾帧 flush；cursor 为下一条期望 seq，重连带 `since=cursor` 与 `Last-Event-ID=cursor-1`，同 seq 去重，done 立即终止不重连，退避重试与轮询兜底。
- `taskState.js` 新增共享 `describeTaskEvent`：真实提取 message/text/thinking/delta/tool_name/tool_call_id/arguments/result/error/evidence ids/status；内容缺失明确显示 `暂无内容（字段缺失）`，时间缺失显示 `时间缺失`，不再用 `—` 伪装。
- `TaskEventStream.vue`、`TaskDetailView.vue` 最近活动、`TaskConversation.vue` 共用同一真实事件/消息数据；`TaskDetailView` 断线→轮询→onOpen 停轮询并恢复 SSE、`retry-limit` 继续轮询并重建流。
- 真实组件测试：`tests/task-event-render.test.js` 挂载真实 `TaskEventStream`，由真实 `createTaskEventStream` 消费本地 ReadableStream 的 CRLF/LF 中文/emoji/工具/证据/状态/done 协议 fixture；`task-stream-recovery.test.js` 挂载真实 `TaskDetailView` + 真实 stream 做断线/轮询/恢复；保留缺 payload/缺时间负向事件断言明确字段缺失。
- 真实栈 Playwright 验证脚本 `scripts/ai_first_live_verify.py`：登录真实 HTTPS 前端，打开任务 `78453fb2-4cdd-45b0-b457-b7eb70113d90`，检查标签含“对话”、170 个事件全部有内容、首卡/摘要真实高度、SSE 响应头 `text/event-stream;charset=UTF-8` / `no-cache, no-transform` 与心跳；另创建本地 smoke 任务 `2dd780dd-3263-4693-8e54-f582308fe7d0` 实测真实 DeepSeek API 的 `agent_turn_start`、`http_request` 工具报错回到 AI、AI 换工具重试、`say_to_user`、`turn_ended`；真实发送后续用户消息后同会话产生 turn 2、`agent_turn_start` 与 AI 回复（12 条消息、30+ 事件），真实对话页截图显示 assistant/tool_call/tool_result 中文文本与完整 payload。

## 2. 逐项 M 验收表（硬合同）

| ID | 结论 | 真实行为/证据 |
|---|---|---|
| M0.1 | PASS | `git log -1` 仍 `82f094d`；`git status --short` 显示原有两份边界文档改动仍保留；未 commit/push。门禁 `git-baseline`。
| M0.2 | PASS | 最终全量 `python -m pytest -q --tb=short` 输出见第 4 节与 `reports/ai-first/logs/full-pytest.log`；旧冲突测试改写原因见第 5 节；门禁 `full-pytest`。
| M0.3 | PASS | `scripts/ai_first_acceptance.py` 真实运行 `python-ai-first`、`python-protocol`、前端、后端、负向对照与审计；无 PENDING 当 PASS；门禁 `contract-audit`/`python-ai-first`/`python-protocol`。
| M0.4 | PASS | 负向对照 `drop_user_injection`、`hide_tool_error`、`verifier_vetoes` 均使对应节点非零失败（输出见第 4 节）；门禁 `negative-controls`。
| M0.5 | PASS | 本报告逐项列 40 个 M、命令输出、改动、旧控制面、测试改动与未验证项；门禁 `report-audit`。
| M0.6 | PASS | `source-audit`：四原则在 `SYSTEM_PROMPT` 原文；生产文件无 `AIAS_ACCEPTANCE_MUTATION`/`PYTEST_CURRENT_TEST` 分支；模型配置文件无 diff；fake 只在模型/本地 HTTP 边界。
| M1.1 | PASS | `test_default_worker_uses_only_agent_session`、`test_default_runtime_router_builds_ai_native_session_only`、`test_real_http_worker_session_...`、`test_runtime_worker_default_branch_is_single_ai_driver_on_demand`；worker trace 仅 AI 工具/文本。
| M1.2 | PASS | `test_native_multi_tool_error_retry_and_free_text_end_turn`：真实 `chat_with_tools` 调用形状、无 DecisionFrame/固定字段；`reasoning_content` 保留；无 `decision_frame`/`tool_route` 事件。
| M1.3 | PASS | 同节点一次调用两个工具、错误回传后重试换工具、最终文本结束；重复 `run_turn`/worker tick 不再调用模型；`test_runtime_worker_default_branch...`。
| M1.4 | PASS | `test_runtime_worker_default_branch...` 与协议 E2E：tick 只执行 AI 动作/等待新消息；禁止 `_engine_tick` 时仍通过；无 frontier/matrix/budget 自动 step。
| M1.5 | PASS | worker/runtime router 默认构造 AgentSession；旧 reasoner/router/matrix 模块仅保留显式历史兼容，不在默认入口；`source-audit` 检查无旧 import/DecisionFrame/ToolRouter/claim_next。
| M2.1 | PASS | `test_catalog_contains_every_kernel_and_dynamic_tool_without_filtering`：registry 全部 + fake custom + fake MCP + `skill_read` 均在 139 工具目录，native 定义数与参数名对齐；`tool_schema` 完整 schema 可读。
| M2.2 | PASS | 同节点直接调用旧 top-8 外 `hash_text`（及错误参数后重试）；`test_native_multi_tool...` 检查无 `disabled_tools`、`preserve_context=True`、tools 全量传入；`source-audit`。
| M2.3 | PASS | 同节点第一个工具返回 `unsupported algorithm`，下一模型请求收到完整 error 后调用正确 `sha256`；`hide_tool_error` 负向对照失败；`test_native_multi_tool...`。
| M2.4 | PASS | 真实 `invoke_tool` 执行 `hash_text`/`evidence_query`/`evidence_get` 等；协议 E2E 经真实 HTTP `TaskRuntimeClient` + kernel；`source-audit`。
| M2.5 | PASS | `test_real_http_facility_queries_and_ai_finding_not_vetoed`：critical/high confirmed 无 proof 成功保存 `ai_confirmed`；可选 refuted verifier 仅进 `optional_verifier`；后端 `TaskVerificationGateTest`/`TaskVerificationIntegrationTest`/`FindingPocGateTest` 全过。
| M2.6 | PASS | `agent_tools.py` 只构建目录/index，真实 `execute_tool` 经 kernel；`source-audit` 无 ToolRouter/能力门选工具；`test_catalog...`。
| M3.1 | PASS | 后端 `TaskMessageControllerTest`/`TaskMessageIntegrationTest` 验证表/API/事件；前端独立聊天窗 `task-conversation.test.js`/`task-detail.test.js`（不在页签内，和任务事件并排，工具轨迹/payload 不进聊天窗）与 build；协议 E2E 真实 HTTP SQLite 消息表；真实 Chromium 验证独立窗口与事件页同屏；`frontend-ai-first`。
| M3.2 | PASS | `test_real_http_worker_session_message_store_evidence_and_continue`：运行中真实 HTTP 发“现在证据是什么？”下一模型调用看到原文；`test_task_dialog_evidence...`；`drop_user_injection` 负向失败。
| M3.3 | PASS | `ask_user`/`say_to_user` 测试检查持久化 question/message + 工具调用/结果 + 用户回复继续同会话；`task-conversation.test.js` 发送/轮询/SSE 去重并断言聊天窗只保留直接对话、过滤执行轨迹/payload；protocol E2E say_to_user；真实 smoke 任务在独立聊天窗显示 AI 主动消息、用户后续提问与进度同步（3 条直接对话，0 张工具卡/0 个 payload 块）。
| M3.4 | PASS | `test_real_http_facility_queries...` 真实 HTTP 取 `EV-777` 原始 payload、task state、report draft、tool_schema；`test_full_tool_result...` >27k 原文入模型；图工具测试；无预裁剪摘要。
| M3.5 | PASS | 对话轮询/发送不调用 stop；聊天窗独立于事件页签并可一边看事件一边聊天；worker on-demand 不自动唤醒；协议 E2E 不停止任务直接 POST 消息并续跑；真实 smoke 任务轮询/后续用户消息进入同一 AI 会话 turn 2；后端消息 API 归属校验；门禁相关项全过。
| M4.1 | PASS | `test_graph_memory_and_asset_tools_are_optional_writers_not_schedulers`：真实 ExplorationGraph 写入 intent/hypothesis/edge 后 intent 仍 `queued`，无自动 claim；asset_upsert/query 真图数据；worker trace 无自动调度。
| M4.2 | PASS | 同节点 `attack_matrix_get` 仅返回 cards，调用前后 intent 状态不变；`source-audit` worker 默认不引用 matrix；无 matrix 事件。
| M4.3 | PASS | `test_full_tool_result_is_not_truncated_before_model_loop`；`test_compaction_only_near_window_preserves_raw_and_history_tool_recovers`：远窗口 `compactions==[]`，近窗口摘要含 index、`raw_messages` 原文完整、AI 调 `session_history_get` 找回 `ORIGINAL-EVIDENCE-ALPHA...END-MARKER`；`preserve_context=True`。
| M4.4 | PASS | 图测试自由新增分支假设、把节点改 `rejected` 并写 note、link lineage，不强制单一 hypothesis；`SYSTEM_PROMPT` 自由推理文本；无固定 hypothesis 字段。
| M4.5 | PASS | 后端 `resolveGate` 状态不变、`ai_verdict`/可选 `verification_verdict` 分离；`test_real_http_facility...` refuted verifier 无法降级；`test_verifier_coverage...` 改写；后端 `TaskVerificationGateTest`/`TaskVerificationIntegrationTest`/`FindingPocGateTest`/`TaskTreeFindingContractIntegrationTest` 全过；`verifier_vetoes` 负向对照失败。
| M4.6 | PASS | `test_api_error_pauses_and_does_not_fallback_to_local_planner`：401 暂停、真实错误进 `runtime_paused`、无 decision_frame/tool_call、不自动重试；`source-audit` 默认无旧 planner 回退。
| M4.7 | PASS | `test_resource_limit_pauses_when_reached_without_changing_ai_output`：token 限额到点暂停等待用户，不自动续命，不改 AI 输出；无连续预算模式默认（`budget_mode` 默认 ask，仅 legacy explicit）。
| M5.1 | PASS | `contract-audit`：验收文档 40 个 M 与 JSON 一一对应；新增真实行为/协议/前端/后端测试节点；旧 callsite 10 条冲突标 RETIRED/superseded_by；新门禁 `python-ai-first`/`python-protocol`/`negative-controls` 真实运行。
| M5.2 | PASS | 本报告存在并覆盖 40 项、命令、输出、改动文件、旧控制面、测试增删改、未验证项；`report-audit` 检查。
| M5.3 | PASS | 最终全量 pytest 4190 passed/39 skipped/0 failed（日志 `reports/ai-first/logs/full-pytest.log`）、前端 `npm test` 27 files/122 tests、`npm run build` 通过、后端 `mvn -q -DskipTests compile` 与目标 67 tests/全量 347 tests 通过；门禁 `full-pytest`/`frontend-tests-all`/`frontend-build`/`backend-compile`/`backend-ai-first`。
| M5.4 | PASS | `git log` 仍 82f094d、模型/provider 配置无 diff、验收文档无改动、未 commit/push；`source-audit`/`git-baseline`/`report-audit`。
| M6.1 | PASS | 根因见第 1 节 W6：协议层 CRLF/尾部 flush/字段丢失，部署层旧容器/旧进程，页面层 `.event-list` flex 列把 166 个卡片压成 2px 边框再由 overflow 裁剪文本；`task-stream-parser.test.js` 保留旧 parser 负向对照，`task-event-render.test.js`、`task-stream-recovery.test.js`、`task-scroll-layout.test.js`、`frontend-build` 通过，真实 Docker+Chromium 页面首卡高 172.17px、170 个事件全文可见、独立聊天窗与事件同屏（截图归档 `reports/ai-first/live-original/`、`live-smoke/`）。
| M6.2 | PASS | 前端 parser 测试覆盖 id/event/多行 data/心跳/payload 两形态/createdAt/done/since/Last-Event-ID；后端 `TaskRuntimeSseTest` 验证 UTF-8 头/头语义/心跳/done/多行转义；`frontend-ai-first`+`backend-ai-first`。
| M6.3 | PASS | `task-stream-parser.test.js` 12 节点覆盖 LF/CRLF/CR、半帧跨多 chunk、多帧同 chunk、多行 data、注释心跳、中文/emoji 多字节逐片切断、末帧 flush（无尾空行）。
| M6.4 | PASS | 后端 SSE 头/立即与周期 heartbeat/flush/done 测试；前端 `task-stream-recovery.test.js` 断线两次→轮询拿到中文→恢复 SSE 带 since=2/Last-Event-ID=1→onOpen 停轮询→done 不重连；nginx /api 关闭缓冲/缓存/压缩；`frontend-build`。
| M6.5 | PASS | `task-event-render.test.js`、`task-conversation.test.js`、`task-detail.test.js`、`task-state.test.js`、`task-flow.test.js`、`task-scroll-layout.test.js` 断言真实内容/类型/时间/引用/工具/长 JSON；缺字段明确 `暂无内容（字段缺失）`/`时间缺失`；任务事件显示推理/工具轨迹，独立聊天窗只显示直接对话；真实 Chromium 截图确认事件卡 172.17px 高、摘要可见、独立聊天窗并排显示。
| M6.6 | PASS | 真实 `createTaskEventStream` 消费本地协议 fixture 并喂真实组件（非 mock 整段）；保留缺字段负向事件；`task-stream-recovery.test.js` 对照无重无漏；全部前端节点见 `npm test` 输出。
| M6.7 | PASS | `npm test -- --reporter=dot` 27 passed files/122 passed tests；`npm run build` 通过；后端 `mvn -q -DskipTests compile` 与目标 67 tests/全量 347 tests 通过；`frontend-tests-all`/`frontend-build`/`backend-compile`/`backend-ai-first`。

## 3. 改动文件清单

### Python 生产（AI-first 主改造）

- 新增：`ai-platform/app/runtime/agent_session.py`、`agent_tools.py`、`agent_builtin_tools.py`
- 修改：`ai-platform/app/runtime/worker.py`（默认唯一 AgentSession 分支、旧 planner 仅显式注入历史兼容）、`client.py`（消息/报告接口 + transport context）、`tool_sources.py`（skill_read 始终进入目录）、`app/llm.py`（preserve_context + reasoning_content）
- 修改：`ai-platform/app/agent/executor.py`（finding_create 旁路、evidence_get 真实任务证据、设施工具规格）、`manifest.py`、`tool_schemas.py`、`tools.py`（统一 schema/名称）、`app/routers/runtime.py`（默认 step 改走 AgentSession）

### 后端 Java / 迁移

- 新增：`TaskMessageService.java`、`TaskMessageController.java`、`InternalTaskMessageController.java`、`TaskMessageView.java`、`TaskMessagePostRequest.java`
- 新增：`backend/src/main/resources/db/migration/V41__ai_first_task_messages.sql`、`V42__finding_ai_verdict.sql`、根镜像 `migration/V24__ai_first_task_messages.sql`
- 修改：`TaskRuntimeController.java`（SSE 头/心跳/flush/游标）、`TaskVerificationService.java`、`TaskTreeService.java`、`TaskFindingRecord.java`、`InternalTaskTreeController.java`
- 新增测试：`TaskMessageControllerTest.java`、`TaskRuntimeSseTest.java`、`TaskMessageIntegrationTest.java`
- 修改测试：`FindingPocGateTest.java`、`TaskTreeFindingContractIntegrationTest.java`、`TaskVerificationGateTest.java`、`TaskVerificationIntegrationTest.java`、`FlywayFreshDatabaseTest.java`、`AiastestCleanup.java`

### 前端 / SSE / 对话

- 新增：`frontend/src/components/TaskConversation.vue`
- 修改：`frontend/src/utils/taskStream.js`、`taskState.js`、`frontend/src/components/TaskEventStream.vue`、`frontend/src/views/TaskDetailView.vue`、`frontend/src/api/tasks.js`、`frontend/nginx.conf`、`nginx.local.conf`
- 新增测试：`frontend/tests/task-stream-parser.test.js`、`task-event-render.test.js`、`task-stream-recovery.test.js`、`task-conversation.test.js`、`task-scroll-layout.test.js`
- 修改测试：`task-detail.test.js`、`task-state.test.js`、`authz-hint.test.js`（仅补新 API mock 导出，不删旧断言）

### Python 测试 / 验收资料

- 新增：`ai-platform/tests/test_ai_first_agent_session.py`、`test_ai_first_protocol_e2e.py`
- 修改：`ai-platform/tests/conftest.py`（隔离会话 SQLite）、`test_acceptance_callsite_gate.py`、`test_callsite_repairs.py`、`test_p1_finding_tree.py`、`test_verifier_coverage.py`、`test_verifier_runtime.py`、`test_verifier_runtime_e2e.py`
- 新增：`scripts/ai_first_acceptance.py`、`scripts/ai_first_live_verify.py`、`docs/acceptance/ai-first-contracts.json`、本报告
- 修改：`docs/acceptance/callsite-contracts.json`（10 条旧控制/门禁契约标 RETIRED + superseded_by）
- 部署修正：`ai-platform/Dockerfile` 增 `COPY services ./services`；`D:\projects\AIAS-docker\docker-compose.yml` 挂载 `/app/services`、移除 `ai-platform -> sandbox-runner` 循环依赖、预算默认 ask；`.env` `RUNTIME_BUDGET_MODE=ask`；`nginx/nginx.conf` `/api/` 加 `proxy_request_buffering off`/`Accept-Encoding ""`/`gzip off`。真实库已备份到 `backups/aias-pre-ai-first-20261215-204744.sql`，重建并上线 `aias/backend:9.0`、`aias/frontend:9.0`、`aias-ai`，Flyway V41/V42 已应用。真实页面/证据归档：`reports/ai-first/live-original/live-task-events.png`、`live-task-conversation.png`、`live-verify.json`；smoke 任务对话/事件归档：`reports/ai-first/live-smoke/live-task-conversation.png`、`live-task-events.png`、`live-verify.json`。
- 未改：`docs/acceptance/AI-FIRST-2026-12-15.md`、`docs/PROMPT-AI-FIRST-2026-12-15.md`（按合同原样保留）；未改模型 API/provider 配置。

## 4. 精确命令、退出码与关键输出

在 `D:\projects\AIAS\ai-platform`：

```text
python -m pytest tests/test_ai_first_agent_session.py tests/test_ai_first_protocol_e2e.py -q --tb=short
15 passed in 5.08s
```

负向对照（门禁 `negative-controls` 自动执行，三个都预期非零；见 `reports/ai-first/ai-first-gate.json` 的 `suites.negative-controls.controls`）：

```text
AIAS_ACCEPTANCE_MUTATION=drop_user_injection
  tests/test_ai_first_agent_session.py::test_native_multi_tool_error_retry_and_free_text_end_turn -> exit 1（未读用户消息未入会话，对应断言失败）
AIAS_ACCEPTANCE_MUTATION=hide_tool_error
  tests/test_ai_first_agent_session.py::test_native_multi_tool_error_retry_and_free_text_end_turn -> exit 1（错误被伪装成 {"ok": true}，断言失败）
AIAS_ACCEPTANCE_MUTATION=verifier_vetoes
  tests/test_ai_first_protocol_e2e.py::test_real_http_facility_queries_and_ai_finding_not_vetoed -> exit 1（confirmed 被降为 candidate，断言失败）
```

在 `D:\projects\AIAS\frontend`：

```text
npm test -- --reporter=dot
Test Files  27 passed (27)
Tests       122 passed (122)
Duration    5.34s

npm run build
✓ 1740 modules transformed.
✓ built in 1.12s
(仅既有 chunk 体积警告，exit 0)
```

在 `D:\projects\AIAS\backend`（backend-ai 实测，日志保留于 backend/target/）：

```text
mvn -q -DskipTests compile
exit 0

$env:MYSQL_TEST_DATABASE='aias_test_ai_first_backend_final1'
mvn "-Dtest=TaskMessageIntegrationTest,TaskMessageControllerTest,TaskRuntimeSseTest,TaskVerificationGateTest,TaskVerificationIntegrationTest,FindingPocGateTest,TaskTreeFindingContractIntegrationTest,TaskTreeServiceIntegrationTest,TaskTreeContractIntegrationTest,TaskRuntimeP2ContractIntegrationTest,TaskApiContractTest,AiastestCleanupTest,FlywayFreshDatabaseTest,TaskRuntimeServiceIntegrationTest,TaskPocServiceTest" test
Tests run: 67, Failures: 0, Errors: 0, Skipped: 0; BUILD SUCCESS

$env:MYSQL_TEST_DATABASE='aias_test_ai_first_backend_full1'
mvn test
FULL_TEST_EXIT=0
Tests run: 347, Failures: 0, Errors: 0, Skipped: 0; BUILD SUCCESS
```

最终 AI-first 机器门禁（报告落盘后最终复跑，结果见下一节；完整 stdout 在 `reports/ai-first/logs/`）：

```text
cd D:\projects\AIAS
python scripts\ai_first_acceptance.py
EXIT 0（overall=PASS，summary.passed=40/40，generated_at=2026-12-15T21:21:56+08:00）
AI-FIRST GATE: PASS 40/40 -> D:\projects\AIAS\reports\ai-first\ai-first-gate.json
```

最终全量 pytest 输出摘要（最终门禁 `full-pytest` 复跑；完整日志 `reports/ai-first/logs/full-pytest.log`）：

```text
python -m pytest -q --tb=short
4190 passed, 39 skipped, 360 warnings in 326.02s (0:05:26)
（0 failed；完整日志 reports/ai-first/logs/full-pytest.log）
```

最终门禁各子套件全部 exit 0：`git-baseline`、`source-audit`、`contract-audit`、`report-audit`、`negative-controls`（3/3 负向对照按预期失败 -> 门禁 PASS）、`python-ai-first`（13 passed）、`python-protocol`（2 passed）、`full-pytest`（4190 passed/0 failed）、`frontend-ai-first`（8 files/41 tests）、`frontend-tests-all`（27 files/122 tests）、`frontend-build`（exit 0）、`backend-compile`（exit 0）、`backend-ai-first`（Tests run: 67, Failures: 0, Errors: 0, Skipped: 0; BUILD SUCCESS）。

## 5. 旧控制面处置与旧测试逐条说明

### 旧控制面退出默认路径

- `RuntimeWorker()` 默认直接构造 `AgentSession`；`_process_task` 在默认分支立即 `return await self._process_agent_session(...)`，不会进入旧 `_load_state/_budget_exhausted/_intent_plan/_matrix_cells_in_plan/runtime.step`，也不调用 `_engine_tick`（仅显式注入旧 runtime 的历史测试单测保留该分支）。
- `app/routers/runtime.py` 的 `_runtime()` 默认返回 `AgentSession`；`/tasks/{id}/step` 调用 `run_turn()`。
- 旧 `reasoner.py`、`tool_router.py`、`service.py`、`matrix_runtime.py`、`fanout.py` 等保留为历史/显式注入测试代码，不再被默认 worker/runtime API 构造或推进；没有并行第二驱动器。
- 旧 `callsite-contracts.json` 中与合同冲突的 10 个契约（goals-in-reasoner、userintent-propagation、task-assets-in-context、runtime-asset-view、exploration-provenance、verifier、matrix、verifier-evidence-producers、verifier-server-proof-main-path、core-tools-runtime-owned）标为 `RETIRED` 并记录 `superseded_by: AI-FIRST-2026-12-15`、原因；`custom-mcp-skill-tool-plane` 改写为统一目录/执行语义。
- Verifier/EvidenceProof：默认 finding 路径不再自动调用 Verifier、不再以 proof 为前提；`TaskVerificationService.resolveGate`、`TaskTreeService` 不再产生 `VERIFICATION_REQUIRED`/`POC_REQUIRED`/confirmed 降级；旧 `verifier`/`verification_gate` 仅在显式可选 `run_verifier=true` 时产生旁路记录，且返回值单独放 `optional_verifier`，不改 `status`。

### 被改写/退役的旧测试及它防的是哪条错误约束

Python：

1. `tests/test_acceptance_callsite_gate.py::test_real_registry_schema_and_required_contracts`：旧断言要求旧 Reasoner 目标注入、旧 worker/service 自动 intent、旧矩阵/Verifier 仍为 `R1` 生产主路径；防的是“旧控制面继续主导/旧 20/20 继续算合格”的错误约束。现断言相关冲突契约 `RETIRED` + `superseded_by`，保留仍正确的 `custom-mcp-skill-tool-plane`/`asset-unification`/reference-only/API-only 契约断言。
2. `tests/test_callsite_repairs.py::test_skill_read_is_a_visible_read_only_tool_with_usage`：旧断言在 skill 全部隐藏后要求 `skill_read` 从工具面消失、再调用返回 unknown tool；防的是“工具会因可见性/资格门被隐藏”的错误约束。现按 AI-first：工具仍可见，调用返回真实 `skill_hidden` 工具错误由 AI 处理。
3. `tests/test_p1_finding_tree.py::test_finding_create_posts_to_task_finding_endpoint`：旧注释/断言要求高风险无 proof 的 `confirmed` 被降为 `candidate`/`critic_only`；防的是 Verifier 降级门禁。现断言未显式 status 时默认 `candidate`（无本地 proof 降级），AI 显式 status 的行为由新测试保证。
4. `tests/test_p1_finding_tree.py::test_finding_create_business_error_code_is_surfaced`：旧断言禁止返回体出现 `ok` 键；防的只是旧错误形状。现允许结构化 `ok: false` 同时保留 `error` 与后端业务码 `40002`，不削弱错误透传。
5. `tests/test_verifier_coverage.py::test_flipping_target_response_downgrades_confirmed_to_candidate`：旧断言要求目标翻转后 Verifier refuted 必须把 AI confirmed 降为 candidate；防的是“Verifier 可否决 AI”的错误约束。现改名 `...records_refutation_but_does_not_downgrade_ai_confirmed`，显式 `run_verifier=true` 证明重放识别 refuted 并保存为旁路记录，但 finding 仍 confirmed/ai_confirmed。
6. `tests/test_verifier_runtime.py` 7 个旧 runtime 测试（`test_structured_confirmed_is_verified_persisted_and_sent_confirmed`、`test_replay_mismatch_downgrades_to_candidate`、`test_observer_error_blocks_and_downgrades`、`test_non_read_only_tool_is_blocked_without_observation`、`test_missing_server_proof_with_verify_true_fails_closed`、`test_unknown_proof_id_fails_closed`、`test_high_confirmed_without_proof_is_downgraded_critic_only`、`test_low_risk_unstructured_confirmed_is_labeled_critic_only`）：旧断言防的是自动 proof 绑定、Verifier fail-closed 降级、无 proof 必须拒绝/critic_only；已按 AI-first 改写为 7 个 sidecar 测试（可选 `run_verifier=true` 正常确认只标旁路 + independent；refuted/blocked/non-readonly/unknown proof 只写旁路、status 仍 confirmed；无 proof/高/低危 AI confirmed 均 `ai_confirmed` 保存）。保留下方 `build_verification_request` 预算校验和 `VerificationStore` 原子性单测。
7. `tests/test_verifier_runtime_e2e.py::test_tool_result_proof_is_bound_to_evidence_and_finding_confirms_automatically`：旧测试期望 evidence proof 自动触发 Verifier 并把 finding 标 `independent_verified`；已改名 `test_ai_confirmed_finding_is_not_changed_by_optional_verifier`，断言无自动 Verifier/verification 请求、finding confirmed + `ai_confirmed`，保留真实工具执行与 HTTP mock 边界。
8. `tests/test_runtime_p4.py::test_all_97_tools_have_input_schemas` 与 `tests/test_tool_contracts_97.py::...`：未删改文件；通过把新增 14 个设施工具纳入 `tool_schemas.schema_map()` 使其真实覆盖全部 139 个注册工具（并非弱化，数量检查改为集合一致 + 最小合法 fixture）。

后端（backend-ai 已逐条记录，未删除/跳过）：

- `FindingPocGateTest.java`：旧断言无 PoC/PoC verified=0/跨任务 PoC 均 `POC_REQUIRED` 409、finding 不落库；防的是 PoC 作为 confirmed 硬门禁。现断言 AI confirmed 真实入库 `ai_confirmed/ai_verdict=confirmed`，保留 verified PoC 正常落库与 candidate 不需 PoC。
- `TaskTreeFindingContractIntegrationTest.java`：旧 `confirmedWithoutEvidenceIsRejected` 断言无 evidence confirmed 抛错；防证据数量/证据门禁否决 AI。改为 `confirmedWithoutEvidenceIsAcceptedAsAiConfirmed`，保留跨任务 evidence 拒绝和合并证据断言。
- `TaskVerificationGateTest.java`：旧断言 high/critical confirmed 无 proof 降 `candidate/critic_only`、verifyEndpoint 409 `VERIFICATION_REQUIRED`、伪造/非只读记录降级；防的是 V40 强制证明门禁。改为断言状态保持 AI requestedStatus、`ai_confirmed`/有效独立记录 `independent_verified`、`ai_verdict` 与 `verdict` 分离，新增状态不被改写测试，保留真实伪造/非只读记录不得标 independent 的数据完整性。
- `TaskVerificationIntegrationTest.java`：旧 high confirmed 无独立验证断言 candidate/critic_only；改为 confirmed + `ai_confirmed` + `ai_verdict=confirmed`，新增 refuted Verifier 不降级且 `verification_verdict=refuted`，保留有效独立验证仍 `independent_verified` 与 V42 列真实 DB 断言。
- `FlywayFreshDatabaseTest.java`、`AiastestCleanup.java`：仅增量要求/清理新表 `task_message` 与 `task_finding_verification` 新列，无弱化旧迁移断言。

前端：

- `task-detail.test.js`：从“点击对话 tab”改为断言任务详情无对话 tab、独立聊天窗默认与任务事件同屏、切到事件页签聊天窗仍打开、可关闭/重开，并验证工具调用/结果不出现在聊天窗；`task-conversation.test.js`：按用户明确要求“不要把所有对话和任务推理扔一块”，把旧断言“工具调用/结果与 payload 也在对话里显示”改为只显示直接人机对话，明确断言 tool_call/tool_result/assistant_text/原始 payload 被过滤留在任务事件；发送/轮询/SSE 合并去重/分页/错误态断言保留；`task-scroll-layout.test.js` 新增，防纵向 flex 滚动列表压缩卡片导致横线。`task-state.test.js` 新增共享事件提取/缺失态断言，原断言保留；`authz-hint.test.js` 仅补两个新 API mock 导出；`task-stream-parser.test.js` 保留旧 CRLF parser/横线 fallback 的负向对照并新增新语义测试；`task-event-render.test.js` 保留真实缺字段事件负向断言。

## 6. 新增测试节点清单

- Python 行为：`tests/test_ai_first_agent_session.py`（13 节点：default worker、default runtime router、production no-test-env、统一目录、原生多工具/错误/文本结束、运行中对话/证据/ask_user、完整原始工具结果、远/近窗口压缩+历史回读、图/资产/矩阵可选、API 错误暂停无回退、worker on-demand 单驱动、资源限额暂停、planning→running 首次接管）。
- Python 协议：`tests/test_ai_first_protocol_e2e.py`（2 节点：真实 HTTP TaskRuntimeClient + 持久 SQLite 消息/证据 + 真实 worker/session/evidence_query/say_to_user + 用户续聊；真实 HTTP task_state/evidence_get/report_draft/tool_schema + finding_create 无 proof confirmed + optional refuted verifier 旁路）。
- 后端：`TaskMessageControllerTest`、`TaskRuntimeSseTest`、`TaskMessageIntegrationTest`（另适配既有 4 个验证/PoC/Flyway 测试类）。
- 前端：`task-stream-parser.test.js`（12）、`task-event-render.test.js`（1）、`task-stream-recovery.test.js`（1）、`task-conversation.test.js`（5）、`task-scroll-layout.test.js`（2，防纵向 flex 滚动列表压缩卡片导致横线），以及 `task-detail.test.js`/`task-state.test.js` 新增断言；全量 27 files / 122 tests。
- 负向对照门禁：`drop_user_injection`、`hide_tool_error`、`verifier_vetoes`（测试文件读取 `AIAS_ACCEPTANCE_MUTATION` 仅在测试代码内，生产代码不含该分支；门禁逐条期望非零失败）。

## 7. 未验证项与环境说明

- 自动化门禁的模型边界使用确定性 ScriptedLLM（合同允许）；另已在真实 Docker 栈用真实管理员会话创建并运行本地 smoke 任务 `2dd780dd-3263-4693-8e54-f582308fe7d0`，实际模型返回并执行 `http_request` 等工具、工具错误回 AI 后自动换工具重试、调用 `say_to_user` 发回中文回复并结束本轮；再通过真实任务消息 API 发后续用户消息，同一会话进入 turn 2 并由 AI 回复，之后已正常停止该 smoke 任务。模型 API/provider 配置未改；未对真实模型输出质量做抽样评估。
- 已启动完整 Docker/MySQL+Spring+nginx+真实 Chromium（headless）栈验证真实任务详情页与对话：`nginx -t` 在 `aias-frontend` 容器内成功；Playwright 打开真实 HTTPS 页面，检查 170 个事件真实渲染、卡片高 172.17px、摘要高 100.38px、无横线占位、SSE 响应头 `text/event-stream;charset=UTF-8` 与 `no-cache, no-transform`、首行心跳；真实截图已归档到 `reports/ai-first/live-original/` 与 `live-smoke/`。未覆盖其他浏览器/移动端像素级兼容。
- 后端测试需要 MySQL；共享库 `aias_test` 存在本轮之前已有的 Flyway V1 checksum mismatch，测试改用隔离新库 `MYSQL_TEST_DATABASE=aias_test_ai_first_backend_full1/...`，完整迁移/业务测试通过，不是功能失败或跳过。
- 真实进程崩溃/操作系统级资源耗尽只做了确定性技术错误/资源限额暂停路径；未做真实 OS OOM/断电注入。
- 未 commit/push（用户未要求）；未修改验收合同、不删/不跳过仍正确的数据/安全测试。

## 8. 机器门禁最终结果

运行命令：`python scripts\ai_first_acceptance.py`；机器 JSON：`reports/ai-first/ai-first-gate.json`；各子套件完整日志：`reports/ai-first/logs/*.log`。

最终门禁摘要：**overall=PASS，40/40 M 项 PASS，0 FAIL，无跳过的门禁套件；全量 pytest 4190 passed / 39 skipped / 0 failed；前端 27 files / 122 tests 与 production build 通过；后端 Maven compile 与目标 67 tests、全量 347 tests 通过；三个负向对照均按预期使对应测试失败。**

最终门禁 JSON 关键字段：

```json
{
  "contract": "AI-FIRST-2026-12-15",
  "generated_at": "2026-12-15T21:21:56+08:00",
  "overall": "PASS",
  "summary": {"total": 40, "passed": 40, "failed": 0}
}
```

## 9. 追加修复：授权信息前端入口（2026-12-16）

用户反馈 AI 在 `*.aliyun.com` 任务里要求补 `authorizationRef` / `engagementId` / 授权范围白名单 / 时间窗，但前端根本找不到填写位置。核对结果：后端 `TaskCreateRequest` 与 `TaskView` 原本已有 `authorizationRef`、`engagementId`、`scope` 字段，但 `TasksView.vue` 的“登记任务”弹窗与 `AiScanView.vue` 建任务表单没有暴露这些输入，只传了 `target/hint/mode/readOnly` 和可选 `allow_hosts`；已有任务也没有补填入口。

本次补齐：

- 新增共享组件 `frontend/src/components/TaskAuthorizationFields.vue` 与工具 `frontend/src/utils/taskAuthorization.js`，在建任务表单中显式提供：授权凭证引用 `authorizationRef`（必填）、授权工单 ID `engagementId`（正整数或留空）、允许目标白名单 `scope.allow_hosts`（必填，逗号/换行分隔，可显式写 `*.example.com`）、排除主机/路径 `scope.exclude_hosts`、授权方、授权方联系人、授权/项目规则链接、授权时间窗开始/结束、授权范围/项目规则补充说明。表单提交前校验授权凭证与白名单，阻止继续创建空授权任务。
- 同步接入 `TasksView.vue`“登记任务”与 `AiScanView.vue` 新建扫描/人工登录表单；创建 payload 直接发送 `authorizationRef`、`engagementId`、`scope`，后端原样落库由同一个 `TaskView` 带给 AgentSession 初始任务简报，因此 AI 后续能直接读到真实授权字段，不再只能看到一句 `user_intent`。
- 任务详情页右侧新增“授权信息”只读摘要（授权凭证、授权工单、授权方、白名单、排除项、联系人、时间窗、规则链接、补充规则）与“补充/修改”按钮；对已有任务（包括当前 `*.aliyun.com` 任务）可打开同款表单补填，调用新增后端 `PUT /api/v1/tasks/{taskId}/authorization`（归属校验，合并写 `task_scope`/`engagementId`，追加 `authorization_updated` 事件，保留原 `user_intent`）保存；默认勾选“保存后通知当前 AI 会话继续”，通过任务消息通道发送一条用户消息唤醒同一 AgentSession。
- 后端新增 `TaskAuthorizationUpdateRequest`、`TaskRuntimeService.updateAuthorization`、`TaskRuntimeController.updateTaskAuthorization` 与 `TaskRuntimeServiceImpl.updateAuthorization`；新增集成测试 `TaskRuntimeServiceIntegrationTest#supplementAuthorizationPersistsExplicitScopeAndNotifiesTrace` 验证 scope 合并、`user_intent` 保留、事件落库与空凭证拒绝。
- 前端新增 `tests/task-authorization-form.test.js`（字段规范化、建任务提交 payload、缺凭证/白名单阻断）并扩展 `task-detail.test.js`（已有任务授权摘要、补充表单保存并通知 AI 对话）；`npm test` 全量 **28 files / 126 tests passed**，`npm run build` 通过。后端 Maven compile 通过，授权集成测试通过。
- 真实 Docker 栈复验：`scripts/ai_first_live_auth_verify.py` 用真实 HTTPS `https://localhost` + 管理员会话 + Chromium，打开“登记任务”看到 11 个授权输入字段；打开 `caf9e2c0-1efe-4186-8beb-1c176cd1661c`（`*.aliyun.com`）任务详情看到“授权信息/未填写/补充修改”与完整弹窗；在一次性 smoke 任务通过真实 UI 保存 `LOCAL-SMOKE-AUTH-UI-002`，PUT 返回 200 并回显新授权凭证/白名单/授权方/补充规则。截图与 JSON 归档于 `reports/ai-first/live-auth/`（`authorization-create-dialog.png`、`authorization-existing-task-dialog.png`、`authorization-saved-smoke-task.png`、`live-auth-verify.json`）。
- 用户当前 `*.aliyun.com` 任务的真实授权材料需由用户自己填写，未伪造/代填任何授权凭证；已部署新版前后端容器，用户刷新页面即可在任务详情“授权信息 → 补充/修改”填写并保存。
