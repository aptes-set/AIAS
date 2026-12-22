# AIAS 当前代码全量审计（只读）

- 审计时间：2026-12-17
- 审计对象：`D:\projects\AIAS` 当前工作树
- Git 基线：`ce5dd54`，`main` 比 `origin/main` 超前 3 个提交，工作树干净
- 规模：`git ls-files` 6256 个跟踪文件；约 1262 个 Python、450 个 Java、32 个 Vue、51 个 JS/TS（不含 node_modules/构建产物）
- 方法：静态源码逐段追踪 + 现有门禁/报告/运行产物核对 + 当前容器身份与环境变量只读检查；7 路并行审计后再抽样复核
- 限制：没有启动任何扫描/业务任务，没有调用运行中的业务 API，没有改代码，没有重跑会写数据库的测试；以下行号均以 `ce5dd54` 工作树为准

## 0. 总结论

AIAS 现在不是“模型不会扫”，而是三条主链断开：

1. **新主循环没有任务级出网上下文**：任务目标只在提示词里，不在运行时策略里；私网目标必被拒，沙箱默认离线，代理还有独立权限故障。
2. **换了大脑，没换账本和界面**：默认大脑是单个 `AgentSession`；树/决策/攻击链仍主要读旧 `TaskTreeService` 与旧 frontier，初始数据是写死的模板假设；新工具结果多数不进入 `task_evidence`。
3. **没有真正并行子 agent**：默认路径只有单会话顺序工具循环；旧 fanout/矩阵/verifier 被默认分支绕开，但代码仍被加载、路由仍暴露、文档仍按旧口径宣传。

门禁全绿没有抓住这些问题，因为测试夹具全局打开 `ALLOW_INTERNAL_TARGETS=1`、关闭内核策略并把沙箱后端改成 process；真实 smoke 在出网全被拦、AI 自述“未能完成”的情况下仍写入硬编码 `ok:true`。

## 1. 出网与沙箱

### 1.1 根因：AgentSession 从不登记任务目标

- `app/security/egress.py:39-40` 的任务允许集合是默认空的 `ContextVar`。
- 旧路径只在 `app/runtime/service.py:993` 使用 `with task_targets(_egress_targets(task))`；来源是 `task.target` 与 `scope.allowed_targets/targets/allowed_hosts`（`service.py:422-436`）。
- 新默认路径 `runtime/worker.py:296-302` 构造 `AgentSession`；`worker.py:1416-1430` 只设 `task_context/use_user_creds`，不设 `task_targets`。
- `runtime/agent_session.py:474-489` 只把 task 写进初始提示词；`:872-875` 直接 `execute_tool`，从未 `set_task_targets`。
- `agent_tools.py` / `kernel/invoke.py` 执行工具时不补这个上下文。
- 结果：`egress.py:165-205` 把 172.23.202.254 视为未登记私网并抛 `EgressBlocked`（`:186-192`），`invoke.py:118-122` 再包成 `PermissionError`。

受影响的不止 `http_request`：`raw_http`、`port_scan`、TLS、GraphQL、JWT/越权比较、Web/云/构造/逻辑/协议探针等直接检查 egress 的工具都被拦。`dns_lookup` 直接解析不受检查；`browser_capture` 的 Playwright 路径无检查；engine-tools 的 nuclei/sqlmap/nikto/protocol_probe 经独立 sidecar，属于另一条不受同一策略控制的路径。

### 1.2 沙箱是第二个、独立的故障

