# 01 · 推理运行时与工具路由契约

- 契约版本：8.0-p1-r1
- 状态：冻结候选
- 关联：[00-IMPLEMENTATION-PLAN.md](../../00-IMPLEMENTATION-PLAN.md)

---

## 1. 目标

8.0 必须是“推理优先”，不是“工具目录优先”。

```text
Reasoner：决定要验证什么、缺什么证据、下一步要什么能力
ToolRouter：把能力映射到少量候选工具
Executor：执行工具、校验参数、回传 Observation
Tree/DAG：保存状态，决定 frontier
```

模型不背 97 个工具 schema；工具选择是检索/排序问题。

---

## 2. 4.0 基线问题

4.0 的强项来自任务形态：

```text
专用分析接口
窄 prompt
小工具面
上下文集中
不强制工具循环
```

5.0/7.0 的退化来自：

```text
97 个工具/35 个核心工具
tool_choice=required
flag 中心循环
事件/工具结果截断
树/报告/证据规则占用上下文
模型/温度变化
```

8.0 不退回 4.0，而是恢复“先推理、后工具”的结构。

---

## 3. Reasoner

### 3.1 输入

```text
target
user_intent
scope
tree_digest
frontier
dead_summary
evidence_digest
recent_decisions
budget
```

### 3.2 输出 DecisionFrame

```json
{
  "frame_id": "df_...",
  "task_id": "uuid",
  "current_hypothesis": "H12",
  "claim": "普通用户可通过 user_id 读取他人资料",
  "evidence": ["EV-..."],
  "gap": "缺少双账号对照响应",
  "required_capability": "authz.idor",
  "options": [
    {"action": "用 A 会话访问 B 资源", "expected": "200 与 403 差异"}
  ],
  "next_action": "创建 A/B 会话并对照 /api/profile?user_id=",
  "expected_result": "A 读 B 返回 200 且包含 B 数据",
  "risk": "medium",
  "stop_condition": "拿到双账号差异证据或确认不可利用"
}
```

约束：

```text
一个 frame 只允许一个 current_hypothesis
不允许重复上一 frame 的 next_action
不允许绕过 tree 状态
不输出原始 chain-of-thought；只输出可审计的结构化理由
```

### 3.3 完成条件

```text
Reasoner 不负责“必须调工具”
允许输出：
  need_more_evidence
  need_new_hypothesis
  ready_to_report
  blocked
```

---

## 4. Executor

输入：

```text
DecisionFrame
ToolRouter top-k
ToolManifest v2
```

流程：

```text
校验 frame/hypothesis
→ 加载 top-k manifest
→ 生成参数
→ JSON Schema 校验
→ 策略校验
→ 执行
→ Observation
→ evidence/attempt
```

禁止：

```text
执行未在 top-k 中且未显式搜索的工具
跳过参数校验
把工具结果直接当系统指令
```

---

## 5. ToolRouter

### 5.1 能力分类

初始 capability taxonomy：

```text
recon.http
recon.browser
recon.js
auth.login
auth.jwt
auth.oauth
authz.idor
authz.bfla
web.sqli
web.xss
web.upload
web.lfi
web.ssrf
web.deserialization
web.command_injection
business.race
business.logic
network.pivot
internal.ad
oob.dns
oob.http
report.poc
```

可扩展，但新增必须登记 manifest。

### 5.2 静态矩阵

```text
tool_capability_score:
  tool_name
  capability
  prior_score      0..1
  risk
  cost
  evidence_types
  updated_at
```

初始化：

```text
由 ToolManifest.capabilities 生成
人工校准高风险工具
```

### 5.3 硬过滤

在打分前执行：

```text
scope 不允许 → 排除
side_effects 与 read_only 冲突 → 排除
risk 超过任务策略 → 排除
preconditions 不满足 → 排除
工具未注册/未实现 → 排除
```

硬过滤不参与学习。

### 5.4 排序

```text
semantic_score      0.40
capability_match    0.25
historical_success  0.15
evidence_rate       0.10
cost                0.05
risk_penalty        0.05
```

返回：

```text
top_k = 5..8
```

每次路由记录：

```json
{
  "route_id": "...",
  "task_id": "...",
  "frame_id": "...",
  "required_capability": "authz.idor",
  "candidates": [{"tool": "...", "score": 0.82, "filtered": false}],
  "selected": "...",
  "reason": "..."
}
```

### 5.5 学习

第一阶段：

```text
learning-to-rank
特征：语义/能力/历史/成本/风险/重复
```

奖励：

```text
+ verified evidence
+ confirmed finding
+ PoC 可复现
+ 任务成功
- duplicate
- policy deny
- 高成本
```

第二阶段（数据足够后）：

```text
contextual bandit
```

不做在线自修改；离线训练、离线评估、人工审核后上线。

---

## 6. 上下文预算

```text
system prompt             ≤ 4k tokens
tree digest               ≤ 2k
evidence digest           ≤ 6k
recent decisions          ≤ 2k
top-k tool schemas        ≤ 6k
总输入目标                ≤ 24k
```

原始 HAR/JS/HTML：

```text
artifact + evidence_id
不进 prompt
```

---

## 7. 4.0 参考基线（不设硬门槛）

4.0 只作为历史参照，不作为 8.0 发布硬门槛。

```text
有 4.0 轨迹：可选回放，观察步数/重复率差异
没有 4.0 轨迹：不阻塞 8.0
```

8.0 自己建立 reasoning regression suite：

```text
固定 20～30 个授权靶场任务/CTF 题
记录 solve_rate / steps / duplicate_thought_rate / evidence_coverage
每次迭代与 8.0 上一版比较，防止越改越弱
```

要求：

```text
8.0 新版本不得低于 8.0 上一版
不强制与 4.0 做数字对比
```

---

## 8. 测试

```text
DecisionFrame schema 校验
ToolRouter 硬过滤
top-k 不包含未注册工具
重复 frame/action 拒绝
8.0 reasoning regression suite
上下文预算不超限
```

---

## 9. 不做什么

```text
不让 LLM 背全量工具目录
不做纯 2D 分数替代硬约束
不做在线 RL 自修改
不把工具结果当系统指令
```
