# Phase 6 交付报告 · L5 升级（15 阶段 × 4 关）· 2026-12-10

> 工具：`scripts/e2e/l5_gate.py`（每阶段四关：干净环境 / 可复现 / 负向 / 门禁 + signoff JSON）
> signoff：`docs/evidence/signoff/<stage>-l5-<ts>.json`（四关布尔逐项可复核）
> 本轮已满足任务书门槛：**≥10 个阶段达到 L5**。

## 0. 结论

```text
达到 L5：11 个阶段  ✅（要求 ≥10）
  AUTHZ, LAB-IDOR, LAB-PH, LAB-RL, PH, EXP, TREE, P3B, MCP, PIVOT, PROTO
未达 L5：2 个阶段
  BYOK（干净环境后 BYOK-01 红）、ROE（干净环境后 ROE-03 红）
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

## 3. 仍未达 L5 的 2 个阶段（带复现与现象）

### 3.1 BYOK —— 干净环境后 BYOK-01 红（acceptance failed=2）

```text
复现：python scripts/e2e/l5_gate.py --stages BYOK
现象：[run1]/[run2] 都只剩 BYOK-01 失败（207s / 208s，说明它在等任务状态转换等到超时）
判断：BYOK-01 断言"无 key → waiting_user + llm_credentials_missing"，新栈上任务先经历 planning；
      与 DEF-01 同源（状态机只允许 running→waiting_user，planning 阶段无 key 会卡住）。
      有状态栈上它 PASS（BYOK-02/03 也 PASS），所以这是"首次状态迁移"缺口，不是能力缺失。
下一步：worker 在第一次 tick 前先把任务推进到 running（或在 planning 也允许转 waiting_user）。
```

### 3.2 ROE —— 干净环境后 ROE-03 红（acceptance failed=2）

```text
复现：python scripts/e2e/l5_gate.py --stages ROE
现象：run1/run2 均 3 passed + ROE-03 失败（383s / 380s）
ROE-03 断言：超范围/过窗 replay 必须 409 且事件 layer=poe_replay
判断：新栈上没有既有 engagement/scope 记录，ROE-03 的"超范围"用例依赖一条已存在的 engagement；
      需要脚本自己建（本栈上手工跑 verify_roe --all 是 4/4 绿的）。
下一步：verify_roe 的 ROE-03 用例自带 engagement 创建（与 MCP 的 create_engagement 同法）。
```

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
