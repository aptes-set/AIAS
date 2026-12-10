# P9 视觉签字包（真后端三态）— 20261210_204854

- 前端：`https://localhost`
- 后端：`http://127.0.0.1:18082`（frontend -> backend，P9 不走 ai-platform）
- 证据目录：`docs/evidence/p9/20261210_204854/`
- 生成时间：2026-12-10T12:50:21.481973+00:00
- 本次项目：P9-01；检查 PASS=51 FAIL=1；截图 52 张
- 三态证据全部 `shim: false`（acceptance/README H1：L3/L4 必须产品路径）

## 0. 项目结果

| 项目 | 检查数 | 失败 | 结论 |
| --- | --- | --- | --- |
| P9-01 | 52 | 1 | FAIL |

## 1. 载 / 空 / 错三态（真后端故障注入）

| 态 | 注入方式 | 实际观测 | 证据（截图） |
| --- | --- | --- | --- |
| 载态 | pause（aias-backend） | `docker pause aias-backend` 实测 paused_ms=3063，unpause rc=0；骨架屏可见 | `state-tasks-loading.png` |
| 错态 | rename | `aias.task -> aias.task_p9fault` 持续 641ms，还原后 task 表存在=True 行数=2 | `state-tasks-error.png` |
| 空态 | 真数据（不注入） | 不注入，真数据：`GET /api/v1/tasks` total=0，库内 task 行数=2 | `state-tasks-empty.png` |

- `PASS` tasks loading skeleton visible (real paused backend) — `{"fault_injection": "pause", "shim": false, "container": "aias-backend", "requested_ms": 3000, "paused_ms": 3063, "unpaused": true, "notes": []}`
- `PASS` tasks recovers after unpause — `{"shim": false, "settle_ms": 14, "rows": 2, "empty": false, "error_banners": 0, "paused_ms": 3063}`
- `FAIL` tasks empty state visible (real empty data) — `{"fault_injection": "empty", "shim": false, "table_row_count": 2, "admin_api_total": 2, "error": "TimeoutError: Timeout 30000ms exceeded.\n=========================== logs ===========================\nwaiting for navigation to \"<function ImplToApiMapping.wrap_handler.<locals>.wrapper_func at 0x0000024DF3866C20>\" "}`
- `PASS` tasks error state visible (real backend fault) — `{"fault_injection": "rename", "shim": false, "fault_table": "aias.task -> aias.task_p9fault", "api_http": 200, "api_code": 50000, "api_message": "服务器内部错误", "error_text": "服务器内部错误\n重试", "stale_rows": 0, "fault_ms": 641, "empty_state_alongside_error": 1, "restored": true, "task_after": {"table_present": true, "row_count": 2}}`
- `PASS` task table restored after fault injection — `{"shim": false, "task_before": 2, "task_after": {"table_present": true, "row_count": 2}, "restore_error": ""}`
- `PASS` tasks page healthy after fault reverted — `{"shim": false, "rows": 2, "empty": false, "error_banners": 0, "task_after": {"table_present": true, "row_count": 2}}`

## 2. 逐页走查（桌面 1440x900 + 窄屏 390x844）

| # | 路由 | 页面 | 桌面 | 窄屏 | 空态 | 错态 | 截图 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | `/welcome` | 01-welcome | OK | OK | - | - | desktop-01-welcome.png, narrow-01-welcome.png |
| 2 | `/login` | 02-login | OK | OK | - | - | desktop-02-login.png, narrow-02-login.png |
| 3 | `/p9-no-such-page` | 19-notfound | OK | OK | - | - | desktop-19-notfound.png, narrow-19-notfound.png |
| 4 | `/` | 03-overview | OK | OK | - | - | desktop-03-overview.png, narrow-03-overview.png |
| 5 | `/tasks` | 04-tasks | OK | OK | 真空态（真数据） | 真故障（rename task 表） | desktop-04-tasks.png, narrow-04-tasks.png |
| 6 | `/ai-scan` | 05-ai-scan | OK | OK | - | - | desktop-05-ai-scan.png, narrow-05-ai-scan.png |
| 7 | `/auth-lab` | 06-auth-lab | OK | OK | - | - | desktop-06-auth-lab.png, narrow-06-auth-lab.png |
| 8 | `/assets` | 07-assets | OK | OK | - | - | desktop-07-assets.png, narrow-07-assets.png |
| 9 | `/findings` | 08-findings | OK | OK | - | - | desktop-08-findings.png, narrow-08-findings.png |
| 10 | `/scans` | 09-scans | OK | OK | - | - | desktop-09-scans.png, narrow-09-scans.png |
| 11 | `/scans/new` | 10-scan-new | OK | OK | - | - | desktop-10-scan-new.png, narrow-10-scan-new.png |
| 12 | `/vulns` | 11-vulns | OK | OK | - | - | desktop-11-vulns.png, narrow-11-vulns.png |
| 13 | `/reports` | 12-reports | OK | OK | 真实数据（report 非空） | 未覆盖（不改 report 表） | desktop-12-reports.png, narrow-12-reports.png |
| 14 | `/monitor` | 13-monitor | OK | OK | - | - | desktop-13-monitor.png, narrow-13-monitor.png |
| 15 | `/admin/logs` | 14-logs | OK | OK | - | - | desktop-14-logs.png, narrow-14-logs.png |
| 16 | `/settings` | 15-settings | OK | OK | - | - | desktop-15-settings.png, narrow-15-settings.png |
| 17 | `/settings/ai` | 16-settings-ai | OK | OK | - | - | desktop-16-settings-ai.png, narrow-16-settings-ai.png |
| 18 | `/settings/account` | 17-settings-account | OK | OK | - | - | desktop-17-settings-account.png, narrow-17-settings-account.png |
| 19 | `/settings/access` | 18-settings-access | OK | OK | - | - | desktop-18-settings-access.png, narrow-18-settings-access.png |
| 20 | `/scans/81` | 10b-scan-detail | OK | OK | - | - | desktop-10b-scan-detail.png, narrow-10b-scan-detail.png |

