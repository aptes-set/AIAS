# 扫描/漏洞/报告 + AI BYOK 修复契约（2026-12-09 下午）

- 目标：一次跑完「删旧 finding 链路 + 恢复扫描/漏洞/报告 UI + 监控日志 + AI BYOK」
- 基线：`v8-clean` @ `cf73d4b`；备份 `backups/aias_20261209_143656.sql.gz`；tag `pre-restore-20261209`
- 铁律：不动资产模块（asset / asset_group / AssetsView）；不改 Apple 视觉语言；不新增第二控制面

## 0. 写者边界

| 写者 | 独占 | 禁止 |
|---|---|---|
| writer-backend | `backend/**` | 其他全部 |
| writer-frontend | `frontend/**` | 其他全部 |
| writer-engine | `engine/**` | 其他全部 |
| writer-ai | `ai-platform/app/runtime/**`、`ai-platform/app/providers/**`、`ai-platform/tests/test_runtime_ai_*.py` | `executor.py/tools.py/main.py` |
| lead | 迁移执行、接线、matrix、docs、证据、commit/push | 各写者独占目录 |

## 1. D0 报告解耦（writer-backend）

`ScanReportServiceImpl` 里两处 `findingMapper`（统计 + 正文发现段）改为读 `vulnerability`：
- 统计：`vulnerability` where `task_id = scanTaskId`（+ user_id）计数；
- 正文：按 `level` 分组列出 `vuln_name` / `description` / `evidence` / `fix_suggestion`；
- 字段名变化要在报告文本里体现（旧"发现"段 → "漏洞"段），但报告结构不变。
验收：造 1 条漏洞（`POST /api/vulns`）→ `POST /api/reports/generate/{scanTaskId}` → `GET /api/reports/{id}/content` 含该漏洞名。

## 2. D1 删除旧 finding 链路（writer-backend）

删除：`FindingController`、`InternalFindingController`、`FindingService`、`FindingServiceImpl`、`FindingMapper`、`entity/Finding.java`。
保留：`TaskFindingRecord*`（新 runtime 用）、`CrawlFinding*`（爬虫用）、`VulnEvidence*`。
路由必须不再出现 `/api/finding`、`/api/internal/finding`（`check-no-legacy` + openapi 双查）。
验收：后端全量测试 0 failed；`grep -r "api/finding" backend/src` 为空。

## 3. D2 表改名（writer-backend 提供迁移，lead 执行）

`V28__legacy_finding_rename.sql`：
```sql
-- 可回滚：RENAME TABLE legacy_finding_20261209 TO finding;
SET @exists := (SELECT COUNT(*) FROM information_schema.tables
                WHERE table_schema = DATABASE() AND table_name = 'finding');
SET @sql := IF(@exists = 1, 'RENAME TABLE finding TO legacy_finding_20261209', 'DO 0');
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;
```
幂等（重复执行不报错），注释里写回滚 SQL。

## 4. S1 扫描结果入库放宽（writer-backend）

现状：`ScanTaskConsumer.VULN_SCAN_TYPES` 只含 10 类，信息类结果只留 `result_json`。
改法：信息类（`http_header` / `sensitive_file` / `cookie_audit` / `config_check` / `api_route` / `web_fingerprint` / `dir_scan` / `port_scan` / `subdomain_scan`）在结果里**存在明确问题项**时入库：
- `http_header`：`findings[]` 中 `status=missing` → 每个 header 一条，`level=low`，`vuln_name="缺少安全响应头: X"`；
- `sensitive_file`：`found_files[]` 非空 → 每个文件一条，`level=medium`；
- `cookie_audit` / `config_check`：按插件输出里的 issue 列表，`level=low`；
- 其余类型保持原规则。
要求：入库代码集中在 `ScanTaskConsumer`（新增 `importInfoScanFindings`），**不改** `VulnerabilityServiceImpl.importFromScanResult` 的 confidence 语义（AI 路径不变）。

## 5. S2 一键入库接口（writer-backend）

`POST /api/vulns/import-from-scan/{scanTaskId}` → 从 `scan_task.result_json` 按 S1 规则重新入库（幂等：同 user+vuln_name+task_id 去重），返回 `{imported, skipped, taskId}`。
验收：对已完成的 `http_header` 任务调用 → `imported > 0`；再调一次 → `imported=0, skipped>0`。

## 6. S5 AI BYOK（writer-backend + writer-ai）

后端新增内部端点（writer-backend）：
`GET /api/internal/v1/tasks/{taskId}/ai-config`
- 由 `task.user_id` 找 `user_ai_config` 默认配置（解密 api_key）；
- 返回 `{configured: true, provider, base_url, model, api_key}` 或 `{configured: false}`；
- 内部 token 保护，日志脱敏（只记 provider/model/userId）。