- `sandbox/client.py:27-32` 默认 `process`；`:226-231` 明确拒绝 `network=true`，只有 runner 后端能联网。
- `executor.py:171-198` 的 `execute_code` 用 `current_task_hosts()` 决定默认 network 与 allow_hosts；新链里集合为空，所以默认离线，走 bwrap `--unshare-net`。
- 即使显式 `network=true`，也已记录真实失败：`reports/ai-first/live-smoke/live-verify.json` 中 `execute_code(network=true)` 返回 `egress proxy spawn failed: PermissionError: [Errno 1] Operation not permitted`。这是代理进程启动/降权路径的独立故障，和 ContextVar 为空不是一回事；仅靠“设置 ALLOW_INTERNAL_TARGETS=1”修不好。
- `SANDBOX_EGRESS_ENABLED=0` 不是放开：`sandbox/manager.py:879-882` 对 `network=true` 直接返回“已被禁用”。runner 的真实出口由 `setup_egress:373-413` 的 iptables 只放行代理 uid/端口；`manager.py:489-494` 要求 allowlist 非空；`egress_proxy.py:35-50,114-116,168-169` 还会再拒一次非白名单 host。
- 只有 `sandbox_http` 在 `manager.py:583-590` 会把 URL host 自动加白，但仍需 runner，仍受代理链约束。

### 1.3 被测试环境掩盖

- `ai-platform/tests/conftest.py:12` 全局 `ALLOW_INTERNAL_TARGETS=1`；`:16` 强制 `SANDBOX_BACKEND=process`；`:19-24` 关闭 kernel egress/scope/approval/budget。
- 旧测试 `test_runtime_p1_egress.py` 用 FakeExecutor 只证明旧 `service` 包装正确；AgentSession 的测试用 ScriptedLLM/假后端。
- Docker 验收脚本常带 `-e ALLOW_INTERNAL_TARGETS=1`；真实默认容器没有该变量。`ai_first_live_verify.py:175-176` 把结果字典的 `ok` 硬编码为 `True`，只断言 UI/心跳/消息布局，没有断言请求成功或证据落库。
- 现有 smoke 事件明确记录 `http_request`、`sandbox_http`、`raw_http` 三次 `egress.blocked`，最终 AI 回复“本轮只读检查未能完成”。这份失败被当成通过证据使用。

### 1.4 “取消白名单、不拒绝”的完整改动面

要按用户要求彻底取消出网白名单，只改 `ALLOW_INTERNAL_TARGETS` 不够，需覆盖：

1. `security/egress.py:165-205 check_egress`：对非空合法 host 直接放行；`check_url:208-215` 只保留 URL scheme 基本解析。metadata 是独立黑名单（`:172-173,:187-188,:202-203`），若要求完全不拒绝需一并处理。
2. `kernel/policy.py:559-624 EgressPolicy.check` 及其在策略链中的挂接：可直接返回 allow 或从 `build_policy_chain` 移除；仅改环境变量不够，因为 handler 仍直接调用 egress。
3. `sandbox/manager.py`：`setup_egress:373-423` 不再装 iptables；`exec:879-892` 对 network=true 不再要求 proxy/allowlist/egress_enabled，不再注入只允许代理的 env；`_ensure_proxy:489-494` 与 `egress_proxy.py` 的 host 检查一起退役。
4. `executor.py:183-197`：`execute_code` 默认 network=True，不再从 ContextVar 取 allow_hosts。
5. `sandbox/bwrap.py:138-139`：去掉 `--unshare-net` 才能直连；`sandbox/client.py:226-231` process 后端也要放开。
6. 运行态清理：旧 `OUTPUT/SX_EGRESS` iptables 规则不随代码重启消失，runner 网络命名空间/容器需重建确认。
7. 与出网无关但会拒绝请求的 `ScopePolicy:92-127`、ROE/pivot 校验是另一层授权逻辑；本次只取消出网白名单时不应顺手删掉任务权限边界。

## 2. 控制面：新大脑 + 旧仪表盘

### 2.1 默认路径

`POST /api/v1/tasks` → `TaskRuntimeController` → `TaskRuntimeServiceImpl` 建 planning → `RuntimeWorker`（`ai-platform/app/runtime/worker.py`）每 2 秒取 planning/running → `_process_task` 遇到 `AgentSession` 提前走 `_process_agent_session:1387` → `run_turn:661` → `llm.chat_with_tools:748` → `execute_tool:873`。

默认主循环是单个 AgentSession；旧 `ReasoningRuntime._engine_tick`、frontier、matrix、fanout 不再驱动默认路径（`worker.py:1129-1133,1221-1223`）。

### 2.2 但旧控制面没有真正清理

