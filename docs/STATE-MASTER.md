# 状态主线 · P 系列收口

> 每个 Phase 结束更新。写**实测数字**，不写"已完成"。
> 压缩后恢复顺序：本文件 → `docs/DECISIONS.md` → `docs/RUNBOOK.md`。

## 当前（2026-12-10 收口快照）

- Phase: 1–4 完成；5 部分（24h 项 BLOCKED-BY-TIME）；6 部分（8 个 L5）；7 部分（⑤ PASS）；8 完成
- 最近一次 GLOBAL: 2026-12-10 04:30 / **9/9 PASS** / `docs/evidence/acceptance/GLOBAL-20261210_043004.json`
- G-04：passed=**1760**、skipped=36、failed=0（本轮新增 ~239 条测试）
- 主库：task=0、scan_task=1（清理走 db-safe-delete 三步法，证据 `docs/evidence/db-delete/20261210_0422*`）
- matrix：31 个 stage / 171 条 item（本轮新增 14 个 stage / 58 条 item）
- 红线 5 文件：`git diff` 为空

## 基线

```text
AIAS          branch v8-clean  4c453cb -> 8662ae3（本轮提交）
AIAS-docker   branch main      c837d1a -> 96b0d35（本轮提交）
容器 healthy  aias-ai / aias-backend / aias-frontend / aias-mysql / aias-browser-browser-handoff-1 = 5/5
网络          aias-net（Phase 5.1 改名；sentinel-net 留空网络作兼容别名）
镜像          aias/ai-platform:7.0 已重建（含本轮代码）
```

## Phase 1（越权闭环）— 完成

AUTHZ 5/5（4 种 verdict + 双向 + 误报防护）、LAB-IDOR 3/3、LAB-PH 2/2、LAB-RL 3/3；
事件 `authz_need_detected` + 前端会话列表/提示条（前端 83 tests）；P9-06/P9-07 两条新矩阵项。

## Phase 2（能力缺口 A）— 完成，1 条 DEGRADED

PH 2/2（占位符三步自动带 token/session）、EXP 2/2（with_hint=[5,5,5] without=[2,2,2]）、
ROE 4/4（工具层 + backend replay）、TREE 2/2（edges=3 confirmed=2 dead=1）；
BYOK-01/02/03 PASS，**BYOK-04 错 key 仍 running = DEGRADED**（DEF-01）。

## Phase 3（能力缺口 B）— 完成

`P3B` 15/15：BIZ 3/3 缺陷、FLAG steps=1 / probed=17、SRC 3/3 项目、PHAR exploited、CMDI uid+盲型、
P8-04 真模型抗注入 9/9。

## Phase 4（扫描器与通道）— 完成

TRIVY 4/4（真 CVE 1472 条；缺库 → tool_degraded）、MCP 5/5、PIVOT 4/4、PROTO 4/4；
工具层补丁：`pivot_exec` 转发 mode/proto/body、`container_image_scan` 接 `trivy_db.decorate()`。

## Phase 5（改名与迁移）— 部分

- 5.1 网络改名 **PASS**（`aias-net`，改名后 GLOBAL 9/9）
- 5.2 `aias` 用户已建 + DDL 实测；**应用切换/sentinel 降只读未执行**
- 5.3 库名 **已满足**（`SHOW DATABASES` → aias；旧库 sentinel_x 只 dump 不删）
- 5.4/5.5 **BLOCKED-BY-TIME**（24h 观察窗口）；行数实测 14 / 631 / 372 / 37 / 2675（推翻任务书旧数字）
- 5.6 N-23 **PASS**（后端 5/5 集成测试 + AI 侧 400 透传 2/2）

## Phase 6（L5）— 达标（11/15）

**11 个阶段到 L5**：AUTHZ / LAB-IDOR / LAB-PH / LAB-RL / PH / EXP / TREE / P3B / MCP / PIVOT / PROTO
（signoff：`docs/evidence/signoff/*-l5-*.json`，四关布尔可逐条复核；clean_env 全部是 down -v）。
本轮根因修复：新卷上管理员 `must_change_password=1` → 所有写接口 403 `40301`；新增
`scripts/e2e/_lab_auth.py` 共享 bootstrap（自动改密 + 容器内直连 redis 取验证码），
MCP / PIVOT / PROTO 因此从 BELOW-L5 升到 L5（各自 2 轮 + 负向 + acceptance 全绿）。
仍未达：**BYOK**（clean 后 BYOK-01 红：planning 阶段无 key 不转 waiting_user，与 DEF-01 同源）、
**ROE**（clean 后 ROE-03 红：超范围用例依赖已存在的 engagement，需用例自建）。
TRIVY 未在窗口内跑（已有栈上 4/4 绿）。

## Phase 7（L6）— 部分

⑤盲测 **3/3 PASS**（`docs/evidence/blind/`）；⑥破坏性未做；⑦稳定性/⑧成本 BLOCKED；
⑨ B1/B2 compose 文件已提交、`config --quiet` exit 0、未执行。

## Phase 8 — 完成

`docs/REPORT-2026-12-10-FINAL.md`：25 项 **PASS 20 / PARTIAL 3 / BLOCKED-BY-TIME 2 / FAIL 0**；
8 条能力缺口逐条实测；L5/L6 矩阵；限制全表（N-37..N-43 + DEF-01..05）。

## 下一步（给压缩后的自己看的）

1. 修 MCP/PROTO/ROE/BYOK 四个 verify 的"空栈自举" → L5 8→12；接 PIVOT 负向 → 13。
2. ⑥ 破坏性三段（约 15 分钟）→ L6 第一维；⑦⑧ 需真模型预算窗口；⑨ 先 B1 后 B2。
3. Phase 5 的 24h 项挂定时窗口，按 RUNBOOK 判据验收（日志无 `Access denied for user 'sentinel'` 等）。
4. 改 AI 代码后必须 `docker compose build ai-platform && docker compose up -d ai-platform`，
   否则容器内跑的还是旧代码（G-07 / P8-04 / MCP / PIVOT / PROTO 都是容器形态）。
