# AIAS 项目硬规则（2026-12-08 定版）

> 本文件是 P 系列（P5–P11）及后续所有工作的**准入规则**。
> 与 `docs/00-CURRENT-STATE.md`、`docs/00-PLAN.md` 冲突时，以本文件为准（计划口径以 00-PLAN 为准）。
> 违反任意一条 = 该次改动/收口不通过，不允许合并或宣称完成。

---

## R1 唯一主线：P 系列

```text
- P5–P11 是唯一产品主线；CP 系列已封存，只读、不实现、不接线、不作为验收依据。
- 任何“补 CP”需求，必须先写成新的 P 阶段需求（含入口/契约/测试），再动代码。
- 不允许用“CP 文档说做过”作为完成证据。
```

## R2 禁止两套控制面

```text
唯一允许的控制面：
  backend  /api/v1/tasks/**          （TaskRuntime）
  ai       /api/v1/runtime/**        （ReasoningRuntime）

禁止新增或恢复：
  backend  /api/ai/pentest/**、/api/ai/orchestrator/**
  ai       /api/v1/agent/users/{id}/pentest/**、/api/v1/agent/run
  任何把旧 Orchestrator / 四 Agent / branches / verification 接回产品的改动

新功能必须具备：
  - 任务状态只写 task / task_transition / task_event
  - 树/证据只写 task_tree / task_attempt / task_evidence / task_finding
  - 对外只暴露 /api/v1/tasks/**（或明确版本化的新前缀）
```

## R3 禁止旧版本残留

```text
代码：
  禁止 import app.agents.* 旧栈（orchestrator/runner/branches/attack_tree/verification/
  reflection/branch_integrator/planner_agent/authz/web/business planners 等）
  禁止调用 AgentProxyService 的 pentest/orchestrator 方法
  禁止前端引用 /api/ai/orchestrator、/api/v1/agent、旧 orchestrator.js

命名：
  新增容器/镜像/网络/库/包名一律用 aias / AIAS，不再新增 sentinel*
  旧名清理统一归 P10，不在功能改动里顺手改

数据：
  不新增第二套任务/证据表；不再写旧表 finding / attack_state
  finding 只写 task_finding（AI 工具侧同规则）
```

## R4 每次收口四项检查（缺一不可）

```text
[ ] 无旧路由：openapi/路由表里没有 /api/v1/agent/*、/api/ai/orchestrator/*、/api/ai/pentest/*
[ ] 无旧前端调用：frontend/src 搜不到 orchestrator / pentest / agent/users
[ ] 无旧测试红：全量测试 0 failed；旧 API 测试要么改 404 契约，要么移入 archive
[ ] 无旧文档“现行”表述：被改动涉及的文档必须同步；历史文档只能出现在 archive/ 且标注历史
```

补充门槛：

```text
- Backend 全量测试绿（当前基线 222）
- AI 本轮相关子集绿；全量失败清单必须显式登记（当前 56 项历史失败）
- Frontend npm test + npm run build 绿（当前 31 tests）
- 真实栈 E2E 绿（scripts/e2e/verify_stack.py，当前 54/54）
- 空 volume 部署可启动（P0-1 修复后纳入）
```

## R5 CP 已拆解 / P10 清理

```text
- CP 作为阶段计划已永久退役（能力已拆进 00-PLAN 的 P5–P13）；CP 代码、旧表、旧品牌清理统一归 P10。
- 已删除的 CP 文档/脚本不允许恢复；如需历史，只看 docs/archive/2026-12/CP-AUDIT-2026-12-08.md（归档，不作现状）。
- P10 清理完成的判定：旧栈不再被构建/导入/调用，旧表无写入，旧名只在兼容说明里出现。
```

## R6 数据删除三步法（2026-12-10 事故后新增，强制）

```text
任何 DELETE / TRUNCATE / DROP 必须三步，缺一步即违规：

  ① 预检：先跑 SELECT COUNT(*)（同样的 WHERE），把数字打出来
  ② 落盘：把 ① 的命令 + 输出写进 docs/evidence/<date>/，文件名带库名与表名
  ③ 执行：确认 ① 的数字与预期一致，才允许 DELETE

禁止：
  - 直接 `DELETE ... WHERE <JSON 谓词>`（MySQL 对 JSON null 用 ->> 会返回字符串 'null'，
    真值判断会误命中，见 R6 事故）
  - 把"清理孤儿数据"和"清理业务数据"写在同一条 SQL 里
  - 删除后不记数量（必须再跑一次 COUNT(*) 并落盘）

正确/错误写法（JSON 列）：

  ✗ DELETE FROM t WHERE task_id NOT IN (...) AND payload->>'$.data.url' IS NOT NULL;
      -- JSON null 经 ->> 变成字符串 'null'，IS NOT NULL 恒真 → 误删
  ✓ DELETE FROM t WHERE json_type(payload->'$.data.url') = 'STRING';      -- 判类型
  ✓ DELETE FROM t WHERE payload->'$.data.url' != CAST('null' AS JSON);    -- 判值
  ✓ 或者先 SELECT 预览：SELECT id FROM t WHERE payload->>'$.data.url' <> 'null';

工具：scripts/db-safe-delete.ps1 已按三步法实现（-Preview / -Execute）。
```

