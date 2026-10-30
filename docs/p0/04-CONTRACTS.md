# P0-04 · 数据模型与接口草案（Contracts v1）

> 状态：**草案（DRAFT）**，P1 开工前评审，P1/P3 实现后回填为 v1.1。
> 铁律：**复用现有表，不建平行模型**。当前库已有 32 张表、`attack_state` 已有 CAS 版本号、`scan_task` 已有授权/预算字段——这些是资产，不是包袱。
> 反模式警告：如果某个新概念能在 `attack_state` + `finding` + `scan_task` 上表达，**就不允许新建表**。

---

## 1. 设计原则

| # | 原则 | 理由 |
|---|---|---|
| 1 | 一个“执行骨架” | `attack_state`（fact/intent DAG）是唯一执行骨架；树/链/原语都是它的视图或节点类型 |
| 2 | 目录 vs 实例分离 | 原语/Gadget 是**目录**（少量、版本化、可审）；任务里的使用是**实例**（进 DAG）。目录变更多，实例不能变 |
| 3 | 密钥永不进上下文 | AI 只能看到 `cred_ref` 字符串，解析在工具层完成；日志/事件/prompt 一律脱敏 |
| 4 | 每个新能力有开关 | `settings.<phase>_enabled`，默认 off；关掉后行为与上线前一致 |
| 5 | 迁移幂等 | 沿用 `migration/V*.sql` 风格：`CREATE TABLE IF NOT EXISTS` + `INFORMATION_SCHEMA` 探测加列 |
| 6 | 向后兼容 | 只加列/加表/放宽约束；不删列、不改字段语义、不收紧已有约束 |

---

## 2. 实体

### 2.1 Engagement（P1）

规格书 §2.4 的 `Engagement` 落地为**一张新表 + `scan_task.engagement_id`**，而不是替换 `scan_task`。

```jsonc
// Engagement
{
  "id": 12,
  "user_id": 1,
  "name": "acme-支付模块-Q4",
  "authorization_ref": "AUTH-2026-1031-ACME",   // 授权书编号/客户联系人
  "roe": {                                       // Rules of Engagement
    "read_only": true,
    "no_bruteforce": true,
    "no_social_engineering": true,
    "no_dos": true,
    "rate_limit_rps": 5,
    "allowed_hours": ["09:00-18:00"],
    "data_handling": "no_pii_copy"
  },
  "targets": [{"type": "url", "value": "https://app.acme.test", "in_scope": true}],
  "exclusions": [{"type": "url", "value": "https://app.acme.test/payments/prod", "reason": "生产支付"}],
  "window": {"start": "2026-11-01T09:00:00+08:00", "end": "2026-11-05T18:00:00+08:00"},
  "risk_profile": "standard",                    // standard | deep | aggressive | custom
  "data_policy": {"evidence_days": 180, "credential_days": 30},
  "status": "active"                             // draft | active | paused | closed
}
```

**与现有字段的关系**（必须写清，避免双写）：

| Engagement 字段 | 现有载体 | 处理 |
|---|---|---|
| `authorization_ref` | `scan_task.authorization_ref` | Engagement 为权威值；任务启动时**复制**并保留快照（报告引用快照，不引用可变值） |
| 目标/排除 | `asset` / `asset_group` | Engagement 存“本次交战范围”，`asset` 仍是资产台账；二者为多对多，不做合并 |
| 只读/限速/窗口 | 无 | 新增 `roe` JSON + 执行层强制 |
| `risk_profile` | 无（有 `AI_MAX_*` 环境变量） | 新增；未显式设置时回落到环境变量 |

### 2.2 IntentProfile（已有，微扩展）

现有 `app/intent/planner.py::analyze_intent` 输出已包含 `task_type/target_type/ctf/goals/focus/constraints/credentials/budget/summary/plan/assumptions/clarify`。

**只加 3 个字段**（不改变已有语义）：

```jsonc
{
  "clarifications": [                    // 多轮问答记录（P1）
    {"id": "q1", "question": "目标是生产还是测试环境？", "answer": "测试",
     "asked_at": "...", "source": "user|inferred"}
  ],
  "engagement_id": 12,                   // 关联交战
  "success_criteria": [                  // 机器可判的成功判据（P1）
    {"kind": "finding_type", "value": "sqli", "required": true},
    {"kind": "flag", "pattern": "flag\\{.*\\}", "required": false}
  ]
}
```

`clarify`（现有，字符串数组）升级为 `clarifications` 的结构化版本；`clarify` 保留以兼容旧前端。

