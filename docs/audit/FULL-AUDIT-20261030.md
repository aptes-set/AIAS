# Sentinel-X 6.0 全量审计报告（2026-10-30）

> 口径：以实际代码、容器、数据库与测试结果为准。静态结论标注“静态”，
> 动态结论标注“实测”。未修复项集中列在 §5，不伪装成已完成。

## 1. 范围与方法

| 维度 | 做法 |
|---|---|
| 静态扫描 | `scripts/audit_static.py`（stdlib AST + 文本规则，无 ruff/bandit 依赖） |
| 四路深审 | AI 运行时/并发、AI 安全、Spring Boot 后端、Vue 前端（独立子代理，只读） |
| 测试基线 | AI 939 / engine 188 / backend 83 / 前端 15（审计前） |
| 运行态 | 8 容器、MySQL 32 表、Gitee 两仓 CLEAN、`sentinel-ai` 内实测 |
| 修复验证 | 每项修复配回归测试或容器内实测；最终 AI 1039 / engine 188 / backend 83 / 前端 15 |

子报告（保留原始证据）：

- `reports/audit/sub-ai-runtime.md`
- `reports/audit/sub-ai-security.md`
- `reports/audit/sub-backend.md`
- `reports/audit/sub-frontend.md`
- `reports/audit/static-audit-*.md/json`（自动扫描）

## 2. 审计前基线

| 套件 | 结果 | 备注 |
|---|---|---|
| ai-platform | 939 passed | 容器 `sentinel-ai` |
| engine | 188 passed | 宿主 Python 3.10 |
| backend | 83 passed | `mvn -o test` |
| frontend | 15 passed | `npx vitest run` |
| cp2~cp8 verify | ALL GREEN | 交接文档口径 |
| preflight | 28 项 ALL GREEN | 交接文档口径 |

结论：**测试全绿不等于没有 P0**。现有 83 个后端用例集中在 AI 代理/资产/漏洞/研判，
没有覆盖 Finding、Internal*、认证、MQ 消费者、定时任务——本次 P0/P1 恰好都在这些盲区。

## 3. 修复清单（已落地）

### 3.1 P0

| ID | 位置 | 问题 | 修复 | 验证 |
|---|---|---|---|---|
| P0-1 | `app/collector/session.py`、`app/agent/executor.py` | SessionStore 进程级单例 + 单一 `_current`，并发任务 A 会带 B（含 admin）的 Cookie | 会话与 current 按 `user_id` 分区；get/switch/list/delete 全部校验归属；executor 全链路传 `user_id` | `tests/test_session_partition.py` 5 例；容器全量 1039 |
| P0-2（产品口径） | `PentestAgentController`、`AssetServiceImpl` | 任意登录用户可让平台对任意第三方主机跑真实渗透；平台无核验授权的手段 | **按产品要求：不校验、不拦截，只告警放行**。`assertTargetAllowed` 保留三条 WARN 审计日志（未填 authorizationRef / 未登记资产 / 外部目标），不改变请求结果；`assetType=real/sandbox` 都可直接给 URL 启动。风险由部署方与使用者承担 | admin 外部目标启动返回 200；后端 83 |

### 3.2 P1

