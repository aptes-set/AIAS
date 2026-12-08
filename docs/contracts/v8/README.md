# AIAS 8.0 P1 契约索引

- 版本：8.0-p1-contracts-r1
- 日期：2026-12-07
- 状态：**契约冻结中；不写业务代码**
- 上级计划：[../../00-IMPLEMENTATION-PLAN.md](../../00-IMPLEMENTATION-PLAN.md)
- 当前状态：[../../00-CURRENT-STATE.md](../../00-CURRENT-STATE.md)

## 契约文件

| 文件 | 内容 |
|---|---|
| [01-REASONING-AND-TOOL-ROUTER.md](01-REASONING-AND-TOOL-ROUTER.md) | Reasoner/Executor、DecisionFrame、ToolRouter、8.0 推理回归 |
| [02-API-CONTRACT.md](02-API-CONTRACT.md) | 公共/内部 API、SSE、错误、删除清单 |
| [03-DB-MIGRATION.md](03-DB-MIGRATION.md) | 新表、UUID、V18–V22、无旧数据迁移 |
| [04-STATE-MACHINE.md](04-STATE-MACHINE.md) | waiting_*/finalizing、转换表、停止/恢复 |
| [05-TREE-DAG.md](05-TREE-DAG.md) | TargetModel/Hypothesis/Attempt/Edge、frontier、dead/pivot |
| [06-REPORT-POC.md](06-REPORT-POC.md) | 报告门禁、PoC、证据、幂等 |
| [07-OOB-AUTH-SCOPE.md](07-OOB-AUTH-SCOPE.md) | OOB、登录态、captcha、scope/egress、本地靶场 |
| [08-TEST-BASELINE.md](08-TEST-BASELINE.md) | 测试金字塔、8.0 推理回归、E2E、发布门槛 |

## 规则

```text
P1 只允许修改 docs/contracts/v8 与文档索引
不允许改 backend/ai-platform/frontend/engine 业务代码
契约确认后才进入 P2
```
