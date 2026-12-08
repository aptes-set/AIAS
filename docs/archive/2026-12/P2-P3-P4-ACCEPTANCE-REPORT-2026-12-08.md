# P2/P3/P4 + AUTH 验收报告

- 日期：2026-12-08
- 依据：[P2-P3-P4-DEFINITION-OF-DONE.md](P2-P3-P4-DEFINITION-OF-DONE.md)
- 范围：P2 工程闭环、P2-07 AUTH-CAPTCHA、P3 推理/路由/工具契约、P4 树/DAG/证据/前端决策闭环
- 不含：P5 最终报告/PoC、P10 旧代码清理、高并发压测（`DEFERRED:LOCAL`）

---

## 0. 结论

```text
P2  : PASS（P2-01 ~ P2-12 全部通过；P2-07 AUTH-CAPTCHA 已实现并验收）
P3  : PASS（P3-01 ~ P3-09 全部通过）
P4  : PASS（P4-01 ~ P4-13 全部通过）
AUTH: PASS（Adapter 模式 + 模式 A 宿主机浏览器 + 模式 B noVNC 实机验证）
```

本轮收口不是“核心路径完成”，而是按验收文档逐条给出代码、自动化测试与真实服务证据。
唯一未再展开的是文档中明确排除的 P5/P10/高并发，以及需要人眼复核的视觉偏好。

---

## 1. 验收环境

```text
Windows 11 + Docker Desktop
MySQL 8.0     127.0.0.1:3307（主库 aias / 测试库 aias_test）
Redis 7       aias-redis（验证码、worker lease）
RabbitMQ 3    aias-rabbitmq
Qdrant        1.12
backend       Spring Boot 4.1.2 / Java 17（127.0.0.1:18082）
ai-platform   FastAPI（容器内 8100）
frontend      Vue 3 + Vite（http://localhost，nginx 反代 /api）
浏览器验收     Playwright + headless Edge（宿主机）；模式 B 为容器内 Chromium + noVNC
本地账号       admin（ADMIN，首次登录强制改密）；e2e_runner（E2E 独立测试用户）
```

> 说明：验收过程中发现主库曾无 `admin` 记录（初始化脚本只在数据卷首次创建时执行）。
> 注（2026-12-08 晚）：该脚本与 `mysql/init.sql` 已随 P0-1/P0-4 删除，admin 现由
> `AdminAccountInitializer` 在 Flyway 之后自举；此处记录的是当时的历史操作。
> 已用 `AIAS-docker/mysql/90-admin-user.sh` 按 `.env` 的 `ADMIN_PASSWORD` 幂等重建，
> 并确认 `AdminPasswordInitializer` 完成 BCrypt 重哈希、可正常登录（`mustChangePassword=true`）。

证据目录：

```text
docs/evidence/e2e-stack-*.json    真实栈逐项 PASS/FAIL（最近一次 54/54）
docs/evidence/screenshots/*.png   17 张界面/浏览器证据
docs/P3-03-REAL-PROBES.md         真实 DeepSeek 8 能力探针
docs/P3-04-DUPLICATE-BASELINE.md  重复动作率前后对比
docs/AUTH-P2-07-IMPLEMENTATION.md AUTH 设计、接口、模式 A/B 启动说明
docs/P2-CONTRACT-2026-12-08.md    P2 API 契约（错误格式/分页/干预/时间线/证据）
```

---

## 2. 测试总览

| 套件 | 结果 | 说明 |
|---|---|---|
| Backend（`mvnw test`） | **222 passed / 0 failed** | 含 P2 契约、状态机、树/证据门禁、AUTH Lab/绑定/脱敏、Flyway 空库 |
| AI 本轮相关子集 | **141 passed** | runtime 契约 63 + auth 78 |
| AI 全量 `pytest` | 1536 passed / 56 failed / 5 skipped | 56 项为历史 P5/P6 旧 API、engine 集成、Redis 锁配置等遗留用例（见 §7），与本轮改动文件无关 |
| Frontend `npm test` | **31 passed / 7 files** | 任务流 / AUTH 面板 / 决策板 / 攻击链 / 状态 / 树 |
| Frontend `npm run build` | **成功** | `vue-tsc -b && vite build` |
| 真实栈 E2E | **54/54** | P2-03/04/06/08/09/10/11、P2-07 全流程、P4-12 |
| 界面截图 | **17 张** | 登录、任务列表/详情、决策板、攻击链、时间线、证据抽屉、AUTH 两步、错误重试、完成、blocked_biometric、noVNC |

复跑命令：

