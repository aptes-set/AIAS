# AIAS 7.0 全量系统审计

> 历史审计（2026-11-01）。当前状态以 [../00-CURRENT-STATE.md](../00-CURRENT-STATE.md) 为准；本文只保留证据与根因分析。

- 日期：2026-11-01
- 仓库：`D:\projects\AIAS`
- 模式：只读代码审计，不修改业务代码
- 范围：AI-Core、TaskRegistry、报告、树突/DAG、工具、浏览器/证据、知识/学习、backend/frontend 契约、安全、测试、部署
- 结论级别：**当前版本可以作为原型/内部演示，不满足“LLM 全程主导、可长期自主运行、可学习、可审计”的产品要求**

---

## 0. 快速结论

当前最严重的问题不是单个工具或单个页面，而是**多个控制面没有统一**：

1. **两套 Agent 体系并存**
   - 5.0 LLM 主循环：`ai-platform/app/agent/planner.py`
   - 6.0 四 Agent/DAG/攻击树：`ai-platform/app/agents/orchestrator.py`、`runner.py`、`attack_tree.py`、`dag.py`
   - 默认入口切到了 LLM-Core，但 findings、DAG、branch、attack state 仍属于旧 Orchestrator。
   - 结果：LLM-Core 没有真正的 finding/DAG/分支闭环，旧能力在默认入口不可见。

2. **任务状态机不完整**
   - `AgentTask.state` 仍按 `running/done/failed` 设计，后来补了 `paused/stopped`。
   - 没有 `finalizing`，没有统一的 `waiting_user / waiting_captcha / waiting_approval`。
   - 停止、取消、报告、恢复之间没有闭环。

3. **报告和 thinking 是两个断开的通道**
   - LLM 写出的最终报告经常以 `thinking` 事件出现。
   - 只有特定条件才发 `report` 事件；停止/取消不会自动生成报告。
   - 报告页因此为空。

4. **树突只是前端展示**
   - `frontend/src/components/BranchDag.vue` 从事件流画图。
   - 它不向 planner 回写“这个分支已失败”。
   - `agents/dag.py` 有 CAS/attempts，但默认 LLM-Core 不调用它。
   - 因此树突无法防止死循环。

5. **没有真正的自学习**
   - 有静态 RAG、人工贡献接口、手动规则生成。
   - 没有任务完成自动提炼经验、自动入库、跨任务召回、反馈权重。
   - 用户对话只影响当前 prompt，不持久化。

6. **任务 ID 契约分裂**
   - LLM-Core：UUID 字符串。
   - Backend 大量接口：Long。
   - 已修 Finding page/list 的一个点，但 Approval、Checkpoint、AttackState、攻击树等仍有 Long 假设。
   - findings 表没有 LLM-Core 的记录，默认入口找不到“确认发现”。

7. **上下文/证据会被截断**
   - `MAX_TOOL_RESULT = 32000`
   - `MAX_EVENT_CHARS = 16000`
   - `MAX_EVENTS = 1500`
   - 长任务早期证据会被丢弃，LLM 和报告看到的不是完整证据。

8. **工具编排仍是“工具很多 + 模型自己猜”**
   - 81 个工具、`tool_search`、核心工具集只是开始。
   - 没有统一的 Observation 类型、工具前置条件、失败语义、动作去重、分支淘汰。
   - 没有“工具调用必须绑定假设”的硬约束。

---

## 1. 需求基线 vs 当前实现

### 1.1 用户确认的核心要求

- 用户给 URL，LLM 是测试主体。
- 5.0 LLM 主循环是核心，不是兜底。
- 浏览器/工具/证据/审批/断点全部是 LLM 的工具。
- 用户可干预、暂停、给验证码/账号。
- 扫描、测试、利用默认执行；只有验证码/账号/2FA 等需要人工。
- 不要步数上限；用户停止、目标不可达、真正穷尽才结束。
- 五维分析是加到原报告，不是替换。
- 树突要防止死循环，而不是只画图。
- 平台要能学习、增加新漏洞知识。
- 平台要自己把题打出来，不能靠人工结果冒充。

### 1.2 文档层面的冲突

