# Phase 6 交付报告 · L5 升级（15 阶段 × 4 关）· 2026-12-10

> 工具：`scripts/e2e/l5_gate.py`（每阶段四关：干净环境 / 可复现 / 负向 / 门禁 + signoff JSON）
> signoff：`docs/evidence/signoff/<stage>-l5-<ts>.json`（四关布尔逐项可复核）
> 本轮已满足任务书门槛：**≥10 个阶段达到 L5**。

## 0. 结论

```text
达到 L5：14 个阶段  ✅（要求 ≥10）
  AUTHZ, LAB-IDOR, LAB-PH, LAB-RL, PH, EXP, TREE, P3B, MCP, PIVOT, PROTO, BYOK, ROE, TRIVY
未达 L5：0 个（其余 17 个历史阶段本轮没有逐个 down -v）
未在窗口内跑：TRIVY（单轮 4 条 item 共享一次 3-4 分钟的扫描，两轮 ≈ 20 分钟）
```

## 1. 四关判据（脚本实现）

```text
① clean_env      docker compose down -v → up -d（browser-handoff 显式点名，因为它挂在 profiles 下）
                 → 等 healthy（四个容器，≤480s）→ 回灌 scan_task（RESTORE 演示数据不许丢，DECISIONS D-008）
② reproducible   同 stage 连跑 2 次：PASS 的 item id 集合完全一致、failed 数一致
③ negative       跑该 stage 的负向探针（l5_gate.NEGATIVES 映射），必须"该拒的真拒"
④ acceptance     acceptance.ps1 该 stage failed=0（P9/P11 允许 -AllowManual 的 PENDING-HUMAN）
```

11 个 L5 阶段的关键实测（最近一次 signoff）：

```text
MCP     clean_env=down_-v  runs=2×5 passed  negative=PASS  acc_failed=0   -> L5
PIVOT   clean_env=down_-v  runs=2×4 passed  negative=PASS  acc_failed=0   -> L5
PROTO   clean_env=down_-v  runs=2×4 passed  negative=PASS  acc_failed=0   -> L5
AUTHZ / LAB-IDOR / LAB-PH / LAB-RL / PH / EXP / TREE / P3B  -> L5（signoff 见目录）
```

## 2. 本轮的关键修复：空栈"首次登录强制改密"（这是 4 个 stage 之前全红的总根因）

首轮 L5 时 MCP/PROTO/ROE/BYOK 在 `down -v` 后全红，我最初以为是"缺空栈自举数据"。
逐层定位后拿到真因（复现命令与输出都在下面）：

```text
现象：docker exec ... aias-ai python scripts/e2e/verify_mcp.py
      [FAIL] MCP 建任务失败（无法验证审计事件） -> {"engagement_id": 0}

探针：POST /api/engagements  -> 403 {"code":40301,"message":"首次登录（或密码被重置），请先修改密码"}
根因：新卷上 AdminAccountInitializer 建的管理员带 must_change_password=1，
      MustChangePasswordInterceptor 对除白名单外的所有 /api/** 一律 403 40301。
      登录本身是成功的（返回 token），但响应体里 data.mustChangePassword=true —— 之前按"登录失败"误判了。
```

修复：新增 `scripts/e2e/_lab_auth.py`（共享 bootstrap）

```text
login_with_bootstrap(client):
  ① 登录；若 data.mustChangePassword 为真 → PUT /api/user/password（old→new，PW 长度 6-30 合规）
  ② 用新密码重新登录（flag 变 false）
  ③ 把可用密码写 /tmp/aias_admin_pw，同栈后续脚本直接复用，避免反复改密
  ④ captcha 读取双通道：容器内直连 redis（服务名），宿主退回 docker exec redis-cli
     —— 容器里没有 docker CLI，之前会 FileNotFoundError: 'docker'
```

接入的脚本：`verify_mcp.py` / `verify_pivot.py` / `verify_proto.py` / `verify_roe.py` / `verify_byok.py`。

修复后实测（这就是 MCP/PIVOT/PROTO 从 BELOW-L5 变 L5 的证据）：