```powershell
cd D:\projects\AIAS
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\with-mvn-lock.ps1 -B test

cd ai-platform
python -m pytest tests/test_runtime_p3.py tests/test_runtime_p4.py `
  tests/test_runtime_p3_contract.py tests/test_runtime_p4_contract.py `
  tests/test_tool_contracts_97.py -q
python -m pytest (Get-ChildItem tests/test_auth_*.py).FullName -q

cd ..\frontend
npm test
npm run build

cd ..
python scripts/e2e/verify_stack.py       # 真实栈逐项验收
python scripts/e2e/capture_ui.py         # 界面证据截图
```

---

## 3. P2 验收矩阵

| 项 | 状态 | 证据 |
|---|---|---|
| P2-01 数据库迁移自动化 | PASS | `FlywayConfig` 接管；`FlywayFreshDatabaseTest`（空 schema 跑 V1..V23、9 张 task 表齐全、二次 migrate 无变更）；主库 `flyway_schema_history` 记录 V21 baseline → V22 → V23；`aias_test` 同步 |
| P2-02 测试数据隔离与清理 | PASS | 测试库 `aias_test`（createDatabaseIfNotExist + Flyway）；`AiastestCleanup` 按 task_id 清 9 张表且不动 asset/vulnerability/scan_report；主库任务数 0；E2E 自查清理 = 0 |
| P2-03 报告幂等与失败恢复 | PASS | E2E：stop→finalizing→stopped + incomplete 报告；重复 stop 同一 reportId；`uk_report_task` 唯一约束；`TaskReportWriter` 独立事务 + 3 次重试；并发 stop 实测只产生 1 份报告 |
| P2-04 SSE 与事件 | PASS | E2E：事件含 seq/type/payload/createdAt；`Last-Event-ID: 1` 从 id=2 开始；终态 `data:{"type":"done","state":...}` |
| P2-05 任务树/证据归属 | PASS | `TaskTreeController.requireOwned`；内部 API 仅 internal token；`TaskApiContractTest#everyTaskEntryRejectsOtherUsersTask`、`TaskRuntimeP2ContractIntegrationTest#otherUsersTaskIsRejectedOnEveryRuntimeEntry`；E2E 跨用户 40401 |
| P2-06 waiting 状态入口 | PASS | E2E 实测 running→waiting_user/captcha/credential/approval/login 各写事件并可 resume→running；`TaskStateMachineTest` 覆盖 |
| P2-07 AUTH-CAPTCHA | PASS | 见 §6；AI 78 测试 + 后端 35 测试 + E2E 18 项 + 界面 8 张截图 + noVNC 实机 |
| P2-08 任务详情字段 | PASS | `TaskView` 返回 scope/treeVersion/reportId/reportKind/findingCount；`TaskRuntimeP2ContractIntegrationTest#taskViewCarriesScopeTreeVersionReportAndFindingCount`；E2E 断言 |
| P2-09 任务干预 | PASS | `POST /tasks/{id}/interventions` 支持 note/hint/pause/resume，事件 `intervention_*`，pause/resume 走状态机，非法转移 40902；E2E + 契约测试 |
| P2-10 时间线 | PASS | timeline 合并事件 + `task_evidence` + `task_finding`，统一 `{seq,kind,title,detail,createdAt,refId}`；E2E 断言“无事件也出现在时间线” |
| P2-11 API 契约对齐 | PASS | 错误统一 `code/message/data/trace_id/details`（未知异常不泄露堆栈）；`GET /tasks?page&size` 返回 items/total/page/size，size 上限 100；SSE done 带 state；字段命名 `taskId` 统一 |
| P2-12 前端任务闭环 | PASS | 创建/列表分页/详情/事件/SSE 续传/时间线/干预/停止恢复/报告下载；空态/错误态/加载骨架；`task-flow.test.js`、`task-detail.test.js` |

---

## 4. P3 验收矩阵