| 文档 | 说法 | 问题 |
|---|---|---|
| `README.md:3` | 本版完成 P1–P7 内核/域能力/CTF 编排/安全升级 | 与路线图冲突 |
| `docs/AI-CAPABILITY-ROADMAP.md:3,9` | P4–P8 未开工；P2 知识层仅第一/二波 | 7.0 的“完成 P1–P7”无法从该基线推出 |
| `docs/audit/P1-P7-FINAL-STATUS.md` | P1–P7 完成、测试全绿 | 以单元测试/本地 lab 为主，不等于产品闭环 |
| `docs/p0/07-CAPABILITY-LEDGER.md` | 多项仍是 🟨/🟡，如工作记忆、知识采集、工具元数据 | 能力台账与 README 口径不一致 |

**结论：当前项目最大的治理问题是“完成”的定义不统一。**  
代码、测试、lab、产品闭环、用户验收是五件事，文档把它们混成了一件。

---

## 2. 架构审计

### 2.1 当前默认入口

```text
frontend AiPentest
→ /api/ai/pentest/start
→ ai-platform app/routers/agent.py start_task
→ app/agent/planner.py run_agent
→ TaskRegistry
```

### 2.2 旧 Orchestrator 入口

```text
/api/ai/orchestrator/start
→ app/agents/runner.py start_pentest
→ app/agents/orchestrator.py
→ Recon/Planner/Exploit/Review + DAG + attack tree + FindingPersister
```

### 2.3 关键问题

- 两条链路都还在，但默认入口只走 LLM-Core。
- `runner.py`/`orchestrator.py` 里的 findings、attack state、branch verification、reflection、DAG 没有接到 LLM-Core。
- LLM-Core 没有调用 `FindingPersister`，所以默认任务不会产生 backend Finding。
- 前端 `Finding（实时）` 对 UUID 任务直接跳过轮询，进一步证明两边没有打通。

**这不是“功能多”，而是“功能分叉”。**

---

## 3. P0 级缺陷

### P0-01 报告收尾失败

**证据**

- `ai-platform/app/agent/planner.py`：`if not tool_calls` 分支中，没有 flag 时强制继续；有 flag 才 `yield report`.
- `ai-platform/app/agent/planner.py`：`content` 会先作为 `thinking` 发出。
- `ai-platform/app/agent/task_registry.py:323`：只有 `mark_done()` 才写 `task.report`。
- `ai-platform/app/routers/agent.py` stop：取消 asyncio task，`mark_stopped`，不生成报告。

**现象**

- LLM 在思考里写了完整报告。
- 报告页为空。
- 用户点停止，任务状态变 stopped，但 `task.report` 仍为空。
- `run_agent_in_background` 在正常退出但没 report 时把任务标记失败，而不是收尾报告。

**影响**

- 用户无法获得最终交付物。
- 所有“报告/五维/证据链”能力在停止场景失效。

**目标态**

- 任何终止路径都必须进入 `finalizing`：
  - flag 成功
  - 用户停止
  - 目标不可达
  - 真正穷尽
  - 异常降级
- `finalizing` 必须生成：
  - 保留 LLM 原始正文
  - 五维分析
  - 证据链
  - 未验证项
  - 停止原因
- 写入 `task.report` 并发 `report` 事件。

---

### P0-02 死循环：没有尝试记忆，树突不参与决策

**证据**

- `planner.py` 没有 `action fingerprint`、没有 `attempts`、没有 `dead branch`。
- `NO_PROGRESS_LIMIT = 0`。
- 没有 flag 时使用 `tool_choice="required"`，强制模型继续调工具。
- `TaskRegistry.hypotheses` 只在工具结果带 `hypothesis_id` 时追加，planner 不读取它做决策。
- `agents/dag.py` 有 CAS/attempts，但 LLM-Core 不调用。
- 前端 `BranchDag.vue` 从 events 构图，不回写。

**现象**

- 同一工具、同一参数反复调用。
- 用户说“停止”，模型继续自问自答。
- 树突看起来有分支，但没有“DEAD”状态驱动下一步。

**根因**

> 当前实现把“不允许停”误解成“无脑继续”。
> 真正的“不允许停”应该是“没有成功就换方向”，不是“重复同一个方向”。

**目标态**

- 每次工具调用记录：
  - `tool`
  - canonical args hash
  - result hash
  - evidence id
  - hypothesis id
  - outcome（success/fail/unknown）
