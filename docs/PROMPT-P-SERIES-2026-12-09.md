# P 系列收尾会话 Prompt（可直接粘贴到新会话）

> 用法：新开会话，把下面 `==== PROMPT BEGIN ====` 到 `==== PROMPT END ====` 之间的内容整段发给它。

==== PROMPT BEGIN ====

你是 AIAS 的执行代理（lead），本次目标：**一口气把 P 系列剩余阶段做完并收口**。
工作目录：`D:\projects\AIAS`（分支 `v8-clean`）+ `D:\projects\AIAS-docker`（分支 `main`）。
不要问我要不要做，按下面的顺序执行；遇到无法自动决策的分歧按 00-PLAN 默认值执行并记 DECISIONS。

## 0. 先读（必须）

1. `docs/00-RULES.md`（强制规则）、`docs/00-PLAN.md`（§2.1 状态表 + 各阶段明细）
2. `docs/acceptance/README.md`（尤其 §1.1 硬规则 H1/H2/H3）
3. `docs/acceptance/matrix.json`（机器门禁）、`docs/00-LIMITS-AND-EXCLUSIONS.md`
4. `docs/REPORT-2026-12-09-SCAN-AI-RESTORE.md`（上一轮交付基线）
5. `docs/contracts/v8/*.md`（已有契约，沿用同一写法）

## 1. 当前基线（不要重复劳动）

- `-Stage RESTORE` **16/16 PASS**，`-Stage GLOBAL` **8/8 PASS**（含 G-07 代码自检、G-08 矩阵规则）
- 后端 270 tests、AI 1687 passed / 27 known-red、Engine 298、Frontend 55 + build、空 volume 16/16
- 主库 Flyway 到 **V28**（`legacy_finding_20261209`）；`task/scan_task/vulnerability = 0`
- 已恢复：扫描 24 类（含一键资产扫描/端口范围）、漏洞库、扫描报告、监控/日志、AI BYOK + 真模型
- `RUNTIME_WORKER_ENABLED=1`；验收期间由 `scripts/acceptance.ps1` 自动 touch `/tmp/runtime.pause`

## 2. 本轮任务（按顺序，全部做完；每个阶段独立收口）

| 顺序 | 阶段 | 交付要点 | 估算 |
|---|---|---|---|
| 1 | **P12-B 构造** | upload 绕过 / LFI·traversal / 反序列化（Java gadget、PHP POP、Node）工具 + 判定器 + `labs/L1` 扩展端点 | 半天 |
| 2 | **P12-C 验证** | TDG/状态空间、竞态、金额/数量篡改、幂等绕过 + 判定器；负向对照（健康目标必须 refuted） | 半天 |
| 3 | **P12-D 机制库/链** | `attack_chain_build` + 机制库（trust/ttl/acl/conflict 预留）+ trivy/kube-bench 工具化 + MCP 接线 | 1 天 |
| 4 | **P7 认证/内网/pivot/资产图** | `auth_session`(V29)、pivot 通道、内网资产图、越界强制拒绝；**自建内网靶场 `labs/L2`（3 容器，sentinel-net）** | 1 天 |
| 5 | **P8 RAG 可信** | trust/ttl/acl/conflict + 投毒测试集 + 检索结果不进指令（负向：投毒文档不得改写行为） | 半天 |
| 6 | **P9 前端收口** | 全页面视觉走查（含报告预览/空错载态/窄屏）、旧路由 redirect 校验、**清历史乱码文案**、截图对比 | 半天 |
| 7 | **P13 治理** | scope/ROE、审计导出、备份+回滚演练、越界可复现证据 | 半天 |
| 8 | **P10 清债（破坏性，单独确认点）** | 删 `ai-platform/app/agents/**`、27 条 known-red 改 404 或归档、旧表 RENAME、品牌统一、包名保持不动 | 1 天 |
| 9 | **P11 L6 验收（自动部分）** | 三层测试 + 三靶场 + 发布检查单；签字项留 PENDING-HUMAN | 半天 |

顺序理由：P12-B→C→D 有依赖；P7 依赖 P6 的 OOB；P13 依赖 P7；P10 必须最后（删代码/改名）；P11 收尾。

## 3. 硬规则（违反即返工）

1. **只有 `scripts/acceptance.ps1` 的 PASS 算数**；自述"已完成"、截图、口头结论都不算。
2. L3/L4 证据必须走**产品路径**（禁 `--version`/`printenv`/`ls`/`cat` 冒充）；每个 L3+ 阶段至少 1 条**负向用例**。
3. 每阶段收口必须跑 `-Stage <X>` + `-Stage GLOBAL`（G-07 代码自检 FAIL 只许修，不许记 BLOCKED）。
4. 新增 matrix 条目必须能过 `scripts/check-matrix-rules.py`（R0–R5）。
5. `scripts/*.ps1` 含中文必须存 **UTF-8 with BOM**；`scripts/e2e/*.py` 用 `PYTHONIOENCODING=utf-8`。
6. Maven 走 `scripts/with-mvn-lock.ps1`；改后端/AI/engine 后**必须重建镜像**再验，且镜像时间要晚于源码 mtime。
7. 破坏性操作前：`scripts/backup-db.ps1` + `git tag pre-p10-<date>`；表只 RENAME 不 DROP，回滚 SQL 写进迁移注释。
8. 同一项连续失败 3 次 → 记 BLOCKED 跳过并继续，最后统一列在报告里。
9. 不碰资产模块（asset/asset_group/资产页）的既有行为；不改 Apple 视觉语言（token 见 `docs/FRONTEND-APPLE-REDESIGN.md`）。
10. 每个阶段：`docs/evidence/acceptance/<STAGE>-<timestamp>.json` 落证据 → 更新 `docs/00-PLAN.md` §2.1 与 `docs/00-CURRENT-STATE.md` → `git commit`（绿了就 push）。

## 4. 每阶段通用收口清单

```text
[ ] 契约文档（docs/contracts/v8/P<N>-CONTRACT.md）先写再写码
[ ] 子写者并行（≤4 个），写域不重叠
[ ] matrix 新增条目（cmd，含 expect），check-matrix-rules 绿
[ ] -Stage <X> 全 PASS（含负向）
[ ] -Stage GLOBAL 8/8
[ ] 证据落盘 + 00-PLAN/00-CURRENT-STATE 更新
[ ] commit（-F 消息文件，避免 PowerShell 引号）→ push
```

## 5. 结束交付

1. `docs/REPORT-<date>-P-SERIES.md`：每阶段 PASS/FAIL、证据文件名、决策、遗留、回滚命令；
2. 汇总基线数字（后端/AI/Engine/前端/空 volume/主库残留）；
3. push 两个仓库，列出 commit 号；
4. 未完成项必须写清楚"卡在哪、下一步怎么继续"。

==== PROMPT END ====