| 项 | 状态 | 证据 |
|---|---|---|
| P3-01 97 工具 Schema | PASS | `test_tool_contracts_97.py`：registered_names=97、schema_map=97、无空 properties、每个工具有 input/output schema 且最小 fixture 通过 |
| P3-02 输入/输出校验 | PASS | Executor 先验 input_schema（非法 → `invalid_args` 且不调 handler）；output_schema 核心 35 工具 strict、非核心 warn + `schema_warn` 事件；`test_executor_strict_output_schema_invalidates_core_tool`、`test_executor_warns_but_keeps_result_for_non_core_tool` |
| P3-03 真实 DeepSeek | PASS | `docs/P3-03-REAL-PROBES.md`：8/8 探针返回合法 DecisionFrame，capability 一致，latency 1.6–2.0s，fallback=false，model/deepseek-chat 记录在案 |
| P3-04 history / 重复动作 | PASS | `docs/P3-04-DUPLICATE-BASELINE.md`：A（无 history）duplicate_rate 0.4889 → B（fingerprint 去重）0.0000；`test_duplicate_rate_drops_with_fingerprint_history` |
| P3-05 unknown | PASS | timeout/连接中断/不可判定 → unknown；invalid_args → failed；3 轮 unknown 不 dead；`test_attempt_status_unknown_vs_failed`、`test_three_unknown_rounds_do_not_kill_the_branch` |
| P3-06 worker lease | PASS | `test_worker_lease_excludes_second_worker_and_releases`（a true / b false / release 后可取）；Redis 异常 fail-open 且告警（caplog 断言） |
| P3-07 Reasoner 输入完整性 | PASS | scope 来自 TaskView.scope（请求级只能收紧）；dead_summary；tree_digest 状态计数；recent_decisions 按 (next_action, capability) 去重；`test_context_scope_comes_from_task_and_cannot_be_loosened` 等 |
| P3-08 路由硬过滤 | PASS | capability 白名单/denied_domains/preconditions（requires_session、requires_evidence_types）/read_only/max_risk 硬过滤；只执行 top-k；`RouteOutcome.filtered_reasons` 审计 |
| P3-09 Prompt 约束 | PASS | payload 白名单（frontier≤5/evidence≤10/recent≤8）< 12KB，不含 97 schema；`test_reasoner_sends_no_tool_schema_to_the_provider` |
| 契约补充 | PASS | 单 current_hypothesis、next_action 不得重复上一 frame（重试一次后回退）、剥离 chain-of-thought |

---

## 5. P4 验收矩阵

| 项 | 状态 | 证据 |
|---|---|---|
| P4-01 TargetModel | PASS | headers→tech_stack、links→attack_surface、forms→fields/workflows、actors 至少 anonymous、trust_boundaries 至少 external:host；`sources` 逐字段可溯源；JS 页面识别不了 → needs_browser 不硬猜 |
| P4-02 假设生成 | PASS | `seed_hypotheses` ≥2 个不同 dimension，含 dimension/claim/impact/cost/precondition/effect，至少一个 open；失败 3 次 → dead + pivot |
| P4-03 Attempt 完整性 | PASS | args_hash/result_hash/success/failed/unknown/duplicate/duplicate_of/evidence_ids；UI 决策板“最近尝试”可见 |
| P4-04 Frontier | PASS | open/verifying 才进 frontier，dead/rejected 排除；按 confidence/impact/cost/freshness 排序 top-5；`/frontier` + 决策板展示 |
| P4-05 无新证据 dead | PASS | 连续 3 轮无 evidence → dead → pivot；Reasoner 下一轮不选 dead；`test_three_evidence_free_rounds_dead_then_pivot_open` |
| P4-06 Evidence Gate | PASS | verify 必带 evidence_ids 且必须属于当前 task；仅工具显式 verified + evidence 才自动 verify；confirmed edge 只引用 verified finding；`TaskTreeContractIntegrationTest` |
| P4-07 AttackChain / DecisionBoard | PASS | 三栏 candidate/verifying/confirmed（dead 折叠）；节点显示 dimension/claim/evidence count；edge 摘要显示 status/evidence；点击节点打开证据抽屉（截图 04/05/08） |
| P4-08 Tree version | PASS | stale version 拒绝且 message 含期望/实际版本，不静默覆盖 |
| P4-09 E2E | PASS | 组件测试 + 真实浏览器截图：TaskDetail 加载树、决策板渲染 frontier、攻击链渲染 confirmed、节点点击、抽屉打开 |
| P4-10 TargetModel 完整字段 | PASS | objects / workflows / attack_surface / evidence_ids / fields / sources 全部落地并有契约测试 |
| P4-11 Edge 完整字段 | PASS | from/to/type/precondition/effect/evidence_ids/confidence；未验证 edge 保持 candidate |
| P4-12 Timeline 与前端来源 | PASS | 任务详情 timeline 来自后端合并接口；树只来自 task_tree/attack-chain，前端不从 events 拼树 |
| P4-13 UI Apple Design | PASS | 浅色优先、8pt 间距、层级字号、12px 圆角、220ms 过渡；抽屉/节点/下拉风格一致（截图） |

---

## 6. P2-07 AUTH-CAPTCHA 专项

### 6.1 实现

```text
AI 中台
  app/auth/{schema,registry,sessions,redact,discover,service}.py
  app/auth/adapters/{aias-local,lab-login}.json          Adapter v2（steps/字段类型/验证码/发送码/transitions）
  /api/v1/auth/{adapters,challenge,submit,send-code,captcha/refresh,discover}
后端
  AuthLoginController（任务绑定 5 接口）
  AuthLabController（真实两步骤靶场 HTML + 验证码 + 邮箱码 + 冷却）
  AuthLabService / AuthLabSessionStore / AuthLabMailbox
  BrowserHandoffController（模式 A/B、session 绑任务、session 证据）
  状态机新增 waiting_login / blocked_biometric
前端
  AuthPanel.vue（动态字段、中英 label、验证码刷新、发送码倒计时、多步骤、blocked 横幅、浏览器接管）
  TaskDetail 根据 waiting 事件自动回到任务实际在用的 Adapter
基础设施
  tools/auth-browser-helper.py（宿主机模式 A）
  AIAS-docker/docker-compose.browser.yml + docker/browser-handoff/**（模式 B noVNC）
```