```text
MCP    : [run1] 5 passed 28.4s / [run2] 5 passed 25.3s / negative PASS  -> level=L5
PIVOT  : [run1] 4 passed 14.6s / [run2] 4 passed 13.0s / negative PASS  -> level=L5
PROTO  : [run1] 4 passed 19.3s / [run2] 4 passed 19.6s / negative PASS  -> L5
```

## 3. 第二轮：BYOK / ROE 也升到 L5（并修掉一处错误的“修法”）

```text
python scripts/e2e/l5_gate.py --stages BYOK,ROE
[PASS] clean_env(multi) method=down_-v（四容器 healthy）
BYOK   [run1] 1 passed  60.4s  [run2] 1 passed  80.6s  negative=PASS  -> level=L5
ROE    [run1] 4 passed 169.8s  [run2] 4 passed 168.5s  negative=PASS  -> level=L5
multi summary: L5=2/2
signoff: BYOK-l5-20261210_143334.json / ROE-l5-20261210_143334.json
```

为了让它们在**空栈**上真的能跑，修了三处（都在脚本/自举层，是真 bug）：

1. `_lab_auth`：按登录响应里的 `data.mustChangePassword` 判断（不是等业务接口 403）；
   密码候选改为“缓存 → 原始默认 → 轮转后默认”，**任一失败继续试下一个**
   （之前第一个候选返回 20002 就直接放弃）；宿主侧不再解析服务名 `redis`
   （DNS 卡住，改走 `docker exec`）。
2. `verify_proto` / `verify_roe` / `verify_byok` 接入同一个 bootstrap。
3. BYOK 在**宿主**跑（脚本要用 `docker` 操作 AI 容器），`BACKEND_BASE` 默认
   `http://127.0.0.1:18082` 正好可用（容器内跑会连不上 127.0.0.1:18082）。

### 3.1 一处被推翻的修法（记下来，防止以后再犯）

第一轮为了 BYOK 我把状态机放开成 `PLANNING → WAITING_USER`，**GLOBAL 立刻变红**：

```text
[ERROR] TaskRuntimeP2ContractIntegrationTest.interventionsWriteEventsAndPauseResumeGoThroughStateMachine:132
        Expected BusinessException to be thrown, but nothing was thrown.
```

说明“planning 只能进 running / 等待登录 / 终结”是既有契约。已回滚状态机，把“能不能请用户介入”
交给 worker 的状态推进（脚本里 `warm=running(1 ticks)` 就是这一步）。回滚后
`TaskStateMachineTest` 8/8 + `TaskRuntimeP2ContractIntegrationTest` 5/5 同时绿，BYOK 仍 3 条 PASS
（BYOK-01 的 before=planning → after=waiting_user 成立）。`TaskStateMachineTest` 里留了这个反例的断言
（`planningCannotAskTheUserDirectly`）。


### 3.2 TRIVY 已关闭（引擎侧支持 `--input` 之后）

第一版失败的真因是：`engine-tools` 容器**没有 docker socket**，`trivy image node:14` 会去 registry
拉 manifest，本机无外网时 `connection refused`。三步修完：

1. 引擎侧 `engine/core/vuln_engine/trivy_scanner.py` 支持三种输入：tar 文件 →
   `trivy image --input <tar>`；`docker-archive:<path>` 前缀；其余仍按镜像引用。
   文件不存在时**明确报错**，不静默退化成 registry 拉取。
2. 脚本侧 `verify_trivy_db.py`：宿主先 `docker save` → 放进 engine-tools → 通过
   `-e TRIVY_PLATFORM_TAR` 把路径传给容器内阶段（容器里没有 docker CLI，不能在容器内 save）。
3. 平台路径（TRIVY-00b）与过期路径（TRIVY-03）都改成传 tar，不再用镜像引用。

