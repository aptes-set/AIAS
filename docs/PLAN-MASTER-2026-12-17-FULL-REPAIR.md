# AIAS 全面修复任务计划（一次性交付）

- 状态：**待评审，尚未开工**
- 日期：2026-12-17
- 基线：`D:\projects\AIAS` @ `ce5dd54`
- 依据：[全量只读审计](<D:\projects\AIAS-full-audit-2026-12-17.md>)
- 关联验收：[FULL-REPAIR-ACCEPTANCE-2026-12-17](acceptance/FULL-REPAIR-ACCEPTANCE-2026-12-17.md)

## 1. 目标与边界

这一轮不是补几个文案，而是把 AIAS 从“新大脑 + 旧身体 + 假界面”改成一套能真实执行、真实记录、真实展示、真实并行的系统。完成后应满足：

1. **能扫**：任务一旦创建，运行期不再被出网白名单、私网判断、沙箱代理或 iptables 拒绝；HTTP、原始报文、端口/TLS、浏览器、沙箱代码执行、engine 工具都能对任务目标正常工作。
2. **不撒谎**：树、决策、攻击链、证据、报告、对话进度全部来自真实事件、工具结果和数据库；没有数据就显示空/错误，不再拿模板假设和假 0%/假 LOW 冒充。
3. **跑得稳**：任务状态只有一套权威账本；心跳、等待用户、消息唤醒、停止、完成、报告、重启恢复形成闭环；长回合不再被 30 分钟 Reaper 误杀。
4. **真并行**：同一任务可以派生多个真正独立的子 agent，每个有独立上下文、预算、工具循环和结构化结果，主 agent 汇总；不是旧 fanout 改名。
5. **对话不再干等**：模型输出流式进入界面，工具执行有真实进度，用户消息事件驱动唤醒，慢任务不占死全局调度。
6. **旧控制面清场**：默认、路由、导入、前端和测试里都不再有旧 Reasoner/ToolRouter/矩阵/旧树双轨；历史文档不再冒充当前能力。
7. **验收不再自欺**：测试在生产同配下跑真实私网请求、真实证据回读、真实流式与并发；硬编码 `ok:true` 和全局绕过环境变量全部移除。

不在本轮范围：修改模型供应商账号、重写漏洞知识库内容、替换前端设计语言、引入新的外部扫描引擎、与 ARTEX 做整套功能复制。现有工具能力保留并接通，不靠增加工具数量充数。

## 2. 设计原则（所有改动共同遵守）

1. **单一权威状态**：后端 `task` 是状态权威；`task_message` / `task_event` / `task_evidence` / `task_agent` 是事实记录；Python 本地 SQLite 只做运行时缓存和会话原文，不再单独决定任务处于 running/awaiting。
2. **观察由执行器记录，不由模型自报**：任何工具调用无论成功失败都产生 observation/evidence；模型的文字总结、置信度、status 只能作为模型判断，不能替代工具事实。confirmed finding 必须绑定真实 evidence。
3. **界面只读事实账本**：不再从模板或旧状态机拼 fallback。空就是空，错就是错，loading 就是 loading；每个节点能回到 evidence id 和原始调用。
4. **任务级无出网拒绝**：出网层不再维护 host/IP/port 白名单、黑名单或私网判断。任务授权与范围只作为任务创建时的业务信息留档，运行期不据此拒绝工具请求；保留协议格式校验、超时、资源上限。
5. **并发是执行单元，不是工具数量**：并行子 agent 是独立 Actor，有生命期、预算、上下文、事件和结果；工具层顺序循环不算子 agent。
6. **旧路径先断生产入口，再归档/删除**：对每个旧模块先做引用闭包，迁移仍在用的纯功能（如 network/pivot 工具函数），确认无生产入口后移出 `app/`；不把死代码换目录继续算覆盖率。
7. **真实验收**：生产同配（runner 后端、内网 token 开、无 ALLOW 绕过），有 nonce 请求、数据库行、API 回读和哈希；UI/协议测试不能用 mock 整替代。

## 3. 目标架构

