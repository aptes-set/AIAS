# AIAS 全面修复验收合同（FULL-REPAIR）

- 状态：**待评审**
- 日期：2026-12-17
- 对应计划：[PLAN-MASTER-2026-12-17-FULL-REPAIR](../PLAN-MASTER-2026-12-17-FULL-REPAIR.md)
- 适用基线：`ce5dd54` 之上的本轮改动
- 验收原则：**只认代码事实、真实请求、数据库记录、API 回读、真实界面/事件；不认口头报告、文档自述、mock 整替代、硬编码布尔、旧快照。**

## 1. 判定规则

1. 每个验收项（R*）必须映射到至少一个自动化测试/脚本；输出保存到 `reports/full-repair-2026-12-17/`（JSON + 原始日志；界面项附截图）。
2. P0 项全部 PASS 才允许宣布完成；不存在“核心通过、这一项以后再说”。若环境阻塞导致无法执行，状态记 BLOCKED，不算 PASS。
3. 生产同配验收：真实 Docker Compose 栈（backend/ai/engine/engine-tools/sandbox-runner/MySQL/Redis/RabbitMQ/Qdrant/frontend），`AI_REQUIRE_INTERNAL_TOKEN=1`、runner 沙箱后端、无 ALLOW_* 绕过；只允许在测试进程内对**模型供应商边界**使用 Scripted/Streaming Fake LLM 以确定性驱动协议，不得 mock 任务循环、工具执行、网络、沙箱、数据库或 SSE。
4. 真实模型 smoke 单独一轮，不参与确定性断言的核心判据；只证明真实 provider 能流式返回并驱动工具，允许模型表述差异，不允许省略请求/证据/回读断言。
5. 静态搜索项要给出命令与空输出/预期输出；否定项不能只靠 grep，需有负向行为测试。
6. 本文件中的阈值如无特别说明为硬阈值；时间阈值以测试机本地时钟为准，记录原始时间戳。

## 2. 验收环境与测试夹具

- **私网 nonce 目标**：`verify-target` 夹具容器或本地实验网内服务，地址必须是 RFC1918 私网/容器网络且不是 loopback，例如 `172.x.x.x:PORT`；`GET /nonce-<run_id>` 返回随机 nonce 与时间戳；`/delay?ms=1500` 延迟；`/echo` 回显请求头；`/status/404` 等错误状态。每次验收生成唯一 run_id，nonce 不预先写进代码。
- **沙箱目标**：同一私网夹具，从 `execute_code` 默认联网访问 `/nonce`；`sandbox_http` 同样访问。
- **真实任务栈**：通过公共 API 以管理员会话创建任务、发消息、停止/查询；不使用内部直调伪造 UI 数据。
- **测试数据**：新任务/新 run_id，结束不删除验收证据；old baseline 不参与。
- **验收脚本**：`scripts/full_repair_acceptance.py`（新）统一运行/汇总；可由干净工作树一次性执行，不要求旧 HEAD 或脏文档。

## 3. 验收项

### A. 构建与代码交付

| ID | 验收条件 | 自动化验证 |
|---|---|---|
| A01 | Python 全量 pytest、前端 vitest/build、后端 Maven 编译与测试全部通过；新增测试真实执行，不以 skip 顶替硬项 | CI 命令 exit 0；日志留档。skipped 列明原因，硬项 skip 即 FAIL |
| A02 | 新验收脚本在当前干净工作树直接 PASS，不检查旧 `baseline_head=82f094d`，不要求保留脏文档 | 运行 `full_repair_acceptance.py`；不存在 `baseline_head` 旧检查路径 |
| A03 | 旧 AI-first 的 40/40 快照、旧 live-verify 文件不再被当前验收引用为通过证据 | 静态搜索当前验收/脚本不读取旧 success 布尔作为 PASS 来源 |
| A04 | 新迁移可在空库从 V1 顺序迁到最新并在已有 V42 库增量成功；重复启动幂等 | Flyway 集成测试含 fresh + upgrade 两条；记录迁移版本 |

