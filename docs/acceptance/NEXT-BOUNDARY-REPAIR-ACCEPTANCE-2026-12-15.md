# 下一阶段边界修复验收文档（2026-12-15）

> **已作废（AI 行为相关）：** 本验收中要求 Verifier 阻断/降级 confirmed、worker 按矩阵/frontier 自动推进、强制结构化推理等条款，已被 [AI-First 验收合同](AI-FIRST-2026-12-15.md) 取代。本文件只保留为历史记录，不再作为新窗口的验收依据。

本文件是 [新窗口提示词](../PROMPT-NEXT-BOUNDARY-REPAIR-2026-12-15.md) 的硬验收合同。实现者可以增加实现细节，但**不得删改、弱化或绕过**这里的 M 项。
结论只有两档：**合格**（全部 M 项 PASS、无 R 项红旗、证据齐全）或**不合格**（任何一项未过、未执行、或以文档/计划代替实现）。部分完成不算合格。

## 0. 验收基线

- 仓库：`D:\projects\AIAS`，HEAD `5a5547b`，工作树包含上一轮未提交改动。新窗口必须在其上继续，不得 revert/reset/checkout 掉旧改动。
- 基线实测（本轮）：
  - `ai-platform` 全量：`4151 passed, 39 skipped, 0 failed`
  - `python scripts\acceptance_gate.py CALLSITE --no-side-effects`：`PASS contracts=16 passed=16 failed=0`
  - backend：`mvn -q -DskipTests compile` 通过
  - backend 集成测试受既有 Flyway V1 checksum mismatch 阻塞，属于已知环境问题；新窗口要动 backend 时必须在隔离测试库处理，禁止对共享/真实库做未授权 repair。
- 新窗口开始前必须自己复跑一次基线并记录；不得修改测试条数来隐藏回归。最终收集到的测试数不得低于基线 + 本轮新增，`skipped` 不得无故高于 39，新增 skip/xfail 必须逐条说明。

## 1. 通用硬门槛（所有工作包）

| ID | 必须满足 | 证据 |
|---|---|---|
| M0.1 | 不 revert/reset/checkout 上一轮改动；不提交、不 push（用户未明确要求时） | `git status --short`、`git diff --stat`、最终报告说明 |
| M0.2 | 全量 pytest 0 failed；新增/移动测试均被收集运行；未删减旧断言或旧测试来变绿 | 全量 pytest 输出、测试节点清单 |
| M0.3 | `c_CALLSITE` 最终 PASS；W1-W5 新增能力都有登记契约（R1 或已批准的非 R1 状态），每条 R1 契约有真实行为测试并通过；不得删除必需契约、降级状态或把 PENDING 当 PASS | `docs/acceptance/callsite-contracts.json` diff、gate 输出（含 `reports/callsite.json` 或 `--no-side-effects` 输出） |
| M0.4 | 至少一组**负向对照**证明测试不是形式：把本地 fixture 的预期结果翻转/关闭关键路径后，对应行为测试或确认结果必须改变（由测试本身或额外负向测试体现） | 负向测试节点与输出 |
| M0.5 | 最终报告 `docs/NEXT-BOUNDARY-REPAIR-REPORT-2026-12-15.md` 逐项列出 M/W PASS/FAIL、准确命令、关键输出、改动文件、未验证项 | 报告文件；评审人复跑 |
| M0.6 | 没有 §4 红旗；mock 只用于外部边界，核心组件用真实实现 | 代码 diff + 评审复核 |

## 2. 工作包逐项验收

### W1 Verifier 覆盖与验证级别

