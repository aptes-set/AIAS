# 05 · 树突与 DAG 契约

- 契约版本：8.0-p1-r1
- 目标：树突/DAG 是决策面，不是展示图

---

## 1. 数据模型

```text
TargetModel:
  tech_stack
  actors
  objects
  workflows
  trust_boundaries
  attack_surface

Hypothesis:
  id UUID
  parent_id UUID?
  dimension
  claim
  status open|verifying|verified|rejected|dead
  confidence
  evidence_ids
  failure_count

Attempt:
  id UUID
  hypothesis_id UUID
  tool
  args_hash
  result_hash
  status success|failed|unknown|duplicate
  evidence_ids

Edge:
  from
  to
  type
  precondition
  effect
  evidence_ids
  confidence
```

存储：

```text
task_tree.tree JSON    整体树 + target model + edges
task_attempt           规范化，用于去重
task_tree.version     乐观锁
```

---

## 2. Frontier 规则

```text
候选 = open + verifying
排除 dead/rejected
按 impact/confidence/cost/freshness 排序
每轮只给 Reasoner top-N（建议 5）
```

每个 hypothesis 必须可验证：

```text
claim 明确
证据类型明确
成功/失败判据明确
```

---

## 3. Attempt 规则

```text
工具调用必须绑定 hypothesis_id
fingerprint = hash(tool + canonical_args + target)
重复 fingerprint 直接拒绝
status=duplicate 写入 attempt
```

失败累计：

```text
同一 hypothesis 连续失败 >= 3
→ dead
→ 创建 pivot 假设
```

无新证据：

```text
连续 N 轮无 evidence/verified
→ 当前 hypothesis dead
→ 换方向
```

---

## 4. 决策注入

每轮 Reasoner 只看：

```text
目标摘要
active hypotheses top-N
dead 摘要
最近 evidence digest
attempts 摘要
next actions
```

不注入：

```text
完整事件流
全部历史工具结果
所有 dead 详情
```

---

## 5. DAG / 攻击链

```text
candidate：尚未验证
confirmed：有 evidence
dead：失败/不可达
```

规则：

```text
edge 必须有 precondition/effect/evidence
未验证 edge 不进 confirmed
confirmed chain 只引用 verified finding
前端 AttackChainView 只显示 confirmed/candidate/dead 三层
```

---

## 6. 前端

```text
DecisionBoard:
  左：目标/信任边界
  中：open/verifying + 下一步
  右：当前假设 Attempt/证据

AttackChainView:
  Vue Flow
  节点点击打开证据抽屉
  默认折叠详情

Timeline:
  状态转换/工具/证据
```

禁止：

```text
从 events 拼假树
把所有字段铺在节点上
```

---

## 7. 验收

```text
同一动作第二次被拒绝
失败分支 dead
Reasoner 下一轮不再选择 dead
前端显示 next action/evidence
tree version 冲突可检测
```

---

## 8. 不做什么

```text
不做纯展示 DAG
不让前端自行推导状态
不让 LLM 直接改 tree JSON 无校验
```
