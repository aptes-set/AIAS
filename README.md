# AIAS（AI-native security testing platform）

自托管的授权安全测试平台：AI runtime 直接调用工具执行，结果实时写入任务账本；Web 控制台只展示真实状态、工具调用和证据。

> 仅用于你拥有或已获书面授权的目标与实验环境。

## 当前运行形态（FULL-REPAIR，2026-12-17）

- **唯一默认大脑**：`ai-platform/app/runtime/agent_session.py` 的 `AgentSession`。旧的 Reasoner/ToolRouter/ReasoningRuntime 不再由默认 worker 或主路由加载。
- **工具面**：内核注册工具 + 6 个任务/子 agent 设施工具 + `skill_read`，当前约 145 个；全部通过原生 function calling 暴露，不排名/不隐藏。
- **出网**：不再有 host/IP 白名单或私网拒绝。任务一旦建立，HTTP、原始报文、扫描工具、浏览器、代码沙箱直接访问目标；只保留 URL 语法、超时和资源上限。
- **沙箱**：process 与 runner 后端都允许联网；runner 不再安装 egress iptables、不要求代理白名单、不对网络命名空间 `--unshare-net`。
- **证据账本**：每次工具调用（成功、失败、超时、参数错误）由执行器自动写入 `task_evidence` 和 `task_attempt`，带 `agent_id`、`tool_call_id`、`content_sha256`；模型工具结果回传真实 `evidence_id`。
- **Finding**：`confirmed` 必须引用至少一条属于当前任务的 evidence，否则后端拒绝；`ai_verdict` 与 `verification_level` 分列，AI 结论不冒充独立验证。
- **任务状态**：Java backend `task` 为唯一状态权威。worker 周期写 `heartbeat_at`；`waiting_user`/`running`、heartbeat、Reaper、stop 边界检查都在同一条链上。用户消息写入 `task_message` 后经 Redis wake 立即唤醒。
- **真正子 agent**：主 agent 可 `spawn_agent` 多个独立 `SubagentSession`（独立上下文、预算、工具循环、结构化结果），用 `wait_agent` 汇合、`send_agent_message`、`cancel_agent`、`list_agents`；结果带各自 evidence id，不生成独立报告文档。
- **流式对话**：LLMClient `chat_with_tools_stream` 按 OpenAI SSE delta 聚合内容/推理/工具调用；`AgentSession` 发 `assistant_delta` 事件，聊天窗增量显示，最终只落一条 message。
- **真实前端**：概览/任务详情/资产/漏洞/日志/监控只读真实 API；任务详情读 `/api/v1/tasks/{id}/investigation`，展示 agents、attempts、evidence、hypotheses、findings；无固定 H1 模板、无假 0.500、无假 LOW、错误不再伪装空态。

## 架构

```text
Vue 3 控制台 ──HTTP/SSE──> Spring Boot backend（task / message / event / evidence / agent / finding / report）
                                  │
                                  └──> FastAPI AI 中台
                                         RuntimeWorker
                                           └─ AgentSession（主 agent）
                                                ├─ Kernel ToolExecutor ──> ObservationRecorder
                                                ├─ SubagentSession × N（独立 asyncio task + 信号量）
                                                └─ LLMClient streaming
```

数据：MySQL 8（Flyway V1–V44）、Redis 7（缓存/唤醒/租约）、RabbitMQ、Qdrant；10 个 Compose 容器。

## 证据与任务接口

- `GET /api/v1/tasks/{taskId}/investigation`：`{task, agents, attempts, evidence, hypotheses, findings}`，前端唯一任务详情数据源。
- `POST /api/v1/tasks/{taskId}/messages`：用户消息；等待用户时自动转 running 并唤醒。
- `POST /api/internal/v1/tasks/{taskId}/heartbeat`：worker 心跳，返回状态/stopRequested。
- `POST /api/internal/v1/tasks/{taskId}/observations`：工具 observation 落 evidence/attempt。
- `POST /api/internal/v1/tasks/{taskId}/agents`：主/子 agent 生命期与结果。
- `POST /api/internal/v1/tasks/{taskId}/complete`：AI `finish_task` 成功收尾（final 报告→done）。

## 验收

- 任务计划：[docs/PLAN-MASTER-2026-12-17-FULL-REPAIR.md](docs/PLAN-MASTER-2026-12-17-FULL-REPAIR.md)
- 验收合同：[docs/acceptance/FULL-REPAIR-ACCEPTANCE-2026-12-17.md](docs/acceptance/FULL-REPAIR-ACCEPTANCE-2026-12-17.md)
- 机器门禁：`python scripts/full_repair_acceptance.py`（见该脚本与 `reports/full-repair-2026-12-17/`）
- 真实私网 smoke：`python scripts/full_repair_live_smoke.py --target http://host.docker.internal:18999/nonce/x`

历史 9.0 / AI-first 报告（97 工具、100% 覆盖、旧 40-40 门禁）仅作历史资料，不代表当前运行形态。

## 已知边界

- 当前为单机、单租户内网部署；多副本并发写需要共享账本。
- 出网白名单已按产品要求移除；平台不再以 URL/IP 方式阻止工具访问内部或元数据地址，部署网络隔离由使用环境负责。
- 浏览器/子 agent 的并行度受模型额度、工具超时和 `AIAS_SUBAGENT_MAX_CONCURRENT` 限制。

## License

Apache-2.0，见 [LICENSE](LICENSE)。