### 2.3 Plan（已有，微扩展）

现有 `build_plan` 已输出 `phases[{name, goal, steps[{action, why, tool, success, risk}]}]` + `stop_conditions` + `budget`。

**只加 3 个字段**：

```jsonc
{
  "phases": [{
    "name": "验证与利用",
    "goal": "...",
    "approval_required": true,           // 新增：该阶段是否需人工批准后才执行
    "budget": {"requests": 40, "minutes": 10, "tokens": 20000},   // 新增：阶段级预算
    "steps": [ /* 现状不变 */ ]
  }],
  "rollback_plan": "...",                // 新增：可回滚说明（哪些动作会改目标状态）
  "plan_version": "1.0"                  // 新增：计划一旦被批准即冻结
}
```

**计划冻结语义**：`approve` 时把 plan 快照写入 `approval_request.payload`；运行中如需改计划，必须产生新的 `approval_request`，不得静默修改。

### 2.4 Primitive（P3）

**这是本次契约里最关键的一条**：

> `Primitive` **不是新表**。它是 `attack_state` 的 `node_type='primitive'` 扩展 + 一张**目录表** `primitive_registry`。

#### 目录表 `primitive_registry`（静态数据，版本化）

```jsonc
{
  "id": "http.read_file",
  "name": "任意文件读取",
  "domain": "web",
  "preconditions": ["path_controlled", "read_perm"],
  "effects": ["file_content"],
  "cost": 1,                       // 相对请求成本
  "risk": "low",                   // low|medium|high|critical
  "required_tools": ["http_request", "raw_http"],
  "evidence_schema": {"kind": "file_read", "fields": ["path", "sha256", "snippet"]},
  "confidence": 0.8,
  "source": "CAPABILITY[CWE-22]",
  "version": 1
}
```

**v0 只做 12 个**（规格书 §7 修订建议）：

| id | 效果 | 主要前置 |
|---|---|---|
| `http.read_file` | 文件内容 | 路径可控 + 读权限 |
| `http.write_file` | 落地文件 | 写权限 + 可访问路径 |
| `cmd.exec` | 命令输出 | 注入点 |
| `ssti.eval` | 表达式结果 | 模板注入 |
| `deser.java` | 命令/对象 | 反序列化入口 + gadget |
| `deser.php` | 对象方法/命令 | phar/反序列化入口 |
| `ssrf.fetch` | 内网响应 | URL 可控 |
| `auth.session_forge` | 有效会话 | 密钥/算法缺陷 |
| `credential.use` | 登录态 | 凭据 + 登录入口 |
| `pivot.blackbox` | 自定义请求通道 | 代码执行 |
| `cloud.metadata` | 临时凭据 | SSRF + 元数据可达 |
| `upload.write` | 可控文件落地 | 上传入口 |

#### DAG 实例（复用 `attack_state`）

```jsonc
// attack_state 行（新增 node_type='primitive'）
{
  "task_id": 91,
  "node_type": "primitive",
  "node_id": "prim-3f2a",
  "parent_ids": ["fact-1a2b", "prim-0c9d"],   // 前置事实/前置原语
  "content": "read_file(/var/www/.env) → 200, 431B",
  "attack_pattern_id": "http.read_file",       // 指向目录表
  "status": "confirmed",                       // pending|verifying|confirmed|rejected
  "confidence": 0.92,
  "evidence_ids": [8811],
  "version": 3
}
```

**要求**：`migration/V9` 需放宽 CHECK 约束：

```sql
-- 现状（V8:66）：node_type in ('fact','intent')
-- V9：改为 in ('fact','intent','primitive')
```

### 2.5 Gadget Registry（P3）

```jsonc
{
  "id": "java.cc6.ysoserial",
  "ecosystem": "java",            // java|php|python|dotnet|node|browser
  "chain": "commons-collections-3.2.1",
  "applies_to": {"libraries": ["commons-collections:3.2.1"], "jdk": "<=8u191"},
  "preconditions": ["deserialization_entry", "classpath_has_lib"],
  "effects": ["cmd.exec"],
  "verification": {"kind": "oob_callback", "expect": "dns_or_http"},
  "failure_reasons": ["no_cc_on_classpath", "jdk_gadget_blocked"],
  "source": "internal(knowledge:deserialization.md)",
  "version": 1
}
```

