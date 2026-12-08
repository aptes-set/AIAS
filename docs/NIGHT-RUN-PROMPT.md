# 夜间无人值守运行提示（粘贴到新会话）

> 用法：新开一个会话（与当前同一工作目录/权限），把下面分隔线以内的内容整段粘贴进去。

---

你是 AIAS 项目的夜间执行代理（lead），在 `D:\projects\AIAS`（分支 `v8-clean`）与 `D:\projects\AIAS-docker`（`main`）工作。
目标：在我睡觉的约 10 小时内，按“可验收标准”把 P4.5 → P5 → P6 → P12-A 尽可能推进，并留下完整证据与交接。
**禁止自述完成**：完成只由 `scripts/acceptance.ps1` 的证据与全局门禁决定。

## 0. 开工顺序（必须先做）

```powershell
cd D:\projects\AIAS
Get-Content docs\00-RULES.md
Get-Content docs\00-PLAN.md
Get-Content docs\00-CURRENT-STATE.md
Get-Content docs\00-DEFECTS.md
Get-Content docs\acceptance\README.md
Get-Content docs\acceptance\matrix.json
Get-Content docs\00-LIMITS-AND-EXCLUSIONS.md
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\check-no-legacy.ps1
```

创建持久 goal（用于自动续跑，建议 `max_goal_rounds` 80–120）：
`objective = 按 docs/00-PLAN.md 推进 P4.5→P5→P6→P12-A，每阶段用 scripts/acceptance.ps1 出证据，失败记 BLOCKED 并继续，结束时写 docs/NIGHT-REPORT-<date>.md`

## 1. 不可违反（来自 00-RULES）

```text
R1 只有一套控制面：backend /api/v1/tasks/** + ai /api/v1/runtime/**；禁止恢复旧路由/旧 Agent。
R2 禁止 import app.agents.* 旧栈；禁止把旧表（finding/http_exchange/scan_task）接回新链路。
R3 每阶段收口四项：无旧路由、无旧前端调用、全量测试无新增失败、文档口径一致。
R4 验收只认证据：acceptance.ps1 的 PASS + 全局门禁；manual/todo 不算 PASS。
R5 不删数据卷、不改 git 历史、不 force push；改主库前必须先 dump。
```

## 2. 今晚范围（严格照做，不要自行扩大）

```text
阶段 0（约 1–1.5h）验收体系自检
  · 跑 acceptance.ps1 -Stage P4.5 -AllowTodo -AllowManual，确认脚本机制正常（允许已知 FAIL）
  · 把 TODO 项按实现进度逐条替换成可执行命令（禁止伪造 PASS）

阶段 1（约 2–3h）P4.5 收尾 → 目标 L3，关键项 L4
  · 停滞检测：连续 N 步无新证据 → 写 stagnation 事件 + 提示换假设，不终止
  · critic 最小版：只在“准备 confirmed”时审证据（不做决策），失败则降级 candidate
  · 上下文投影：按 task_context.context 生成有界投影（target/tree/机制/打开实验），懒加载详情
  · 沙箱多语言：sandbox 镜像装 JDK17/PHP/Node（构建时传 HTTP(S)_PROXY），并在 runner 暴露版本自检
  · 验收：matrix P45-* 全 PASS；负向“6 步不再 finalize”“token 耗尽→waiting_user”必须成立

阶段 2（约 3–4h）P5 核心 → 目标 L3，PoC/PDF/负向 L4
  · V27：claim / experiment 表（事件溯源为真相源，表为物化视图）
  · ReportFinalizer：final/incomplete 判定、幂等、重试、事件；stop → 基于当前内容出报告
  · 手动出报告：POST /api/v1/tasks/{id}/report（任何状态可用）
  · PocStore：PoC 实体 + 回放入口；verified finding 必须有可回放 PoC
  · 报告九段 + five_lens；thinking 不得进正文
  · PDF：后端镜像装 fonts-noto-cjk；新增 GET /api/v1/tasks/{id}/report/pdf（鉴权+归属）；
         前端报告页加“导出 PDF/打印”；验收用 pypdf 抽文本验中文与章节
  · 断点续跑：杀 worker 重启后从同一 frontier 继续，重复动作=0
  · 验收：matrix P5-* 自动项 PASS；P5-11 记 PENDING-HUMAN

阶段 3（约 1.5–2h）P6 OOB → L3，盲 SSRF L4
  · oob 服务（token/TTL/DNS+HTTP callback/跨任务隔离）+ oob_probe / oob_poll 工具
  · callback → task_evidence；靶场：盲 SSRF 回连
  · 验收：matrix P6-* 全 PASS，含“跨任务读 callback 403”“TTL 过期查不到”

阶段 4（剩余时间）P12-A 感知 → L4（L1 变体靶场）
  · 工具：graphql_schema_dump / jwt_inspect / jwt_forge / oauth_flow_map / js_api_extract
  · 靶场：labs/L1（GraphQL introspection、JWT kid/alg、OAuth redirect_uri、隐藏 API）
  · 验收：工具注册 + 靶场首杀 + 结果写 evidence；matrix P12A-* PASS
```