```text
浏览器(SSE/HTTP)
   │
Vue 3 控制台 ──> Java Backend（任务状态权威 / 消息 / 事件 / 证据 / Agent / Finding / 报告）
   │                    │
   │                    ├── task（state, heartbeat_at, worker_id, stop_requested, epoch）
   │                    ├── task_message（user/assistant/tool/progress，可带 agent_id）
   │                    ├── task_event（状态/工具/流式最终稿/错误）
   │                    ├── task_agent（主 agent + 子 agent 生命期与结构化结果）
   │                    ├── task_evidence（所有工具 observation，哈希可回读）
   │                    ├── task_hypothesis / task_attempt（真实投影，非模板）
   │                    └── task_finding（必须引用 evidence）
   │
   └──> FastAPI AI 中台
          RuntimeSupervisor（每任务独立协程 + Redis 唤醒 + 并发信号量）
             └─ Main AgentSession（原生 function calling）
                   ├─ spawn_agent / wait_agent / send_agent_message / cancel_agent / list_agents
                   ├─ SubagentSession × N（独立上下文/预算/工具循环/结果）
                   └─ Kernel ToolExecutor
                         ├─ 出网：直连（无 egress 白名单/代理/iptables）
                         ├─ 沙箱：process/runner 均可联网，默认 network=True
                         └─ ObservationRecorder ──> Backend task_evidence + task_attempt + SSE
```

### 3.1 任务状态机与唤醒

- `planning → running`：worker 领取任务，启动 `AgentSession` 主 run。
- `running → waiting_user`：AgentSession 正常等待用户、资源限额、可恢复 LLM 错误、`ask_user` 后回写后端；不再只改本地状态。
- `waiting_user → running`：用户 `POST message` 或有效 resume 时，由后端事务写消息并投递 Redis wake；worker 立即被唤醒。
- `running → finalizing → done`：模型调用 `finish_task` 或用户触发现有 finalize 时生成报告并终态。
- `running/waiting_user → finalizing → stopped`：stop 请求；AgentSession 在每个模型调用前后、每个工具边界检查任务 epoch/stop 标志，终止后禁止继续落消息/工具结果。
- 心跳：独立 `heartbeat_at` 字段（新增迁移）；长 LLM 调用/工具执行期间由心跳协程周期刷新。Reaper 只在 `heartbeat_at` 超时且任务确属 running 时回收，不再看被消息/事件影响的旧 `updated_at`。
- Supervisor：每任务一个受管协程；全局并发是信号量。一个任务等 LLM 不占住其它任务的调度；空闲/等待用户协程让出，Redis 事件唤醒。
- 保留 2s 周期扫描做兜底对账，主路径是事件驱动。

### 3.2 证据与投影账本

新增/调整（具体迁移号按实施时最新版本接续）：

- `task_evidence`：一条工具 observation 一行。字段至少包含 `id, task_id, agent_id, tool_call_id, tool_name, target, ok, request_json/response_json 或 payload_json, http_status, summary, content_sha256, created_at`。大结果截断摘要，原文/大文件落 artifact 并引用。
- `task_agent`：`id, task_id, parent_agent_id, role, brief, status, result_json, usage_json, created_at, updated_at, finished_at`。主 agent 用保留 id `main`，子 agent 用 UUID。
- `task_attempt`：每次工具调用一条 attempt（agent_id/tool/args摘要/target/status/evidence_id/时间），攻击链与决策板从 attempt+evidence+hypothesis 读，不再依赖旧 `TaskTreeService.attempts` 的孤立写入。
- `task_hypothesis`：模型可通过 `tree_update` 增改；初始为空，不创建固定 H1。status 只允许 hypothesis 状态（open/verifying/exhausted/rejected）；verified/confirmed 由 finding/证据链投影产生。
- `task_finding`：`evidence_ids` 必须非空且全属于当前任务；`status=confirmed` 缺证据直接拒绝；保留 `ai_verdict` 与 `verification_level` 两列并明确标注“AI 结论/独立验证”，不把 AI 自报显示成独立证明。
- `ObservationRecorder` 挂在 kernel `invoke_tool` 的统一返回路径：成功、业务失败、权限/超时/异常都落 evidence/attempt，并回传 `evidence_id` 给模型。模型可引用 evidence_id，不可伪造不在库中的 id。
- 资产：对成功 HTTP/浏览器/扫描结果写 normalized target/asset 投影；失败的阻断/超时也记录为 observation 与原因，不产生假资产。
- 报告只读 canonical evidence/finding/attempt；`report_finalize` 引用的 evidence 必须能在库中按 id 回读。