**存储**：与 `primitive_registry` 同构，建议**同一张表** `attack_catalog(kind, id, payload_json, version)`，`kind in ('primitive','gadget')`。理由：两者都是“带前置/效果/验证方式的目录项”，分表会造成两套加载器。

### 2.6 Chain（P3，派生不落库）

链 = `attack_state` 里从入口原语到目标原语的**有向路径**。

- **不建表**：链可由 `parent_ids` 拓扑还原；
- **要有缓存**：`target_profile.data_flow` 已是 JSON 字段，可放 `chains_summary`；真正的链按需计算；
- **要可复现**：链的每条边引用 `attack_state.node_id` + `evidence_ids`，报告只渲染有证据的边。

### 2.7 Lesson（P6，扩展现有 `attack_experience`）

现有 `attack_experience` 字段：`target_hash, tech_fingerprint, attack_pattern_id, tech_stack_snapshot, attempt_plan, result, effective_payloads, failure_reason, elapsed_ms, token_spent`。

**加 5 列**（不新建表）：

| 新列 | 类型 | 用途 |
|---|---|---|
| `task_id` | bigint | 追溯来源任务 |
| `tool` | varchar(64) | 用了哪个工具 |
| `params_digest` | char(64) | 参数指纹（不存原文，防泄漏） |
| `lesson_type` | varchar(24) | `success_chain` / `missing_precondition` / `wrong_tool` / `false_positive` |
| `confidence` | float | 经验可信度（人工可纠正） |

### 2.8 Approval（P1，新表）

```jsonc
{
  "id": 7,
  "task_id": 91,
  "user_id": 1,
  "phase": "验证与利用",
  "step_id": "s3",
  "action": "cmd.exec",              // 原语/工具 id
  "risk_level": "high",              // low|medium|high|critical
  "payload": { /* 计划快照 + 待执行参数（脱敏） */ },
  "status": "pending",               // pending|approved|rejected|expired
  "decided_by": 1,
  "decided_at": "...",
  "reason": "客户要求先确认再执行命令",
  "expires_at": "..."                // 超时自动 rejected
}
```

**执行语义（必须严格）**：`approval_required` 的步骤在 `status != approved` 时**不得调用工具**；超时视为 `rejected` 并记录 `stop_reason`。

### 2.9 CredentialRef（P1，新表 + 间接引用）

```jsonc
{
  "id": 3,
  "user_id": 1,
  "engagement_id": 12,
  "label": "acme 测试账号 A",
  "kind": "basic",                 // basic|bearer|cookie|ssh|aws_key|api_key
  "encrypted_blob": "<AES-GCM>",   // 复用 ai_session 的加密实现与密钥来源
  "fingerprint": "sha256:...",     // 用于去重/审计，不可逆
  "expires_at": "..."
}
```

**硬约束**：
1. 只有 `id`/`label`/`kind` 可进入 prompt 与事件；
2. 工具层通过 `credential_ref` 解析到明文，解析动作写审计（`operation_log`，`operation='credential.resolve'`）；
3. 明文禁止进入 `http_exchange` 落库（落库前脱敏，沿用 `poc_curl` 的脱敏要求）。

---

## 3. API 草案

> 风格沿现有：`/api/v1/...`；调用方经 backend 代理；AI 内部接口需 `X-Internal-Token`。

### 3.1 Engagement（P1）

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/v1/engagements` | 创建（可只传自然语言，服务端解析补字段） |
| GET | `/api/v1/engagements` | 列表 |
| GET | `/api/v1/engagements/{id}` | 详情（含 ROE、范围、窗口） |
| PATCH | `/api/v1/engagements/{id}` | 修改（`status=closed` 后只读） |
| POST | `/api/v1/engagements/{id}/tasks` | 用该交战配置启动任务（替代裸 `pentest/start`） |

### 3.2 意图与计划（扩展现有）

| 方法 | 路径 | 变更 |
|---|---|---|
| POST | `/api/v1/intent/analyze` | **加** `clarifications[]`、`engagement_id`、`success_criteria[]` |
| POST | `/api/v1/agent/users/{uid}/pentest/plan` | **加** `approval_required`、阶段预算、`rollback_plan` |
| POST | `/api/v1/agent/users/{uid}/pentest/approve` | **新增**：批准/拒绝计划（body: `task_id, decision, note`） |
| POST | `/api/v1/agent/users/{uid}/pentest/approvals/{aid}` | **新增**：单个高风险步骤的批准 |
| GET | `/api/v1/agent/users/{uid}/pentest/{tid}/approvals` | **新增**：待批列表（前端轮询/SSE） |

### 3.3 原语与链（P3）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/primitives` | 目录（可按 domain 过滤） |
| GET | `/api/v1/primitives/{id}` | 单条（前置/效果/证据 schema） |
| GET | `/api/v1/agent/users/{uid}/tasks/{tid}/graph` | DAG 原语视图（复用现有 `/dag`，加 `view=primitive`） |
| GET | `/api/v1/agent/users/{uid}/tasks/{tid}/chains` | 派生链（含每边证据、缺口） |
| GET | `/api/v1/gadgets` | Gadget 目录（按生态/库过滤） |