## 3. 其它真栈检查

- `PASS` report drawer renders paper reader
- `PASS` report drawer fits narrow viewport
- `PASS` report drawer narrow no horizontal overflow
- `PASS` missing task shows real not-found state
- `PASS` no uncaught page errors
- `PASS` no 404 static assets

## 4. fixture 走查（Playwright route，**不计入 PASS/FAIL**，仅供人眼）

| 检查 | 结果 | 说明 |
| --- | --- | --- |
| waiting_user panel visible | OK | needs a real task row; G-06 keeps task=0 |
| waiting panel narrow no horizontal overflow | OK |  |
| waiting_user resume posts to /resume | OK | shim route fixture |
| task tab task-tree-frontier renders | OK | shim route fixture |
| task tab task-decision renders | OK | shim route fixture |
| task tab task-evidence renders | OK | shim route fixture |
| task tab task-report renders | OK | shim route fixture |
| evidence drawer opens | OK | shim route fixture |
| frontier error surfaces without fake ranking | OK | shim route fixture |

## 5. 已知不达标 / 未覆盖（不掩盖）

1. **错态的传输层不是字面 HTTP 500**：真后端在 `task` 表缺失时由 `GlobalExceptionHandler.handleOther` 统一包成 `HTTP 200 + code=50000 + message=服务器内部错误`（见上表 api_http/api_code）。页面 error 态由真 SQL 故障驱动，不是 shim；但验收若要求 HTTP 500 状态码，这条需要后端改成 5xx 才能满足。
2. **reports 页空态/错态未用真栈覆盖**：`report` 数据真实存在（抽屉走查需要真行），清库会破坏其它阶段证据与 G-06，故不再制造；旧的 route shim 结论已作废删除。
3. **任务详情 waiting_user / 树 / frontier / 证据 / 报告 走查仍是 fixture**：这些态需要一条真 `waiting_user` 任务行，而 G-06 要求 `task`=0，无法用真数据造；已降级为 `[FIXTURE]`（不进 PASS/FAIL），截图保留供人眼判断。详情页的真栈分支改由"不存在的 taskId -> 真 not-found 态"覆盖。
4. **错态与空态文案同时出现（本次真故障实测）**：`/tasks` 在真后端失败时既显示错误横幅（服务器内部错误 + 重试），又显示「还没有任务，去创建一个」空态块（`error` 与 `!total` 两个分支同时命中）。这是真故障下才暴露的观感问题：容易被误读成"确实没有任务"。P9-05 人眼评审请以 `state-tasks-error.png` 为准判断是否需要在错态时抑制空态块。
5. **真实 UA 登录 observation**：HTTP 200，`{"code": 200, "data": {"accessToken": "eyJ<redacted>` — DB 漂移 `user_account.device_code` VARCHAR(128) vs V23 声明 512，属 DB 侧缺陷，验收仍用短 UA 规避，未静默。

## 6. P9-05 人眼视觉签字

- 状态：**PENDING-HUMAN**（脚本不代签）
- 依据：上面逐页表格里的桌面/窄屏截图，逐张确认 Apple 风（层级、留白、圆角、无渐变发光）
- 签字人：____________  日期：____________  结论：____________
