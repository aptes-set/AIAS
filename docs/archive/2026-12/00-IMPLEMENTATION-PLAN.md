# AIAS 8.0 任务计划（最终版）

- 版本：AIAS 8.0
- 日期：2026-12-07
- 状态：**待批准后执行**
- 依据：[00-CURRENT-STATE.md](00-CURRENT-STATE.md)、[00-DEFECTS.md](00-DEFECTS.md)
- 原则：**推理优先；工具服务推理；一个控制面；旧运行时代码全删；旧数据不保留**

---

## 0. 最终决策

```text
1. 版本：AIAS 8.0
2. 旧运行时代码/旧接口/旧前端入口：全部删除
3. 旧数据：不保留、不建 legacy_*、不做数据库备份
4. 代码回滚：只依赖 Git/Gitee
5. 控制面：一个 TaskRuntime，位于 backend
6. 推理：Reasoner + Executor 两阶段，同一运行时
7. 工具：ToolRouter + ToolManifest v2，不把 97 个 schema 塞进 prompt
8. 树突/DAG：唯一决策面，不是展示图
9. OOB：统一服务
10. 内网/后渗透：先本地授权靶场
11. 目标调度：本轮不做
```

明确风险：

```text
数据迁移不可逆。迁移失败不能靠备份恢复，只能重新初始化。
代码可回滚，数据不可回滚。
```

---

## 1. 目标架构

```text
Vue 3 控制台
  │ HTTPS + SSE
  ▼
backend（Java 17 / Spring Boot 4.1.2）
  ├─ TaskRuntime：唯一任务状态源
  ├─ TaskStateMachine：状态 + transition log
  ├─ TreeStore：TargetModel/Hypothesis/Attempt/Edge
  ├─ EvidenceStore / FindingStore / ReportStore / PocStore
  ├─ AuthSession / CredentialVault / Scope
  ├─ OobRegistry
  └─ REST + SSE
        │ X-Internal-Token
        ▼
ai-platform（Python 3.11 / FastAPI）
  ├─ ReasoningRuntime：Reasoner + DecisionFrame
  ├─ ToolRouter：过滤 + 检索 + 排序 + top-k
  ├─ ToolManifest v2
  ├─ Executor
  ├─ ReportFinalizer
  ├─ RagTrust
  └─ OobClient
        │
        ▼
engine（Python 3.13）
  └─ 扫描通道（RabbitMQ）
```

### 1.1 核心原则

```text
Reasoner 决定“要什么能力”
ToolRouter 决定“哪些工具值得看”
Executor 决定“怎么执行”
Tree 决定“现在验证什么”
Report 只引用证据
```

模型不背工具目录。

---

## 2. 技术选型

| 项 | 选型 | 说明 |
|---|---|---|
| 任务状态源 | backend MySQL | 唯一状态、UUID、RBAC、恢复 |
| AI 侧状态 | 无 TaskRegistry | AI 只执行，不保存任务状态 |
| 推理 | Reasoner + Executor | 同一 TaskRuntime 的两阶段 |
| 工具选择 | ToolRouter | capability 矩阵 + 向量检索 + 学习排序 |
| 工具契约 | ToolManifest v2 + JSON Schema 2020-12 | input/output/preconditions/evidence |
| UUID | `CHAR(36)` | Java/Python/JSON 直接兼容 |
| 树/DAG | MySQL `task_tree` JSON + `task_attempt` | 树整体读写，attempt 去重 |
| 前端图 | Vue Flow | 只画 DAG/攻击链；决策板用 Element Plus |
| 指标图 | ECharts | 趋势/分布，不画交互树 |
| OOB | 独立 `oob` 容器 | DNS/HTTP 回调，统一证据 |
| 可观测 | Micrometer/Prometheus + 结构化日志 | 现有基础 |
| E2E | Playwright | 真实 UI/SSE/停止/恢复 |

---

## 3. 推理运行时

### 3.1 Reasoner

输入：

```text
目标
用户意图
当前树摘要
frontier
dead 摘要
证据 digest
最近决策
预算
```

输出 `DecisionFrame`：

```json
{
  "current_hypothesis": "H12",
  "evidence": ["E-..."],
  "gap": "缺少管理员接口的越权证据",
  "required_capability": "authz.idor",
  "options": [],
  "next_action": "验证 user A 读取 user B 资源",
  "expected_result": "403/200 差异",
  "risk": "medium"
}
```

约束：

```text
Reasoner 不直接调工具
不允许重复同一 DecisionFrame
不允许绕过树状态
不强制 tool_choice=required
```

### 3.2 Executor

```text
接收 DecisionFrame
→ ToolRouter top-k
→ 加载 top-k manifest
→ 参数校验
→ 执行
→ Observation
→ 证据/Attempt
```

---

## 4. ToolRouter

### 4.1 静态先验

```text
tool × capability 矩阵
每个 cell：匹配度、风险、成本、证据类型
```

能力分类示例：