### B. 出网、沙箱与网络（用户：直接取消白名单，不拒绝）

| ID | 验收条件 | 自动化验证 |
|---|---|---|
| B01 | 新建任务目标为私网 nonce URL，AgentSession `http_request` 返回 200 且 body 含本次 run_id nonce | 真栈端到端脚本断言响应 + 服务端访问日志 |
| B02 | `raw_http` 对同一私网目标成功返回 nonce | 真栈脚本；断言原始响应 |
| B03 | `sandbox_http` 对同一私网目标成功返回 nonce（runner 后端） | 真栈脚本；断言 task_id/evidence |
| B04 | `execute_code` 不传 `network` 或传 `network=true` 均可联网访问 nonce；结果含 nonce | 真栈脚本；无 allow_hosts 参数；旧 PermissionError 不再出现 |
| B05 | 原被 egress 拒绝的所有主要工具类别（port_scan/TLS/authz/GraphQL/构造/逻辑等经参数检查）不再因 host/private IP 返回 blocked；loopback/私网/localhost 夹具可达 | 参数化工具测试 + 私网夹具；只允许超时/协议错误，不允许 egress 拒绝 |
| B06 | 生产代码/Compose/默认环境不再使用 `ALLOW_INTERNAL_TARGETS`、`SANDBOX_EGRESS_ENABLED`、`SANDBOX_EGRESS_ALLOW`、`KERNEL_EGRESS_ENABLED` 作为放行前提；旧 `EgressBlocked` 不再由正常工具返回 | rg 搜索生产代码/模板零引用；负向确认无 `egress.blocked` 事件 |
| B07 | 沙箱不再启动 egress_proxy、不再安装/依赖 iptables 白名单、不再加 `--unshare-net`；process/runner 联网均可用 | manager/bwrap 单测 + runner 实跑；容器 iptables/进程检查（runner 无相关代理） |
| B08 | 元数据/平台内网地址也不因“白名单/私网/黑名单”被代码拒绝；任务一旦创建运行期无 host/IP 拒绝规则 | 以 loopback 受控 nonce 或私网夹具验证直连；静态确认 host 拒绝分支删除/恒 allow；不要求真的访问外网 metadata |
| B09 | 删除出网拒绝后，资源上限/超时/格式校验仍生效：超长/非法 scheme/超时返回正常工具错误而非崩溃 | 单测+集成：timeout/scheme enforcement |

### C. 状态、心跳、唤醒、收尾

| ID | 验收条件 | 自动化验证 |
|---|---|---|
| C01 | AgentSession 启动后后端 task 为 running；模型/工具运行期间 `heartbeat_at` 周期刷新（≤15s 间隔） | 真栈心跳接口/DB 查询；记录多次递增时间戳 |
| C02 | 长工具/长模型等待超过 Reaper 阈值仍不被回收：将测试 Reaper 阈值设短（如 8s），运行 20s 的延迟工具仍保持 running，结束后可正常完成 | 集成测试读 task 状态/heartbeat；旧 `updated_at` 不参与判定 |
| C03 | 真正丢失心跳的 running 任务在阈值后被正确 finalize 为 stopped/incomplete；不误杀 waiting_user | 短阈值负向测试 + waiting_user 保活测试 |
| C04 | `ask_user`/`say_to_user`/模型纯文本收尾/可恢复暂停后，后端状态变为 waiting_user（或约定的 blocked），不再保持 running | API 查询 task.state；DB transition 记录 |
| C05 | 等待用户时 `POST /messages` 在同一后端事务写 task_message 并投递 wake；状态转 running；worker 立即开始新回合，调度等待 p95 <1s（不含模型响应耗时） | 真栈计时：消息 API 返回→出现 agent_turn_start；Redis/queue 检查 |
| C06 | 任务 running 时发新消息，在当前模型调用结束后的下一个边界进入上下文并由模型看到（messages 原文）；不丢不重 | 确定性 LLM 捕获请求 messages 含新内容；task_message 唯一 id |
| C07 | `/resume` 以 user 消息写入 task_message 并唤醒，等待框文字进入模型上下文 | 集成：resume→新 turn→模型请求含文本 |
| C08 | Stop 请求在每个模型/tool 边界生效：停止后不再调用模型/工具，不再写新 task_evidence，最终 finalizing→stopped 并生成 incomplete 报告 | 真栈或协议测试；stubbed 长工具期间发 stop，记录调用数冻结 |
| C09 | 模型调用 `finish_task`（或用户 finalize）→ finalizing→done，生成 final 报告；不会永久挂 running | 真栈：完成工具后状态 done + 报告 API 可读 |
| C10 | 每任务独立受管协程，慢任务不阻塞别的任务；全局最大并发信号量生效；取消/异常不影响其它任务 | 并发测试：任务 A 等长工具时任务 B 正常运行；统计 active≤limit |
| C11 | worker 重启/任务对象缺失后不伪造完成；运行中子 agent/任务标 interrupted/failed 或按约定恢复，状态可从 DB 看出 | 杀进程/重建集成测试；重连后 API 状态与 DB 一致 |