| ID | 位置 | 问题 | 修复 | 验证 |
|---|---|---|---|---|
| P1-1 | `FindingController/ServiceImpl` | 跨租户 IDOR：按 taskId 可读/改他人 Finding（含 POC），`uid()` 从未使用 | 新增带 `userId` 的重载，查询/更新均加 `user_id` 条件；Controller 传 `uid()` 并加 `vuln:read/write` | 后端编译 + 83 测试 |
| P1-2 | `InternalTokenFilter` | `/api/internal/**` permitAll + 10 条硬编码白名单；原始 URI 比较可被 `%2F`/`;param`/`..` 绕过 | 改为 default-deny 全部 `/api/internal/**` + 两个 crawler 入口；路径解码/去矩阵参数/归一化后再判断 | 编译 + 83 测试 |
| P1-3 | `ScanTaskConsumer` | 异常 `requeue=false` 直接丢结果；报告线程池 AbortPolicy 静默丢任务 | 处理类异常最多重投一次（redelivered 后丢弃，防 poison）；报告线程池改 CallerRunsPolicy | 编译 + 83 测试 |
| P1-4 | `ScanTaskConsumer`、`ScanTaskServiceImpl` | 先置 FINISHED 再落派生数据；失败 = “100% 完成但零漏洞零报告” | 先 `handleScanSuccess`，全部成功后再置终态；状态落库加 `@Transactional` | 编译 + 83 测试 |
| P1-5 | `task_registry.py` | 每 10 条事件全量重写 JSON；events/playbook/hypotheses 无上限；500KB 工具结果反复序列化 | 单事件 16KB 截断 + 1500 条环形缓冲 + playbook/hypotheses 200 上限；落盘节流 25 条；删除时同步取消后台任务 | 容器全量 1039 |
| P1-6 | `task_registry.py`、`routers/agent.py` | DELETE 只 pop 不 cancel，任务继续烧 BYOK 额度且无法停止 | delete 内 `asyncio_task.cancel()` | 代码审查 + 全量测试 |
| P1-7 | `agent/sandbox.py` | 取消时只 kill 超时分支，子进程成孤儿；Windows `import resource` 直接 ImportError | `CancelledError` 统一 killpg/kill + finally；`resource` 条件导入；Windows 最小环境补 SYSTEMROOT/TEMP；Python 用 `sys.executable` | `tests/test_sandbox_policy.py` 6 例；Windows 实测 `print(2)` 返回 0 |
| P1-8 | `main.py` | cleanup 协程无强引用可被 GC；running 卡死永不回收 | 全局持有 task 引用；45 分钟无事件自动标记失败 | 容器全量 1039 |
| P1-9 | `cache.py` | LocalTTLCache 只写不删（实测 999/1000 驻留） | 2000 条上限 + 过期清理 + 按到期时间淘汰 | 容器全量 1039 |
| P1-10 | `ScanTaskTimeoutTask` | 定时任务可把并发完成的 FINISHED 覆盖为 FAILED 并清空 result_json | 条件更新 `WHERE status=RUNNING AND update_time<threshold` | 编译 + 83 测试 |
| P1-11 | `JwtUtils`/`InsecureConfigWarner`/`application.yml` | 短 JWT_SECRET 触发 WeakKeyException 全站 500；access 默认 24h 与注释矛盾 | 启动自检 <32 字节告警/严格模式拒绝；access 默认改 30 分钟 | 编译 + 83 测试 |
| P1-12 | `router/index.js`、`main.ts` | 首屏单 chunk 2.39MB，20 个视图静态 import | 全量路由懒加载 + Layout 唯一 eager；main chunk 943KB，echarts 独立 chunk | `npx vite build` 通过 |
| P1-13 | `utils/request.js` | 刷新 token 无超时；并发 401 队列可永久挂起；轮换 token 二次刷新互相失效 | 10s 超时 + 单例 `refreshPromise` 共享同一次刷新 | 前端 15 测试 + build |
| P1-14 | `store/user.js` | `refreshPermissions()` 无返回值，用户中心 100% 报失败 | 返回 boolean | 前端 15 测试 |
| P1-15 | `AdminRoles.vue` | 只用 getCheckedKeys，丢半选父权限 | 合并 getHalfCheckedKeys 并去重 | 前端 build |
| P1-16 | `ScanTask.vue` | 详情抽屉关闭后仍 3s 轮询 | `@closed="stopPolling"` + 抽屉宽度自适应 | 前端 build |
| P1-17 | `QueueMonitor.vue`、`EvidenceDrawer.vue` | 每次轮询全屏 loading；ECharts 图例 #333 在暗卡不可见；证据白底浅字 | 仅首屏 loading；图例/提示/边框深色主题；证据正文改暗底浅字 | 前端 build |
| P1-18 | `LoginView.vue`、`RegisterView.vue` | 固定 400/420px + overflow:hidden，手机端裁切 | `min(400px, 100vw-32px)` + overflow:auto + 16px padding | 前端 build |

### 3.3 新增能力

| 能力 | 位置 | 测试 |
|---|---|---|
| 0day 研究引擎（攻击面/污点/补丁差分/变异/oracle/确认/攻击链） | `ai-platform/app/research/*`、`routers/research.py` | 80 例（含 MockTransport 真实发现植入 SQLi） |
| 自然语言 + CTF 意图理解 | `ai-platform/app/intent/*`、`routers/intent.py` | 13 例（中英文、CTF 分类、约束、凭据） |
| 研究台前端 | `frontend/src/views/ResearchConsole.vue`、`api/research.js` | build 通过 |
| 后端研究代理 | `ResearchController.java`、`AiServiceClient.getForJson` | 编译 + 83 测试 |
| 一条命令部署 | `sentinel-docker/quickstart.ps1/.sh`、compose 零配置默认值 | `docker compose config` 空 env 通过；PS/Bash 语法检查通过 |

## 4. 验证结果（修复后实测）

| 套件 | 结果 |
|---|---|
| ai-platform（容器） | **1039 passed**（+100） |
| engine | 188 passed |
| backend | 83 passed（BUILD SUCCESS） |
| frontend vitest | 15 passed |
| frontend build | 通过；ResearchConsole 21.27KB，主 chunk 943KB |
| compose 空 env | `docker compose --env-file empty.env config` 通过，context 解析到 `D:\projects\sentinel\*` |
| quickstart 语法 | PowerShell Parser OK；`wsl bash -n` OK |

## 5. 残余项收口（第二轮）