```text
recon.http
recon.browser
auth.login
auth.jwt
authz.idor
web.sqli
web.xss
web.upload
web.ssrf
web.deserialization
network.pivot
internal.ad
oob.dns
oob.http
report.poc
```

### 4.2 运行时排序

```text
1. 硬过滤：
   scope
   risk
   side_effects
   preconditions
   read_only
   approval
2. 语义检索：
   capability embedding + tool description embedding
3. 历史排序：
   成功率、平均耗时、证据产出率、重复率
4. 返回 top-k = 5～8
```

### 4.3 学习

```text
先做 learning-to-rank，不上 RL
特征：
  semantic_score
  capability_match
  historical_success
  evidence_rate
  cost
  risk
  duplicate_rate
奖励：
  + verified evidence
  + confirmed finding
  + PoC
  + task success
  - duplicate
  - policy deny
  - high cost
```

冷启动：

```text
manifest + embedding 即可路由
无历史数据也能用
```

落库：

```text
tool_capability_score
tool_route_log
```

---

## 5. 状态机

```text
created
planning
running
waiting_user
waiting_captcha
waiting_credential
waiting_approval
finalizing
done
stopped
failed
```

允许转换：

```text
created → planning
planning → running | failed
running → waiting_* | finalizing
waiting_* → running | finalizing
finalizing → done | stopped | failed
```

规则：

```text
所有终止路径先 finalizing
finalizing 幂等
每次转换写 task_transition
AI 只能请求转换，backend 校验
停止后 5～10 秒内生成 report
```

---

## 6. API

```text
POST   /api/v1/tasks
GET    /api/v1/tasks
GET    /api/v1/tasks/{uuid}
GET    /api/v1/tasks/{uuid}/events
GET    /api/v1/tasks/{uuid}/events/stream
GET    /api/v1/tasks/{uuid}/tree
GET    /api/v1/tasks/{uuid}/report
GET    /api/v1/tasks/{uuid}/poc
POST   /api/v1/tasks/{uuid}/stop
POST   /api/v1/tasks/{uuid}/resume
POST   /api/v1/tasks/{uuid}/interventions
GET    /api/v1/tasks/{uuid}/timeline
```

删除：

```text
/api/ai/pentest/**
/api/ai/orchestrator/**
/api/v1/agent/run
/api/v1/agent/users/{user_id}/**
旧 Long 任务接口
```

---

## 7. 数据模型

核心表：

```text
task
task_transition
task_event
task_tree
task_attempt
evidence
finding
report
poc
auth_session
task_scope
oob_callback
tool_capability_score
tool_route_log
```

关键约束：

```text
task.id CHAR(36)
task_event UNIQUE(task_id, seq)
task_attempt UNIQUE(task_id, tool, args_hash)
finding UNIQUE(task_id, hypothesis_id, evidence_hash)
report UNIQUE(task_id)
```

迁移：

```text
V18 task runtime
V19 tree/attempt
V20 evidence/report/poc
V21 auth/scope/oob
V22 删除旧表/旧字段
```

不做 `legacy_*` 保留；确认后直接清理旧表。

---

## 8. 树突 / DAG

```text
TargetModel
Hypothesis: open/verifying/verified/rejected/dead
Attempt
Edge: precondition/effect/evidence/confidence
```

规则：

```text
工具调用必须绑定 hypothesis_id
重复 fingerprint 直接拒绝
连续无新证据 → dead
frontier 只保留 open/verifying
每轮 prompt 只注入 active/dead 摘要/next actions
攻击链只从 verified finding/edge 生成
```

前端：

```text
DecisionBoard：目标 / 假设 / 证据三栏
AttackChainView：confirmed / candidate / dead
TaskTimeline：状态/工具/证据
```

---

## 9. 报告 + PoC

每个 verified finding 必须带：

```text
poc:
  target
  precondition
  request
  response
  reproduce_steps
  expected_result
  evidence_ids
  confidence
```

报告规则：

```text
没有证据不进 confirmed
thinking 不能当 final
stop/error 生成 incomplete
PoC 从证据生成
```

---

## 10. 认证 / 内网 / 后渗透

```text
auth_session：
  cookies / headers / token 加密
  角色标签
  任务隔离

waiting_captcha / waiting_credential：
  人工接管 → 恢复原动作

内网：
  资产图
  pivot / proxy / tunnel
  凭据保险箱
  横向路径
  后渗透审计
```

只在本地授权靶场执行。

---

## 11. OOB

```text
oob 服务：
  DNS/HTTP callback
  token/域名
  callback 入库
  TTL 清理
```

工具：

```text
oob_probe
oob_poll
```

---

## 12. RAG 可信度

```text
source_trust
source_url
fetched_at
ttl
acl
doc_hash
injection_flags
```

规则：

```text
冲突并列
stale 标记
不可信文档不进入系统指令区
RAG 投毒测试
```

---

## 13. 前端

```text
Vue 3 + TS + Element Plus + Pinia
Vue Flow（DAG）
ECharts（指标）
```

删除：

```text
api/orchestrator.js
ExpertStrategy 旧入口
BranchDag 事件拼图
旧审批/旧任务页
```