### 3.3 真正并行的子 agent

新增运行时模块（建议 `ai-platform/app/runtime/subagents.py` + `supervisor.py`，名称实施时可调）：

- `SubagentManager` 归属一个任务，管理子 agent 的创建、运行、等待、消息、取消、汇总。
- `SubagentSession`：复用同一原生工具调用循环与 kernel，但有独立 `raw_messages`、system brief、token/轮次预算、当前 agent_id、状态（queued/running/waiting_user/done/failed/cancelled）。初始上下文只给任务摘要、目标、角色 brief、可用工具，不带父 agent 私有推理全文。
- 父 agent 设施工具：
  - `spawn_agent(brief, role="worker", name?, budget?, tools?)`：异步启动，立即返回 agent_id；支持一次调用拉起多个。
  - `wait_agent(ids?, mode="any|all", timeout?)`：等待完成并取结构化结果；父可先干别的。
  - `send_agent_message(agent_id, message)`、`cancel_agent(agent_id)`、`list_agents()`。
- 子 agent 完成结果固定结构：`{agent_id, status, summary, findings:[{title,severity,evidence_ids,status}], evidence_ids[], next_steps[], errors[], usage}`。这是执行结果，不是给人看的报告文档。
- 并发：任务级 `AIAS_SUBAGENT_MAX_CONCURRENT` 默认 4（可配 1–16）；子 agent 共享工具/证据账本但事件、消息、状态隔离；写证据使用幂等 `(task_id, agent_id, tool_call_id)` 防重复。
- 失败隔离：一个子 agent 异常/超时不影响其它；父 `wait` 返回部分结果并标失败原因；取消是协作式，边界检查。
- 持久化与恢复：`task_agent` 落库，子 agent 事件/工具结果带 agent_id；worker 重启可从 task_agent 恢复未终态为 failed/interrupted 并通知父，不假装成功。
- 工具调用并发：同一 agent 一轮内多个互不依赖的只读 tool_calls 可 `asyncio.gather`；写操作串行或明确标识。并行子 agent 是主效率来源。
- 前端新增/替换“执行单元”面板：按 agent 显示角色、状态、当前工具、耗时、证据数、结果摘要；主对话默认只显示主 agent，子 agent 可展开看真实轨迹，不混成一份假报告。

### 3.4 彻底取消出网白名单

按审计报告 §1.4 逐点执行，验收时以静态搜索为零 + 真实请求成功为准：

- `app/security/egress.py`：删除任务 host 集合/私有 IP/metadata 拒绝；保留最小 URL 解析或改为通用网络工具；`EgressBlocked` 不再作为业务拒绝来源。
- `app/kernel/policy.py`：移除/禁用 `EgressPolicy`，不再把 approval/intercept 当作执行层拦截；保留格式与资源限制。
- `execute_code`：默认 `network=True`，不再读取 `current_task_hosts()` 或 allow_hosts 决定能否联网。
- `sandbox/manager.py`：不安装 iptables、不要求 proxy 启动成功、不按 allowlist 合并；`exec(network=true)` 直通运行；`egress_proxy` 与相关默认环境变量退役。
- `sandbox/bwrap.py`：去掉 `--unshare-net`；runner 网络命名空间与宿主/任务网络可达。process 后端也允许联网。
- `sandbox/client.py`：process 后端不再拒绝 network=true；runner 调用不再传 allow_hosts 作为拒绝条件。
- `Docker Compose`/env/docs：移除 `ALLOW_INTERNAL_TARGETS`、`SANDBOX_EGRESS_ENABLED`、`SANDBOX_EGRESS_ALLOW`、`KERNEL_EGRESS_ENABLED` 等生产前提；旧容器/iptables 状态重建。
- 复核所有曾调用 `check_egress/check_url` 的工具（web、network、cloud、construct、logic、authz、web3、ics、ad_endpoint、graphql、browser、ctf、pivot 等）都直连成功；engine-tools/sidecar 本身不添回白名单。

