# P1 · 对话、Engagement 与执行内核

> 阶段目标（规格书 §14 P1）：自然语言意图 → 确认 → 计划 → 批准 → 执行；高风险动作未批准不执行。
> 本阶段额外前置：**ADR-004 的执行内核重构**（用户确认"这个重构很重要"）。
> 状态：**Step 0 完成**，Step 1 待开工。

---

## 1. 进度

| Step | 内容 | 状态 | 验收 |
|---|---|---|---|
| **0** | 工具与 invoke 解耦（ADR-004 内核骨架） | ✅ **完成** | 1079 passed（1061+18 新），容器 healthy |
| **1** | V9 迁移 + 攻击目录（20 谓词 / 12 原语）+ 一键部署迁移执行器 | ✅ **完成** | 38 表；新装演练 0 ERROR；**1098 passed**；迁移连跑两遍幂等 |
| **2** | backend：Engagement / Approval 实体 + API + V11 权限码 | ✅ **完成** | 114 backend tests；真实接口端到端通过；ADMIN 6 / USER 2 条授权 |
| **3** | 范围强制 + 审批挂起（内核生效、编排器不喂回 LLM） | ✅ **完成** | AI 1110 passed；范围判定端到端 True/False/False |
| **3b** | 前端待审批面板 | ✅ **完成** | `ApprovalCenter.vue` + 路由 + 3 个测试 |
| **4** | 凭据保险箱 | ✅ **完成** | AES-GCM 加密、列表只回元数据、内部 resolve 写审计；131 backend tests |
| **5** | 无题解 guard（三层拦截） | ✅ **完成** | 6 拦 / 6 放行 / 结果层 / 审计不含原文 |
| **6** | 审计字段（task_id/decision/rule） | 🟨 **一半** | 列已加（V12）+ 凭据解析已写审计；AI 拦截事件落库待做 |
| **7** | IntentDialog 多轮澄清（≤3 问） | ✅ **完成** | 12 测试；按严重度排序、能推断不问 |

### P1 收口状态

- **7/8 步完成**，第 6 步（审计）做了"表 + 凭据解析"一半；
- 遗留 3 项：backend 镜像重建（A2-8）、`init.sql`/`V8` 注释乱码（A1-7）、AI 拦截事件落库（S4-6）；
- 数字：AI **1146**、backend **131**、frontend **18**、engine 188 = **1483**。

---

## 2. Step 0 做了什么（已完成）

### 2.1 结构变化

```text
新增  app/kernel/
        types.py      Invocation / Decision / ToolSpec / InvocationContext
        registry.py   工具规格注册表（懒加载内置工具，幂等注册）
        policy.py     策略链：Scope / Approval / Budget / Egress（默认关闭=放行）
        invoke.py     唯一调用入口：resolve → policy → execute → post-hooks
        hooks.py      后置钩子：计数/日志（证据/审计/grounding 预留）

改造  app/agent/executor.py
        execute_tool        110 行 if-chain → 3 行薄适配器
        _dispatch_*         新增 4 个：crawl_website / fetch_js_content /
                            search_knowledge / execute_code（原来内联在 execute_tool）
        模块尾               注册 22 个 ToolSpec（含 primitives/risk/side_effects/审批标记）
```

**依赖方向**：`executor → kernel`，kernel **不** import executor。
`registry.ensure_builtins()` 做懒加载，保证"只用 kernel 的调用方（测试、P3 规划器）也能拿到完整注册表"。

### 2.2 行为保持不变（这是本次重构的硬指标）

| 契约 | 验证 |
|---|---|
| `execute_tool(name, args, user_id, task_id)` 签名不变 | `test_execute_tool_is_thin_adapter` |
| 未知工具 → `{"error": "unknown tool: X"}` | `test_unknown_tool_keeps_legacy_message` |
| 已注册未实现 → `{"error": "tool not implemented: X"}` | 保留分支（当前无工具命中） |
| 异常 → `{"error": "Type: msg"}` + 打栈 | `test_exception_becomes_error_dict` |
| 默认策略链**不改变**任何行为 | `test_default_policies_are_inert` |
| 1061 个既有测试 | 全部通过 |

### 2.3 策略链现在能做什么（默认全关，按阶段打开）

| 策略 | 环境开关 | 打开后的行为 | 阶段 |
|---|---|---|---|
| `ScopePolicy` | `KERNEL_SCOPE_ENABLED=1` | 命中 `exclusions` → 拒绝；不在 `allowed_targets` → 拒绝 | P1 |
| `ApprovalPolicy` | `KERNEL_APPROVAL_ENABLED=1` | `requires_approval` 且未批准 → `pending_approval` | P1 |
| `BudgetPolicy` | `KERNEL_BUDGET_ENABLED=1` | 超 `max_calls` → 拒绝并写原因 | P1 |
| `EgressPolicy` | `KERNEL_EGRESS_ENABLED=1` | 记录全部出站目标（P4 加强制白名单） | P4 |

