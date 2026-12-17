# AI-First 主循环改造提示词（2026-12-15，v2）

> 本提示词取代 [上一阶段边界修复提示词](PROMPT-NEXT-BOUNDARY-REPAIR-2026-12-15.md) 中关于 AI 行为、推理方式、工具路由、树/矩阵调度与验证门禁的部分。旧提示词和 [旧验收文档](acceptance/NEXT-BOUNDARY-REPAIR-ACCEPTANCE-2026-12-15.md) 的 W1–W5 只保留为历史记录；新窗口不得拿“CALLSITE 20/20 / 4175 条旧测试”作为本次 AI-first 改造的验收目标。

```text
你是接手 D:\projects\AIAS 的修复工程师。工作目录 D:\projects\AIAS（Windows / PowerShell）。这是一次方向性纠正：把 AI 从“被本地规则驱动的填表器”恢复成“项目里的专家大脑”。直接实现、测试、留证；不要停在方案。

## 先读、先确认

1. 硬验收合同：`docs/acceptance/AI-FIRST-2026-12-15.md`。其中每个 M 项都必须满足；任何一项未过、未执行、用计划/文档冒充，总体判 FAIL。不得删改该验收文档降低标准。
2. 读 `docs/PROMPT-AI-FIRST-2026-12-15.md`（本文件）和 `docs/acceptance/AI-FIRST-2026-12-15.md`，再看当前代码。旧 `docs/acceptance/NEXT-BOUNDARY-REPAIR-ACCEPTANCE-2026-12-15.md` 中凡与本合同冲突的约束（例如“Verifier 必须阻断 confirmed”“worker 用 frontier/matrix 自动推进”“工具只看 top-k”）全部作废，不得为了旧门禁而保留认知限制。
3. 当前仓库约为 HEAD `82f094d`，可能有更新；先 `git status --short`、`git log -1`。已有未提交改动不得 revert/reset/checkout。不要把旧 W1–W5 代码或文档破坏后假装完成；旧控制面要按本合同真正退出默认路径。
4. 不改模型 API/provider 配置来“调聪明”：用户已把 AIAS 接到与 ARTEX 相同的模型 API。问题在 harness，不在模型。

## 用户反复强调、必须写进实现的四句话

- **AI 是请来的专家，工具是给它配套的设施。** 所有工具都要让 AI 知道存在、可以调用，不是反过来让工具/注册表/调度器限制 AI。
- **AI 的推理能力在正常工作中不受拘束。** 不强制固定 JSON、不禁止推理、不强制 hypothesis/capability/next_action、不用 top-k 或域过滤替它选工具。
- **用户可以在任务对话框里和 AI 直接对话、随时提要求、问当前证据；AI 也可以主动对用户说话、提要求。** 对话不是另一个聊天机器人，是同一个任务的同一条 AI 会话。
- **本地自研规则只做兜底、记忆、执行和事后记录，永远不冒充大脑。** 上下文压缩、树突假设、攻击矩阵、Verifier 都是防幻觉/可追溯设施，不能替 AI 决定下一步，也不能否决 AI 的结论。

## 当前错误现状（不要继续沿用它）

- `app/runtime/reasoner.py` 强制每步只返回固定 JSON，禁止 chain-of-thought，要求固定 `current_hypothesis`/`required_capability`/`next_action`，再让运行时用规则编译工具参数。
- `app/runtime/tool_router.py` 默认 top-8 工具路由，有固定 capability 枚举/域过滤；模型看不到完整工具面。
- `app/runtime/worker.py` 默认 `RUNTIME_BUDGET_MODE=continuous`，frontier/matrix/预算自动把任务续下去；`ready_to_report` 只写事件，不真正让 AI 停下；模型不能输出一句普通话结束这一轮。
- `app/runtime/matrix_runtime.py` 和探索图接线把 cell/frontier/intent 变成自动调度指令，worker 每步替 AI 决定；攻击矩阵是 AIAS 自加的，ARTEX 本身没有。
- `app/runtime/verification_gate.py`、后端 `TaskVerificationService`/V40 验证门禁会把无服务端 proof 的 high/critical finding 降级或拒绝。
- `POST /api/v1/chat` 只是 RAG 知识问答，不连接任务会话；用户无法问正在跑的任务“现在证据是什么”，AI 也无法主动找用户。

## W1. 唯一控制面：AI-native AgentSession

1. 默认任务执行只允许一个驱动器：AI-native AgentSession。它可以实现为现有 worker/service 内部的新循环，但不得在旧 reasoner/worker step 之外并行挂第二套能推进同一任务的驱动器。
2. 使用现有 `app/llm.py` 的 `chat_with_tools()` 或等价原生工具调用协议；不强制一个 JSON 决策帧，不禁止推理，不再要求 `required_capability`/`current_hypothesis`/`next_action`/`expected_result` 这套填表结构。模型返回的自然语言、工具调用以及工具结果都保留在该任务会话中。
3. 一轮里模型可以调用任意多个工具（按模型 API 支持顺序/并行）；结果原样或带完整原文引用回到会话，模型继续决定。模型输出普通文本、调用 `ask_user`/`say_to_user` 或显式结束，表示这一轮交给用户；运行时不自动替它发起下一轮，不因 frontier/matrix/预算续命而把它叫醒。常驻 worker 循环可以保留，但它只负责执行模型发出的动作和等待事件，不是第二决策者。
4. 删除/旁路旧固定 reasoner、ToolRouter 选工具、强制 hypothesis、矩阵/探索图自动调度；旧文件、旧 prompt、旧测试按 W4 退出默认路径/归档。不得留下一个默认开启的旧路径和新的 AgentSession 同时写同一个任务。
5. 回归验证必须证明：同一任务只出现一个循环/一个写会话者；旧 reasoner/tool_router/matrix 推进不在默认调用链；日志/trace 可证明下一步是 AI 工具调用或 AI 文本，不是 worker 造的计划。

## W2. 全部工具让 AI 知道、由 AI 调用

1. 将一个统一工具目录交给 AI：kernel registry、custom tools、MCP 已发现/启用工具、skills（`skill_read` 等）全部进入同一原生工具定义/目录。AI 知道每个工具的名称、用途、参数；长 schema 可以目录索引 + AI 主动查看完整 schema，但**运行时不得 top-k、capability 枚举、域过滤或静态白名单替它选**。
2. 取消 `disabled_tools` 三轮 autodisable、强制 `required_capability`、ToolRouter 结果截断等限制。参数错误/命令不存在/网络失败作为工具结果返回 AI，由 AI 自己重试或换工具。
3. 所有工具调用走现有 kernel/registry/custom/MCP/skill 执行路径；运行时只做真实执行前置条件（参数可解析、程序存在、网络可达、与真人专家同等的任务权限）。不增加“模型行为审批”或隐藏工具资格门。
4. `finding_create`、`finding_update`、`report_finalize`、PoC 创建、任务状态/树/矩阵工具都是普通工具：AI 的输出状态按 AI 说的保存，不因本地 critic/verifier/proof/矩阵未满足而降级或拒绝。高风险/严重级也听从 AI 的 confirmed 结论；独立验证只能作为旁边记录。
5. 必须证明一个**旧 top-8 之外/少见工具**可以被 AI 直接看见并调用；必须证明工具报错后 AI 得到错误并可换工具，运行时没有自动禁用或隐藏。

## W3. 任务对话框 + AI 能主动说话/提要求 + 能问当前证据

1. 新增任务级消息通道（数据库表/迁移或持久化消息存储、发送/分页读取/流式接口、前端任务详情对话框）。消息在同一任务的 AgentSession 会话里，不是第二个 RAG/聊天机器人，也不是只在前端显示日志。
2. 用户消息在 AI 运行时也能进入会话：下一次模型调用能看到未读用户消息；用户可问“现在证据是什么”“先停下/换个方向/继续”，AI 可以即时回答、调用工具查当前证据，或调整正在做的事。不要要求用户先停任务才能对话。
3. 提供 AI→用户工具：`say_to_user`（发送进度/结论/问题）和 `ask_user`（明确提问、请求凭据/选择/输入）；工具调用结果写入前端对话框，并可被下一次用户回复继续。AI 自己也必须能在普通文本里对用户说话。待用户回答与否由 AI 决定，不用 worker 强制切换状态。
4. 提供实时证据/状态查询工具并接入真实数据源：`evidence_query/evidence_get`、`task_state_get`、`asset_query`、`exploration_get`、`report_draft`（名称可调整，但必须可用）。用户问当前证据时，AI 不依赖预裁剪 summary，能查原始 evidence id、工具结果、资产/探索图后回答并给出引用。
5. 端到端行为测试：真实 worker/会话循环 + 真实消息存储 + 真实证据查询（LLM 可只在外部 API 边界用确定性 fake 驱动）；测试用户在任务运行中发消息、AI 在会话中收到并调用查询工具、AI 用消息工具回答/反问、用户回答后 AI 继续；另测前端对话框能发送/显示这些消息。

## W4. 双图、上下文、树突假设、Verifier 全部降为记忆/兜底

1. **双图**：保留 AssetGraph（资产事实）和 ExplorationGraph（意图/目标/证据/活动/血缘）存储与接口，但它们是 AI 的记忆工具，不是控制器。AI 可查询/写入/忽略/改写图；worker 不再自动 `claim_next`、强制 frontier、注入矩阵 cell、强制 anchor 当前 AI 步骤。攻击矩阵保留为可选 AI 工具/看板，不是调度循环。
2. **上下文压缩**：完整任务对话和原始工具结果进入持久会话/事件存储；只有接近模型上下文窗口时才压缩，压缩产物只是摘要/索引，原文和原始证据可被 AI 用工具回读。不得把初始 payload 预先裁成 frontier/evidence_digest 小块、不得静默丢弃原始结果或禁止 AI 读取。
3. **树突假设/探索图**：AI 可以按自己的思路分支、否定、合并、跳过、改写假设；探索图只负责防忘、血缘和可追溯，永不强制“当前只有一个 hypothesis”或替 AI 选下一步。矩阵同理。
4. **Verifier/EvidenceProof**：改为可选第二意见/事后审计。保存 `ai_verdict`（AI 自己写下的状态）和可选 `verifier_verdict`；verifier 不阻断工具、不阻断 `finding_create`、不降级、不拆掉后端 confirmed。删/旁路 V40 强制 `VERIFICATION_REQUIRED`；保留的 proof/verifier 仅是额外字段/旁路告警。evidence proof 若保留持久化，不得成为确认前提。
5. **兜底**：LLM API 错误、进程/网络/工具故障、上下文超窗、资源耗尽时，运行时可以暂停并把真实错误/状态发到 UI 等用户处理；但不得回退到本地确定性规划器/固定 JSON 机器人来替 AI 决策，也不得用预算耗尽作为常态续命/终止决策。
6. 旧 Verifier gate、矩阵自动排程、固定假设、预裁剪上下文等旧测试和契约按新合同更新/退役；不得为了保留它们而重新加约束。

## W5. 验收、文档与留痕

1. 新增机器可复跑的 AI-first 行为验收（建议 `scripts/ai_first_acceptance.py` 或在 `acceptance_gate.py` 中新增 `AI_FIRST`，配套 `docs/acceptance/ai-first-contracts.json`），每个合同必须有真实行为测试节点并运行；不能只查 import/符号。旧 CALLSITE 契约中与 AI-first 冲突的条目要删除/标记 superseded/改写，不得拿旧 20/20 冒充本次合格。
2. 写 `docs/AI-FIRST-REPORT-2026-12-15.md`：逐项列出 M 项 PASS/FAIL、准确命令和关键输出、改动文件、旧控制面处置、测试增删改清单、未验证项。报告不得只用文字总结。
3. 最终必须跑并记录：新 AI-first gate/验收、全量 pytest（0 failed）、关键 AI-first 行为测试、前端构建（若改 UI）、backend 编译/迁移/相关测试（若改后端）；旧测试被删/改写必须逐条说明为什么防的是错误约束。
4. 不改模型配置来伪造智能；不删除/跳过/弱化仍正确的安全/数据测试；不 commit/push（除非用户明确要求）。

## W6. 前端 SSE 修复（必须一起做，不能跳过）

现状：前端任务事件流在真实页面上显示大量“横线/占位符”，用户看不到 AI 的真实推理、工具调用、状态和回复。这不是 UI 小问题，必须按真实链路定位并修好；只改 CSS、把横线藏起来或换静态占位不算完成。

1. 相关代码至少包括：`frontend/src/utils/taskStream.js`、`frontend/src/components/TaskEventStream.vue`、`frontend/src/views/TaskDetailView.vue`、`frontend/src/utils/taskState.js`，以及后端 SSE 输出 `backend/src/main/java/com/sentinel/sentinel_x/controller/TaskRuntimeController.java` 的 `/api/v1/tasks/{taskId}/events/stream`。用真实本地前端 + 真实后端（或协议级本地 SSE fixture 加真实浏览器/组件渲染）复现“全是横线”，在报告里写清实际根因，不许猜一个原因就交差。
2. SSE 协议必须前后端对齐并健壮：
   - `id:` / `event:` / 多行 `data:`、`payload` JSON（字符串或对象两种形态）、`createdAt`、`done`、心跳/注释行；
   - UTF-8 多字节字符可能被 TCP 分片截断；CRLF/LF、半帧、帧间空行、尾部 flush 都必须正确解析；
   - `since` / `Last-Event-ID` 续传不丢事件、不重复已显示事件；断开自动重连，重连失败走轮询兜底；`done` 后停止重连；
   - 检查代理/后端压缩或缓冲（`X-Accel-Buffering`、`Cache-Control`、`Content-Type`、流式 flush），确保事件不是攒到结束才到。
3. 页面必须渲染真实内容：`thinking`、`action`、`observation`、`evidence`、`state_changed`、工具调用/结果、AI 文本/增量回复等事件要显示实际文本/载荷/关联 ID；缺失字段显示明确空状态或原因，不能用 `—`/横线伪装成有内容；长文本/JSON/Markdown/代码块可读。任务详情页事件流、总览最近活动、任务对话框都必须显示同一份真实会话数据，不能说“全是横线”。
4. 必须新增自动测试：
   - 前端 parser 单测：CRLF、多行 data、注释心跳、UTF-8 中文/emoji 被分片、单帧跨多个 chunk、多个帧粘在一个 chunk、末尾 flush；
   - 真实协议/端到端测试：后端或本地 SSE fixture 发出中文、推理文本、工具调用、payload、状态变化、done；前端真实 `createTaskEventStream` 消费并渲染，不是 mock `createTaskEventStream` 整段；
   - 重连续传：拿 Last-Event-ID/since 后只补新事件、不重复；断线→轮询→恢复流；
   - DOM/组件断言：有真实 payload 时页面显示该文本/事件类型/时间/引用，不得显示 `—` 横线占位或空行；负向测试保留一个真正缺字段的事件，确认显示明确“暂无内容/字段缺失”，而不是把缺失伪装成正常内容；
   - 前端 `npm run build` 通过；报告贴出真实命令与输出。

## 范围与体量

这是中等规模的控制面改造，不是全仓重写：当前 runtime 约 3.6 万行，但工具实现（约 1.2 万行 agent 工具）、扫描器、MCP/skills/custom runtime、资产/探索图存储、SQLite/backend 基础设施保留。集中改约 20–30 个核心文件：新 AgentSession/原生 tool loop、任务消息 API/前端对话框、工具目录适配、旧 reasoner/tool_router 退出、Verifier/后端门禁降级、双图/矩阵调度解除、SSE 修复、测试重写。预估完整约 10–17 人日，另加 SSE 修复约 1–2 人日；生产代码新增/修改约 1,600–2,900 行、测试约 1,600–3,200 行；最小可用（AI 自由调用工具 + 对话/问证据/提要求 + 验证不阻断 + SSE 可见）约 6–9 人日。不得为了赶时间保留两套控制面或把旧约束换皮保留。
```

> 发送方法：把围栏内整段复制给新窗口。新窗口会和本文件、`docs/acceptance/AI-FIRST-2026-12-15.md` 在同一仓库工作。
