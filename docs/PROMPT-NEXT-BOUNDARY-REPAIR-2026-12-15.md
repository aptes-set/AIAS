# 新窗口提示词：关闭 CALL-SITE 剩余边界（直接复制以下全文）

> **已作废（AI 行为相关）：** 本文件关于 Verifier 强制确认、树/矩阵自动调度、固定路由/推理约束的要求，已被 [AI-First 改造提示词](PROMPT-AI-FIRST-2026-12-15.md) 取代。本文件只保留为历史记录，不再发给新窗口执行。

```text
你是接手 D:\projects\AIAS 的修复工程师。工作目录是 D:\projects\AIAS（Windows / PowerShell）。不要问是否要开始，直接实现、测试、留证。

## 先读并遵守

1. `docs/acceptance/NEXT-BOUNDARY-REPAIR-ACCEPTANCE-2026-12-15.md` 是本次任务的硬验收合同，里面的每一条 M 项都必须满足；任何一条未过都算整体不合格。不要改这份验收文档来降低标准，除非用户明确书面同意。
2. 先读 `docs/REPAIR-PLAN-CALLSITE-2026-12-15.md`、`docs/acceptance/callsite-contracts.json`、`docs/acceptance/CALLSITE-GATE.md`，以及 `docs/AUDIT-CALLSITE-2026-12-15.md` 的第 5、6、7 节，理解当前基线和已知边界。
3. 当前仓库不是干净 HEAD：HEAD 是 `5a5547b`，工作树已有上一轮大量未提交改动（资产统一、探索图持久化、矩阵、Verifier gate、CALLSITE gate 等）。**不得 revert、reset、checkout 掉这些改动**；必须在其上继续。

## 当前基线（先核实，不要凭记忆）

```powershell
cd D:\projects\AIAS
$env:PYTHONIOENCODING='utf-8'
$env:NO_PROXY='127.0.0.1,localhost'

python scripts\acceptance_gate.py CALLSITE --no-side-effects
# 应为：CALLSITE PASS contracts=16 passed=16 failed=0