### 3.5 对话流式与实时进度

- `LLMClient` 新增流式 tool-call 聚合：请求 `stream:true`，逐块解析 content/reasoning_content/tool_calls(delta index/id/name/arguments)，组装成与现有 `chat_with_tools` 相同最终结构；非流式路径保留作兼容。
- AgentSession 在模型流式期间把 `assistant_delta` / `reasoning_delta`（可选显示）通过事件通道实时发布；最终完整文本仍只落一条 `task_message(kind=message)`，避免每个 token 写库。
- 传输：ai-platform → Redis Pub/Sub（或现有 broadcaster 升级）→ backend SSE `/stream` 推 `assistant_delta`；断线重连以最终 task_message + since 游标补齐，不重不漏；前端 `taskStream` 增加 delta 合并状态。
- 聊天窗：主 agent 的 assistant 文本增量显示；工具执行时显示真实单行进度，如 “调用 http_request · 进行中 / 已返回 200 · evidence EV-…”；不显示长推理原文和原始大 payload（留事件页）。进度必须来自真实 tool_call/tool_result 事件，不写固定“正在思考”假动画超过实际状态。
- 消息发送：`TaskMessageService.postUser` 事务内置 waiting_user→running（若适用）并 `LPUSH ai_wake_queue task_id`；Supervisor 阻塞消费；若任务 running 则消息入库并在当前模型调用结束后的最近边界注入（当前调用不强杀）。`/resume` 统一写成 task_message/user 触发同一路径。
- 每任务独立协程 + 并发信号量，替代 `_run_tasks_concurrently` 长 turn 占住整批 tick；周期扫描只兜底。

### 3.6 前端真实化与文案清理

按页面定义真实数据源，不再做“失败即清空/空即成功”：

| 页面/组件 | 必须显示 | 明确禁止 |
|---|---|---|
| Overview | 真实状态计数（running/waiting_user/done/failed/stopped）、最近任务分页/全量入口、真实更新时间 | 把 failed 算最近完成、只取前 50 当全部、错误后显示 0 |
| TaskDetail | 后端 task 状态、agent 列表、events、messages、evidence、attempts/hypotheses、findings、report | `/frontier` 空回落 H1、吞错显示暂无、假 score/rank_reason |
| TaskTree/Decision | 真实 attempt/tool/target/evidence/status/时间；hypothesis 标来源和证据 | 固定 confidence 0.5/0.8/0.3、缺字段填 0 |
| AttackChain | 真实步骤：agent→tool→target→结果→evidence→finding；无 confirmed 就显示未确认但保留观察链 | 只有 confirmed 才显示、空模板 |
| TaskConversation | 流式 assistant 文本 + 真实工具进度行 | 等待期无反馈、过滤全部执行中信息、显示原始 payload |
| ScanDetail | 后端原始 severity/state/result；未知显示“未知/待确认”，found_files 明确是文件命中 | 未知→LOW、found_files→漏洞 MEDIUM |
| Logs | 后端明确 status/error 字段 | 仅以“异常”开头判失败、空值成功 |
| Monitor | 真实健康接口（在线/不可用/队列/失败） | 写死在线、错后 0/没有失败 |
| Assets/Findings/Vulns/ScanTasks | loading/error/empty 三态与重试；错误显示错误 | 请求失败清空后显示“还没有…” |
| Reports | 真实报告类型（final/incomplete）、证据引用数与降级原因 | 把 incomplete 当完整成果 |

**删除/替换的 AI 味文案**（实施时再做一次全前端字符串巡检，以下为审计确认项）：

- `OverviewView.vue:7` 整句删除。
- `WelcomeView.vue` 改为直接功能页：删“把安全工作整理成可以复现的任务”“概览不是指标墙”“不把思考过程伪装成最终结论”“先处理需要你介入的事”等口号/说教，只保留任务创建入口和真实最近任务。
- `SettingsView.vue:14` 删“石墨层级，不使用纯黑霓虹”，保留“跟随系统/浅色/深色”。
- `TaskDetailView.vue:181` 改为纯 placeholder“补充说明或提示”；`:353` 改为“授权凭证或目标信息未填写完整”。
- `AiScanView.vue:33` 改“已提交，等待执行”，不向用户解释 planning/ReasoningRuntime worker。
- `AuthPanel.vue:227` 删除“全部按真人处理”等自证文案，只保留操作事实与必要提示。
- 其他页面中“AI 可能会…”“不会伪造…”“只回答三个问题”等解释产品价值观/自夸/拟人化文本一并删除；错误信息改成客观原因+下一步。