### D. 证据、Finding、报告与树投影

| ID | 验收条件 | 自动化验证 |
|---|---|---|
| D01 | 每次工具调用（成功/失败/超时/异常）自动生成一条 task_evidence 与 task_attempt，带 task_id、agent_id、tool_call_id、tool_name、目标/参数摘要、ok、结果摘要、content_sha256、时间 | 真栈调用正常+失败工具；查询 DB/API 行数对应；失败也留证 |
| D02 | evidence API 按 id 回读的原始 payload 哈希与落库 content_sha256 相同；大结果原文可从 artifact 取回 | 读取 API/DB/artifact 计算哈希一致 |
| D03 | 工具结果返回给模型的 JSON 含真实 evidence_id；模型引用不存在的 id 被后端拒绝；跨任务 evidence 引用被拒 | 负向集成测试 |
| D04 | `finding_create(status=confirmed)` 无 evidence_ids 或全为空/全无效 → 400 类业务拒绝，不落 confirmed；有合法 evidence 才落库并保留 evidence 关联 | 后端集成 + Python 工具调用测试 |
| D05 | `ai_verdict/status` 与 `verification_level`（ai_confirmed/independent_verified）分列展示；AI 自报 confirmed 不被界面/报告显示成独立验证 | API 字段断言 + 前端渲染测试 |
| D06 | 新任务初始树无固定 H1（hypotheses 为空、无 0.500 模板）；模型不调用 tree_update 时 UI 显示空假设而非模板；调用后节点/证据/来源真实显示 | 新建任务 API + 前端截图/组件测试 |
| D07 | 树/决策/攻击链从 attempt+evidence+hypothesis+agent 投影；至少有一次真实工具调用后，链上显示工具→目标→结果→evidence→finding；无 confirmed 时仍显示观察链并标“未确认” | 真栈创建任务执行访问后页面/DOM 断言；非硬编码字符串 |
| D08 | 报告只读新账本：报告中每个引用 evidence_id 可按 id 回读且属于本任务；无证据/缺失结果标 incomplete，不冒充完整 | 报告 API/DB 一致性脚本 |
| D09 | `tree_update` 不再能写 verified/confirmed；其新增/更新节点只作为 hypothesis 投影，来源/证据缺省不伪造 | API 负向测试 |

### E. 真正并行子 agent