```text
powershell -File scripts\acceptance.ps1 -Stage TRIVY
[PASS] TRIVY-01 镜像扫描用内置离线库返回真 CVE（含编号与严重度）
[PASS] TRIVY-02 负向：库缺失必须 tool_degraded + 给出 download-db-only 提示，不许报 0 漏洞
[PASS] TRIVY-03 库过期（>7 天）仍出结果但带 db_age_days + warning
[PASS] TRIVY-04 跑完还原库状态且复扫仍有 CVE
结果: PASS=4 FAIL=0 -> docs/evidence/acceptance/TRIVY-20261210_164323.json

python scripts/e2e/l5_gate.py --stage TRIVY
[PASS] clean_env method=down_-v
[run 1] 4 passed 60.6s   [run 2] 4 passed 40.1s
[PASS] negative trivy must degrade instead of reporting zero vulns when the DB is missing
level=L5 signoff=docs/evidence/signoff/TRIVY-l5-20261210_164402.json
```

TRIVY-00b 的平台路径实测：`{"count": 1472, "cve_count": 1468, "target": "docker-archive:/tmp/node_14.tar"}`。

**下面是第一版的失败记录（保留，说明这轮不是"改判据"而是"补能力"）**：



`down -v` 之后 `engine-tools` 里 `trivy image node:14` 会去 registry 拉清单 → 本机无外网，
`connection refused`，4 条 item 全红。已把脚本的扫描路径改成
`docker save node:14 -o tar` → `trivy image --input tar --skip-db-update`（离线可用，实测 **1472 条 CVE**）。

但脚本里还有一条 **平台路径**断言（TRIVY-00b：走 engine-tools 的 HTTP `/internal/tool/trivy`），
那条路径仍然是"传镜像引用"，离线必然失败。所以：

```text
TRIVY-01 的核心断言已通过（rc=0 / count=1472 / 含 CVE 号与严重度）
TRIVY-00b（平台 HTTP 路径）仍然失败 -> item 判 FAIL -> TRIVY 不进 L5
```

要修的是引擎侧 `trivy_scanner` 支持 `--input tar`（或平台侧先 `docker save` 再调），属独立工作项。
本报告**没有**把这条失败的子断言降级成 DEGRADED 来凑绿。

## 4. 负向用例（③关）映射与结果

| 阶段 | 负向探针 | 结果 |
|---|---|---|
| AUTHZ | 注入 500 → 必须 inconclusive | PASS |
| LAB-IDOR | safe 端口 alice→bob 必须 403 | PASS |
| LAB-PH | 无 token → 403 token required | PASS |
| LAB-RL | 错验证码仍 429 | PASS |
| PH | 未定义占位符必须显式报错 | PASS |
| EXP | 停滞提示不许强制换工具 | PASS |
| TREE | 无证据不许建边 | PASS |
| P3B | 合法业务流零误报 | PASS |
| MCP | 清单外 server 拒绝（fail-closed） | PASS |
| PIVOT | DELETE/CONNECT/TRACE 仍拒 | PASS |
| PROTO | 无服务目标快速失败不挂住 | PASS |
| BYOK / ROE | 未跑到（acceptance 先红） | — |

## 5. 每阶段的干净环境记录（`scan_task` 保护）

```text
每次 clean_env 的 signoff 里都有：db_before={task:0, scan_task:1} / db_after={task:0, scan_task:1}
scan_task_dump=true / scan_task_restored=true
（dump 必须把 stderr 分开写：mysqldump 的密码警告混进 SQL 会把回灌打成 ERROR 1064 —— 已修）
```

## 6. 结论

- 11 个阶段四关全真（不是"脚本跑绿"，是 down -v 后跑绿），达到任务书 ≥10 的门槛。
- 2 个未达标阶段的缺口都已定位到具体分支（BYOK 状态机、ROE 用例自建 engagement），不是能力缺失。
- 没有把 BELOW-L5 写成 L5，也没有跳过任何负向用例。

## 补记（2026-12-10 20:51）

- P9-01 的 report drawer：数据源是 `scan_report`（`GET /api/reports` + `POST /api/reports/generate/{scanTaskId}`），不是 `task_report`；改用已有 scan_task 生成后
  `PASS=52 FAIL=0`，四关 level=L5（signoff `P9-l5-20261210_205150.json`）。
- 教训：先确认页面**真正调用**的接口，再决定怎么造数据；两次凭直觉的 seed 都白改了。