- `ai-platform/app/runtime/__init__.py:3-8` 导入包就预载 `ToolRouter`、`Reasoner`、`Executor`、`ReasoningRuntime`；`worker.py` 仍导入 `intent_parallel`/`fanout`。
- `main.py:371` 仍挂旧 `runtime` 路由；`routers/runtime.py:973/1011` 的旧 control 接口操作另一套账，不写 backend task。
- `reference/legacy/` 只归档了 `scheduler.py`、`planner.py`、`intent_session.py`、`intent_rollup.py`、`tree_feedback.py`；仍有旧路径留在生产 `app/runtime`。
- 旧 worker/fanout/matrix 分支仍可由显式注入触发；`verifier` 仍经 `finding_create` 可选调用（`executor.py:674-684`）。
- 后端 `TaskRuntimeController`、`TaskTreeController`、`TaskRuntimeService`、`task_tree/task_finding` 表仍在生产；`TaskMessageService` 还依赖旧 `TaskRuntimeService`。
- 结论：**默认不驱动成立；生产已加载/已暴露/仍依赖旧控制面也成立。不是清理完成。**

### 2.3 两套状态账本脱节（P0）

- 新 AgentSession 的 `awaiting_user/paused` 只是本机 SQLite JSON（`agent_session.py` 的 `AgentSessionStore`）；只在本地 `_post_message`/`_emit`，不把 backend task 改成 waiting_user/blocked，也不 finalize。后端仍是 running。
- `TaskMessageService.postUser`（`:60-64`）只 INSERT 消息并 append message 事件，不改状态、不唤醒 worker；内部同路径。worker 的 `tick` 只查 planning/running（`worker.py:1120-1123`），没有事件唤醒；`run_turn` 只在回合开始及每次模型调用前 poll 消息（`agent_session.py:685,736`）。
- `/resume` 只写元数据，不写 task_message；等待框文字不是对话消息，新 AI 不消费。
- 后端 `TaskRuntimeReaperTask:42-68` 默认 30 分钟把 `updated_at` 过期的 running/planning 任务停止；消息、事件、工具调用均不刷新 `updated_at`（`TaskRuntimeServiceImpl.appendEvent:797-814` 只插事件；`TaskMessageService.append` 亦然）。长回合或等人中的任务会被误杀；被杀后 AgentSession 也不检查后端状态，仍可继续执行工具。
- 没有任何默认完成/收尾路径把 AgentSession 的纯文本结束或 end_turn 对接到 backend finalize/DONE，任务可长期停在 running。

### 2.4 数据账本分裂

- `task_message` / `task_event` 是真实存在的；AgentSession 的 `say_to_user/ask_user/thinking/tool_call/tool_result` 事件也真实写入。
- 但默认内核 `invoke_tool` 只记 usage（`kernel/invoke.py:116-127`），不调用旧 `service.py:1063-1077` 的通用 add_evidence/资产挂接。多数工具结果只留在会话/事件里，不进 `task_evidence`、资产图、finding 血缘。
- `asset_upsert/query` 写本地内存+SQLite 资产图；`exploration_update` 写本地探索图；`tree_update` 可手动写 backend 树（`executor.py:944-1048`），但模型可不调用，未调用就只剩初始模板。
- `finding_create`（`executor.py:647-759`）把模型自报 status 原样落库，`evidence_ids` 可空；只有显式 `run_verifier=true` 且带 proof 才跑旁路验证，失败不会降级。默认无 proof 也可 confirmed，仅标 `ai_confirmed`。普通工具也没有稳定 EvidenceProof 生产者；旧强校验 `_dispatch_finding_create_legacy_block` 已是死代码。于是“AI 没干活也可能有 confirmed finding”。
- `report_tools` 仍读旧树/证据，报告会在证据为空时生成不完整结论；`report_draft` 只是 GET/回显，不落库。

## 3. 树、决策、攻击链为什么全是套话