## R7 验证入口（CI 决断，2026-12-11 B6）

```text
验证入口 = scripts/e2e/l5_gate.py + scripts/check-matrix-rules.py

  每批必跑（闸门）：cd D:\projects\AIAS   →  python scripts/check-matrix-rules.py
                    期望：末行 PASS=7 FAIL=0，退出码 0（Windows 控制台的中文乱码属正常）
  收口再跑（门禁）：cd D:\projects\AIAS   →  python scripts/e2e/l5_gate.py --stages <产品阶段列表>
                    产品阶段：P4.5,P5,P6,P7,P8,P9,P10,P11,P12A,P12B,P12C,P12D,P13,TENANT

为什么不维护 .github/workflows/ci.yml（2026-12-11 B6 决断：删除，不修路径）：
  ① 交付形态是**单机内网部署**：一台内网机器跑这套服务、同内网浏览器访问、不对公网开放；
     仓库在本机，没有 Gitee Go / GitHub Actions 运行器，一条运行记录都没有。
  ② 该文件里 working-directory 指向 sentinel-x / sentinel-x-frontend / sentinel-x-engine，
     P10 之后这些目录已不存在 —— 修路径等于维护一套永远没人运行的流水线（坏了也没人发现）。
  ③ 真门禁已经落在脚本里，且必须在交付机上能跑（矩阵 7 条规则 + L5 四关 + G-01..G-08）。
  将来若真接 CI：让流水线调用上面两个脚本，不要把命令再抄一份进 yml。
```

绑定验收：`docs/acceptance/REPAIR-ALL-ACCEPTANCE.md` §8 A6-4、`docs/PROMPT-2026-12-11-REPAIR-ALL.md` §10.5 B8-4。

---

## R8 分支与发布约定（2026-12-11 8.0 收尾后定版）

```text
唯一长期分支 = main（也是 Gitee 的默认分支，首页 README 显示的就是它）

  日常开发     直接提交 main；不再新开长期分支
  发布          在该提交上打 annotated tag（如 v8.0.0），tag 与 main 同步推：
                  git push origin main
                  git push origin v8.0.0
  收口后补文档  可以继续提交 main（tag 停在发布那一刻的提交，属正常）

为什么定这条：8.0 收尾时在 v8-clean 上开发、main 从不更新，
Gitee 首页因此长期显示 7.0 的 README（2026-12-11 踩过）。

历史分支处置：
  v8-clean     8.0 发布分支，已合回 main，保留归档，不再提交
  feat/*       7.0 时代的特性分支，只读归档，不合并、不删除

禁止：
  - 开新的长期开发分支然后忘记合回 main
  - 只推特性分支不推 main（首页/默认分支会停在旧版本）
  - 在 tag 之后又改发布内容却不打新 tag（改发布内容 = 新版本号）
```

---

## 违规判定示例

| 行为 | 判定 |
|---|---|
| 为了让某个 GraphQL 功能“先跑起来”，把 `routers/agent.py` 重新 include | 违反 R2/R3，不通过 |
| 新增 `/api/ai/pentest/start` 兼容层 | 违反 R2，不通过 |
| 前端为了旧页面方便，继续调 `/api/v1/agent/*` | 违反 R2/R3，不通过 |
| 引用已删除的 `cp4_verify.ps1` 作为验收证据 | 违反 R1/R4，不通过 |
| 只跑单元测试就宣称 P5 完成 | 违反 R4，不通过 |
| 在功能 PR 里顺手把 `sentinel-net` 改名 | 允许，但必须单独标注并回归；默认归 P10 |

---

## 新会话启动检查（每次开工先做）

```powershell
cd D:\projects\AIAS
# 1) 当前状态与规则
Get-Content docs\00-CURRENT-STATE.md
Get-Content docs\00-RULES.md
Get-Content docs\00-PLAN.md

# 2) 旧控制面/旧残留门禁（必须 exit 0）
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\check-no-legacy.ps1

# 3) 测试门禁
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\with-mvn-lock.ps1 -B test
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\verify-fresh-deploy.ps1
python scripts\e2e\verify_stack.py
```

部署链硬约束（P0-1/P0-4 之后）：

```text
- 库结构唯一来源 = backend Flyway（classpath:db/migration）。禁止再引入 init.sql /
  apply-migrations.ps1 之类的第二条建库路径。
- admin 账号由 backend AdminAccountInitializer 自举；禁止把建账号逻辑塞回 MySQL 初始化脚本。
- engine-tools 属于默认 compose；不要把工具侧车再拆回 overlay。
```

`check-no-legacy.ps1` 的已知例外（P10 待清理，当前不影响产品路径）：

```text
ai-platform/app/routers/agent.py        旧 pentest 路由文件（未挂载）
ai-platform/app/routers/ai_security.py  从 app.agents.ai_security 导入（CP-8 活代码，物理位置待迁）
ai-platform/app/llm.py                  import app.agents.rate_limiter（旧限流桶）
```

除上述三项外，出现任何 `app.agents` import、旧路由映射、前端旧调用、CP 脚本残留，门禁直接失败。
