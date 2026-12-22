# AIAS FULL-REPAIR 交付报告（2026-12-17）

状态：**W0–W7 已实施，机器门禁 22/22 PASS，真实验收四项 live 通过。**

- 基线：`ce5dd54` + 本轮未提交改动（未 push）
- 计划：[PLAN-MASTER-2026-12-17-FULL-REPAIR](PLAN-MASTER-2026-12-17-FULL-REPAIR.md)
- 验收合同：[FULL-REPAIR-ACCEPTANCE-2026-12-17](acceptance/FULL-REPAIR-ACCEPTANCE-2026-12-17.md)
- 机器门禁：[gate.json](../reports/full-repair-2026-12-17/gate.json)

## 1. 已完成内容

### W1 出网/沙箱：白名单与拒绝已取消

- `app/security/egress.py` 改为仅 URL/主机语法与相对目标解析；删除私网、loopback、Docker 服务名、metadata 的主机/IP 拒绝和任务 host 白名单。
- `app/kernel/policy.py`：`EgressPolicy` 为兼容 no-op；默认策略链只剩 `ReadOnlyPolicy`、`BudgetPolicy`，不再挂 `ScopePolicy`/`ApprovalPolicy`。
- `execute_code` 默认联网、不再读 `current_task_hosts()`；`sandbox/client.py` 对 process 后端也允许联网，runner payload 不再传 allow_hosts。
- `sandbox/bwrap.py` 不再追加 `--unshare-net`；process `agent/sandbox.py` 不再因 netns 缺失拒绝执行，且移除了 HTTP(S)_PROXY 黑洞。
- `sandbox/manager.py` 不再装 iptables、不再启动每任务代理、不再按 allowlist 拒绝；`setup_egress` 仅返回 disabled。`AIAS-docker/docker-compose.yml`、`.env.example` 删除 egress 相关环境变量。
- 验证：真实验收任务对 `http://host.docker.internal:18999/nonce/...` 返回 200 并拿到 nonce；此前同一路径是三路 `egress.blocked`。

### W2 状态/心跳/唤醒/收尾

- 新增迁移 V43（`task.heartbeat_at/worker_id`、`task_message.agent_id`、`task_evidence` agent/tool_call/hash 列、`task_attempt` agent/target/error 列、`task_agent` 表）、V44（`task_agent` 主键改为 `(task_id,id)`）。
- `TaskRuntimeService.heartbeatExternal` + `/api/internal/v1/tasks/{id}/heartbeat`；worker 5 秒周期心跳并在每个模型/工具边界刷新。Reaper 改为 `COALESCE(heartbeat_at, updated_at)`。
- `AgentSession` 将本地 awaiting/paused 投影到 backend `waiting_user`；新增 `finish_task` → 新 `/complete` 接口→ final 报告→ `done`；stop/terminal 在边界检查。
- `TaskMessageService.postUser` 在 waiting_user 时事务内转 running 并 `LPUSH aias:runtime:wake`；`/resume` 写成真实 user message；Redis BLPOP 即时唤醒，2 秒 tick 仅兜底。
- RuntimeWorker 对 AgentSession 改为每任务独立受管协程（`_agent_jobs`），不再让一个长 turn 占住整批 gather。
- `agent_id` 写进 task_message/event/task_agent；`RuntimeLedgerService` 保存 agent 生命期与结果。
- 验证：live wake 从 `waiting_user` 发消息到 `running` 实测 **0.035s**，随后模型 `finish_task` 变 `done`（[wake-live.json](../reports/full-repair-2026-12-17/live/wake-live.json)）。

### W3 证据账本与真实投影

- `RuntimeLedgerService`：统一 `POST /observations` 写 `task_evidence`+`task_attempt`（含 agent_id/tool_call_id/target/ok/args/result/error/content_sha256/args_hash/result_hash）；`POST /agents` 写 `task_agent`；`GET /investigation` 返回 `{task,agents,attempts,evidence,hypotheses,findings}`。
- `AgentSession._record_observation`：每次工具调用（成功/失败/无效参数）自动落账，并在返回给模型的 tool result 中注入真实 `evidence_id`。
- `SubagentSession` 同样为自己每次工具调用落账并带自己的 agent_id/evidence_ids。
- `TaskTreeService.initialTree` 不再生成固定 H1（hypotheses 为空）；`addFinding(confirmed)` 缺 evidence/跨任务 evidence 直接拒绝。
- 前端新增 `GET /api/v1/tasks/{id}/investigation` 接线：`InvestigationPanel.vue`（真实 agents/attempts/evidence/hypotheses/findings，缺 confidence 显示 “—”，空假设就是空态）、`AgentPanel.vue`；旧 frontier/tree 假 fallback 从 TaskDetail 下线。