- `TaskTreeService.getOrCreate:65-80` 第一次 GET 时创建；`initialTree:673-707` 写死 H1：dimension=business、claim=`先建立目标业务模型，再验证最可能的攻击面`、confidence=0.5、impact=0.8、cost=0.3、status=open。
- 前端 `TaskDetailView.vue:624-632`：`/frontier` 为空/失败就用树里未完成节点，`score=confidence`、`rank_reason=confidence=... · source=tree`；`:737-739` 格式化成三位小数，所以显示 0.500。截图正是这个种子。
- `TaskDetailView` 还吞掉 `/tree`、`/attack-chain` 和证据接口错误（`:707-715,751-799`），显示“未建立目标模型/暂无/还没有证据”，把请求失败伪装成空状态。
- `tree_update` 能改 hypotheses（限 30 条），但只支持 open/verifying/exhausted/rejected；`verified` 只能由旧 `/tree/verify` 产生，新 AgentSession 从不调用 `verify_hypothesis`，所以默认没有 verified 假设、confirmed 边和 task_attempt；`AttackChainView` 的 confirmed 通常为空。
- 当前不是“树完全不能写”，而是：**初始假节点一定存在，模型可选写但系统不保证自动写，界面又把空结果伪装成真实结论。**

## 4. 对话慢与并行缺失

### 4.1 延迟来源

- `llm.py` 的 `chat_with_tools` 走整包 POST/JSON（`_completion`），无 stream；只在完整响应回来后入库。
- 每轮都下发全部约 139 个工具 schema + system + 活跃上下文；压缩阈值约 104960 tokens（128000×0.82），只压消息不压工具清单。
- 一个 run_turn 里 `tool_calls` 是 `for` 逐个 await；上限 128 轮；只有无工具调用的终稿才变成 `message`，模型随工具调用一起说的 `assistant_text` 被聊天窗过滤。故用户看到的是长段空白，之后才蹦一条完整答复。
- worker 每 2 秒 tick，默认任务并发 3；一 tick 用 `asyncio.gather` 等最慢回合，长回合会占槽、其它任务空等；前端聊天恒 3 秒轮询（SSE 只推已存在事件，不产 token、不唤醒）。
- 用户消息只在回合开始和下轮模型调用前被 poll；正在等 LLM 或工具执行时无法即时进入。

### 4.2 没有并行子 agent

- 当前 139 个工具 = 内置 138 + 固定 `skill_read`；没有 `spawn_agent/join/cancel` 等子 agent 工具。`AgentRegistry` 只存管理元数据/LLM 配置，不是执行器。
- 单个 `AgentSession` 是唯一默认大脑；多个 tool_calls 顺序执行。
- 旧 fanout/intent_parallel 只是同一旧 `runtime.step` 在多个 intent 上并发，并不拥有独立上下文/工具循环，且在 AgentSession 下被提前 return 绕开。
- `reference/legacy/scheduler.py` 已不在生产；`agent/report.py` 是确定性排版，不是 ARTEX 式 reporter agent。
- 结论：**当前同一任务内并行子 agent 数为 0；worker 的“任务并发 3”是三个不同任务，不是三个子 agent。**

## 5. 工具面：数量不等于干活

- 139 个工具无健康过滤、无 top-k；内置工具 `requires_approval=True` 为 0；执行策略还剔除 approval/intercept（`agent_tools.py:167-178`）；只读边界不依赖审批。
- 粗分：会话/任务/证据/报告 24，元工具/MCP/技能 5，HTTP/浏览器/前端 12，扫描/网络/执行/隧道 17，越权/构造/逻辑/云/AD 等探测 29，离线计算/取证/情报 47，CTF 5。
- 纯“对用户说话/交还控制”只有 `say_to_user/ask_user/end_turn`；`tool_schema/tool_search/skill_read/mcp_list_tools` 只是元数据/说明；`skill_read` 不执行技能脚本。
- 未见整段 TODO/pass，但有大量离线分析、正则匹配与知识查询被计入 139；`jwt_forge` 只造 token，`oob_probe` 只发 token，`analyze_*` 只产假设；真正的 HTTP/扫描/代码执行链又依赖外部 engine-tools/runner/egress，当前多处断。
- 关键链：`http_request/raw_http/port_scan/TLS/graphql/authz` 被 egress；`sandbox_http/execute_code` 受 process 默认拒网+runner 权限；`browser_capture` 需 Chromium；`crawl_website/fetch_js_content` 依赖 backend API 与内部 token；nuclei/sqlmap/nikto/protocol_probe 依赖 engine-tools sidecar 与凭据。只有在这几条链都通后，139 才有意义。