- 重复调用直接拒绝，返回：
  - “该动作已执行过，结果无变化；必须换工具/换假设/换参数。”
- 每个 hypothesis 有状态：
  - `open / verifying / verified / rejected / blocked`
- 失败分支进入 `dead`，下一轮 prompt 明确列出。
- 树突由后端状态生成，前端只是视图。

---

### P0-03 任务 ID / 数据契约分裂

**证据**

- LLM-Core task_id 是 UUID。
- `ApprovalController.java`：`@RequestParam Long taskId`。
- `CheckpointController.java`：`@PathVariable Long taskId`。
- `InternalAttackStateController.java`：`@PathVariable Long taskId`。
- `FindingController` 只有 page/list 做了 String 兼容，get/transition 仍是 Long。
- 审批表使用合成 Long（UUID 哈希），不是真实任务 ID。

**现象**

- Finding 页 500（已修 page/list，但其他接口仍可能）。
- 审批按 taskId 查询失败。
- checkpoint、attack state、DAG 与 LLM-Core 任务不互通。
- 任务、审批、finding、证据的归属关系混乱。

**目标态**

- 全系统统一 `task_id` 为字符串 UUID。
- 需要 Long 的旧表使用显式映射表，而不是哈希合成。
- 统一：
  - `/api/tasks/{task_id}`
  - `/api/tasks/{task_id}/events`
  - `/api/tasks/{task_id}/report`
  - `/api/tasks/{task_id}/findings`
  - `/api/tasks/{task_id}/approvals`
  - `/api/tasks/{task_id}/checkpoints`
- 所有接口对同一任务 ID 类型一致。

---

### P0-04 默认入口没有 Finding / DAG / 攻击树闭环

**证据**

- `runner.py` 使用 `Orchestrator` + `FindingPersister` + `build_attack_tree`。
- `agent/planner.py` 没有 import `FindingPersister`，没有创建 Finding。
- `TaskRegistry` 不保存 finding。
- 前端 UUID 任务跳过 finding 轮询。

**现象**

- 平台“确认发现 0”。
- 报告里没有结构化 Finding。
- Finding 管理页与 AI 任务脱节。
- 旧 6.0 的攻击树/DAG/分支验证在默认入口不可见。

**目标态**

- LLM-Core 的每条确认发现都转换为 Finding：
  - 类型/严重性/标题
  - 证据 exchangeId
  - PoC
  - 置信度
  - 五维
  - 任务/用户归属
- DAG/攻击树与 Findings 同源。

---

### P0-05 停止/恢复/断点不是真状态机

**证据**

- `AgentTask.state` 注释只有 running/done/failed。
- `mark_stopped` 只在 `state == "running"` 时生效；paused 任务停止可能不变。
- `restart_task` 依赖 playbook；LLM-Core 的 playbook 通常为空。
- 前端“继续”是新建任务，不是从上下文继续。
- `resume` 仅恢复 pause，不处理“报告已生成但任务未结束”等中间态。

**现象**

- 停止按钮不可靠。
- 暂停后停止无效。
- 续跑丢失上下文。
- 报告/状态/恢复三者不一致。

**目标态**

统一状态机：

```text
created
→ planning
→ running
→ waiting_user / waiting_captcha / waiting_approval
→ running
→ finalizing
→ done / stopped / failed
```

每次转换持久化，并记录：
- reason
- actor（user/system/policy）
- checkpoint_id
- report_id

---

### P0-06 上下文与证据截断

**证据**

- `planner.py:MAX_TOOL_RESULT = 32000`
- `task_registry.py:MAX_EVENT_CHARS = 16000`
- `task_registry.py:MAX_EVENTS = 1500`
- 事件过大只保留前 2KB。

**影响**

- 长任务早期请求/证据丢失。
- LLM 看到的结果和报告/证据库不一致。
- 代码/JS/HAR 被截断后模型可能得出错误结论。
- 报告无法完整引用。

**目标态**

- 工具结果分两层：
  - `summary` 给 LLM
  - `artifact` 完整落盘/对象存储，带 evidence_id
- LLM 按需 `evidence_get` 拉取片段。
- 不把完整 HAR/JS 塞 prompt。
- 事件保留引用，不保留大原文。
- 报告引用 evidence_id，不复制全文。