### 3.4 知识（P2）

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/v1/knowledge/lookup` | 现场查询（`query, scope, allow_web`）；返回 `{answer, citations[], confidence, refused}` |
| POST | `/api/v1/knowledge/search` | 本地混合检索（现有 `search_knowledge` 工具的 HTTP 版） |
| GET | `/api/v1/knowledge/collections` | 库/来源/最后更新时间 |

**`refused` 字段是硬要求**：查不到时必须 `refused=true` + `reason`，不得返回“貌似合理”的答案。

### 3.5 凭据（P1）

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/v1/credentials` | 创建（返回 id，永不回显明文） |
| GET | `/api/v1/credentials` | 列表（只有 label/kind/expires） |
| DELETE | `/api/v1/credentials/{id}` | 删除并写审计 |

### 3.6 事件（扩展）

现有事件类型（`thinking/tool_call/fact/finding/...`）**新增 3 个**，前端只需忽略未知类型即可兼容：

```jsonc
{"type": "approval_required", "step_id": "s3", "action": "cmd.exec", "risk": "high"}
{"type": "approval_decided",  "approval_id": 7, "status": "approved", "by": 1}
{"type": "guard_blocked",     "rule": "no_solution", "query_digest": "...", "reason": "..."}
```

---

## 4. V9 迁移草案（P1 第一批）

> 遵循现有风格：幂等、`IF NOT EXISTS`、加列用 `INFORMATION_SCHEMA` 探测、不删不改。

