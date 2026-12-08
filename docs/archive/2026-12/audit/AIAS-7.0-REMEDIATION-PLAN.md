# AIAS 7.0 统一修复计划（Canonical Remediation Plan）

> 历史修复计划（2026-11-01）。当前升级方案以 [../00-UPGRADE-PLAN.md](../00-UPGRADE-PLAN.md) 为准；本文保留作对比与验收参考。

- 版本：7.0-remediation-r1
- 日期：2026-11-01
- 状态：**历史修复计划**；旧计划/旧审计结论以本文和当前状态文档对照使用
- 原则：不删减安全能力；旧接口只做兼容，不做能力删除
- 目标：LLM 主驾驶、树突控制、知识驱动、可学习、可审计、无审批阻塞、验证码可恢复

---

## 0. 目标定义

修复完成后，系统必须满足：

1. 用户输入 URL/目标，LLM 从第一步开始自主研判业务逻辑。
2. 树突（TargetModel + HypothesisTree）是控制面，不是展示层。
3. 每一次工具调用都绑定假设、证据和尝试记录。
4. 重复调用被拒绝，失败分支标记 DEAD，LLM 下一轮必须换方向。
5. 没有步数上限；只有用户停止、目标不可达、token/资源真正耗尽才结束。
6. 任何结束路径都进入 `finalizing`，生成报告：
   - 保留 LLM 原始正文
   - 五维分析
   - 证据链
   - 未验证假设
   - 停止原因
7. `thinking` 与 `report` 分离；停止/取消/异常也生成报告。
8. UUID 任务全链路统一：findings / checkpoint / DAG / report / evidence。
9. 默认可用 CVE/CPE/KEV/EPSS 查询。
10. 国内社区/漏洞库可实时检索，带来源和引用（不访问国外网络）。
11. 任务结束自动生成 lesson，入库、下次召回、反馈权重。
12. 审批环节从默认流程删除；保留 scope/egress/sandbox/read-only 安全边界。
13. 验证码/账号/2FA 暂停后可恢复，验证码后可重试提交。
14. 前端只做视图，不再用事件流拼“假树突”。

---

## 1. 现状根因（来自全量审计）

### 1.1 两套控制面

- `app/agent/planner.py`：LLM-Core 默认入口
- `app/agents/orchestrator.py` + `runner.py`：旧四 Agent、DAG、攻击树、FindingPersister

默认入口切到 LLM-Core 后，旧 Orchestrator 的 Finding、DAG、攻击树、分支验证没有接回来。

### 1.2 状态机不完整

当前 `AgentTask.state`：`running/done/failed/paused/stopped`  
缺少 `planning/finalizing/waiting_*`，导致停止、报告、恢复不一致。

### 1.3 报告通道断裂

LLM 报告经常作为 `thinking` 发出；`report` 事件只在特定条件产生；stop 只 cancel，不 finalize。

### 1.4 树突只是展示

`BranchDag.vue` 从 events 画图；`agents/dag.py` 有 CAS/attempts，但 LLM-Core 不调用。

### 1.5 知识资产未进入决策

- 本地知识 98 篇
- CVE 416,408
- CPE 2,717,764
- KEV 1,762
- EPSS 397,508
- 默认 LLM-Core 没有 CVE/CPE/KEV/EPSS 工具
- 没有外部论坛/Exploit-DB/GitHub Advisory/搜索引擎连接器
- `agents/attack_chain.py`、`research/chain.py` 没有接 LLM-Core

### 1.6 UUID/Long 契约分裂

LLM-Core task 是 UUID；Approval/Checkpoint/Finding/AttackState 大量 Long；审批表使用 UUID 哈希合成 Long。

### 1.7 文档口径冲突

`README` 说 P1–P7 完成；`AI-CAPABILITY-ROADMAP` 说 P4–P8 未开工；能力台账多项仍是部分完成。

---

## 2. 总体架构

```text
Frontend
  ├─ Task/Report/Thinking (read-only views)
  ├─ TreeView (backend tree)
  ├─ EvidenceView
  └─ Knowledge/Citations

Backend
  ├─ Task API (UUID)
  ├─ Finding API
  ├─ Checkpoint/DAG API
  ├─ Report API
  ├─ Evidence API
  └─ Knowledge/CVE APIs

AI-Core
  ├─ TaskRuntime (state machine)
  ├─ LLMPlanner (主驾驶)
  ├─ TargetModelBuilder
  ├─ HypothesisTree
  ├─ AttemptLedger
  ├─ ToolGateway
  ├─ EvidenceStore
  ├─ KnowledgeRouter
  ├─ LearningLoop
  └─ ReportFinalizer

Infrastructure
  ├─ MySQL/Redis (task/tree/report/finding)
  ├─ Qdrant (knowledge/cases)
  ├─ SQLite CVE/CPE (read-only)
  ├─ Artifact store
  └─ External search connectors
```