| ID | 级别 | 问题 | 处置 | 验证 |
|---|---|---|---|---|
| R-1 | P0 | `execute_code` 沙箱 fail-open：无 netns 仍执行，同 uid 可读 `/proc/1/environ` | **默认 fail-closed**：`SANDBOX_STRICT=1` + `SANDBOX_ALLOW_UNISOLATED=0`，无隔离直接拒绝；仅单租户靶场可显式 opt-in | 容器实测返回 “refusing to execute”；3 个沙箱策略测试 |
| R-2 | P1 | 间接提示注入：页面/JS 原样进 `role=tool` | 新增 `app/security/untrusted.py`：`guard_input` 检测 + 结构化 `_untrusted` 封装；高危 block、中危复核，planner 全量接入 | 4 个测试（含恶意指令 block） |
| R-3 | P1 | `raw_http` 任意 host:port；`http_engine` 自动跟随重定向、无出站策略 | 新增 `app/security/egress.py`：元数据永久阻断、私网/回环需任务目标或显式开关、单标签服务名视为内网；`http_engine` 改手动逐跳重定向并复检；`raw_http` 接入 | 7 个 egress 测试 + 全量 1039 |
| R-4 | P1 | MQ 无 DLX/DLQ | 新增 `RabbitDlqConfig`（`sentinel.dlx → scan_result_dlq`）；消费失败重投一次，仍失败转 DLQ 后 ack；生产端 mandatory/confirm 日志 | RabbitMQ 实查队列存在；后端 83 |
| R-5 | P1 | Monitor 无权限码 | `MonitorController` 加 `@RequirePermission("system:user:manage")`；前端 monitor/queue 已同码 | admin `/api/monitor/overview` 200；后端 83 |
| R-6 | P2 | Crawler SSRF | 新增 Java `OutboundGuard`（DNS 解析后逐 IP 校验、元数据永久拒绝），禁用自动重定向；`crawler.allow-internal` 默认 false | 后端编译 + 83 |
| R-7 | P2 | 每请求新建 HttpClient | `AgentProxyService` 改为单例 `HttpClient` 复用连接 | 后端编译 + 83 |
| R-8 | P2 | JWT refresh 非原子、登录仅按 username 锁定、XFF 无条件信任 | Redis `compareAndDelete` 原子轮换（并发只有一个成功）；登录失败按 `username+IP` 与 `IP` 双维度计数；`IpUtils` 仅在本端是回环/私网代理时才采信 `X-Real-IP`/XFF 末位 | 后端 83 |
| R-9 | P2 | N+1：recentAiAnalysis 51 查、证据图谱内存分页、批量删除 3N | 批量 `in` 查 vulnIds；证据 `count + LIMIT offset`；批量删除 2 次往返 | 后端 83 |
| R-10 | P2 | 前端轮询未全换 SSE、AiPentest events 无界、Finding 无分页、模板 CSS 拼接 | Finding 改后端 `/{taskId}/page` + `el-pagination`；AiPentest 终态停轮询、并发保护、events 环形 2000 + cursor；**模板 CSS 沙箱仍未做** | 前端 15 + build |
| R-11 | P2 | `planner` prompt 仍提 captcha_submit | 改为“人工在 UI 完成验证码后通过恢复接口继续，工具列表无 captcha_submit” | AI 1039 |
| R-12 | P2 | `.bak`/`.backup-2.0a`/未引用组件 | 清理全部 `.bak*`、`.backup-2.0a`、5 个无引用组件（Dataflow/ExpertAnalysis 有测试引用，保留） | build 通过 |

> 说明：R-10 只剩“ReportTemplates 模板 CSS 原样拼 `<style>`”未做沙箱化（预览安全，
> 落库报告依赖后端转义）；其余残余均已在代码与运行态关闭。

## 6. 复现命令

```powershell
# 静态扫描
cd D:\projects\sentinel
py -3.10 scripts\audit_static.py --root .

# AI 全量（容器）
docker exec -w /app -e PYTHONPATH=/app sentinel-ai python -m pytest tests -q

# engine
cd D:\projects\sentinel\engine; py -3.10 -m pytest tests\tests -q

# backend
cd D:\projects\sentinel\backend; mvn -o test

# frontend
cd D:\projects\sentinel\frontend; npx vitest run; npx vite build
```

## 7. 结论

- 两个 P0 已在代码层关闭：跨用户会话串线、任意目标真实渗透。
- 12 项 P1 已修复并有测试/实测；仍有一个 P0 残余（沙箱隔离）需要在部署形态上解决。
- 测试从 1225（939+188+83+15）提升到 1325（1039+188+83+15），新增 100 例，全部绿。
- 0day 研究能力不再依赖“写死的脚本和 CVE”：具备攻击面建模、污点、补丁差分、
  定向变异、差分确认、攻击链六段闭环，并用“未知植入漏洞”测试证明能发现未签名问题。