```sql
-- ============ V9__engagement_approval_credential.sql ============
-- 幂等；只增不改；放宽 attack_state.node_type 约束。

CREATE TABLE IF NOT EXISTS `engagement` (
  `id` bigint NOT NULL AUTO_INCREMENT,
  `user_id` bigint NOT NULL,
  `name` varchar(128) NOT NULL,
  `authorization_ref` varchar(128) DEFAULT NULL,
  `roe` json DEFAULT NULL,
  `targets` json DEFAULT NULL,
  `exclusions` json DEFAULT NULL,
  `window_start` datetime DEFAULT NULL,
  `window_end` datetime DEFAULT NULL,
  `risk_profile` varchar(16) NOT NULL DEFAULT 'standard',
  `data_policy` json DEFAULT NULL,
  `status` varchar(16) NOT NULL DEFAULT 'draft',
  `create_time` datetime DEFAULT CURRENT_TIMESTAMP,
  `update_time` datetime DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `idx_eng_user` (`user_id`),
  KEY `idx_eng_status` (`status`),
  CONSTRAINT `ck_eng_status` CHECK (`status` IN ('draft','active','paused','closed'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='P1 交战/授权边界；任务通过 scan_task.engagement_id 关联';

CREATE TABLE IF NOT EXISTS `approval_request` (
  `id` bigint NOT NULL AUTO_INCREMENT,
  `task_id` bigint NOT NULL,
  `user_id` bigint NOT NULL,
  `phase` varchar(64) DEFAULT NULL,
  `step_id` varchar(64) DEFAULT NULL,
  `action` varchar(64) NOT NULL,
  `risk_level` varchar(16) NOT NULL,
  `payload` json DEFAULT NULL,
  `status` varchar(16) NOT NULL DEFAULT 'pending',
  `decided_by` bigint DEFAULT NULL,
  `decided_at` datetime DEFAULT NULL,
  `reason` varchar(512) DEFAULT NULL,
  `expires_at` datetime DEFAULT NULL,
  `create_time` datetime DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `idx_appr_task` (`task_id`,`status`),
  KEY `idx_appr_user` (`user_id`),
  CONSTRAINT `ck_appr_status` CHECK (`status` IN ('pending','approved','rejected','expired')),
  CONSTRAINT `ck_appr_risk` CHECK (`risk_level` IN ('low','medium','high','critical'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='P1 高风险动作审批；pending 超时按 expired 处理';

CREATE TABLE IF NOT EXISTS `credential` (
  `id` bigint NOT NULL AUTO_INCREMENT,
  `user_id` bigint NOT NULL,
  `engagement_id` bigint DEFAULT NULL,
  `label` varchar(128) NOT NULL,
  `kind` varchar(16) NOT NULL,
  `encrypted_blob` varbinary(4096) NOT NULL,
  `fingerprint` char(64) NOT NULL,
  `expires_at` datetime DEFAULT NULL,
  `create_time` datetime DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_cred_fp` (`fingerprint`),
  KEY `idx_cred_user` (`user_id`),
  CONSTRAINT `ck_cred_kind` CHECK (`kind` IN ('basic','bearer','cookie','ssh','aws_key','api_key'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='P1 凭据保险箱；明文只在工具层解析，禁止入 prompt/证据';

-- 加列（幂等探测）
-- scan_task.engagement_id bigint NULL
-- attack_experience: task_id/tool/params_digest/lesson_type/confidence

-- 放宽 node_type 约束（先 DROP 再 ADD，需探测存在性）
-- ALTER TABLE `attack_state` DROP CHECK `ck_state_node_type`;
-- ALTER TABLE `attack_state` ADD CONSTRAINT `ck_state_node_type`
--   CHECK (`node_type` IN ('fact','intent','primitive'));

-- P3 目录表（V10 再做，此处占位说明不执行）
-- attack_catalog(kind, id, payload_json, version)
```

**迁移注意**：
1. MySQL 8 的 `DROP CHECK` 语法在部分版本需 `ALTER TABLE ... DROP CHECK`，执行前先 `SELECT ... FROM information_schema.check_constraints`；
2. 现有库已有 32 表，本次新增 3 表 → 35，`preflight.ps1` 的“表数 ≥32”断言不会挂，但报告里的数字要更新；
3. `encrypted_blob` 用 `varbinary` 而非 `text`，避免 base64 膨胀与字符集问题。

---

## 5. 兼容与回滚

| 场景 | 策略 |
|---|---|
| 前端未升级 | 新事件类型未知→忽略；新字段多余→忽略。**契约保证只加字段** |
| 后端未升级 | AI 侧新接口返回 404 → 降级为现状行为（`approval_required` 视为 false 需显式配置，不能默认放行） |
| 迁移失败 | 只新增表 → 直接 `DROP TABLE` 回滚；不涉及存量表结构变更（除放宽 CHECK） |
| 功能关闭 | `settings.p1_engagement_enabled=false` 时：不建 Engagement、审批视为“不适用”，行为回到现状 |

**回滚演练要求**（P1 验收项）：在 `sentinel_x_drill` 库上跑一次 V9，再删表，确认存量 32 表数据不变。

---

## 6. 明确不做（反 scope）

| 不做 | 原因 |
|---|---|
| 新建 `primitive` / `chain` / `gadget` / `lesson` 四张业务表 | 与 `attack_state`/`attack_experience` 重复，会形成双写 |
| 把 Engagement 做成多租户 SaaS 模型（tenant 表） | 当前单租户；`user_id` 足够，多租户是 P8 再议 |
| 给 `attack_state` 加“原语参数原文” | 参数可能含凭据/PII；只存摘要与证据引用 |
| 让计划可运行中静默修改 | 破坏“批准的是你看到的”这一基本信任 |
| 用 `target_profile.data_flow` 存整条链 | JSON 大字段整行覆盖，会丢并发；链按需派生 |

---

## 7. P1 落地顺序（细化到可开工）

1. **V9 迁移**（engagement / approval_request / credential）+ backend entity/mapper/service/controller；
2. **Engagement API + 前端最小表单**（自然语言为主，字段可折叠）；
3. **凭据保险箱**（复用 `ai_session` 加密；先只支持 basic/bearer/cookie）；
4. **计划 `approval_required` + approve API**（先只支持“整计划批准”，再扩到“单步批准”）；
5. **执行层门禁**（`execute_tool` 前置检查：有 `approval_required` 且未批准 → 直接返回 `{"blocked": true, "reason": "approval_required"}`，并 emit 事件）；
6. **审计补字段**（`operation_log` 加 `task_id`、`decision`）；
7. **guard 落地点**（05-GUARDRAILS 的检索入口拦截）。

每步都要有测试：AI 侧 `test_approval_gate.py`、backend `ApprovalControllerTest`、前端 `approval-panel.test.js`。