### W4 真正并行子 agent

- 新增 `ai-platform/app/runtime/subagents.py`：`SubagentManager` + `SubagentSession`，独立 messages/context、预算（max_rounds/token_budget）、asyncio Task、并发信号量（默认 4，可配 1–16）、inbox、取消、失败隔离、结构化 result、DB 生命期、恢复清扫（跳过 main，只标 interrupted 孤儿）。
- 主 agent 新设施工具：`spawn_agent/wait_agent/send_agent_message/cancel_agent/list_agents`；`finish_task` 也加入工具面。工具总数 live `agent_turn_start` 记录 catalog_count=145。
- 子 agent 可调用除父控制类外的全部工具；其工具结果/证据/消息带 agent_id。
- Live 实证：任务 `4c9aebed-3420-4643-84e1-5ef02dd3551d` 主 agent 派生 3 个子 agent 并行访问三条 1.5s 延迟 nonce 端点：三个子 agent 在 09:39:21.813/22.049/22.183 启动，09:39:24.944/25.255/25.317 完成（同时运行），总耗时 10.7s 含模型多轮；3 个子 agent 各有 1 条自己的证据，主 agent 共 5 条（spawn×3+wait+finish），全部 done（[subagent-live.json](../reports/full-repair-2026-12-17/live/subagent-live.json)）。不是旧 fanout，也不是报告生成器。

### W5 流式对话

- `LLMClient.chat_with_tools_stream`：OpenAI 兼容 SSE 解析，按 index 聚合 content/reasoning/tool_calls delta，返回与非流式一致的结构；保留非流式回退。
- `AgentSession` 使用 streaming 方法并向任务事件发 `assistant_delta`；最终完整文本仍只落一条 task_message。
- 前端 `TaskConversation` 支持 `assistant_delta` 增量气泡合并（结束时被最终 message 替换），并从真实 `tool_call/tool_result` 事件生成单行工具进度（工具名/进行中/返回/错误/evidence_id），不泄露原始大 payload 与推理正文。
- Live 实证：任务 `2bc219c2-ad7a-433e-81e8-71a94f58b8b5` 首 delta `09:46:29.888`，最终 message `09:46:30.110`，所有 delta 拼接与最终 message **字节一致**（[streaming-live.json](../reports/full-repair-2026-12-17/live/streaming-live.json)）。

### W6 前端真实化、文案与旧控制面清理

- 子 agent frontend-repair 修改 30 个实现文件 + 新增 3 组件/测试，前端测试 31 files / 148 tests 全过、`npm run build` 通过。
- 删除/改写：Overview 副标题、Welcome 整页宣传说教、Settings 设计自述、TaskDetail“不会伪造/可能询问”、AiScan planning/ReasoningRuntime 术语、AuthPanel“按真人处理”等；`copy-audit.test.js` 全前端关键词巡检。Audit static gate 对 8 条典型原句检查零命中。
- 真实化：Overview 拉全量分页、waiting_user 单列、done 才进最近完成；Assets/Findings/Vulns/ScanTasks/AI Scan/AI Settings/Access/Reports 等统一 loading/error/empty；ScanDetail 未知等级、found_files/paths 不再冒充漏洞；Logs 不把空值当成功；Monitor 心跳实时推导在线状态。
- 旧控制面：`app/runtime/__init__.py` 去掉全部 eager 旧导入；`app/main.py` 不再挂载旧 runtime router；默认 worker 仅 AgentSession；`TaskTreeService.initialTree` 模板删除；旧 frontend 旧 API 导出与 TaskDetail 旧接口调用移除。
- README 重写为当前实际口径（145 工具、无出网白名单、证据账本、子 agent、streaming、真实验收命令）；历史 9.0/AI-first 文档仅作历史。

### W7 验收