**被策略拒绝时返回** `{"blocked": true, "rule": ..., "reason": ...}`；
**挂起审批时返回** `{"pending_approval": id, "rule": ..., "reason": ...}`。
两种返回都**不会执行** handler（测试里用计数器断言过）。

### 2.4 工具元数据（P1 的审批与 P3 的图都靠它）

| 工具 | primitives | risk | side_effects | 需审批 |
|---|---|---|---|---|
| `execute_code` | — | **high** | **exec** | **是** |
| `http_request` | can_reach, can_control_input | medium | read | 否 |
| `sqlmap_scan` | can_control_input, has_data | medium | read | 否 |
| `nuclei_scan` / `nikto_scan` | has_vuln | medium | read | 否 |
| `session_create` | has_session | low | **write** | 否 |
| 其余 | 见 `executor.py` 尾 | low~medium | read | 否 |

### 2.5 顺带修正了一处我自己的错判

P0 盘点里我写"`captcha_submit` 注册但未实现，会让 LLM 反复调用必失败工具"——**这是错的**。
实测：它定义了 schema，但**不在 `ALL_TOOLS`**，所以 `TOOL_NAMES` 只有 22 个，LLM 根本看不到它，
调用返回 `unknown tool`。它是**死代码，不是缺陷**。

已修正 `02-CAPABILITY-INVENTORY.md` 与 `ADR-004` 的表述，并加了守护测试
`test_registry_matches_tool_names`：注册表与 `TOOL_NAMES` 必须完全一致。
以后谁再"加了 schema 忘了实现"或"实现了忘了注册"，测试立刻红。

> 这条值得记下来：**新加的守护测试第一次跑就抓到了文档里的错误**。
> 这说明"用测试守约束"比"用文档记约定"可靠。

---

## 3. Step 1 做了什么（已完成）

### 3.1 数据库

`migration/V9__p1_engagement_approval.sql`（幂等，可连跑多遍）：

| 对象 | 内容 |
|---|---|
| `engagement` | 交战/授权边界：ROE、targets、exclusions、时间窗、风险画像、数据策略 |
| `approval_request` | 高风险动作审批：pending/approved/rejected/expired + 超时字段 |
| `credential` | 凭据保险箱：AES 密文 + 指纹去重；**明文不入 prompt** |
| `predicate_registry` | 20 个类型化谓词（ADR-002），含 `origins`（recon/primitive/grounding） |
| `attack_catalog` | 12 个 v0 原语（ADR-003），含 verification/failure_modes/retry_space |
| `scan_task.engagement_id` | 任务挂到交战上 |
| `attack_state.node_type` | 放宽为 `fact / intent / primitive` |

实测：**38 张表**（32 + 6）；谓词 20；原语 12；`schema_migrations` 记录 V2–V9。

### 3.2 代码侧目录（单一真值源）

```
app/catalog/predicates.py   20 个谓词（args/origins/evidence_schema）
app/catalog/primitives.py   12 个原语 + PRODUCERS/CONSUMERS（由 pre/effects 推导）
```

**关键设计**：`produced_by` / `consumed_by` **不手写**，由原语的 preconditions/effects 推导。
手写两处必然漂移。这是审计 A1-4 直接促成的改动。

种子由 `scripts/gen_catalog_seed.py` 从代码生成到 V9，测试 `test_catalog.py`（17 例）双向校验：
代码 ↔ SQL 种子 ↔ 工具注册表。

### 3.3 一键部署（你要求的"同步跟进"）

| 变更 | 说明 |
|---|---|
| `scripts/apply-migrations.ps1` | 幂等迁移执行器：只跑未登记版本；口令走 `MYSQL_PWD`；`-DryRun` |
| `deploy.ps1` 新增 6.5/9 步 | 子进程调用执行器（避免其 `exit` 提前终止部署）；失败即中止并提示备份位置 |
| `init.sql` 同步 | 追加 V9 DDL + 5 条模型种子 + V2–V8 基线登记 → "新装即最新" |
| 空库演练 | 用 `mysql:8.0` 起临时库挂 `init.sql`：38 表 / 5 模型 / 20 谓词 / 12 原语 / 8 条登记，**0 ERROR** |

### 3.4 审计发现（详见 [AUDIT-LOG.md](AUDIT-LOG.md)）

最严重的一条：**`V6` 迁移脚本从未执行成功**（转义引号少一个，字符串未闭合）。
因为新装走 `init.sql`，这个 bug 潜伏至今；任何人做 V1→V6 升级都会失败。已重写。

第二严重：**新装库比运行库少 3 个列**（`vulnerability.task_id`、`expert_analysis.ai_reference/ai_diff`），
意味着**全新部署上漏洞/专家分析相关接口会 "Unknown column"**。已用 `V10` 补齐，
并新增 `scripts/check-schema-parity.ps1`：起一个临时 MySQL 跑 `init.sql`，与运行库做
**列 + 索引全量比对**。当前结果：**418 列 / 123 索引，零差异**。