## 6. 前端：假状态与 AI 味文案

### 6.1 P0 数据真实性

- `OverviewView.vue`：最近完成含 failed；全部任务仅取前 50；请求失败后清零仍显示 0/空态（`:191` 等）。
- `TaskDetailView.vue:625-632` 假 fallback（见上）；树/决策/链错误吞掉后显示空结论。
- `utils/taskTree` 缺 confidence 填 0；`TaskTree`、`AttackChain`、`DecisionBoard` 显示 0%，把“没有数据”说成“0 分/0%”。
- `ScanDetailView.vue:366-403,434-461`：未知等级映射成 LOW，`found_files` 映射成 MEDIUM、`found_paths` 映射成 LOW，并把文件命中称漏洞。
- `LogsView.vue:149-150`：只有 result 以“异常”开头才算失败，空值等当成功。
- `Assets/Findings/Vulns/ScanTasks` 错误后清空并显示“还没有资产/漏洞/任务”；`MonitorView` 错后仍显示 0 与“没有失败任务”，在线状态写死。
- 聊天室过滤 `assistant_text`、工具执行轨迹（`TaskConversation.vue:356-380`），所以只显示干等和最终答复。

### 6.2 应删除/改写的文案（用户要求全删 AI 味）

| 文件:行 | 现文案 | 处理 |
|---|---|---|
| `views/OverviewView.vue:7` | 先处理需要你介入的任务，再看正在运行和最近完成的工作。 | 删副标题；直接显示统计 |
| `views/WelcomeView.vue:24,26,37,38,48` | 把安全工作整理成可以复现的任务。/ 从授权目标开始… / 先处理需要你介入的事。/ 概览不是指标墙… / 不把思考过程伪装成最终结论。 | 整页宣传/说教删除，改成任务入口+真实字段 |
| `views/SettingsView.vue:14` | 默认跟随系统。暗色使用石墨层级，不使用纯黑霓虹。 | 删后半句设计自述 |
| `views/TaskDetailView.vue:181` | placeholder：给任务补充说明或提示；不会伪造任务状态 | 改成“补充说明或提示” |
| `views/TaskDetailView.vue:353` | 授权凭证或允许目标白名单尚未填写完整，AI 可能会在对话里向你询问。 | 改成客观缺失字段提示 |
| `views/AiScanView.vue:33` | 任务会先进入 planning，ReasoningRuntime worker 接管后转为 running。 | 改“已提交，等待执行”，不泄露实现术语 |
| `components/AuthPanel.vue:227` | 这样不经过任何模拟输入，站点的环境检测、加密、CSRF 全部按真人处理。 | 删营销/自证式说明，只保留操作事实 |

正常功能标签、字段名、真实错误/重试文案保留；不把功能性文本一并删掉。

## 7. 门禁、测试与文档失真

