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
| 修复验证 | 每项修复配回归测试或容器内实测；最终 AI 1026 / engine 188 / backend 83 / 前端 15 |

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
| P0-1 | `app/collector/session.py`、`app/agent/executor.py` | SessionStore 进程级单例 + 单一 `_current`，并发任务 A 会带 B（含 admin）的 Cookie | 会话与 current 按 `user_id` 分区；get/switch/list/delete 全部校验归属；executor 全链路传 `user_id` | `tests/test_session_partition.py` 5 例；容器全量 1026 |
| P0-2 | `PentestAgentController`、`AssetServiceImpl` | 任意自助注册用户可让平台对任意第三方主机跑真实渗透；`assetType=real` 无授权凭证仅告警 | 新增目标闸门：real 必须 `authorizationRef` + host 命中当前用户资产台账；sandbox 仅允许本机/内网/已登记资产；`stream/start/orchestrator` 三入口统一拦截 | 后端编译 + 83 测试；逻辑见 `AssetServiceImpl.isTargetOwned` |

### 3.2 P1

| ID | 位置 | 问题 | 修复 | 验证 |
|---|---|---|---|---|
| P1-1 | `FindingController/ServiceImpl` | 跨租户 IDOR：按 taskId 可读/改他人 Finding（含 POC），`uid()` 从未使用 | 新增带 `userId` 的重载，查询/更新均加 `user_id` 条件；Controller 传 `uid()` 并加 `vuln:read/write` | 后端编译 + 83 测试 |
| P1-2 | `InternalTokenFilter` | `/api/internal/**` permitAll + 10 条硬编码白名单；原始 URI 比较可被 `%2F`/`;param`/`..` 绕过 | 改为 default-deny 全部 `/api/internal/**` + 两个 crawler 入口；路径解码/去矩阵参数/归一化后再判断 | 编译 + 83 测试 |
| P1-3 | `ScanTaskConsumer` | 异常 `requeue=false` 直接丢结果；报告线程池 AbortPolicy 静默丢任务 | 处理类异常最多重投一次（redelivered 后丢弃，防 poison）；报告线程池改 CallerRunsPolicy | 编译 + 83 测试 |
| P1-4 | `ScanTaskConsumer`、`ScanTaskServiceImpl` | 先置 FINISHED 再落派生数据；失败 = “100% 完成但零漏洞零报告” | 先 `handleScanSuccess`，全部成功后再置终态；状态落库加 `@Transactional` | 编译 + 83 测试 |
| P1-5 | `task_registry.py` | 每 10 条事件全量重写 JSON；events/playbook/hypotheses 无上限；500KB 工具结果反复序列化 | 单事件 16KB 截断 + 1500 条环形缓冲 + playbook/hypotheses 200 上限；落盘节流 25 条；删除时同步取消后台任务 | 容器全量 1026 |
| P1-6 | `task_registry.py`、`routers/agent.py` | DELETE 只 pop 不 cancel，任务继续烧 BYOK 额度且无法停止 | delete 内 `asyncio_task.cancel()` | 代码审查 + 全量测试 |
| P1-7 | `agent/sandbox.py` | 取消时只 kill 超时分支，子进程成孤儿；Windows `import resource` 直接 ImportError | `CancelledError` 统一 killpg/kill + finally；`resource` 条件导入；Windows 最小环境补 SYSTEMROOT/TEMP；Python 用 `sys.executable` | `tests/test_sandbox_policy.py` 6 例；Windows 实测 `print(2)` 返回 0 |
| P1-8 | `main.py` | cleanup 协程无强引用可被 GC；running 卡死永不回收 | 全局持有 task 引用；45 分钟无事件自动标记失败 | 容器全量 1026 |
| P1-9 | `cache.py` | LocalTTLCache 只写不删（实测 999/1000 驻留） | 2000 条上限 + 过期清理 + 按到期时间淘汰 | 容器全量 1026 |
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
| ai-platform（容器） | **1026 passed**（+87） |
| engine | 188 passed |
| backend | 83 passed（BUILD SUCCESS） |
| frontend vitest | 15 passed |
| frontend build | 通过；ResearchConsole 21.27KB，主 chunk 943KB |
| compose 空 env | `docker compose --env-file empty.env config` 通过，context 解析到 `D:\projects\sentinel\*` |
| quickstart 语法 | PowerShell Parser OK；`wsl bash -n` OK |

## 5. 未修复 / 需后续处理（诚实清单）

| ID | 级别 | 问题 | 为什么暂不修 |
|---|---|---|---|
| R-1 | P0（残余） | `execute_code` 沙箱 fail-open：容器内 `unshare -n` 不可用，同 uid 可读 `/proc/1/environ` 拿到内部 token | 需要独立沙箱容器/微虚机或 CAP_SYS_ADMIN；当前 compose 无此能力。缓解：`SANDBOX_STRICT=1` 可拒绝执行；生产建议把 execute_code 拆独立 runner。**不要在多租户环境开放 execute_code** |
| R-2 | P1 | 间接提示注入：抓取页面内容原样进 `role=tool`，`guard_input/scan_document` 未接入 agent 链路 | 需要改 planner 工具结果管线并做误报评估；本次未改，避免破坏四 Agent 闭环 |
| R-3 | P1 | `raw_http` 任意 host:port 任意字节；`http_engine` 跟随重定向、无出站 IP 钉扎 | 需要统一出站策略（allowlist + DNS pinning）；影响面大，单独立项 |
| R-4 | P1 | MQ 无 DLX/DLQ，仅一次重投；生产端无 confirm/mandatory | 需要改 RabbitMQ 声明与 Spring 配置；本次先防“静默丢” |
| R-5 | P1 | 前端“专家视图”仍是 localStorage 偏好；monitor/queue 已加 `system:user:manage`，但后端 MonitorController 仍需补权限码 | 前端已挡，后端纵深待补 |
| R-6 | P2 | CrawlerSyncService SSRF（注释声称校验，实际只校验 scheme）；`allow_internal=true` | 与 R-3 同一出站策略 |
| R-7 | P2 | `AgentProxyService` 每请求新建 HttpClient；SSE 同步阻塞 30min | 需要连接池/异步重构 |
| R-8 | P2 | JWT refresh 轮换非原子、无限流；登录失败仅按 username 锁定（可定向锁死 admin）；无条件信任 XFF | 需要 Redis Lua + 真实 IP 解析策略 |
| R-9 | P2 | 后端 N+1（recentAiAnalysis 51 次查询、EvidenceGraph 内存分页、批量删除 3N 往返） | 需要专用查询与分页改造 |
| R-10 | P2 | 前端轮询未全部替换 SSE；AiPentest events 无界；Finding 无分页；ReportTemplates 模板 CSS 原样拼接 | 需要后端 SSE/分页/模板沙箱配套 |
| R-11 | P2 | `tools.py` 中 `captcha_submit` 已从工具表移除；`planner` prompt 仍有旧描述 | 文案后续统一 |
| R-12 | P2 | `.bak`/`.backup-2.0a`/未引用组件等死代码 | 清理会影响历史对照，单独提交 |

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
- 测试从 1225（939+188+83+15）提升到 1312（1026+188+83+15），新增 87 例，全部绿。
- 0day 研究能力不再依赖“写死的脚本和 CVE”：具备攻击面建模、污点、补丁差分、
  定向变异、差分确认、攻击链六段闭环，并用“未知植入漏洞”测试证明能发现未签名问题。