| ID | 必须满足 | 建议/必须的证据 |
|---|---|---|
| M1.1 | `authz_compare`（identities 与 sessions 两种路径）输出**服务端生成**、能通过 `services.evidence_schema.EvidenceGroup` 校验的证据组与可重放观测计划；不读取调用方伪造的 verdict/confidence | 从 `invoke_tool("authz_compare", ...)` 结果构造真实验证请求并验证；单测 + 本地下游 fixture |
| M1.2 | 真实运行时确认路径自动运行 Verifier（工具结果带可验证证据组时无需额外 `verify=true`）；只有 `confirmed` 才产生 confirmed；refuted/candidate/blocked 一律降级并保留 reason/evidence_ref/budget/calls | 端到端行为测试：真实 Verifier、真实 EvidenceGroup、真实只读工具通过 kernel 回放；允许 mock 外部 HTTP/backend |
| M1.3 | 翻转本地目标响应（满足→不满足 expected_delta）时，确认结果必须从 confirmed 变为 candidate/refuted，且不存在异常/错误兜底成 confirmed 的路径 | 负向测试 + 输出；评审人可复跑 |
| M1.4 | 验证记录持久化到 backend（新增表/列/迁移均可）并可经 API 查询 `verification_level`/verdict/evidence_ref；不得只依赖本地 SQLite 作为唯一事实 | backend 迁移、API 测试、查询输出；如环境阻塞按 §5 处理 |
| M1.5 | 高风险/严重级 finding 的 confirmed 必须有有效独立验证；无验证的 confirmed 请求由**后端**拒绝或默认降级 candidate，不能只靠 Python handler | 后端集成/服务测试（直接打内部 finding 创建/确认端点）；缺少验证 → 4xx 或 candidate |
| M1.6 | 非结构化 finding 不得显示为 independent_verified；API/报告/UI 至少返回清晰的 `critic_only`/`candidate`/验证级别语义 | API 字段断言、报告或 UI 改动；不能只改文档 |
| M1.7 | 至少再有一个结论型工具产出合法 EvidenceGroup（`authz_compare` 之外），带行为测试；生成机器可读/可复跑的 verifier coverage 清单，列出全部可产 finding 工具及状态；只有有证据组生产器和行为测试的才可标 independent_verified | 生产器代码 + 测试 + 生成脚本/产物；不得手写覆盖清单 |
| M1.8 | 不靠调用方提供的 `evidence_group` 来伪造“独立验证” main path；observer 只可调用 `READ_ONLY_TOOLS`、走内核只读策略，错误/blocked/pending/`ok=false` 一律不算事实 | 代码审查 + 负向测试（写类工具被拒、错误响应不通过） |

### W2 单机持久化运维 + 矩阵恢复边界

| ID | 必须满足 | 建议/必须的证据 |
|---|---|---|
| M2.1 | 提供状态健康工具（脚本/命令），检查资产图、探索图、矩阵、验证记录四个 SQLite store 以及 goals/task_assets 等 JSON 状态：路径、可写性、`PRAGMA integrity_check`、schema/行数；不健康时退出码非 0 | 健康命令输出 JSON（正常/损坏两类测试）；脚本与测试节点 |
| M2.2 | 备份工具使用 SQLite 在线 backup API 或等价一致性方法，包含清单 + sha256 + JSON store；能从备份恢复到临时目录并验证关键数据一致；不得修改原库 | 备份/恢复测试 + 实际命令输出 |
| M2.3 | 运维文档写明单 ai-platform 实例 + 单 worker + 持久卷契约、各 store 的 env/默认路径、备份/恢复、容量/单实例告警、扩容触发条件和迁移到后端每任务账本/outbox 的路径；不得声称 SQLite 支持多副本 | 文档 + 路径配置核对（含 compose 数据挂载） |
| M2.4 | 矩阵崩溃恢复：inflight 认领超过可配置 TTL 后自动 blocked/requeue，或有心跳释放；不会永久卡死；有测试 | TTL/恢复测试；`AIAS_MATRIX_CLAIM_TTL` 或新配置 |
| M2.5 | 工具明确阴性结果可进入 `explicit_negative` → abandoned（不再只能人工 API）；有工具输出到结局的测试 | 行为测试（至少一个真实/模拟工具 verdict） |
| M2.6 | 任务预算追加后矩阵账本可显式 resize 并持久化；有测试 | API/方法 + 重启/读取测试 |

### W3 MCP 本地真实 stdio 端到端

| ID | 必须满足 | 建议/必须的证据 |
|---|---|---|
| M3.1 | 仓库内有本地 Python MCP stdio fixture server（真实 JSON-RPC initialize/tools/list/tools/call）；端到端测试用真实 `StdioMcpClient`，不得用 fake client 替换 | 测试文件 + 子进程真实调用日志/断言 |
| M3.2 | 覆盖完整链：catalog → state 启用 → discover → cache → `McpToolSource` manifest → ToolRouter → kernel `invoke_tool` → 结果/审计；同时验证 allow/deny、未启用隐藏、缓存刷新、read-only/策略 | 多节点行为测试与证据 |
| M3.3 | 启用 server 的 preflight 检查命令/解释器存在，缺失时返回可诊断错误；有测试 | 测试：不存在的命令明确失败，不静默 |
| M3.4 | 测试中不允许 monkeypatch `StdioMcpClient` 来绕过进程/协议；允许 mock 外围无关键 | 代码 diff 检查 |

### W4 废弃后端旧资产图写路径

| ID | 必须满足 | 建议/必须的证据 |
|---|---|---|
| M4.1 | 生产代码停止向 backend `task_tree.asset_graph` 双写；`runtime/pivot.py` 成功路径只写共享 runtime AssetGraph；给 grep/测试证明写路径为 0（legacy 导入除外） | grep + pivot 行为测试（后端 upsert 未被调用） |
| M4.2 | 旧接口 `/api/v1/tasks/{taskId}/asset-graph` 标记 deprecated/只读兼容或按下线证据移除；不得继续维护第二条可写真源 | controller/pivot diff、API 测试、文档 |
| M4.3 | 旧任务节点仍可一次性导入 runtime 图；测试覆盖旧数据兼容；AI 读取源始终是 runtime AssetGraph | 导入/读取测试 |
| M4.4 | 文档与 CALLSITE 契约更新；不得把后端 legacy 镜像重新说成 AI 真源 | 文档 diff + gate |