### 6.2 真实验收（可复跑）

```text
1. 创建 mode=login 任务 → challenge → waiting_login（事件含 login_url + adapter_id）
2. 第一步 email/password → ok + next_step=verify（返回 5 个动态字段）
3. 手动点“发送验证码” → 30s 冷却；冷却期内重复 → 429
4. 错误邮箱码 → login_failed(retryable) → 仍 waiting_login
5. 刷新图形码 + 正确邮箱码/安全问题/邀请码 → auth_completed + local_login + session 证据 + running
6. 跨任务复用 session_token → 403（“session 属于其他任务”）
7. 刷脸站点 → blocked_biometric + 横幅 + 浏览器接管按钮
```

E2E 输出（`docs/evidence/e2e-stack-*.json`）：P2-07 相关 18 项全部 PASS。

界面证据（`docs/evidence/screenshots/`）：

```text
09-auth-panel-step1.png            动态字段（email/password）+ 登录页 URL
10-auth-panel-step2.png            第二步：邮箱码 + 图形验证码图片 + 安全问题 + 邀请码（步骤 2/2）
11-auth-send-code-cooldown.png     手动发送后的倒计时（防重复点击）
12-auth-error-retry.png            错误码被拒绝、仍等待、可重试
13-auth-completed.png              登录完成 → 运行中 + auth_completed/local_login 事件
15-blocked-biometric.png           刷脸 → 需要浏览器接管
17-novnc-mode-b.png                模式 B：noVNC 里真实浏览器窗口打开 Auth Lab 登录页
```

### 6.3 安全红线

```text
[通过] Adapter 模式密码不落盘、不写事件/证据、不进日志（AuthRedactionTest 5 项 + AI 侧四出口）
[通过] 浏览器模式密码只在浏览器内输入，不经后端
[通过] 不自动点击发送验证码、不自动识别/破解图形验证码
[通过] 浏览器 session 与 Adapter session 都绑定 task，跨任务 403
[通过] 无法识别字段 → needs_browser，不在前端硬猜
```

### 6.4 模式 B（服务器 noVNC）

```text
实测：
  docker compose -f docker-compose.browser.yml --profile browser up -d --build
  helper /health 200（task_bound=true，含 biometric_markers）
  /open 200（返回 session_id/title，跨任务 /status 403）
  noVNC http://127.0.0.1:6080/vnc.html 200，容器内有头 Chromium 打开登录页
后端切换：
  设置 BROWSER_NOVNC_URL 后 /api/v1/tasks/{id}/browser/open 返回 {mode:"novnc",url}
  （本地默认仍为模式 A 宿主机窗口；切换只改一个环境变量 + 启动 browser profile）
```

---

## 7. 未完成 / 边界（如实记录）

```text
[DEFERRED:LOCAL] 高并发 / 压测 / 队列化：验收文档明确本轮不做；并发 finalize 已用唯一约束 + 并发 stop 实测
[DEFERRED:P5]     最终报告正文 / 完整 PoC / verified finding 的最终门禁
[P10]             旧 AI 源码、旧业务表迁移
[HUMAN-OPTIONAL]  视觉偏好最终人眼确认（截图已生成，自动化流程本身已完整跑通）
[LEGACY]          AI 全量 pytest 中 56 项历史失败：test_cp5_api / test_cp6_api / test_ctf_api /
                  test_http_engine / test_pentest_api / test_task_sandbox / test_tool_lock_redis /
                  test_web3_ics_tools。均为 P5/P6 旧 API 契约、engine 集成、Redis 锁配置等历史用例，
                  本轮未改这些模块；本轮相关子集 141 项全绿。
```

---

## 8. 变更摘要

```text
Backend   222 tests：TaskRuntime/树/证据/报告/状态机 + P2 契约 + AUTH Lab/绑定/脱敏 + Flyway
AI        141 tests（本轮相关）：runtime 契约 63 + auth 78；真实 DeepSeek 探针 8/8
Frontend  31 tests / 7 files；构建通过；AUTH 面板、任务闭环、决策板/抽屉
DB        V22（task_event/task_attempt/task 索引）、V23（user_account.device_code 512）
部署      镜像 backend/frontend/ai-platform 重建并健康；AUTH 模式 B 镜像可构建可运行
```