| ID | 验收条件 | 自动化验证 |
|---|---|---|
| E01 | 当前任务内可并行存在至少 3 个 SubagentSession；每个有独立 agent_id、上下文消息、预算、状态、工具循环；事件/证据/消息带 agent_id | 确定性 LLM（边界替身）+ 真栈：父 agent 一轮 spawn 3 个；DB task_agent 3 行、各自消息隔离 |
| E02 | 三个子 agent 并发访问不同 nonce/delay 端点（每个延迟 1.5s）：三个请求开始时间窗重叠；总墙钟明显小于串行 4.5s（目标 ≤3.0s，含启动开销记录实际值） | 目标服务访问日志时间戳 + task_agent created/finished 时间；断言 overlap≥2 对 |
| E03 | 每个子 agent 返回结构化 result：status/summary/findings/evidence_ids/next_steps/errors/usage；findings 中 evidence_ids 真实可回读；无独立报告文档要求 | wait_agent 响应 + DB result_json + evidence API 校验 |
| E04 | 父 agent 用 wait_agent(mode=any/all) 收取结果并继续调用工具；父上下文只含结果摘要/evidence id，不自动混入子 agent 原始思考全文 | Scripted LLM 捕获父下一轮 messages；断言含 result、不含子私有原文标记 |
| E05 | 一个子 agent 失败/超时/被 cancel_agent 取消，其它子 agent 继续完成；父得到明确失败状态且无重复/悬空 evidence | 注入一个延迟/失败子任务；DB/证据行数唯一幂等键 |
| E06 | 并发上限（默认 4，可配 1–16）生效；尝试 spawn 超限时排队或明确拒绝，不无限起；预算/轮次上限生效并标终态 | 配置单测 + 集成：active 计数≤上限；用尽预算标 failed/limit |
| E07 | 子 agent 事件在 UI 的“执行单元”面板真实显示：角色、状态、当前/最后工具、耗时、证据数、结果摘要；可展开看真实轨迹，不与主对话混成假报告 | Playwright 真栈截图 + DOM 文本断言匹配 DB/API |
| E08 | 同一 agent 一轮多个只读工具可并发且结果不串；写操作不并发破坏状态 | 单测时间窗/结果映射；可选但作为效率项 |

### F. 流式对话与实时进度

| ID | 验收条件 | 自动化验证 |
|---|---|---|
| F01 | LLMClient 对 OpenAI 兼容 provider 使用流式请求；按 delta index 聚合 content/reasoning/tool_calls；最终组装消息与现有非流式结构等价 | 本地 SSE fixture 覆盖：纯文本、多 tool_calls 跨 chunk、arguments 分片、finish_reason、断流/缺 chunk 错误；真实 provider smoke |
| F02 | AgentSession 在模型生成期间发 `assistant_delta`（必要时 reasoning_delta），事件实时到 SSE 客户端；最终完整 assistant 文本只落一条 task_message，用户可见文本与拼接一致 | 真栈 scripted streaming provider 人为分片延时：记录 SSE 首 delta 时间 < 完整响应完成时间；最终 message 比对 |
| F03 | 聊天窗收到首 delta 即显示，不等完整 turn、不等工具链结束；后续 delta 有序拼接、不重复丢失；重连以已存 message 补齐 | 前端组件测试 + 真栈 Playwright：首字出现时间早于 turn_ended/最终响应；断线重连无重复 |
| F04 | 工具执行期间聊天窗显示真实单行进度（工具名、进行中/返回状态/HTTP 状态或错误、evidence id 可点），不显示原始大 payload/长推理；无真实进度时不伪造 | Playwright 在 delay 工具执行 1.5s 内断言进度文本与真实 tool_call 对应；截图 |
| F05 | 等待用户→发消息→新 turn 的事件驱动唤醒；同任务运行中消息在下一模型边界进入上下文；其它慢任务不阻断 | 计时 + Scripted LLM 消息断言；与 C05/C06 共用证据 |
| F06 | 长工具/模型调用期间用户界面/接口仍可读取状态、发消息、停止；无全局锁卡死 | 真栈并发请求计时；一个任务 delay 时 API 读写另一个任务正常 |

### G. 前端真实化与文案