---

## 3. 阶段 P0：统一运行时与任务契约

### 3.1 任务状态机

新增统一状态：

```text
created
→ planning
→ running
→ waiting_user
→ waiting_captcha
→ waiting_credential
→ running
→ finalizing
→ done
→ stopped
→ failed
```

规则：

- 任何终止路径必须先 `finalizing`。
- `finalizing` 幂等：只能生成一次最终报告。
- 状态转换写 `task_state_transition`。
- 每个转换记录 actor（user/system/policy）、reason、timestamp、checkpoint_id。

### 3.2 统一 UUID

- `task_id` 全部字符串 UUID。
- 删除审批表合成 Long。
- 旧 Long 表迁移到映射表：

```text
task_alias(legacy_long BIGINT PRIMARY KEY, task_uuid CHAR(36) UNIQUE)
```

- 所有接口接受 `task_uuid`。
- 保留旧 Long 接口作为兼容 adapter，内部转换为 UUID。
- 迁移数据：
  - `scan_task`
  - `finding`
  - `approval_request`
  - `checkpoint`
  - `attack_state`
  - `report`

### 3.3 API 统一

```text
POST   /api/ai/tasks
GET    /api/ai/tasks
GET    /api/ai/tasks/{task_uuid}
GET    /api/ai/tasks/{task_uuid}/events
GET    /api/ai/tasks/{task_uuid}/report
POST   /api/ai/tasks/{task_uuid}/stop
POST   /api/ai/tasks/{task_uuid}/intervene
POST   /api/ai/tasks/{task_uuid}/resume
GET    /api/ai/tasks/{task_uuid}/tree
GET    /api/ai/tasks/{task_uuid}/findings
GET    /api/ai/tasks/{task_uuid}/checkpoints
```

兼容旧路径：旧路径内部调用新服务；不删能力。

### 3.4 停止语义

- `stop` 不再直接 cancel。
- 流程：

```text
user stop
→ set stop_requested
→ finalizing
→ cancel tool loop
→ generate report
→ stopped
```

- stop intent 解析：
  - `停止`
  - `停`
  - `结束`
  - `收尾`
  - `输出报告`
  - `可以停了`
- stop intent 进入任务状态，不是普通 prompt 文本。

### 3.5 报告收尾

`ReportFinalizer.finalize(task, reason)`：

输入：

- LLM 原始正文
- events
- evidence
- tree
- findings
- stop reason

输出：

- `report` Markdown
- `report_id`
- `five_lens`
- `evidence_index`
- `unverified_hypotheses`

规则：

- LLM 正文永远保留，不替换。
- 五维是追加/校验，不是替代。
- 缺数据写 `insufficient_data`。
- `report` 事件必须发。
- 前端报告页只读 `report`，不读 thinking。
- stop/error/target_unreachable 全部触发。

### 3.6 验收

1. 用户点停止，5 秒内任务 `stopped` 且有报告。
2. 用户说“输出报告”，任务不继续调工具。
3. 报告页不为空；thinking 不冒充 report。
4. UUID 任务在 findings/checkpoint/DAG 全部可用。

---

## 4. 阶段 P0：树突控制面

### 4.1 数据模型

```text
TargetModel
  id
  task_id
  tech_stack
  actors[]
  objects[]
  workflows[]
  trust_boundaries[]
  state_machine
  attack_surface[]
  source_evidence_ids[]
  updated_at

Hypothesis
  id
  task_id
  parent_id
  dimension
  claim
  status: open|verifying|verified|rejected|dead|blocked
  confidence
  evidence_ids[]
  attempts[]
  created_by: llm|tool|human
  updated_at

Attempt
  id
  task_id
  hypothesis_id
  tool
  args_canonical
  fingerprint
  result_hash
  status: success|failed|unknown|duplicate
  evidence_ids[]
  started_at/finished_at
```

### 4.2 落库

- `tree_store` 持久化到 MySQL/Redis，按 task_id。
- 每个事件更新 tree。
- `GET /tree` 返回：
  - target model
  - open/verifying/dead branches
  - attempts
  - statistics

