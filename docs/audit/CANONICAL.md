# AIAS 7.0 Canonical Documents

> 只有一个有效来源；旧状态/旧审计/旧交接文档已移入 `docs/archive/2026-10-legacy/`，不再作为当前状态依据。

## 当前唯一有效

1. **全量审计**
   [FULL-SYSTEM-AUDIT-2026-11-01.md](FULL-SYSTEM-AUDIT-2026-11-01.md)

2. **统一修复计划**
   [AIAS-7.0-REMEDIATION-PLAN.md](AIAS-7.0-REMEDIATION-PLAN.md)

3. **能力台账（需求基线）**
   [../p0/07-CAPABILITY-LEDGER.md](../p0/07-CAPABILITY-LEDGER.md)

4. **架构/接口/契约**
   以修复计划中的 TaskRuntime、ToolManifest、Tree、Knowledge、Report 定义为准。

## 已归档

`docs/archive/2026-10-legacy/` 中的文档只用于历史追溯：

- 旧 `P1-P7-FINAL-STATUS`
- 旧 `P1-P7-FULL-AUDIT`
- 旧 `FULL-AUDIT-20261030`
- 旧交接文档

## 原则

- 旧文档中的“完成/全绿”不能作为当前验收依据。
- 当前状态只看代码、测试、真实部署和本目录两份文档。
- 任何新的“完成”必须同时更新：
  - 能力台账
  - 测试证据
  - 真实目标回归