| ID | 验收条件 | 自动化验证 |
|---|---|---|
| G01 | 审计报告 §6.2 所有 AI 味/口号/设计自述文案删除或改客观（Overview 副标题、Welcome 宣传整页、Settings 设计自述、TaskDetail placeholder/“不会伪造”、AiScan 实现术语、AuthPanel 自证句等） | 前端源码 rg 不含列出的原句；组件测试；任务页截图人工可读（不做唯一依据） |
| G02 | 每个页面正确区分 loading / error / empty / 有数据；接口失败显示明确错误与重试，不清空成“还没有…”或 0 | 组件测试逐页 mock 错误响应；真栈关服务/错 response 截图/断言 |
| G03 | Overview 统计真实：waiting_user 单列、failed/stopped 不算“最近完成”、任务总数不被截断为前 50 冒充全部；真实更新时间 | API 构造已知数量/状态，DOM 断言对应；分页入口可达 |
| G04 | TaskDetail 不调用 `/frontier` 假 fallback、不读取固定 H1；树/决策/链显示真实 attempts/evidence/agents；任何接口错显示 error 不是“暂无证据/未建立目标模型” | 前端测试 + 真栈运行后 DOM 对照 DB；空新任务显示空假设 |
| G05 | 缺 confidence/score 显示“—/未知”，不显示 0%/0.000；已确认/未确认/假设三态清楚 | 组件快照/文本断言 |
| G06 | ScanDetail 未知等级显示“未知”，found_files/found_paths 不显示成已确认漏洞；Logs 用明确结果状态判断成功/失败，空值不成功；Monitor 不写死在线，错误显式失败 | 逐页组件测试 + 真实 API fixture |
| G07 | Assets/Findings/Vulns/ScanTasks/Reports 不显示假数据/假完成；报告 final/incomplete 与证据引用数真实 | 组件测试 + 真栈 API 回读 |
| G08 | 整个前端用户可见字符串巡检：不再出现“不伪造/不会伪造/不把思考过程/只回答三个问题/石墨层级/不纯黑霓虹/全部按真人处理”等自述式文案；正常字段/错误/操作文案保留 | rg 列表 + 关键字脚本结果为空（允许出现在归档文档/测试 assert 名称） |

### H. 旧控制面与历史遗留清理

| ID | 验收条件 | 自动化验证 |
|---|---|---|
| H01 | 生产 `ai-platform/app` 导入链不再加载旧 `Reasoner/ToolRouter/ReasoningRuntime`；`runtime/__init__.py` 不再 eager import 旧控制面；默认 worker 唯一 AgentSession | 启动导入检查/模块列表；AST/grep 静态检查；运行 `worker.runtime` 类型断言 |
| H02 | `app.main` OpenAPI/路由清单不再包含旧 `/runtime/tasks/*/step` 旧控制/旧 decision/frontier 接口；保留的新接口均有真实调用 | 启动后读取 `/openapi.json` 与路由表；旧路由调用 404；前端 API client 不引用 |
| H03 | `reference/legacy` 不被生产 app 导入、不被覆盖率/验收统计；旧测试只能作为历史归档，不计入产品通过率 | import 分析；coverage 配置/报告无 legacy |
| H04 | 仍被纯工具使用的旧模块功能（pivot/network/asset 解析等）已迁到新命名空间/新 service 并有测试；旧矩阵/旧树/旧 verifier 主路径不再被生产调用 | 调用图/测试清单；旧符号排除清单 |
| H05 | 后端旧 `TaskTreeService.initialTree` 模板 removed；树/链 API 从新投影表/服务读取；旧 runtime controller/service 不再独立驱动状态；task_tree 旧数据只读归档 | Java 测试：新任务 hypotheses 空；API 返回新投影；旧方法/路由 404 或仅内部只读 |
| H06 | 前端不调用旧 frontier/decision/attempt 接口；旧组件改用真实 Investigation API 或被替换 | rg API client/视图；Playwright 网络日志无旧 endpoint |
| H07 | README/QUICKSTART/RELEASE 等当前文档与实际一致：工具数动态/真实 139、AgentSession、子 agent、无 egress 白名单、证据账本、真实验收命令；旧 100%/40-40/旧报告移档并标历史，不再被脚本读取 | 文档关键词/链接校验；验收脚本不读取旧报告分数作为输入 |

### I. 测试、门禁与真实验收闭环