### 3.7 旧控制面清理

先做依赖闭包清单，再执行，不盲目删仍被纯工具使用的模块：

1. **Python**：`runtime/__init__.py` 不再预载旧 `Reasoner/ToolRouter/ReasoningRuntime/Executor`；`worker.py` 去掉旧分支与 eager import；`routers/runtime.py` 拆出仍在用的消息/agent/SSE/证据 API，旧 reasoner/decision/frontier/旧 control 接口删除或迁入不被 app 导入的 `reference/legacy`；`main.py` 不再挂旧 router。`reference/legacy` 只作历史参考，不被 app 导入、不被门禁统计。
2. **旧模块处置**：`service.py/reasoner.py/tool_router.py/matrix_runtime.py/attack_matrix.py/fanout*.py/intent_parallel.py/verifier 旧主路径/engine_timeout` 等逐文件列依赖；纯工具（pivot、network、asset 解析等）迁到新 runtime/tools 命名空间继续使用，其余移 archive/删除。测试同步迁移：真正仍需要的纯功能测试保留，旧控制面测试标 legacy 不计入产品通过率。
3. **Java**：`TaskTreeService.initialTree` 固定种子删除，新任务树从空开始；`TaskTreeService` 的树/链读接口改为从新 projection 表读取或下线；旧 runtime controller 接口只保留新的消息/event/agent/evidence/finalize；`TaskRuntimeService` 保留任务 CRUD/权限，不再承载第二套执行状态。旧 `task_tree/task_finding` 表数据保留归档但不再作为唯一读写真源。
4. **前端**：删除对旧 `/frontier`、旧 decision/frontier/attempt 端点的调用与 fallback；`TaskTree/DecisionBoard/AttackChainView` 改接新 projection API 或合并成真实 Investigation 面板。
5. **文档**：README/RELEASE/QUICKSTART 改成实际 139 工具、AgentSession、子 agent、状态机、证据账本和真实验收命令；旧 `RELEASE-9.0/FINAL-REPORT/AI-FIRST-REPORT/100%` 文件移 `docs/archive/` 并顶部标注历史，不再被脚本读取为当前分数。`ARTEX` 对照仅作历史资料，不再作 100% 能力口径。

### 3.8 测试与门禁重建

- 删除 `tests/conftest.py` 的 `ALLOW_INTERNAL_TARGETS=1`、`KERNEL_EGRESS_ENABLED=0`、强制 process 等产品绕过；测试需要真执行就用真 runner/真网络；单测如果必须替身，单独标记为 unit，不混入端到端验收。
- `ai_first_acceptance.py` 旧固定 HEAD 基线检查报废；新统一脚本（建议 `scripts/full_repair_acceptance.py`）接受“当前 HEAD + clean working tree”，输出机器 JSON 与原始日志。文档只由测试结果生成，报告审计只做一致性校验不作为通过来源。
- 删除 `ai_first_live_verify.py` 的硬编码 `ok:true`；每个布尔由断言计算。Live smoke 必须断言：请求到达 nonce 服务、HTTP 200/body 含 nonce、task_evidence 多行、按 evidence id 回读同一哈希、AI 回复引用真实证据。
- 旧门禁/报告：`reports/ai-first/ai-first-gate.json` 等归档为历史，不再作为“当前已通过”证据；`coverage_report.py` 不再通过读取 Markdown 自报百分比出分。
- 新验收测试层次：单元/契约（快速）→ 真 MySQL 后端集成 → 真 runner 沙箱 → 真 Docker 栈 live（scripted streaming provider 边界 + 真模型 smoke 各一层）。

## 4. 实施工作包（WBS）