### 4.3 Planner 读写

每轮 prompt 必带：

- 当前业务模型
- open hypotheses
- dead branches
- 已尝试 fingerprint
- 最近证据摘要
- token/资源状态

工具调用前：

```text
fingerprint = hash(tool + canonical_args + session + target)
if fingerprint in attempts:
  reject
  return "duplicate_action; choose another branch/tool"
```

重复调用不执行；标记 `duplicate`；记录到 branch。

### 4.4 换向策略

- 同一 hypothesis 连续失败 N 次：
  - 标记 `dead`
  - 从 frontier 移除
  - 提示 LLM 选择其他 hypothesis
- 同一工具类别连续失败：
  - 强制换工具类
- 连续无新证据：
  - 不停止
  - 进入 `strategy_switch`，不允许同样 payload
- 全部假设 dead 且用户未停：
  - 扩展业务模型/新假设
  - 仍不停止

### 4.5 验收

1. 同一 HTTP 请求重复 2 次，第 2 次被拒绝。
2. 失败分支在 `/tree` 中状态 `dead`。
3. LLM 下一轮 prompt 含 dead branches。
4. 前端树突来自 `/tree`，不是本地事件拼接。

---

## 5. 阶段 P0：工具网关与证据

### 5.1 ToolManifest

每个工具声明：

```json
{
  "name": "http_request",
  "domain": "web",
  "phase": ["recon","verify"],
  "preconditions": ["target_reachable"],
  "risk": "medium",
  "side_effects": "read",
  "input_schema": {},
  "output_schema": {},
  "evidence_types": ["http_exchange"],
  "failure_modes": ["timeout","blocked"],
  "cost": {"tokens": 100, "timeout_s": 30}
}
```

### 5.2 Observation 统一

所有工具返回：

```json
{
  "ok": true,
  "summary": "...",
  "evidence_ids": ["..."],
  "artifacts": [{"id":"...","kind":"js|har|html|screenshot"}],
  "hypothesis_id": "...",
  "next_hints": [],
  "error_code": null
}
```

### 5.3 首轮核心工具

默认只加载：

- task/tree
- browser_capture
- http_request
- fetch_js_content
- execute_code
- knowledge_search
- cve_search / cve_match / kev / epss
- evidence_get
- attack_chain_build
- session/tools necessary
- tool_search

其余 60+ 工具通过 `tool_search` 按需加载；不删除能力。

### 5.4 证据

- 大内容：artifact store。
- prompt：summary + evidence_id。
- 报告：引用 evidence_id，不复制全文。
- 事件：保留引用，不截断大原文。
- `evidence_get` 分页/片段读取。

### 5.5 验收

1. 工具结果有统一结构。
2. 重复 fingerprint 被拒绝。
3. 长任务 500+ 事件仍能引用早期证据。
4. 所有确认发现能落到 Finding。

---

## 6. 阶段 P1：知识与实时检索

### 6.1 默认知识查询

新增/暴露工具：

```text
knowledge_search
cve_search
cve_get
cve_match_fingerprint
cpe_search
kev_lookup
epss_lookup
```

数据源：

- 本地知识 98 篇
- CVE 416,408
- CPE 2,717,764
- KEV 1,762
- EPSS 397,508

规则：

- CVE/CPE/KEV/EPSS 默认可用，不需要用户额外配置。
- 结果带 `source/version/fetched_at/confidence`。
- 知识冲突并排显示，不自动选一个。
- 无结果 `refused=true`，不编造。

### 6.2 KnowledgeCard

```text
id, category, cwe, attack, source, url, version, fetched_at, ttl,
confidence, content, citations[]
```

任务开始：

```text
TargetModel → query expansion → hybrid retrieval → rerank → cards
```

不是等 LLM 想起来才 `search_knowledge`。

### 6.3 国内社区/漏洞库实时检索（禁止国外网络）

连接器仅允许国内站点：

- 百度 / 搜狗（国内搜索）
- 先知社区 `xz.aliyun.com`
- 安全客 `www.anquanke.com`
- FreeBuf `www.freebuf.com`
- 看雪 `bbs.kanxue.com`
- Gitee `gitee.com`
- CSDN `blog.csdn.net`

不访问 DuckDuckGo、Google、GitHub、Exploit-DB、NVD 等国外站点。

要求：

- 每条结果带 `source_url/fetched_at/citation`
- robots/ToS/rate limit
- 不搜索题解/flag/writeup（CTF 护栏）
- 结果缓存，避免重复请求
- 失败/无结果明确 `refused`
- 返回 `scope=domestic-only`