| ID | 验收条件 | 自动化验证 |
|---|---|---|
| I01 | `tests/conftest.py` 不再设置 `ALLOW_INTERNAL_TARGETS=1`、强制 process、关闭 egress/scope/approval/budget 来让产品测试通过；需要的替身测试单独标注 unit 层 | 静态检查 + 全部测试运行；已删除项 rg 为空（除归档） |
| I02 | `ai_first_acceptance.py` 旧基线/旧报告口径退出当前验收；新 `full_repair_acceptance.py` 以当前 HEAD/clean tree 运行，所有 hard 项由实际命令/断言产生 | 运行脚本 exit 0 + JSON 原始命令/exit code/log |
| I03 | 新 live smoke 不再硬编码 `ok:true`；`ok` 是各断言 AND；若任何请求未到达/未命中 nonce/未落证据则为 FAIL | 代码检查 + 注入一次失败请求验证脚本返回非零 |
| I04 | 真栈 live 任务：创建任务→AI 工具访问私网 nonce→task_evidence 行→按 id API 回读同哈希→报告引用→前端截图/DOM 显示真实证据，全链路 PASS | 独立验收脚本保存 run_id、response、evidence id、hash、截图、报告引用 |
| I05 | 并行 live：真实任务中 3 个子 agent 访问不同 delay nonce 端点，重叠时间窗与总时延断言通过，证据归属正确 | 访问日志+DB+SSE/截图；可由 fake LLM 驱动确定性，再用真模型 smoke |
| I06 | 流式 live：真实 provider（或兼容流式边界测试）首个 assistant delta 在最终完成前到达并被前端可见；最终落库 message 与增量拼接一致 | SSE 抓包时间戳 + DOM 文本 + DB message 比对 |
| I07 | 验收报告由机器结果生成，逐项 R ID→测试命令/exit code/log path；人工只评审，不代填 PASS；无“关键词出现=PASS”的文档自证项 | 审查报告 JSON 与脚本；随机抽取项复跑一致 |

## 4. 验收输出物清单

- `reports/full-repair-2026-12-17/gate.json`：全部 R 项的 status/command/exit_code/duration/log_path。
- `reports/full-repair-2026-12-17/logs/`：各套件原始 stdout/stderr。
- `reports/full-repair-2026-12-17/live/`：私网 nonce 响应、请求日志、evidence JSON/哈希、报告回读、截图、SSE 时间线、子 agent 时间窗。
- `docs/FULL-REPAIR-REPORT-2026-12-17.md`：最终实现结果、逐项证据索引、遗留边界（必须为空或明确非本轮硬项）。
- 代码与迁移：全部提交在 AIAS 工作树，git diff/stat 与实际一致；不自动 push。

## 5. 一票否决项（任一失败即整体不通过）

1. 真实私网目标仍返回 egress/私有地址/白名单/permission proxy 拒绝（B01–B08）。
2. 生产默认任务仍因状态不同步被 Reaper 误杀，或消息/停止不能唤醒/中止（C01–C10）。
3. 任何 confirmed finding 无真实 evidence，或报告引用无法回读的证据（D01–D08）。
4. 当前验收脚本依赖旧 HEAD/旧 40-40/硬编码 `ok:true`（A02、A03、I02、I03）。
5. 名为并行实际仍只有一个顺序 AgentSession；3 个子 agent 无独立上下文/事件/证据 ID（E01–E07）。
6. 界面仍展示固定 H1/假 0.500/LOW/空态伪装或仍保留审计列出的 AI 味文案（G01–G08）。
7. 旧 Reasoner/ToolRouter/旧 runtime 路由仍在生产加载或驱动；旧报告/README 仍以 100% 冒充能力（H01–H07）。

## 6. 评审后的执行约定

- 本验收文档与任务计划评审通过后，按计划 W0→W7 一口气执行；中间不再向用户逐项请示，但每阶段自己的硬门必须真实通过才前进。
- 若实施中发现某验收项与目标冲突或技术上不可行，先保留原始失败与证据并告知用户，不改验收标准偷偷降低难度。
- 最终交付时直接给出该 gate.json 的真实 PASS/FAIL 与未完成项，不把“测试绿”当全部完成。