其余：`init.sql` 缺 `ai_models` 种子（新装模型页为空）、缺迁移登记、谓词 `produced_by` 与代码矛盾、
前置/后果的绑定规则未定义、`edit` 工具会剥掉 `.ps1` 的 BOM。

### 3.5 一键部署现在的完整链路

```
deploy.ps1
  ├─ 6/9  初始化数据库（空库跑 init.sql；存量库先自动备份到 backups\db\）
  ├─ 6.5/9 数据库迁移（scripts\apply-migrations.ps1，幂等，只跑未登记版本）   ← 本轮新增
  ├─ 7/9  启动服务
  └─ 8/9  健康检查
scripts\check-schema-parity.ps1   ← 本轮新增：验证"新装 = 运行库"
scripts\gen_catalog_seed.py      ← 本轮新增：谓词/原语种子生成
```

## 4. 风险与注意

| 风险 | 说明 | 缓解 |
|---|---|---|
| 策略链性能 | 每次工具调用多 4 次 await | 都是内存判断；ADR-004 要求 P95 增幅 ≤5% |
| 懒加载循环 import | `ensure_builtins` 在 kernel 内 import executor | flag 防重入 + 失败复位 + try/except 兜底 |
| 默认关闭的隐患 | 开关没打开时看似"有治理"其实没有 | `hooks.stats()` 记 `tool.blocked`；P1 验收要求打开开关跑一遍 |
| `execute_code` 标记需审批 | 开关打开后会挂起，可能影响既有调试脚本 | 调试可显式 `ctx.approved={"execute_code"}` |
| `edit` 工具去 BOM | 改 `.ps1` 后 PowerShell 5.1 解析中文失败 | 改完必查 BOM + `Parser::ParseFile`（见 AUDIT A1-6） |
| `init.sql` 与 `V9` 双写 | 两条路会分叉 | 改迁移必同步 init.sql，并跑空库演练 |
| 库表注释乱码 | `init.sql`/`V8` 历史注释双重编码 | 待单独修复（AUDIT A1-7），不影响功能 |

---

## 5. 下一步（Step 3b）

1. 前端待批面板：`/api/approvals/pending` 轮询 + 事件驱动，批准/拒绝（拒绝必填原因）；
2. 审批通过后恢复分支：把 `approved_actions` 放进内核上下文，重跑被挂起的 intent；
3. `KERNEL_SCOPE_ENABLED` / `KERNEL_APPROVAL_ENABLED` 灰度开关（UI 可见，默认关闭）；
4. 审计 + 部署同步（重建 backend 镜像）。

---

## 6. Step 3 做了什么（已完成）

| 组件 | 内容 |
|---|---|
| `app/kernel/context.py` | contextvar 传递 `engagement_id` / `approved_actions`：不改工具签名，并发任务天然隔离 |
| `app/engagement/client.py` | 范围校验 / 提交审批 / 轮询 / 取任务交战；失败返回 `None`（策略层据此 fail-closed） |
| `ScopePolicy` | 未挂交战 → 放行；挂了但校验器缺失/不可用/异常 → **拒绝**；有结论 → 按结论 |
| `ApprovalPolicy` | 高风险工具未批准 → `pending_approval`，handler **不执行**；预批准可放行 |
| `ExploitAgent` | 识别 `pending_approval`/`blocked` → 暂停分支、发事件、fact 只记门禁信息（**不喂回 LLM**） |
| `Orchestrator` | 启动时解析交战（仅 `KERNEL_SCOPE_ENABLED=1`）；统计 `pending_approvals` |
| backend | 任务状态接口补 `engagementId`；`expireStale` 按用户收窄；`SecretRedactor` 落库前脱敏 |

**数字**：AI **1110 passed**（1098 + 12），backend **121 passed**（114 + 7）；真实环境验证范围判定（True/False/False）与状态透传。

---

## 7. Step 2 做了什么（已完成）

| 层 | 内容 |
|---|---|
| 实体 | `Engagement`（ROE/范围/排除/窗口/风险画像/数据策略）、`ApprovalRequest`（pending→approved/rejected/expired，超时自动过期） |
| 服务 | `EngagementServiceImpl`：CRUD + 关闭 + **`isTargetAllowed` 范围判定**（排除项、非 active 拒绝、子域匹配）；`ApprovalServiceImpl`：一次性状态迁移、拒绝须写原因、过期视同拒绝、非本人不可决策 |
| API | `/api/engagements`（分页/我的/详情/创建/更新/关闭）、`/api/approvals`（待批/按任务/详情/决策） |
| 内部 API | `/api/internal/approvals`（AI 提交、轮询、决策）、`/api/internal/engagements/{id}/allow`（内核范围查询） |
| 权限 | `V11__p1_permissions.sql`：6 个权限码 + ADMIN 全授 / USER 只读；因 `@RequirePermission` 是精确匹配（无 admin 旁路），**不种就全员 403** |
| 测试 | backend **114 passed**（83 + 29 新增 + 2 状态机修复）；真实接口端到端通过 |