---

## 4. P1 级缺陷

### P1-01 工具编排缺少语义层

**证据**

- 81 工具，`tool_search` 只返回 name/description。
- `ToolSpec` 有 risk/side_effects，但没有前置条件、失败语义、证据产出契约。
- `executor` 返回结构因工具而异。
- 没有 `Observation`/`Evidence` 统一类型。
- `tool_search` 只追加 schema，不裁剪。

**影响**

- 模型不会按前置条件选工具。
- 工具失败无法统一升级策略。
- 报告无法统一消费工具结果。
- 工具越多越乱。

**目标态**

- `ToolManifest`：
  - 输入/输出 schema
  - 前置条件
  - 风险/副作用
  - 证据类型
  - 失败模式
  - 适用阶段
- 统一 `Observation`：
  - summary
  - evidence_ids
  - artifacts
  - status/error_code
  - next_hints
- 工具调用必须绑定 hypothesis。

---

### P1-02 浏览器/证据不是“一等公民”

**证据**

- `browser_capture` 在 executor 中，但默认主循环没有自动规划浏览器阶段。
- 浏览器结果 `domText`/`jsContentSamples` 被 `MAX_TOOL_RESULT` 截断。
- 前端只展示事件文本，不能对证据做结构化查看。
- `browser_capture` 单实例、即启即关；长任务/并发资源受限。

**目标态**

- 浏览器 `Observation`：
  - URL/标题/DOM 快照/JS 文件列表/源码 artifact/HAR/console/dialog/storage
  - 每个 artifact 有 ID
- LLM 可以按需读取，不一次性塞满。
- 前端有证据抽屉/源码查看。

---

### P1-03 报告/五维是模板，不是分析

**证据**

- `report.py` 在缺少“## 五位一体分析”时追加固定段落。
- 数据流只是交换数量；代码审计只看工具名；业务与心理只写用户意图。
- 没有从证据中提取业务对象、状态机、信任边界。
- 没有引用具体 JS 行/HAR/请求。

**目标态**

- 五维由 LLM 基于证据生成，模板只做校验。
- 每维包含：
  - 证据引用
  - 假设
  - 已验证/未验证
  - 置信度
- 没有数据就 `insufficient_data`，但不伪造。

---

### P1-04 知识/学习闭环缺失

**证据**

- RAG 存在：`app/kb`。
- 人工贡献存在：`/api/v1/ingest-contribution`。
- 任务完成不会自动 `ingest_contribution`。
- `TaskRegistry.mark_done` 只写 report，不写经验。
- 没有任务后 lesson 提取、embedding、入库、召回。
- 没有成功/失败反馈权重。
- 用户对话 hint 不持久化。

**目标态**

```text
任务结束
→ lesson 提取（LLM）
→ 脱敏/校验
→ 入库 contributions
→ 下次任务按目标特征召回
→ 成功/失败反馈更新权重
```

### P1-05 安全/审批语义冲突

**证据**

- `KERNEL_APPROVAL_ENABLED=0`（按用户要求）。
- `execute_code` / `forge_tool` 自动执行。
- `ApprovalPolicy` 仍存在，但默认不生效。
- `captcha_submit` 在 TOOL_NAMES 中但未注册（`executor.py` 注释）。
- DASCTF submit 429 风控会转 `__pause__`，但没有真正的“验证后重试”字段。

**影响**

- “授权测试自动执行”与“生产安全边界”没有清晰分层。
- 验证码只能暂停，不能完成验证后继续提交。
- 审批中心在默认配置下是空壳。

**目标态**

- 明确授权测试模式 vs 生产模式：
  - 测试模式：扫描/测试自动执行，仅账号/验证码暂停
  - 生产模式：高风险动作审批
- 验证码输入后：
  - 保存 challenge/token
  - 重试提交
  - 失败则再次暂停
- 不再使用合成 taskId 做审批归属。

---

## 5. P2 级缺陷

