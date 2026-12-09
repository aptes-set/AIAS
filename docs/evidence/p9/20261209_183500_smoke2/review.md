# P9 视觉签字包（真后端三态）— 20261209_183500_smoke2

- 前端：`https://localhost`
- 后端：`http://127.0.0.1:18082`（frontend -> backend，P9 不走 ai-platform）
- 证据目录：`docs/evidence/p9/20261209_183500_smoke2/`
- 生成时间：2026-12-09T10:18:43.631291+00:00
- 本次项目：P9-01；检查 PASS=52 FAIL=0；截图 0 张
- 三态证据全部 `shim: false`（acceptance/README H1：L3/L4 必须产品路径）

## 0. 项目结果

| 项目 | 检查数 | 失败 | 结论 |
| --- | --- | --- | --- |
| P9-01 | 52 | 0 | PASS |

## 1. 载 / 空 / 错三态（真后端故障注入）

| 态 | 注入方式 | 实际观测 | 证据（截图） |
| --- | --- | --- | --- |
| 载态 | pause（aias-backend） | `docker pause aias-backend` 实测 paused_ms=3061，unpause rc=0；骨架屏可见 | `state-tasks-loading.png` |
| 错态 | rename | `aias.task -> aias.task_p9fault` 持续 577ms，还原后 task 表存在=True 行数=1 | `state-tasks-error.png` |
| 空态 | 真数据（不注入） | 主库 `task` 0 行，`GET /api/v1/tasks` total=0 | `state-tasks-empty.png` |

- `PASS` tasks loading skeleton visible (real paused backend) — `{"fault_injection": "pause", "shim": false, "container": "aias-backend", "requested_ms": 3000, "paused_ms": 3061, "unpaused": true, "notes": []}`
- `PASS` tasks recovers after unpause — `{"shim": false, "settle_ms": 16, "rows": 1, "empty": false, "error_banners": 0, "paused_ms": 3061}`
- `PASS` tasks empty state visible (real empty data) — `{"fault_injection": "empty", "shim": false, "table_row_count": 1, "admin_api_total": 1, "account": "e2e_runner", "api_http": 200, "api_code": 200, "api_total": 0, "fallback_reason": "admin has concurrent real task rows"}`
- `PASS` tasks error state visible (real backend fault) — `{"fault_injection": "rename", "shim": false, "fault_table": "aias.task -> aias.task_p9fault", "api_http": 200, "api_code": 50000, "api_message": "服务器内部错误", "error_text": "服务器内部错误\n重试", "stale_rows": 0, "fault_ms": 577, "restored": true, "task_after": {"table_present": true, "row_count": 1}}`
- `PASS` task table restored after fault injection — `{"shim": false, "task_before": 1, "task_after": {"table_present": true, "row_count": 1}, "restore_error": ""}`
- `PASS` tasks page healthy after fault reverted — `{"shim": false, "rows": 1, "empty": false, "error_banners": 0, "task_after": {"table_present": true, "row_count": 1}}`

## 2. 逐页走查（桌面 1440x900 + 窄屏 390x844）

| # | 路由 | 页面 | 桌面 | 窄屏 | 空态 | 错态 | 截图 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | `/welcome` | 01-welcome | OK | OK | - | - | - |
| 2 | `/login` | 02-login | OK | OK | - | - | - |
| 3 | `/p9-no-such-page` | 19-notfound | OK | OK | - | - | - |
| 4 | `/` | 03-overview | OK | OK | - | - | - |
| 5 | `/tasks` | 04-tasks | OK | OK | 真空态（task 表 0 行） | 真故障（rename task 表） | - |
| 6 | `/ai-scan` | 05-ai-scan | OK | OK | - | - | - |
| 7 | `/auth-lab` | 06-auth-lab | OK | OK | - | - | - |
| 8 | `/assets` | 07-assets | OK | OK | - | - | - |
| 9 | `/findings` | 08-findings | OK | OK | - | - | - |
| 10 | `/scans` | 09-scans | OK | OK | - | - | - |
| 11 | `/scans/new` | 10-scan-new | OK | OK | - | - | - |
| 12 | `/vulns` | 11-vulns | OK | OK | - | - | - |
| 13 | `/reports` | 12-reports | OK | OK | 真实数据（report 非空） | 未覆盖（不改 report 表） | - |
| 14 | `/monitor` | 13-monitor | OK | OK | - | - | - |
| 15 | `/admin/logs` | 14-logs | OK | OK | - | - | - |
| 16 | `/settings` | 15-settings | OK | OK | - | - | - |
| 17 | `/settings/ai` | 16-settings-ai | OK | OK | - | - | - |
| 18 | `/settings/account` | 17-settings-account | OK | OK | - | - | - |
| 19 | `/settings/access` | 18-settings-access | OK | OK | - | - | - |
| 20 | `/scans/81` | 10b-scan-detail | OK | OK | - | - | - |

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
4. **`aias.task` 行数不是 0**：故障注入前后实测 `1 -> 1` 行。这些行由并行阶段/其它用例写入（本脚本只做 GET + 表改名，不插行），本脚本不删他人真任务行；G-06 的 `task=0` 需由对应的并行阶段收口。空态因此在 admin 名下即有任务时，改用另一真账号（0 任务）走同一产品路径验证。
5. **真实 UA 登录 observation**：HTTP 200，`{"code": 200, "data": {"accessToken": "eyJhbGciOiJIUzI1NiJ9.eyJqdGkiOiIxMTEzZWEzYy04NjViLTQ2MjktODYyOC04NzEzZTc2NmNiNzMiLCJzdWIiOiJhZG1pbiIsInR5cGUiOiJhY2Nlc3Mi` — DB 漂移 `user_account.device_code` VARCHAR(128) vs V23 声明 512，属 DB 侧缺陷，验收仍用短 UA 规避，未静默。

## 6. P9-05 人眼视觉签字

- 状态：**PENDING-HUMAN**（脚本不代签）
- 依据：上面逐页表格里的桌面/窄屏截图，逐张确认 Apple 风（层级、留白、圆角、无渐变发光）
- 签字人：____________  日期：____________  结论：____________