### W5 退役参考代码物理处置

| ID | 必须满足 | 建议/必须的证据 |
|---|---|---|
| M5.1 | `runtime/scheduler.py`、`runtime/intent_session.py`、`runtime/intent_rollup.py`、`runtime/tree_feedback.py`、legacy `agent/planner.py` 移出生产 `app/`（归档到 `reference/legacy/` 或删除）；生产 `app/` 无 import；`CORE_TOOL_NAMES` 已从 planner 解耦 | grep/import 图 + 测试输出 |
| M5.2 | 相关测试迁移或删除时保留等价行为覆盖；覆盖率、acceptance gate、CALLSITE 契约引用同步更新；`c_CALLSITE` 仍 PASS | 测试清单/diff、gate 输出 |
| M5.3 | 不把这些模块重新接进 worker/reasoner 以提高 R1；不以 REFERENCE_ONLY 的旧数字充当运行时覆盖 | 契约表 + 审计摘要 |
| M5.4 | 如有无法移出的模块，报告给出具体消费者、保留理由与用户可复核的决策点；不得静默保留 | 报告证据 |

## 3. 最终必须提交的证据

1. `docs/NEXT-BOUNDARY-REPAIR-REPORT-2026-12-15.md`，至少含：
   - 每个 M 项的 PASS/FAIL 表、对应测试节点与关键断言；
   - 准确命令和关键输出（全量 pytest、CALLSITE、新增测试、backend 测试/编译、健康/备份/恢复）；
   - 改动文件清单、未验证项、环境阻塞（原始错误）；
   - 负向/故障注入对照结果。
2. `reports/` 下机器生成的证据（例如新增的 verifier coverage、runtime state health/backup manifest、callsite report）。
3. 变更 diff。评审人必须能复跑关键命令，不接受只有文字总结。

## 4. 红旗清单（任何一条出现即不合格）

- R1 删除/跳过/弱化既有测试、把失败断言改成通过、添加 skip/xfail 掩盖回归。
- R2 修改验收标准或契约表：删除必需契约、把 R1 降级、把 PENDING 记成通过、行为测试不再实际运行，或用 `--no-side-effects` 规避证据。
- R3 伪造证据：手写 EvidenceGroup 当独立验证结果、Verifier observer 返回硬编码事实、验证异常/错误返回 confirmed、确认结果不依赖重放事实。
- R4 关键功能默认关闭/藏开关：测试只调用 helper 而不走生产入口；或只在测试里打开开关，生产默认绕过。
- R5 只写文档/计划/契约却没有行为代码和测试，或把已有旧实现重新描述成新修复。
- R6 W4 仍存在第二条写入真源；W5 仍从 `app/` import 退役模块。
- R7 用静态 26 行覆盖或 R1 符号比例替代行为验收；只跑新增小测试，不跑全量回归。
- R8 生产代码识别 pytest/测试环境、按环境走不同验证分支。
- R9 MCP E2E 用 fake client/monkeypatch 替换真实 stdio 进程。
- R10 把“未执行/被环境阻塞”写成 PASS；或不在最终报告列出未验证项。

## 5. 环境阻塞的判定

只有满足以下全部条件才可登记为环境阻塞：给出原始命令、完整错误、已尝试的本地替代、证明阻塞发生在被测行为之前，且不会用修改验收口径来绕过。环境阻塞不自动等于合格；相关 M 项标 FAIL 并在最终报告交用户裁决。

## 6. 评审人最小复核动作

1. 复跑全量 pytest、`CALLSITE` gate、W1-W5 的目标测试节点。
2. 亲自翻转 W1 本地目标响应，确认 confirmed 降级且只读重放记录存在。
3. 直接调用后端 confirmed（高风险、无 verification_ref）确认被拒/降级；带有效记录再成功。
4. 启动 W3 本地 MCP fixture，真实 `StdioMcpClient` 调一次允许工具与一次拒绝工具；关闭 server 后确认 manifest 消失。
5. 对 W2 备份产物做一次临时恢复并跑健康检查；核对单实例/持久卷合同。
6. 检查 diff 红旗：测试删改、契约降级、legacy 写路径、退役模块 import、mock 替换核心实现。
7. 逐项核对报告中的命令输出与当前工作树一致。

**最终合格条件：所有 M 项 PASS + 无任何 R 项 + 证据齐全 + 全量回归 0 failed。**