cd ai-platform
python -m pytest -q
# 基线：4151 passed, 39 skipped, 0 failed（最终以你当前树的实测为准）
```

后端另需 `cd backend; mvn -q -DskipTests compile`。已知问题：本地 backend 任务集成测试会被既有 Flyway V1 checksum mismatch 挡在 ApplicationContext 启动前，这不是本任务引入的；要动 backend 时，使用隔离测试库或先说明可复现的既有环境阻塞，禁止在真实/共享库上做破坏性 flyway repair 来“修绿”。

## 本轮目标（必须完成，不是方案）

实现并验证以下 5 个工作包，全部以本地 fixture/本地服务为准，不依赖外部网络或真实靶场：

### W1. Verifier 覆盖与诚实验证级别（最高优先级）

当前只有调用方显式传 `evidence_group` 或 `verify=true` 的 finding 才经过独立 Verifier；大量普通工具产生的 finding 仍只过 critic + 证据存在性检查。必须做到：

1. 给 `authz_compare`（identities + sessions 两种路径）增加**服务端生成**的合法 `EvidenceGroup` 和可只读重放的验证计划：不读取调用方伪造的 verdict/confidence；EvidenceGroup 必须能通过 `services.evidence_schema.EvidenceGroup` 校验，重放事实必须来自真实探测结果。
2. 把独立 Verifier 接入真实运行时确认路径：工具结果带可验证证据组时自动进入验证，不要求 LLM 额外传 `verify=true`。只有 Verifier 判定 confirmed 才能产生 confirmed；refuted/candidate/blocked 必须降级并保留原因、verification record、evidence_ref、budget/calls。
3. 持久化与可见性：验证记录不能只存在本地 SQLite 作为唯一事实；在 backend/API 中可查询每条 finding 的 verification level/verdict/evidence_ref。API、报告、前端可见字段必须区分 `independent_verified`、`critic_only`、`candidate`（字段命名可自定，但语义必须清晰，不得把 critic_only 显示成已验证）。
4. 防绕过：高风险/严重级（high/critical）finding 的 confirmed 必须带有效独立验证；无验证的 confirmed 请求在后端被拒绝或默认降级为 candidate。后端 enforcement 要做，不能只靠 Python handler；至少覆盖内部 finding 创建/确认入口。低/中风险的无结构化证据 finding 允许保留，但必须带 `critic_only` 类明确标记。
5. 为至少 2 个结论型工具补 EvidenceGroup 生产者（`authz_compare` 必做；第二个选当前高价值、能产出基线/载荷差异的工具），并产出一份机器生成的 verification coverage 清单：哪些工具会产出可验证证据组、哪些仍只到 critic_only。不能把只有手写测试函数的工具标成 verified。

验收底线：必须有真实 Verifier + 真实 EvidenceGroup + 真实只读 observer/policy 的端到端行为测试（允许 mock 外部 HTTP 目标/backend 网络，不允许 mock 验证结论或 EvidenceGroup 校验）；把本地目标响应从“满足 expected_delta”翻转为“不满足”时，confirmed 必须变成 candidate/refuted，重放调用必须发生在只读工具上，不允许出现 `confirmed` 兜底。详细 M 项见验收文档。

### W2. 单机持久化运维硬化 + 矩阵恢复边界

1. 增加可执行的状态健康/备份/恢复校验工具（例如 `scripts/runtime_state_health.py` 和 `scripts/runtime_state_backup.py`），覆盖资产图、探索图、矩阵、验证记录四个 SQLite 存储，以及 task_goals/task_assets 等 JSON 状态：输出路径、可写性、`PRAGMA integrity_check`、schema 版本/行数；备份必须使用 SQLite 在线 backup API 或等价一致性方法，生成 manifest + sha256，并能从备份恢复到临时目录验证数据一致。必须有自动测试。
2. 写一份运维文档：当前部署契约是**单 ai-platform 实例 + 单 worker 进程 + 持久卷**；列明各 store 的 env 覆盖、默认路径、备份/恢复步骤、容量和单实例告警；写清切换多副本的触发条件（多实例、多 worker、HA、写放大/延迟）以及迁移到后端每任务表的路径。不得把“单机 SQLite”伪装成多副本方案。
3. 修复矩阵已有三个边界：进程崩溃后的 inflight 认领可在配置 TTL 后自动 blocked/requeue（或实现心跳释放，不能永久卡住）；工具明确阴性结果能进入 `explicit_negative`→abandoned（不能只能人工 API 触发）；任务预算追加后 MatrixLedger 能显式 resize 并持久化（不能永远锁在创建时的预算）。各配行为测试。
4. 不改现有 store 文件格式导致旧数据丢失；升级需向后兼容或提供迁移测试。

### W3. MCP 本地真实 stdio 端到端

1. 在测试支持目录加入一个小型本地 Python MCP stdio 服务（真实 JSON-RPC：initialize/tools/list/tools/call，禁止用桩替代客户端），使用真实 `StdioMcpClient` 走完整链：catalog → 启用 state → discover → cache → `McpToolSource` manifest → ToolRouter → kernel `invoke_tool` → 结果/审计。
2. 验证 allowlist、deny、未启用 server 隐藏、缓存刷新、非只读/read_only 策略、超时/错误返回均符合现有 MCP gate 语义。端到端测试中不得用 fake client 替换真实 stdio 进程。
3. 增加启用 server 的可执行文件 preflight（缺 `npx`/`uvx`/python 时给明确可诊断错误，不等到调用才炸），并测试。

### W4. 废弃后端旧资产图写路径

1. 生产代码中停止向 backend `task_tree.asset_graph` 双写：`runtime/pivot.py` 成功后只写共享 runtime AssetGraph；旧 pivot/legacy 节点只作为一次性导入来源。用 grep/测试证明生产写路径为 0。
2. 标记/改造旧接口 `/api/v1/tasks/{taskId}/asset-graph` 和 `TaskAssetGraphController` 为 deprecated/read-only 兼容（或按实际消费者证据下线）；不得继续维护第二条可写资产真源。旧数据读取兼容与导入测试保留。
3. 更新文档与 CALLSITE 契约，说明 runtime AssetGraph 为唯一写/读源，旧 backend 字段仅为兼容镜像；不得用“后端还是有图”来重新打开双写。

### W5. 退役参考代码的物理处置

将 `runtime/scheduler.py`、`runtime/intent_session.py`、`runtime/intent_rollup.py`、`runtime/tree_feedback.py`、legacy `agent/planner.py` 及其测试移出生产 `app/`（移到 `ai-platform/reference/legacy/` 或删除；推荐归档保留来源），同步处理：`CORE_TOOL_NAMES` 迁出 planner、导入/测试/覆盖率脚本/gate/契约登记。最终要求：生产 `app/` 无这些模块 import；CALLSITE 仍 PASS；契约表不再用这些模块当 R1 证据；测试迁移后不丢覆盖。若某个模块确需永久保留在 app，必须在最终报告给出具体消费者和决策，但不得重新接进 AI 主循环来充数。

### W6. 交付与门禁

- 新增/修改的每项能力必须登记进 `docs/acceptance/callsite-contracts.json`，必须有 `verification=behavior` 的真实行为测试映射（不能只写静态 R1）；`c_CALLSITE` 保持 PASS，且不能删除必需契约/降级状态来绕过。
- 更新 `docs/acceptance/CALLSITE-GATE.md` 与修复路线/运维文档，反映真实状态。
- 最终必须跑并报告：全量 pytest、CALLSITE gate、新增目标测试、backend 编译/能运行的相关测试、健康/备份/迁移测试、W1-W5 各自的准确命令与输出摘要。写出 `docs/NEXT-BOUNDARY-REPAIR-REPORT-2026-12-15.md`：逐项 PASS/FAIL、改动文件、测试节点、未验证项；不得只给总结性文字。
- 不改既有测试的断言来“变绿”；不为过门禁加跳过/xfail、不改口径、不伪造验证结论或证据。若发现验收要求与代码事实冲突，给出可复现命令和具体冲突点，判 FAIL 并停下等用户裁决，不得悄悄降低目标。

## 硬纪律

- 先检查工作树当前改动；不要提交、不要 push，除非用户明确要求。
- 禁止在代码里识别 pytest/测试环境并走不同验证路径；禁止给生产代码加 `pytest` 开关来让测试通过。
- mock 只能用于外部网络/backend HTTP 等边界；Verifier、EvidenceGroup 校验、只读路径、MCP stdio 客户端、契约 gate 必须使用真实实现。
- 任何“成功”必须来自命令/测试/生成产物；最终答复里必须明确列出未完成项和未验证项，不得用“基本完成/已接入”掩盖。
- 你必须完成所有 W1-W6 的 M 项；任一项未过，最终结论就是 FAIL。
```

> 给发送者：把上面围栏内的整段复制给新窗口即可。新窗口会读取同一仓库中的验收文档；验收文档不要删改。