- 文档/README 声称 P1–P7 完成，路线图说 P4–P8 未开工。
- `.bak` 文件在仓库。
- 5.0/6.0/7.0 三套概念并存。
- 本地 `.env` 有真实 token。
- Docker 镜像与 main 的一致性靠手工。
- 缺少任务级 token/成本观测。
- 缺少 agent loop 指标（重复率、分支死亡率、证据利用率）。
- 测试以 mock/单元为主，缺少 LLM 循环 E2E。
- 前端轮询/事件/报告状态没有统一模型。
- 失败重试只覆盖个别工具，LLM 失败直接结束。
- `run_agent` 正常退出但无 report 会被 mark_failed，语义不清晰。

---

## 6. 功能差距矩阵

### 6.1 按原始 P0–P8 路线图逐项看

| 路线阶段 | 原始要求 | 当前实际 | 差距 |
|---|---|---|---|
| P0 规格/台账 | 109 条能力逐项状态、可验收 | 有台账，但 README 说 P1–P7 完成，路线图说 P4–P8 未开工 | 口径冲突，无法作为交付依据 |
| P1 对话/治理 | Engagement/IntentProfile/Plan；授权/窗口/约束；计划批准 | 有 hint + intent summary + authorizationRef；无完整 Engagement/Plan 实体；审批默认关闭 | 结构化意图/计划/授权未闭环 |
| P2 知识层/现场学习 | 本地知识 + 现场查询 + 引用 + 经验记忆 + 评测 | 静态 Markdown RAG；人工 `/ingest-contribution`；无自动经验/反馈 | 只算“可检索”，不算“学习” |
| P3 原语图/链 | 原语、Gadget、A*/束搜索、失败回溯、工作记忆 | `agents/dag.py`、`attack_tree.py`、`branch_integrator.py` 存在；LLM-Core 不调用 | 图/链不是主循环的一部分 |
| P4 工具工坊/沙箱 | ToolManifest、ToolForge、Browser Agent 接入、资源配额 | 工具有 registry/ToolSpec/沙箱；无统一 Observation/前置条件；browser 非默认阶段 | 工具是“函数集合”，不是“能力图” |
| P5 领域包 | Web/API/云/AD/二进制/逆向/密码/取证/ICS/Web3/社工 | 工具有 81 个，lab 有覆盖；核心首轮只加载 23 个；无域 playbook 路由 | 能力存在，但不可组合/不可发现 |
| P6 学习/评测 | 经验模型、任务后写经验、人工纠正、评测样本 | 无自动 lesson/入库/召回/反馈 | 未实现 |
| P7 CTF 平台 | 登录/选题/附件/solve/submit；只做训练渠道 | DASCTF 适配器 + CTFWorkflow；其他平台无适配；gocaptcha 后不能重试 | 平台绑定单一，提交闭环不完整 |
| P8 性能/可靠性/部署 | 观测、回滚、资源、CI | 本地 Docker + preflight；无 loop 指标、成本指标、CI 可重复证明 | 原型级运维 |

### 6.2 按用户验收语言

| 用户要求 | 当前 | 差距 |
|---|---|---|
| 用户给 URL，LLM 主导 | 默认 LLM-Core，部分通过 | 仍有硬编码 flag 正则、强制 tool_choice、固定工具集 |
| LLM 看网页/JS | browser_capture + fetch_js | 证据截断、无按需 artifact、无 DOM 状态卡 |
| 5.0 主循环 | 已接回 | 没有和 6.0 findings/DAG/attack tree 合并 |
| 用户干预 | UI + queue | 没有 stop intent，停止不可靠 |
| captcha/账号断点 | pause + resume UI | 验证码后不能继续提交，账号/2FA 无专门流程 |
| 无步数上限 | 已取消 | 没有替代的失败分支/换向机制，退化成死循环 |
| 树突防循环 | 前端事件图 | 不参与决策，无持久化分支状态 |
| 五维报告 | 模板补齐 | 不是证据驱动分析 |
| 自学习 | 静态 RAG + 人工贡献 | 无自动入库、召回、反馈 |
| 81 工具 | tool_search | 无前置条件/统一 Observation/去重 |
| CTF 提交 | DASCTF 适配器 | 其他平台无适配；captcha 后不能重试 |
| Finding | 旧 Orchestrator 有 | LLM-Core 不产生 Finding |
| 报告图 | 前端事件图 | 不是后端 DAG；无失败分支 |
| 断点续跑 | 新建任务 | 不是上下文续跑 |
| 审计/证据 | 事件 + http_exchange | 截断、ID 不统一、报告不引用 |