新增：

```text
DecisionBoard
AttackChainView
TaskTimeline
EvidenceDrawer
PocPanel
Resume/CaptchaPanel
```

---

## 14. 可观测

```text
trace_id
task_id
run_id
tool_call_id
event_seq
```

指标：

```text
task_success_rate
report_finalize_rate
duplicate_action_rate
dead_branch_rate
evidence_coverage
tool_route_hit_rate
tool_error_rate
provider_error_rate
p95_task_duration
```

---

## 15. 8.0 推理回归基线

4.0 只作历史参考，不设硬对比门槛。

```text
1. 建 20～30 个授权靶场任务/CTF 题
2. 记录 solve_rate / steps / duplicate_thought_rate / evidence_coverage
3. 8.0 每个版本与上一版比较
4. 新版本不得低于上一版
5. 没有稳定回归基线，不发布
```

---

## 16. P11 本地靶场

```text
1. sx-lab-web
   IDOR / JWT / SSRF / upload / LFI / deserialization

2. DVWA
   SQLi / XSS / LFI / command injection

3. sx-lab-ad / sx-lab-internal
   AD + pivot + 横向 + 登录态
```

第三个在 P7 同步搭建。

---

## 17. 阶段计划

### P0：冻结与开分支

```text
打 tag 7.0-final
建 v8-clean 分支
停止 7.0 功能开发
确认无数据备份策略
```

产出：8.0 分支基线。  
验收：分支可构建，旧 7.0 可 checkout。

### P1：契约冻结

```text
01-REASONING-AND-TOOL-ROUTER.md
02-API-CONTRACT.md
03-DB-MIGRATION.md
04-STATE-MACHINE.md
05-TREE-DAG.md
06-REPORT-POC.md
07-OOB-AUTH-SCOPE.md
08-TEST-BASELINE.md
```

产出：所有契约文档。  
验收：你确认 API/表/状态机/路由契约后，才写代码。

### P2：Backend TaskRuntime

```text
task/task_transition/task_event
TaskStateMachine
stop/finalizing
SSE
UUID
```

产出：可创建/停止/恢复任务。  
验收：停止后有报告；一个任务一套状态。

### P3：AI ReasoningRuntime + ToolRouter

```text
Reasoner/Executor
DecisionFrame
ToolRouter
ToolManifest v2
top-k 工具加载
```

产出：推理与工具解耦。  
验收：prompt 不再包含全量 97 schema；重复动作下降。

### P4：树突/DAG 决策

```text
task_tree/task_attempt
frontier
dead/pivot
prompt 注入
```

产出：树驱动下一步。  
验收：dead 不再出现；重复分支被拒。

### P5：执行约束 + 报告/PoC

```text
RunPolicy
ProgressLedger
ReportFinalizer
PocStore
```

产出：报告带 PoC。  
验收：verified finding 必有 PoC；无证据不进 confirmed。

### P6：OOB

```text
oob 服务
oob_probe/oob_poll
callback 证据
```

验收：盲 SSRF 能回连。

### P7：认证 / 内网 / 后渗透

```text
auth_session
captcha/credential 等待
pivot/proxy/tunnel
内网资产图
```

验收：授权靶场登录态 + 横向链路跑通。

### P8：RAG 可信度

```text
trust/ttl/conflict/acl
投毒测试
```

验收：冲突不静默合并；投毒不进入系统指令。

### P9：前端重构

```text
DecisionBoard
AttackChainView
Timeline
Report/PoC
Resume
删除旧入口
```

验收：树能看出为什么走下一步；旧页面不存在。

### P10：旧代码清理 / 切换

```text
删除旧 Orchestrator/Controller/Service/DTO/Entity
删除旧前端 API
执行 V18–V22
切换 8.0
```

验收：旧接口 404；仓库无旧控制面引用。

### P11：测试 / 验收

```text
AI/Java/前端/preflight
E2E stop/restart/captcha
3 个本地靶场
8.0 推理回归基线
```

验收：全绿 + 8.0 回归不低于上一版。

---

## 18. 工期

```text
P0–P1   2 天
P2      4–5 天
P3      4–5 天
P4      4–5 天
P5      3–4 天
P6      2–3 天
P7      4–5 天
P8      2–3 天
P9      4–5 天
P10     3–4 天
P11     4–5 天

合计约 6–8 周
```

---

## 19. 完成定义

```text
1. 一个 TaskRuntime
2. Reasoner/Executor 分离
3. ToolRouter 不再把全量 schema 塞 prompt
4. 树突/DAG 驱动决策
5. waiting_* + stop + report
6. UUID 全链路
7. 报告带 PoC
8. OOB 可用
9. 登录态/内网/后渗透在本地靶场跑通
10. 8.0 推理回归不低于上一版
11. AI/Java/前端/preflight 全绿
12. 旧代码/旧接口/旧前端入口全删
```

---

## 20. 下一步

P1 契约已完成（见 `docs/contracts/v8/`），下一步进入 P2：Backend TaskRuntime + 状态机 + UUID。