AI 侧（writer-ai）：
- `app/runtime/client.py` 新增 `get_task_ai_config(task_id)`；
- `RuntimeWorker.tick`（或 `ReasoningRuntime.step` 入口）取配置 → `providers.context.use(UserCredentials(...))` 包住本次 step，结束 `use(None)` 复位；
- 无 BYOK 且 env 无 key → 任务转 `waiting_user` + 事件 `llm_credentials_missing`（不重试、不失败）；
- worker 开关：`RUNTIME_WORKER_ENABLED` 默认按 env；新增 `RUNTIME_PAUSE_FILE`（默认 `/tmp/runtime.pause`）——文件存在时 tick 直接返回，供验收使用。
验收：单测 3 条（注入生效/回退 env/缺 key 转 waiting_user）+ 真栈 1 条（配 key 后真模型跑 1 步）。

## 7. 前端六页（writer-frontend）

| 路由 | 页面 | 接口 |
|---|---|---|
| `/monitor` | `MonitorView`：引擎卡片（id/cpu/mem/activeTasks/心跳时间）+ 队列深度 + 最近失败 | `/api/monitor/overview`、`/engines`、`/queue` |
| `/admin/logs` | `LogsView`：分页表（时间/用户/IP/动作/结果）+ 筛选 + 详情抽屉 | `/api/admin/logs`、`/logs/{id}` |
| `/scans` | `ScanTasksView`：列表（状态筛选/进度轮询）+ 新建入口 | `/api/scan-tasks` |
| `/scans/new` | `ScanNewView`：任务名/目标/扫描类型（18 类）/选项/自动报告 | `POST /api/scan-tasks` |
| `/scans/:id` | `ScanDetailView`：结果 tab（findings/文件/头/指纹/端口）+ **爬虫 tab**（pages/api/js/敏感） + 一键入库按钮 | `/api/scan-tasks/{id}`、`/api/crawler/tasks/{id}/pages|findings`、`/api/vulns/import-from-scan/{id}` |
| `/vulns` | `VulnsView`：列表（等级/状态/关键字筛选）+ 详情抽屉 + 新建/编辑/状态流转 | `/api/vulns`（GET/POST/PUT/PUT status/DELETE） |
| `/reports` | 扩展 `ReportsView`：生成（选扫描任务）/预览/下载/PDF/模板 | `/api/reports*`、`/api/report-templates` |
| `/settings/ai` | `AiSettingsView`：provider/base_url/model/key（掩码）/测试连通/设默认 | `/api/user/ai-config`、`/api/ai/models` |

要求：
- 复用 `AppShell` / `page-head` / `section-card` / `el-table` 与现有 token（`#f5f5f7`、`#0071e3`、圆角 8/12/16、PingFang）；**不新增主题变量、不改现有页面视觉**；
- 新增 `src/api/{monitor,admin,scan,vuln,aiConfig}.js`；
- 侧栏加「系统」分组（运行状态/日志/AI 设置，按权限显示）；
- 每个新页面至少 1 条组件测试（渲染 + 空态）；`npm test` + `npm run build` 必须绿。

## 8. S0 engine 沙箱（writer-engine）

问题：`scheduler` 日志 `沙箱执行失败，回退进程内执行: RuntimeError: can't start new thread`。
要求：
- 定位是进程/线程限制（容器 pid 限额、线程池大小、`run_in_executor` 默认池）还是沙箱封装本身；
- 修复后 3 类扫描（alive_detect/http_header/sensitive_file）日志中**不再出现回退**；
- 不改插件业务逻辑；`engine/pytest.ini` 全量测试保持绿。

## 9. 验收（lead 统一执行）

```text
DEL-01  路由无 /api/finding；表名 legacy_finding_20261209；后端全量绿
DEL-02  扫描报告仍能生成且"漏洞"段有内容（造 1 条漏洞验证）
S0-01   扫描日志无"回退进程内执行"
S1-01   建扫描→FINISHED→详情可见；S1-02 信息类入库（http_header → low）
S2-01   漏洞 CRUD；S2-02 一键入库 imported>0，重复调用 imported=0
S3-01   报告生成→内容→下载→PDF 非空
S4-01   运行状态有引擎心跳；S4-02 日志页有数据
S5-01   ai-config 内部端点；S5-02 真模型 1 步；S5-03 缺 key → waiting_user
G-07/G-08 + GLOBAL 8/8；前端 test/build；主库 task=0
```