> 全部工作在同一轮完成；以下顺序是依赖顺序和提交内阶段，不要求用户逐段确认。每完成一个工作包先过其局部验收，再进入下一包。

### W0 冻结基线与骨架

- 记录当前 HEAD ce5dd54、审计报告、旧门禁快照归档。
- 新建新迁移、运行时模块、验收契约表；不改运行行为。
- 产出：迁移草稿、模块边界、旧符号依赖清单。

### W1 出网与沙箱直通（M1）

- 全量移除 egress 白名单/拒绝、沙箱 proxy/iptables/unshare-net、execute_code 默认 offline。
- 清理环境变量/Compose；重建 runner/sandbox 镜像和网络。
- 起点验收：真实私网 nonce 目标从 `http_request`/`raw_http`/`sandbox_http`/`execute_code` 四种方式均成功；这是进入后续工作的硬门。

### W2 状态权威与唤醒/收尾

- 后端新增 heartbeat/worker epoch/stop 检查；AgentSession 本地状态映射回后端 waiting_user/paused；postUser/resume 唤醒。
- 实现 Redis wake、RuntimeSupervisor 每任务独立协程、per-task semaphore；更新 Reaper。
- 实现 `finish_task`、报告 finalize、stop 协作取消、重启恢复策略。
- 验收：长任务心跳保活、等待用户不回收、消息秒级唤醒、停止后不再写证据、finish 后 DONE+报告。

### W3 证据账本与真实投影

- 新增 task_evidence/task_agent/task_attempt 等迁移与内部/公共 API。
- Kernel/Executor 统一 ObservationRecorder；接入所有工具返回路径（含错误/超时）。
- 删除 initialTree 固定种子；tree_update/finding 改新账本；报告只读新账本。
- 前端改读真实 attempts/evidence/agents；删除 fallback/假状态；删全部 AI 味文案。
- 验收：每次工具调用有 evidence/attempt；无证据 finding 被拒；新任务树为空直到真实产生数据；页面截图与 nonce 证据一致。

### W4 真正子 agent 并行

- 实现 SubagentManager/SubagentSession、spawn/wait/send/cancel/list 工具、DB 生命期与结构化结果。
- 事件/消息带 agent_id；子 agent 独立上下文/预算；父可并行推进；失败隔离、取消、幂等证据。
- 前端执行单元面板。
- 验收：3 个子 agent 访问带延迟的不同 nonce 端点，时间窗重叠、总耗时近 max 而非 sum；每个证据带正确 agent_id；杀掉/取消一个其余完成；父汇总含真实 evidence id。

### W5 流式模型与实时聊天

- LLMClient streaming tool_call 聚合；AgentSession delta 事件；Redis/SSE 推送；前端增量渲染与重连续传。
- 聊天窗真实工具进度行；消息事件驱动唤醒与任务运行中注入边界。
- 验收：首 delta 在最终文本完成前到达；拼文与最终 message 一致；重连不重不漏；工具执行中聊天有真实进度；消息唤醒 p95 小于 1 秒（调度加模型首调用前等待，不含模型自身耗时）。

### W6 旧控制面清场与文档重写

- 完成旧模块依赖闭包、归档/删除、路由/导入/前端清单清空。
- README/RELEASE/QUICKSTART 与历史文档重写/归档。
- 旧门禁脚本/报告退出当前验收。
- 验收：生产 import 无旧 Reasoner/ToolRouter/ReasoningRuntime；`/docs` 无旧 endpoint；worker 仅 AgentSession；coverage 不统计 legacy；文档事实与代码一致。

### W7 全量回归与真实 live 验收

- 跑新验收全部层级；真实 Docker 栈、真模型 smoke（含流式、子 agent、证据回读）。
- 修复回归；整理最终验收 JSON/截图/日志。
- 验收：FULL-REPAIR 验收文档所有自动项 PASS；无跳过的硬项；旧测试通过率不再作为主指标。

## 5. 关键文件改动地图（初版，实施中据依赖闭包修正）

