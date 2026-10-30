# 架构决策记录（ADR）

> 目的：把"我们讨论过、你拍板过"的设计决定固化成文件。
> 规则：**改实现前先看 ADR；要改 ADR 必须写"推翻理由"并升版本**，不接受"我记得当时说的是……"。

## 索引

| ADR | 决策 | 状态 | 约束阶段 |
|---|---|---|---|
| [ADR-001](ADR-001-planning-model-c.md) | 规划模型 C：符号搜索定路径，LLM 只做落地 | 已接受 | P3 |
| [ADR-002](ADR-002-fact-predicates.md) | 事实用**类型化谓词**（v1 共 20 个） | 已接受 | P1/P3 |
| [ADR-003](ADR-003-primitive-tool-vuln.md) | 原语/工具/漏洞/战术四层收敛（增强版） | 已接受 | P3/P5 |
| [ADR-004](ADR-004-invocation-kernel.md) | 工具与 invoke 解耦，唯一执行咽喉 | 已接受 | P1/P4 |
| [ADR-005](ADR-005-evidence-gate.md) | 证据门禁：control/probe/signal 三元组 | 已接受 | P1/P3 |
| [ADR-006](ADR-006-knowledge-dual-channel.md) | 知识双通道：文档不得直接造链边 | 已接受 | P2 |
| [ADR-007](ADR-007-task-sandbox.md) | 任务级执行环境：bwrap 命名空间 + overlay 根（独立特权 runner） | 已接受 | P4 |

## 状态词

- **已接受**：执行中，实现必须遵守；
- **已废弃**：被新 ADR 取代（注明取代者）；
- **待定**：讨论中，不作为约束。

## 与规格书的关系（重要）

这 6 条 ADR **不删减规格书里的任何能力**，只改变"怎么实现"和"什么算做完"。
任何一条 ADR 与规格书冲突时：**以规格书的能力要求为准，以 ADR 的实现方式为准**。
如果某条 ADR 会导致某个能力做不出来，那就是 ADR 写错了，回来改 ADR——不是砍能力。

能力的覆盖情况统一由 [../p0/07-CAPABILITY-LEDGER.md](../p0/07-CAPABILITY-LEDGER.md) 追踪，**台账里每一条都必须有归宿，且只许更强**。