工具：

```text
web_search
advisory_search
exploit_search
community_search
```

### 6.4 国内镜像/本地 NVD 更新（最后做）

按用户要求放在最后，且不访问国外网络：

- 从国内镜像或本地 NVD feed 导入
- 增量更新
- KEV/EPSS 更新
- 索引重建/版本戳
- 失败降级到旧库，并标注 stale
- 不影响在线任务

### 6.5 验收

1. LLM 默认能查 CVE/CPE/KEV/EPSS。
2. 外部搜索可返回真实 URL/citation。
3. 知识结果有来源/时效；无结果不编造。
4. NVD 更新不影响在线任务。

---

## 7. 阶段 P1：攻击链接入 LLM-Core

### 7.1 既有资产

- `agents/attack_chain.py`
- `agents/attack_tree.py`
- `research/chain.py`
- `agents/dag.py`

不删除，重构为服务：

```text
attack_chain_build(findings, business_model, tree)
attack_chain_next(tree)
attack_chain_validate(edge)
```

### 7.2 接入方式

- LLM 可调用 `attack_chain_build` / `attack_chain_next`。
- 结果写入 HypothesisTree，不是独立 DAG。
- 每条边必须有：
  - 前置条件
  - 工具
  - 证据
  - 失败模式
- 未验证的边不进入 confirmed chain。
- 报告/树突/Finding 同源。

### 7.3 验收

1. 树突能看到攻击链节点。
2. 每个链节点有 evidence_id。
3. 失败边进入 dead，不进入 confirmed。
4. 不再有“旧 Orchestrator 才能生成攻击链”的分叉。

---

## 8. 阶段 P1：学习闭环

### 8.1 Lesson

任务结束自动生成：

```json
{
  "target_features": [],
  "vuln_class": "",
  "preconditions": [],
  "payload_pattern": "",
  "evidence": [],
  "outcome": "success|failed",
  "confidence": 0.0,
  "source_task": "uuid",
  "flag_format": ""
}
```

### 8.2 入库

- 脱敏
- 去重（fingerprint）
- 质量检查
- 写入 `experience` / `contributions` Qdrant
- 失败案例写负经验

### 8.3 召回

新任务：

```text
TargetModel → embed → top-k lessons/cases → prompt
```

提示词明确：

- 历史经验是假设，不是事实
- 必须用当前目标证据验证

### 8.4 反馈

- 成功：权重上升
- 失败：下降
- 冲突：并排
- 过期：降权/标记
- 人工纠正：覆盖权重

### 8.5 比赛 profile

用户对话中的：

- flag 格式
- 平台 URL
- 账号/凭证引用
- 范围

持久化为 `competition_profile`，不只当前 prompt。

### 8.6 验收

1. 成功/失败任务都生成 lesson。
2. 下一任务能召回。
3. 召回内容带 source/score。
4. 权重随结果变化。

---

## 9. 阶段 P1：安全边界、审批删除、验证码

### 9.1 删除审批

- 从默认执行链移除 `ApprovalPolicy`。
- 删除前端审批中心入口/路由（保留历史审批只读查询，避免审计丢失）。
- 删除 `KERNEL_APPROVAL_ENABLED` 默认路径。
- 不再创建审批记录。
- 保留：
  - scope
  - egress
  - sandbox
  - read-only
  - 授权/范围校验
  - 审计日志

### 9.2 验证码

- 实现 `captcha_submit`（当前在 TOOL_NAMES 但未注册）。
- 暂停事件带：
  - provider
  - challenge URL
  - session/cookie
  - 目标/操作
- 用户输入：
  - captcha code/token
  - cookie
- 恢复：
  - 保存 token
  - 重试原操作
  - 失败再次暂停
- DASCTF gocaptcha：
  - 浏览器完成验证
  - 保存 token/cookie
  - `ctf_dasctf_submit` 带 token 重试

### 9.3 账号/2FA

- 统一 `waiting_credential`
- 凭证只存加密引用
- 恢复后继续原工具，不换方向

### 9.4 验收

1. 不再弹审批。
2. 验证码暂停后能继续。
3. 验证码后提交能重试。
4. 账号/2FA 不丢上下文。

---

## 10. 阶段 P1：前端

### 10.1 任务页

- 状态机视图
- stop/finalize
- report tab 只读 report event
- thinking tab 独立
- tree tab 读 `/tree`
- evidence drawer
- knowledge citations

