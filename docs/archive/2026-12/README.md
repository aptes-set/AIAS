# 历史材料归档（2026-12）

这里的文件**只作为工作痕迹**，用于追溯“某个版本当时是什么状态 / 当时怎么判断的”。

**不能当作版本现状使用**：

- 现行计划只看 [../../00-PLAN.md](../../00-PLAN.md)
- 现行状态只看 [../../00-CURRENT-STATE.md](../../00-CURRENT-STATE.md)
- 现行缺陷只看 [../../00-DEFECTS.md](../../00-DEFECTS.md)
- 现行规则只看 [../../00-RULES.md](../../00-RULES.md)

任何“CP 已完成 / P5 已完成 / 部署全绿”之类的表述，如果出自本目录，一律按历史陈述处理，
不作为验收依据（见 00-RULES R1）。

## 归档内容

```text
00-IMPLEMENTATION-PLAN.md / 00-UPGRADE-PLAN.md     旧阶段计划
CP-AUDIT-2026-12-08.md / CP任务计划现状总结.md      CP 审计与封存结论
P0-DEPLOY-CONTRACT / P0-FREEZE                     P0 收口证据与冻结记录
P1-FIX-REPORT-2026-12-09.md                        P1 级缺陷修复证据
P2-* / P3-* / P4-*                                 各阶段实施记录、契约、验收报告
P5..P11-*-DEFINITION-OF-DONE.md                    各阶段验收文档（已被 00-PLAN 吸收）
P5-P11-HANDOFF.md / P-ROADMAP-2026-12-09.md        交接与路线图（已被 00-PLAN 取代）
REMAINING-WORK-2026-12-08.md                       当时的未做项清单
p0/ p1/ audit/ upgrade/                            更早的审计/升级资料
```

## 使用约定

```text
1. 不要在本目录新增“计划/状态”类文档；新计划写进 docs/00-PLAN.md。
2. 归档文档之间的互相链接可能已失效（文件被移动），按文件名在 archive/2026-12 下找。
3. 需要引用某条历史结论时，写“（历史，见 archive/2026-12/xxx.md）”并说明适用版本。
```