- `docs/acceptance/ai-first-contracts.json:4` 固定 `baseline_head: 82f094d`；当前 HEAD `ce5dd54`，工作树干净。`scripts/ai_first_acceptance.py:65-85` 的 git-baseline 要求旧 HEAD 且两份脏文档仍在 status 中；当前直接运行必失败。现存 `reports/ai-first/ai-first-gate.json`（40/40、generated_at 2026-12-15）是旧脏树产物，不是当前代码的验收。
- 报告审计 `ai_first_acceptance.py:223-229` 只对文档做 PASS/关键词正则，不能证明行为。
- `conftest.py:9-24` 关闭内部鉴权/范围/审批/预算/egress 并强制 process；`test_ai_first_agent_session.py` 用 ScriptedLLM、自建 SQLite 假后端、预置 EV；这些只证明循环走通，不证明生产能发一个请求。
- `ai_first_live_verify.py:175-176` 硬编码 `ok:true`；现存 live-smoke 记录显示三路 egress.blocked、AI 说“未能完成”，但仍作为验收证据。报告声称“替身只在模型边界”与事实不符。
- `README.md:16,31,57,72,81` 仍写 97 工具、首轮核心工具集、假树/矩阵；实际 139 全部注入、强验证改可选。`RELEASE-9.0.md`、`FINAL-REPORT.md` 的 100%/26/26 是静态字段/实现覆盖，不是运行时能力。`coverage_report.py:51-63` 只读 Markdown 自报百分比。
- `acceptance_gate.py:2569-2618` 仍检查旧 Reasoner 接线；`audit_callsite.py:1165-1188` 把旧 reasoner/service/tool_router 与注册 handler 种为 R1；`reports/callsite.json` 仍是旧 20/20 快照，当前登记 3 R1/11 RETIRED。旧测试/旧指标把死代码继续算成能力。
- 真实回归应改为：干净 HEAD + 生产同配（ALLOW=0、runner、内网 token 开）独立运行；私网目标 nonce 请求真实到达并 200 → MySQL 证据行 → API 回读原文 → 报告引用同哈希；另测首 token 时延、断线恢复、N≥2 子 agent 不同 nonce 并发汇合。现有 40 项没有这条闭环。

## 8. 修复顺序建议（审计后，尚未执行）

### Phase 0：让扫描先真正能发请求
1. 按 §1.4 全量移除 egress 白名单/拒绝和沙箱代理闸门，任务创建后运行期不再按 host/private/metadata 拒绝；重建 runner/iptables 状态。
2. 修补 runner 代理启动 PermissionError（或彻底不用代理）；`execute_code(network=true)`、`sandbox_http`、`http_request`、`raw_http` 对真实私网目标全部实测。
3. 去掉测试里 ALLOW=1/process/关策略的全局绕过，用生产同配真实请求验收；删除硬编码 `ok:true`。

### Phase 1：一套真实状态账本
4. backend task 状态/heartbeat 与 AgentSession 单源同步：回合边界回写，awaiting/paused→waiting_user，postUser 转 running 并事件唤醒；reaper 查租约/心跳而非旧 updated_at；stop/reap 后禁止再执行工具。
5. 内核在每次工具调用后统一落 `task_evidence`（请求/响应/哈希/工具/时间/父调用），自动投影资产/观察/假设；树、决策、攻击链只读投影，不允许模型自报作为唯一证据。删除初始假假设；无数据就显示空态；`finding_create` 必须绑定真实 evidence，`ai_confirmed` 与 `independent_verified` 分离展示。
6. 清理旧控制面：旧 runtime 路由与旧 service/reasoner 导入下线或明确归档；旧 TaskTree 作为只读兼容层重新从投影生成或移除；报表不再混读旧账。

### Phase 2：并行子 agent 与交互
7. 在 AgentSession 之上实现真正子 agent：独立上下文/预算/工具策略，`spawn/join/cancel`，事件带 agent_id，结果回主 agent；并行工具调用不等于子 agent；不复用旧 Faithful fanout 冒充。
8. 模型流式 delta + 工具进度可见；消息队列事件驱动唤醒；supervisor 为每任务持独立协程，不阻塞全局 tick；聊天室只显示自然语言/进度，但进度必须真实。

### Phase 3：界面与文档清理
9. 按 §6.2 删除全部 AI 味口号/设计自述，改客观标签；修 §6.1 的假 0/LOW/成功/空态；前端展示状态必须区分 loading/error/empty/真实值。
10. 重写 README/RELEASE/REPORT 的口径；旧验收脚本与快照停止作为当前事实来源。

## 9. 关键未验证项

- 没有实测当前运行容器的出网、沙箱、聊天耗时、并行性能；这些是对当前代码和已有 smoke 产物的静态核对。
- 代理 PermissionError 的精确 syscall/权限位未做运行时栈捕获；代码已证独立存在，根因需在 Phase 0 实测。
- 没有读取真实用户的业务数据库；所有状态结论来自源码与现有产物。