### 10.2 树突

- 后端 tree 渲染
- 节点状态：open/verifying/dead/verified
- 点击节点看证据/尝试
- 横向滚动/缩放
- 不再从 events 拼假树

### 10.3 报告

- 原始 LLM 正文
- 五维
- 证据链
- 未验证假设
- 停止原因
- 不再“思考里有、报告页没有”

### 10.4 错误

- UUID/Long 不再 500
- 所有 API 错误有可读 message
- 不再弹“服务器内部错误”

---

## 11. 阶段 P2：测试、评测、迁移、文档

### 11.1 测试矩阵

- 单元：state machine、tree、fingerprint、report、knowledge
- 集成：UUID API、finding、checkpoint、DAG、approval removal
- E2E：
  - stop → report
  - duplicate → reject
  - failed branch → dead
  - captcha → resume → retry
  - CVE search
  - live search citation
  - learning recall
- 真实目标：
  - 至少 3 个授权靶场
  - 不允许人工代打

### 11.2 指标

- 重复调用拒绝率
- dead branch 率
- 报告 finalize 成功率
- task success
- knowledge hit/citation
- token/latency
- UUID 500 数

### 11.3 迁移

- UUID 映射表
- 旧数据回填
- 兼容 API
- feature flag
- 回滚方案

### 11.4 文档清理

- 新建唯一权威文档：
  - `docs/architecture/AIAS-7.0-CANONICAL.md`
  - 本修复计划
  - 能力台账
- 旧文档：
  - 先移动到 `docs/archive/`
  - 更新 README 链接
  - 确认无引用后删除重复/过期文档
  - 不删除审计证据和用户要求原文
- README 只保留当前状态，不再写“P1–P7 完成”之类无依据结论

---

## 12. 实施顺序

```text
Phase 0  冻结文档/接口清单/能力台账
Phase 1  统一状态机 + UUID + 报告 finalizing
Phase 2  树突后端 + attempt ledger + 去重/换向
Phase 3  ToolManifest + Observation + 证据 artifact
Phase 4  CVE/CPE/KEV/EPSS 工具 + 本地知识路由
Phase 5  外部实时检索（论坛/Exploit-DB/Advisory）
Phase 6  攻击链接入 tree / finding
Phase 7  学习闭环 + competition profile
Phase 8  删除审批 + captcha 恢复
Phase 9  前端 tree/report/evidence 改造
Phase 10 测试/迁移/文档清理
Phase 11 实时 NVD 更新（最后）
```

### 时间估算

- P0 运行时/报告/UUID：4–6 天
- 树突/去重/换向：4–6 天
- 工具/证据：3–5 天
- CVE/知识：3–5 天
- 外部检索：3–5 天
- 攻击链：2–4 天
- 学习闭环：3–5 天
- 验证码/审批删除：2–3 天
- 前端：3–5 天
- 测试/迁移/文档：4–6 天
- NVD 实时更新：3–5 天

总量：**约 5–7 周**（单人），可并行压缩。

---

## 13. 最终验收

1. 用户给 URL，LLM 自主建立业务模型和假设树。
2. 同一动作重复被拒绝，失败分支 DEAD，下一轮换方向。
3. 用户停止/说“输出报告”，5 秒内报告页有完整报告。
4. 报告保留原正文 + 五维 + 证据链。
5. UUID 在 Finding/Checkpoint/DAG/Report 全通。
6. 默认能查 CVE/CPE/KEV/EPSS。
7. 外部论坛/漏洞库能实时检索并引用。
8. 攻击链由 LLM-Core 生成并写入树。
9. 成功/失败任务都生成 lesson，下次能召回。
10. 不再有审批弹窗。
11. 验证码暂停后可恢复并重试。
12. 不再出现 UI 500、报告丢失、死循环复读。
13. 至少 3 个真实授权目标由平台自主完成。
14. README/路线图/能力台账一致。

---

## 14. 不删能力清单

以下能力**不允许删除**，只能重构/适配：

- 5.0 LLM 主循环
- 浏览器/HAR/JS/console/screenshot
- HTTP/session/mutation/evidence
- 81 工具与 16 域 lab
- CVE/CPE/KEV/EPSS
- 攻击树/攻击链/reflection
- Finding/五维/报告
- CTF 工具/CLI/API
- 验证码/账号暂停
- 授权/scope/egress/sandbox/read-only

删除的只有：

- 默认审批阻塞
- 重复/过期的干扰文档
- 伪树突/前端事件拼图作为控制面
