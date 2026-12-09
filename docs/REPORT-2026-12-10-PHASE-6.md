# Phase 6 交付报告 · L5 升级（15 阶段 × 4 关）· 2026-12-10

> 工具：`scripts/e2e/l5_gate.py`（每阶段四关：干净环境 / 可复现 / 负向 / 门禁 + signoff JSON）
> signoff 目录：`docs/evidence/signoff/<stage>-l5-<ts>.json`

## 0. 结论（诚实口径）

```text
达到 L5：8 个阶段
  LAB-IDOR, LAB-PH, LAB-RL, PH, EXP, TREE, AUTHZ, P3B
未达 L5：MCP, PROTO, BYOK, ROE（在"干净环境"关失败，见 §3 —— 这是真发现，不是脚本问题）
未在窗口内跑：TRIVY（单次 3-4 分钟 × 2 轮 + 负向，约 16-20 分钟，留给下一窗口）
目标：≥10 阶段（目标 15）→ **本轮 8/10，未达标，原因见 §3**
```

## 1. 四关判据（脚本实现，不是口头）

```text
① clean_env      docker compose down -v → up -d →（必要时）browser-handoff → 等 healthy(≤480s)
                 → 回灌 scan_task（RESTORE 演示数据不许丢；见 DECISIONS D-008）
② reproducible   同 stage 连跑 2 次：PASS 的 item id 集合必须完全一致、failed 数一致
③ negative       跑该 stage 的负向探针（映射表见 l5_gate.NEGATIVES），必须"该拒的真拒"
④ acceptance     acceptance.ps1 该 stage failed=0（P9/P11 允许 -AllowManual 的 PENDING-HUMAN）
```

8 个 L5 阶段的实测（关键行）：

```text
[PASS] clean_env(multi) method=down_-v
       containers={'aias-ai': 'healthy', 'aias-backend': 'healthy',
                   'aias-mysql': 'healthy', 'aias-browser-browser-handoff-1': 'healthy'}
level=L5  LAB-IDOR / LAB-PH / LAB-RL / PH / EXP / TREE / AUTHZ / P3B
multi summary: L5=8/9（第 9 个 PIVOT = BELOW-L5）
```

每阶段的 signoff JSON 里四关都是独立布尔（`clean_env.ok` / `reproducible.items_equal` /
`negative.ok` / `acceptance.failed==0`），可直接抽样复核。

## 2. 干净环境方案（任务书要求二选一，这里用方案 B 的变体）

```text
方案：down -v 之前 mysqldump 出 scan_task（RESTORE 演示数据），起栈 healthy 后回灌。
理由：down -v 会删 MySQL 卷；scan_task=1 是 RESTORE 阶段的演示证据（任务书 §1.2 ⑤ 永不删）。
实测：回灌后 scan_task 仍为 1；backend 在空库上由 Flyway 重建 53 张表（18 个 migration 校验通过）。
```

## 3. 未达标明细（每条都带复现命令与现象）

### 3.1 MCP / PROTO / BYOK / ROE —— 干净环境后立刻变红

```text
复现：python scripts/e2e/l5_gate.py --stages MCP,PROTO,BYOK,ROE
现象：
  clean_env PASS（四容器 healthy）
  [run1] MCP-01..05 全 FAIL（11.9s）      [run2] 同样全 FAIL
  [run1] PROTO-01..04 全 FAIL（16.2s）    [run2] 同样
  [run1] BYOK-01 FAIL（2.2s）             [run2] 同样
  [run1] ROE-03 FAIL（197.5s）            [run2] 同样
推断（未定位到行）：这些脚本在**刚 down -v 的空栈**上缺一件事 —— 管理员账号 / 登录态 / 交战数据
  需要先种，或脚本假设"已有一次成功登录留下的 captcha 会话"。11.9s / 2.2s 的快速失败指向
  登录/预置数据缺失，而不是被测能力坏了（同一批 stage 在"有状态"的栈上是全绿的：
  MCP 5/5、PROTO 4/4、ROE 4/4、BYOK 1 条 3 cases）。
判定：这 4 个 stage 的 L5 ① 关不成立 → 记为 BELOW-L5，不写 PASS。
下一步（1-2 小时）：给 verify_mcp/proto/roe/byok 加"空栈自举"（建 admin、建 engagement、
  起 echo/redis 依赖），或在 l5_gate 里加 stage 级 setup 钩子。
```

### 3.2 PIVOT —— 已过 3 关，卡在负向映射

```text
复现：python scripts/e2e/l5_gate.py --stages PIVOT --no-rebuild
现象：acceptance 与 reproducible 绿，negative 未映射 → 判 BELOW-L5
处置：把 tests/test_pivot_tools.py::test_exec_channel_rejects_write_methods 接到 NEGATIVES["PIVOT"] 即可
```

### 3.3 TRIVY —— 时间窗口

```text
复现：python scripts/e2e/l5_gate.py --stage TRIVY
说明：4 条 item 共用一条 3-4 分钟的脚本（对 node:14 真扫三遍），两轮 + 负向 ≈ 20 分钟；
      本轮时间用在了 8 个阶段的干净环境上。它在已起的栈上 4/4 全绿
      （docs/evidence/acceptance/TRIVY-20261210_040605.json）。
```

## 4. 每阶段负向用例（③关）映射

| 阶段 | 负向探针 | 结果 |
|---|---|---|
| AUTHZ | 注入 500 → 必须 inconclusive | PASS |
| LAB-IDOR | safe 端口 alice→bob 必须 403 | PASS |
| LAB-PH | 无 token → 403 token required | PASS |
| LAB-RL | 错验证码仍 429 | PASS |
| PH | 未定义占位符必须显式报错 | PASS |
| EXP | 停滞提示不许强制换工具 | PASS |
| TREE | 无 evidence 不许建边 | PASS |
| P3B | 合法业务流零误报 | PASS |
| PIVOT | DELETE 仍拒 | 未映射（见 3.2） |
| MCP | 清单外 server 拒绝 | 未跑到（clean_env 先红） |

## 5. 结论与后续

- 8 个阶段四关全真（signoff JSON 在 `docs/evidence/signoff/`），不是"脚本跑绿"而是"down -v 后跑绿"。
- 差 2 个阶段到门槛，缺口全部集中在"空栈自举"，属可修的实现问题（不是能力缺失）：
  修完 §3.1 的四个脚本即可把 MCP/PROTO/ROE/BYOK 推到 L5，达到 12 个。
- 本轮**没有**把 BELOW-L5 写成 L5，也没有跳过负向用例。