---

## 7. 改完是什么样子（目标态）

### 7.1 统一运行时

```text
TaskRuntime
  task_id: UUID
  state: created/planning/running/waiting_*/finalizing/done/stopped/failed
  goal, target, constraints, authorization
  observations[]
  evidence[]
  hypotheses[]
  attempts[]
  frontier[]
  dead_branches[]
  token_usage
  report_id
```

### 7.2 证据优先

- 所有工具返回 `Observation`。
- 大内容进入 artifact store，prompt 只给摘要 + evidence_id。
- 报告和 finding 引用 evidence_id。
- 前端可按 evidence_id 查看原始请求/响应/JS/HAR。

### 7.3 树突是控制面

```text
Hypothesis H1
  ├─ attempt A1 -> failed -> branch dead
  ├─ attempt A2 -> evidence -> verifying
  └─ child H2
```

- LLM 每轮看到 open/verifying/dead 分支。
- 重复 action fingerprint 直接拒绝。
- 连续失败触发策略切换，不是停止。

### 7.4 报告收尾

- 任何终止都进 `finalizing`。
- LLM 原始正文 + 五维 + 证据链 + 未验证项 + 停止原因。
- 任务停止后 5 秒内报告可见。

### 7.5 学习闭环

```text
task done/failed
→ lesson schema
→ sanitize/dedup
→ contributions
→ retrieve next task
→ feedback
```

### 7.6 统一契约

- UUID task_id everywhere.
- `/api/tasks/**` 统一入口。
- Finding/Approval/Checkpoint/DAG/Report 全部通过 task_id 归属。
- 前端不再出现 UUID/Long 兼容分支。

---

## 8. 修复优先级

### P0（必须先做）

1. 统一状态机 + finalizing + 报告落盘 + stop intent。
2. 尝试记录/action fingerprint + dead branch + 换向策略。
3. UUID 全链路统一 + Finding/Approval/Checkpoint 归属。
4. 证据 artifact 化，停止事件截断造成的上下文丢失。

### P1

5. 树突接 planner（后端状态 + 前端视图）。
6. LLM-Core 接 FindingPersister / attack tree / DAG。
7. 知识学习闭环（lesson → contributions → retrieval → feedback）。
8. 工具 Manifest/Observation/前置条件/去重。
9. 报告五维由证据生成，模板只校验。
10. 验证码/账号/2FA 完整恢复流程。

### P2

11. 跨域 playbook（binary/cloud/AD/ICS/Web3/forensics）。
12. 观测/成本/重复率/分支死亡率指标。
13. E2E 测试、真实目标回归、报告截图。
14. 文档/README/路线图口径统一。
15. 密钥/镜像/部署一致性。

---

## 9. 验收标准

1. 用户说“停止/输出报告” → 5 秒内任务 `done`，报告页有完整报告，包含原文+五维+证据链。
2. 同一工具+参数重复 2 次 → 第 2 次被拒绝，分支标记 dead，下一轮换方向。
3. 长任务 500+ 事件后，报告仍能引用前 50 条证据（artifact ID 不丢）。
4. UUID 任务在 Finding/Approval/Checkpoint/DAG 全部可用。
5. 任务成功/失败后自动生成 lesson 并可被下一任务检索。
6. 报告不出现“思考里有、报告页没有”。
7. 不再出现 `服务器内部错误`。
8. 真实目标：平台自主拿到 flag，而不是人工代打。
9. 测试不只 mock：至少 3 个真实目标 E2E，包含验证码/审批/停止/续跑。
10. README/路线图/能力台账状态一致。

---

## 10. 结论

- 当前版本的核心能力不是“没有”，而是**没有形成统一闭环**。
- LLM-Core 解决了“谁做主驾驶”，但没有解决“状态、证据、分支、报告、学习、契约”六件事。
- 树突不是装饰问题，是**控制面缺失**。
- 自学习不是宣传问题，是**根本没有任务后学习回路**。
- 下一步不应该继续加工具或改 prompt，而应该先做**运行时/状态机/证据/分支**四件基础设施。

> 本次审计未修改任何业务代码。以上为只读代码审计结论。