| 领域 | 主要文件 |
|---|---|
| 出网 | `ai-platform/app/security/egress.py`, `kernel/policy.py`, `agent/executor.py`, `runtime/agent_session.py`, `sandbox/{manager,client,bwrap,runner_api,egress_proxy}.py`, compose env |
| 状态/唤醒 | `backend/.../TaskRuntimeServiceImpl.java`, `TaskMessageService.java`, `TaskRuntimeController.java`, `InternalTaskRuntimeController.java`, `TaskRuntimeReaperTask.java`, `ai-platform/app/runtime/{agent_session,worker}.py`, new `supervisor.py`, Redis worker |
| 证据/投影 | `backend/.../TaskTreeService.java`, `TaskVerificationService.java`, new migration V43+, new Java evidence/agent services/controllers, `ai-platform/app/kernel/invoke.py`, `runtime/agent_tools.py`, `agent/executor.py`, `agent_builtin_tools.py`, `report_tools.py` |
| 子 agent | new `ai-platform/app/runtime/subagents.py`, changes to `agent_session.py`, `agent_builtin_tools.py`, `agent_tools.py`, backend task_agent API, Vue agent panel |
| 流式/聊天 | `ai-platform/app/llm.py`, `agent_session.py`, backend SSE controller, `frontend/src/components/TaskConversation.vue`, `utils/taskStream.js`, `utils/taskState.js`, nginx |
| 前端 | `views/{Overview,Welcome,Settings,TaskDetail,AiScan,ScanDetail,Logs,Monitor,Assets,Findings,Vulns,ScanTasks,Tasks}View.vue`, `components/{TaskTree,DecisionBoard,AttackChainView,TaskConversation,TaskTimeline,AuthPanel}.vue`, API clients |
| 清理 | `ai-platform/app/runtime/__init__.py`, `worker.py`, `routers/runtime.py`, `main.py`, old runtime modules → `reference/legacy`/archive, backend old runtime routes, `scripts/ai_first_acceptance.py`, `scripts/ai_first_live_verify.py`, `tests/conftest.py`, README/RELEASE/docs |

## 6. 风险与控制

| 风险 | 影响 | 控制 |
|---|---|---|
| 去出网策略后工具/沙箱仍有隐藏拒绝 | M1 过不了 | 以四种放行路径真实 nonce 请求为硬门，不以单测通过为准 |
| 沙箱代理 PermissionError 根因不只权限位 | 联网仍失败 | 彻底不用代理/iptables，直通网络；若 runner 仍失败，保留真实错误并修到直连成功 |
| 同时改状态机和前端引发回归 | 页面/任务乱 | 先做后端状态权威 + API 契约测试，再改前端；不用旧 fallback 过渡 |
| 证据写入放大 DB/上下文 | 慢或爆库 | 原始大结果 artifact 化，DB 存摘要+哈希+引用；模型只拿必要摘要+id，全文可按需取 |
| 子 agent 爆炸/死锁/重复写 | 资源失控/数据脏 | 并发上限、预算/轮次、幂等键、取消/超时、失败隔离；先脚本化确定性验收 |
| 流式 tool_calls 聚合兼容性 | 工具调用丢失/错序 | 按 OpenAI delta index 聚合，最终组装后再执行；单测覆盖跨 chunk/中断/多 tool/重连 |
| 清理旧代码误删仍在用纯功能 | 工具失灵 | 先做符号/import/调用闭包；纯功能迁新命名空间并保留测试；分模块删 |
| 改动量大导致验收遗漏 | “又全绿但坏” | FULL-REPAIR 验收逐项映射测试命令与原始证据；生产同配 live 为最终门 |

## 7. 完成定义

- 本计划 W0–W7 全部完成并留下对应代码、迁移、测试、日志、截图、验收 JSON。
- [FULL-REPAIR 验收文档](acceptance/FULL-REPAIR-ACCEPTANCE-2026-12-17.md) 中所有自动项 PASS，无硬项豁免。
- AIAS 真实 Docker 栈上：一个新建任务能对私网非 loopback 目标完成工具请求→证据落库→API 回读→界面真实显示→报告引用；并行子 agent 产生重叠时间窗的证据；聊天流式首字在最终完成前出现。
- 旧控制面不再被生产加载/路由/前端依赖；旧 100%/40/40 报告退出当前验收；README 等当前文档与代码一致。
- 工作树改动可审计；不偷偷提交/推送，除非用户另行要求。
