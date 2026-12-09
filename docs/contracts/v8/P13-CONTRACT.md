# P13 契约：治理 / 合规 / 实战准备（scope·ROE·审计导出·备份回滚）

- 阶段：P13（原 CP-0/1/10 的收口）
- 状态：现行（2026-12-09）
- 上游：P7（auth_session / pivot / 越界拦截）、P2-07（AUTH）、P5（报告）
- 下游：P11（发布门禁）

## 1. 目的

让“谁授权、跑了什么、数据怎么保存、出事怎么回滚”四件事**可解释、可导出、可演练**：

```text
1. scope / ROE   授权边界（engagement）→ 任务 → 越界强制拒绝，三处一致
2. 审计导出      操作日志/任务事件可按过滤条件导出 JSON+CSV（给合规/复盘）
3. 备份 + 回滚   backup-db.ps1 → 恢复到影子库 → 表数/行数比对 → 清理；演练脚本一条命令
4. 越界证据      越界请求必须被拒，且留下可复现证据（请求/响应/scope 判定）
```

## 2. 不变量（硬）

```text
I1  越界拒绝是**执行点**行为，不是提示：请求不发出去，返回 out_of_scope + 判定依据。
I2  ROE 三条硬约束：授权状态必须 active、窗口必须有效、目标必须落在 scope 内；
    任一不满足 → 拒绝（fail-closed），并写审计事件。
I3  审计导出只读，不修改业务数据；导出文件写 docs/evidence/<stage>/，不进主库。
I4  备份/回滚演练必须在影子库（aias_restore_check）里做，不碰主库；演练后删除影子库。
I5  任何治理判定都要能在报告里引用（字段/取值/依据），不允许“黑盒拒绝”。
```

## 3. 交付物

| 文件 | 说明 |
|---|---|
| `scripts/e2e/verify_p13_governance.py` | 验收：scope/ROE 越界、审计导出、备份回滚演练 |
| `scripts/e2e/restore-drill.ps1` | 备份 → 影子库恢复 → 比对 → 清理（一条命令，UTF-8 with BOM） |
| `scripts/e2e/audit-export.py` | 调 `/api/admin/logs` 分页拉全量 → JSON/CSV 落盘 + 计数摘要 |
| backend `AdminLogController` | 新增 `GET /api/admin/logs/export`（json/csv，复用权限 `log:list`） |
| `docs/contracts/v8/P13-CONTRACT.md` | 本文 |

## 4. 验收（matrix P13）

```text
P13-01 L3  越界拒绝可复现：任务 scope 外的目标被硬拒（请求未发出）+ 审计事件
P13-02 L3  审计导出：分页拉全量 → JSON+CSV，条数与接口 total 一致，文件可解析
P13-03 L3  备份 + 回滚演练：备份成功、影子库恢复后关键表行数一致、影子库已清理
P13-04 L2  ROE 记录可读写：engagement 带 authorization_ref/scope/窗口；过期或未授权 → 拒绝
P13-05 L4  负向：无授权（无 engagement / 非 active）的任务不得执行越界动作
```

## 5. 已知边界

```text
N-P13-1  审计导出走管理端 API（log:list 权限）；普通用户只能导出自己任务的 task_event。
N-P13-2  engagement 的审批流仍是单级（提交→通过），多级审批不在本阶段。
```

## 6. 回滚

```text
代码：git revert <commit>
数据：无表变更（复用 engagement / operation_log / task_event）
演练：影子库删除即回滚（aias_restore_check 每次重建）
```