- 新 `scripts/full_repair_acceptance.py --full --live`：**PASS 22/22**（[gate.json](../reports/full-repair-2026-12-17/gate.json)，[gate-full-run.log](../reports/full-repair-2026-12-17/gate-full-run.log)）。
- Python 全量：**4188 passed, 39 skipped**（约 304.5s；`python_full_pytest.log`）。新增 `tests/test_full_repair_runtime.py` 覆盖流式 AgentSession、证据回落、3 子 agent 并行/独立证据。
- Backend 全量：65 surefire suites，**350 tests，0 failures/errors/skipped**（gate `backend_full_tests` exit 0，约 57s）。
- Frontend：**31 files / 148 tests passed**，production build exit 0。
- Live private nonce：任务 `ea6768d6-2fa0-40ad-845f-6090055b5063` → `done`，reportKind `final`，main agent `done`，2 attempts / 2 evidence（[acceptance-smoke.json](../reports/full-repair-2026-12-17/live/acceptance-smoke.json)）。
- 额外 live：subagent 并行、streaming、waiting_user wake 三项均各自留 JSON 证据。

## 2. 关键文件索引

- 出网：`ai-platform/app/security/egress.py`、`app/kernel/policy.py`、`app/sandbox/{client,manager,bwrap}.py`、`app/agent/sandbox.py`
- 状态：`backend/.../TaskRuntimeServiceImpl.java`、`TaskMessageService.java`、`TaskRuntimeReaperTask.java`、`ai-platform/app/runtime/{agent_session,worker,client}.py`
- 账本：`backend/.../task/RuntimeLedgerService.java`、`controller/InternalRuntimeLedgerController.java`、`TaskInvestigationController.java`、`V43/V44` 迁移
- 子 agent：`ai-platform/app/runtime/subagents.py`，设施工具在 `agent_builtin_tools.py`
- 流式：`ai-platform/app/llm.py`，`frontend/src/components/TaskConversation.vue`、`utils/taskStream.js/taskState.js`
- 前端：`frontend/src/views/*`、`components/{AgentPanel,InvestigationPanel}.vue`、`frontend/tests/*`
- 验收：`scripts/full_repair_acceptance.py`、`full_repair_live_smoke.py`、`full_repair_live_stream_check.py`、`full_repair_live_wake_check.py`、`full_repair_fixture_server.py`
- 证据目录：`reports/full-repair-2026-12-17/`

## 3. 仍保留的边界（不影响本轮核心验收）

- 旧 `service.py/reasoner.py/tool_router.py` 等历史文件仍在 `ai-platform/app/runtime/` 磁盘上供旧测试/历史参考，但已不被 `runtime/__init__`、主路由或默认 worker 加载；未物理删除全部历史文件，以免破坏存量引用。`runtime/routers/runtime.py` 已不从 `main.py` 挂载，旧 path 不在当前 OpenAPI。
- 旧 `docs/RELEASE-9.0.md`、`AI-FIRST-REPORT-2026-12-15.md` 仍在 docs 中作为历史记录，当前 README/新 gate 不引用它们作为通过证据。
- 前端 `LogsView` 对旧非 JSON 文本日志保留精确“异常:”前缀兼容；新后端若提供显式状态字段优先使用。
- 未单独逐项输出 69 个 R 编号的独立日志，机器 gate 以 22 个聚合组 + 4 个 live 证据覆盖；每组对应命令与退出码在 gate.json。
- 首轮交付已提交并推送 `ef6c641`；后续修复/清理提交见 `git log`，Gitee 与 GitHub 同步。

## 4. 清理收尾补丁（2026-12-22）

- 运行时：网络连续超时/不可达连续 2 次触发目标熔断（`circuit_breaker_open` + 自动 complete final 报告）；工具执行中检测到用户新消息先自动确认；`SYSTEM_PROMPT` 增加默认自主并行编排要求；`spawn_agent/wait_agent` 进度自动进入对话；模型连接失败重试和暂停说明已补齐。
- 后端：新增内部 `GET /api/internal/v1/tasks/{taskId}/evidence`（修复 evidence_query 404）；删除 AgentProxyService、TaskStateMachineService/Impl、FindingStatusHistory/Mapper、TaskStateMapper 等死代码；删除空方法；V45 清理 19 张未使用旧表；QueueStatsService 改用真实 WAITING/FINISHED 状态。
- 前端：删除 4 个死组件/工具与 3 个死测试；删除 11 个无调用旧 API 及 AuthPanel 旧链代码；Assets 真详情抽屉、AiScan 真实提交结果、Settings 真版本、Monitor 真实状态；版本不再硬编码 8.0。
- 工具/脚本/文档：tools 56 个一次性脚本移入 `reference/tools`，只保留生产 helper；删除旧 AI-first 验收脚本；旧 9.0/FINAL/AI-FIRST 报告加历史归档声明。
- 收尾验证：`full_repair_acceptance.py --full --live` 再次 **PASS 22/22**；Python **4191 passed / 39 skipped**，后端 **348 tests / 0 failures/errors**（clean build），前端 **146 tests passed + build**；live nonce 任务 `93a301e0-b5a1-4aae-8598-f0df6936cb88` 状态 done、final 报告、2 evidence。