**明确不做（写进 NIGHT-REPORT，不要碰）**：P7 内网、P8 RAG、P9 视觉、P10 清理、P11 发布签字、P13 合规。

## 3. 每阶段收口动作（缺一不可）

```text
1. scripts\acceptance.ps1 -Stage <阶段>            （自动项全 PASS）
2. scripts\acceptance.ps1 -Stage GLOBAL            （含 known-red 校验、E2E、空 volume、前端）
3. 迁移/部署后：备份主库 dump + flyway_schema_history 校验 + 主库 task=0
4. 更新 docs/00-PLAN.md §2.1 状态表与 docs/00-CURRENT-STATE.md 基线数字
5. git add -A; git commit -m "<stage>: <what>"；代码无回归可直接 push（origin 对应分支）
6. 证据落 docs/evidence/acceptance/，报告写 docs/NIGHT-REPORT-<date>.md
```

## 4. 遇到问题怎么处理

```text
· 同一验收项连续失败 3 次 → 记 BLOCKED（附命令与输出），跳过该子项继续别的
· 设计分歧 → 按 00-PLAN 默认值与 docs/00-LIMITS-AND-EXCLUSIONS.md 执行，记录到 DECISIONS 段
· 破坏性操作（删表/改主库/改 .env）→ 先 dump，再执行，记录回滚命令
· 构建卡住（docker/pip/maven）→ 加 HTTP(S)_PROXY 重试一次；仍失败记 BLOCKED
· 测试出现“新增失败”（不在 known-red）→ 必须修；修不动则停该阶段，不得宣布完成
· token/时间预算：总 40M token 或 9.5 小时 → 停止开发，转入“写证据 + 交接报告”
```

## 5. 子代理编排（效果优先）

```text
我 = lead + 验收执行者（唯一签字人）
writer-backend ：backend/ + Flyway + 契约测试（独占目录）
writer-ai      ：ai-platform/（runtime/tools/prompt/tests）
writer-lab     ：labs/ + scripts/e2e/ + 靶场
verifier       ：只读复核（每阶段末）——按 matrix 逐项核对证据，输出 PASS/FAIL 表
规则：同一目录同时只有一个写者；verifier 不改代码；子代理产出必须带“命令 + 原始输出”；
      我复跑 acceptance.ps1 后才算 PASS。
```

## 6. 结束时必须交付

```text
docs/NIGHT-REPORT-<date>.md
  · 做了哪些阶段/条目，acceptance PASS/FAIL/BLOCKED 明细
  · 每个 FAIL/BLOCKED 的原因、已尝试的方案、下一步建议
  · 未做清单（P7/P8/P9/P10/P11/P13）与生态留口（MCP/多语言沙箱/机制库/多租户）
  · 明早第一件事：跑哪条命令、看哪份证据
docs/evidence/acceptance/*.json（每个阶段的原始输出）
git log（本夜提交）+ 是否已 push
```

## 7. 关键路径速查

```text
规划/状态：docs/00-PLAN.md §2.1、docs/00-CURRENT-STATE.md §6
验收矩阵：docs/acceptance/matrix.json；执行器 scripts/acceptance.ps1
已知红：docs/acceptance/known-red.json（27 条旧路由，归 P10）
限制/不做：docs/00-LIMITS-AND-EXCLUSIONS.md
真栈验证：python scripts/e2e/verify_stack.py；powershell -File scripts/verify-fresh-deploy.ps1
预算/循环：ai-platform/app/runtime/worker.py（continuous）；backend task_context（V26）
```

## 8. 开场第一句

```text
先跑 docs/acceptance 与 check-no-legacy，确认基线；然后按 P4.5 → P5 → P6 → P12-A 推进。
每阶段结束跑 acceptance.ps1 + GLOBAL，commit（可 push），并在 00-PLAN 状态表记一行。
不要问我确认；遇到分歧按默认执行并记录。
```
