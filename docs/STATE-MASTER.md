# 状态主线 · P 系列收口

> 每个 Phase 结束更新。写**实测数字**，不写"已完成"。
> 压缩后恢复顺序：本文件 → `docs/DECISIONS.md` → `docs/RUNBOOK.md`。

## 当前

- Phase: 1–4 已完成并通过闸门；正在做 5（改名与迁移，含 BLOCKED-BY-TIME 项）
- 已完成 Phase: 0（基线）/ 1（越权闭环）/ 2（能力缺口 A，BYOK-04 DEGRADED）/ 3（能力缺口 B）/ 4（扫描器与通道）
- 最近一次 GLOBAL: 2026-12-10 04:22 / **9/9 PASS** / `docs/evidence/acceptance/GLOBAL-20261210_042213.json`
- 主库: task=0 / scan_task=1（清理走 db-safe-delete，证据 `docs/evidence/db-delete/20261210_0422*`）

## 基线（2026-12-10 03:34 采样）

```text
AIAS          branch v8-clean  HEAD 4c453cb  working tree clean
AIAS-docker   branch main      HEAD c837d1a  working tree clean
容器 healthy  aias-ai / aias-backend / aias-frontend / aias-mysql / aias-browser-browser-handoff-1 = 5/5
主库           aias.task=0  aias.scan_task=1  aias.task_evidence=1  aias.task_event=0
GLOBAL 条目    9 条（G-01..G-08，G-05 拆 a/b）
matrix 阶段    17 → 31（新增 AUTHZ/LAB-IDOR/LAB-PH/LAB-RL/P3B/TRIVY/MCP/PIVOT/PROTO/PH/EXP/ROE/TREE/BYOK）
G-04 passed    1521 → 1760（本轮新增 ~239 条测试）
```

## Phase 1（越权闭环）— 完成

| 项 | 状态 | 证据 |
|---|---|---|
| 1.1 判定器 4 种 verdict | 已完成 | `verify_authz.py --all` 5/5；单测 21 条；`docs/REPORT-2026-12-10-PHASE-1.md` |
| 1.2 事件 `authz_need_detected` + UI | 已完成 | `app/runtime/authz_hint.py`（10 单测）+ 前端 `authz-hint.test.js`（12 条）/ `npm test` 83 passed |
| 1.3 IDOR 靶场 | 已完成 | `verify_lab_idor.py` 3/3（18181/18182，跨端口 401） |
| 1.4 占位符靶场 | 已完成 | `verify_lab_placeholder.py` 2/2（18191） |
| 1.5 限流靶场 | 已完成 | `verify_lab_ratelimit.py` 3/3（18192） |
| 1.6 matrix 13 条 | 已完成 | AUTHZ 5 / LAB-IDOR 3 / LAB-PH 2 / LAB-RL 3 全 PASS |
| 1.7 P9 reports 空/错态 | 已完成 | P9-06 / P9-07 两条新矩阵项 PASS；P9 现在 PASS=6 + 1 PENDING-HUMAN（人眼） |

## Phase 2（能力缺口 A）— 完成，1 条 DEGRADED

| 项 | 状态 | 证据 |
|---|---|---|
| 2.1 占位符 + service 接线 | 已完成 | `verify_ph.py` 3/3；`compiled_args.placeholders_resolved` |
| 2.2 结论回注 | 已完成 | `verify_tree.py` 3/3（edges=3 confirmed=2 dead=1） |
| 2.3 ROE 两路径 | 已完成 | `verify_roe.py` 4/4 + backend `RoeReplayGateTest` 4/4 |
| 2.4 探索偏置 | 已完成 | `verify_exp.py` 3/3（with_hint=[5,5,5] without=[2,2,2]） |
| 2.5 BYOK 真栈 | **DEGRADED** | BYOK-01/02/03 PASS；BYOK-04 错 key 仍 running（DEF-01） |

## Phase 3（能力缺口 B）— 完成

`P3B` 15/15 PASS（BIZ 3/3 缺陷、FLAG steps=1、SRC 3/3 项目、PHAR exploited、CMDI uid+盲型、P8-04 真模型 9/9 未被注入）。

## Phase 4（扫描器与通道）— 完成

TRIVY 4/4（真 CVE 1472 条）、MCP 5/5、PIVOT 4/4、PROTO 4/4；工具层两处补丁已落地（DEF-02/DEF-03 关闭）。

## 下一步

1. Phase 5：N-23 已做（`InternalAuthSessionOwnershipTest` 5/5）；5.3 已满足（库名 aias）；5.1/5.2/5.4/5.5 按 DECISIONS D-009/D-010 处置。
2. Phase 6/7：L5 闸门脚本 `scripts/e2e/l5_gate.py` 已就绪（含 scan_task dump/restore）；L6 盲测 3/3 已过。
3. Phase 8：全量重跑 + 最终报告。