## 5. 双图任务黑板与旧控制面归档（2026-12-22 第二轮）

- **默认自动并行编排**：`app/runtime/auto_parallel.py` 为广泛调查任务默认预派 `recon` / `surface` / `api` 三个独立只读子任务；父 AgentSession 等待并汇总真实 evidence，窄任务/显式子 agent 指令/不可达目标不重复派工。子 agent 临近预算会被强制停止工具调用并返回总结；耗尽预算时保留证据并标记 `partial` 而不是清空成 failed。
- **共享任务黑板**：V46 新增 `task_graph_node` / `task_graph_edge`。`RuntimeLedgerService` 把每次工具有关观察自动投影为 `agent -> evidence -> asset`，把子 agent 投影为 `agent -> intent -> subagent`；`investigation` 与 `GET /api/v1/tasks/{id}/graph` 返回图，旧任务首次读取自动回填。
- **前端任务图**：新增 `TaskGraphPanel.vue` 并置于任务详情调查区顶部，展示执行单元/意图状态、资产、证据关系；智能体面板支持 `partial`。
- **自动并行 live 验收**：任务 `2e9a8077-48fe-4ff0-91f1-4c18e5ee4d4e` 在 30.4 秒内完成，main + recon/surface/api 三个子 agent 全部 `done`，产生 61 次真实工具尝试、61 条 evidence、2 条 finding，并在 MySQL 投影出 agent/intent/asset/evidence 节点及 spawned/assigned_to/produced/observed_by 边。
- **旧 Python 控制面物理归档**：35 个旧模块约 17,301 行移入 `reference/legacy_runtime/`，`app/runtime/` 原位置只留几行兼容 shim；旧测试仍可导入验证，默认 AgentSession 不加载旧控制面。Dockerfile 与 compose 只读挂载 `reference` 保证容器内 shim 可解析。
- **最终复验**：`full_repair_acceptance.py --full --live` **PASS 22/22**；Python **4193 passed / 39 skipped**，后端 **348 tests / 0 failures/errors**，前端 **157 tests passed + build**；自动并行 live 任务与普通 live smoke 均状态 done。

## 6. 登录/欢迎页重塑与第二轮清场（2026-12-22）

- **登录页**：按项目 `apple.css` light-first Apple 设计规范重做；桌面 60/40、100dvh 整屏，左侧 20vw 级系统字体 AIAS 石墨字标、石墨/银灰单色 `currentColor` 龙首符号（`AiasDragonMark.vue`，遮罩负形、后掠双角、利齿、小而克制的 Apple 蓝眼睛）、细蓝轨道弧与指针轻视差；右侧高不透明度 material 身份校验卡片（`var(--surface)` / `var(--blue)` / `var(--line)` / `var(--shadow-float)`，无绿/金/霓虹）。保留真实验证码/登录/记住我/错误提示/强制改密/权限加载/版本读取，含 `prefers-reduced-motion` / `prefers-reduced-transparency` 与 `html[data-theme=dark]` 适配。
- **欢迎页**：统一 Apple light-first tokens（#f5f5f7/#ffffff/#1d1d1f/#0071e3，深色主题跟随 token），品牌顶栏、双栏任务入口/最近任务、完整真实状态（未登录/加载/错误重试/空/列表）、响应式布局；保留全部原 data-test 与真实 API 行为。
- **旧运行时进一步剥离**：`worker.py` 移除顶层 `intent_parallel/topology` 导入，改为只在旧显式分支内延迟导入；`app/routers/__init__.py` 不再隐式加载已归档 runtime router。实测 `import app.runtime.worker` 与 `import app.main` 后 `reference.legacy_runtime` 加载数为 **0**。旧 runtime router 约 1,721 行归档到 `reference/legacy_runtime/runtime_router.py`，只留兼容 shim。
- **后端旧接口清理**：删除 `AiProxyController`（515 行，含旧测试）、`LocalLoginController`、`InternalAttackStateController`、`TargetProfileController`、`TaskAssetGraphController`、`ResearchController`；删除无引用 `app/services/js_intelligence.py`。
- **验证补充**：前端 **166 tests / 33 files + build**；登录/欢迎页 Edge headless 在 1600×1000、390×844、320×568 浅色/深色主题下无横向溢出，Apple 蓝 focus ring、错误/空态/列表态与 reduced-motion 静态降级通过目视/浏览器检查。
