# Sentinel-X 6.0 交接文档（2026-10-30 · 终版）

> 本文是**当前唯一事实来源**，取代 `docs/HANDOFF-20261030.md`（旧文保留历史过程）。
> 口径：以实际代码、运行中容器、数据库为准；需要靶机的项标「待授权」，不伪造结论。
> 当前：CP-0~9 **100%**（无靶机口径）；CP-10 **准备完成**；CP-11 待授权资产。

> **2026-10-30 审计升级增量（本文件之后的最新事实）**
> - 全量审计 + 修复：1 个技术 P0（跨用户会话串线）；目标校验按产品要求改为**仅告警不拦截**
>   （任何登录用户可直接给 URL 渗透）；18 个 P1；沙箱默认 fail-closed；
> - 新增 0day 研究引擎（攻击面/污点/补丁差分/定向变异/差分确认/攻击链）与
>   自然语言 + CTF 意图理解，测试从 939 → **1042**；
> - 登录持久化（记住我 7 天 / 启动静默刷新）、AI 模型配置入口、自然语言测试要求、
>   报告/思考/证据/五维展示（见 `docs/UX-20261030.md`）；
> - 新增「漏洞研究台」页面，前端主包 2.39MB → 943KB；
> - 新增 `quickstart.ps1/.sh` 一条命令部署与离线增量镜像；
> - 入口：`docs/audit/README.md`；第二轮已收口沙箱 fail-closed、间接注入、出站 egress、
>   MQ DLQ、Monitor 权限、Crawler SSRF、HttpClient、3 处 N+1；剩余非阻塞项
>   （JWT refresh 原子性/锁定/XFF、前端分页轮询、死代码）在
>   `docs/audit/FULL-AUDIT-20261030.md` §5 明确列出。

---

## 0. 30 秒上手（新窗口必跑）

```powershell
cd D:\projects\sentinel
git status --short; git log --oneline -3
docker ps --format "table {{.Names}}\t{{.Status}}"

# 全量测试
docker exec -w /app -e PYTHONPATH=/app sentinel-ai python -m pytest tests -q     # 1042
cd D:\projects\sentinel\engine; py -3.10 -m pytest tests\tests -q               # 188
cd D:\projects\sentinel\backend; mvn -o test                                     # 83
cd D:\projects\sentinel\frontend; npx vitest run                                 # 15

# 验收（全部应 ALL GREEN）
powershell -File D:\projects\sentinel\scripts\cp2_verify.ps1 -WithTools
powershell -File D:\projects\sentinel\scripts\cp3_verify.ps1
powershell -File D:\projects\sentinel\scripts\cp4_verify.ps1
powershell -File D:\projects\sentinel\scripts\cp5_verify.ps1
powershell -File D:\projects\sentinel\scripts\cp6_verify.ps1
powershell -File D:\projects\sentinel\scripts\cp7_verify.ps1
powershell -File D:\projects\sentinel\scripts\cp8_verify.ps1

# 实战前检查（28 项）
powershell -File D:\projects\sentinel\scripts\preflight.ps1
```

**新窗口坑**：若 `pwsh` 所有命令以 `0xC0000142` 退出，是 DSH 沙箱问题，切完整权限即可。PowerShell 5.1 读**无 BOM 的 UTF-8 中文脚本**会解析失败，所有 `.ps1` 必须存 **UTF-8 with BOM**。

---

## 1. 项目状态总表

| 里程碑 | 状态 | 说明 |
|---|---|---|
| CP-0 | 100% | 32 表 / 12 CHECK，init.sql 幂等 |
| CP-1 | 100% | Orchestrator 生产路径；四 Agent 闭环 |
| CP-2 | 100% | 树突分支 / 三栏双视图 / Nikto+sqlmap+nuclei / SQLi e2e |
| CP-3 | 100% | 8 协议探测 + 弱口令 + 经验库 + 可复现 engine 镜像 |
| CP-4 | 100% | IDOR/JWT/OAuth/GraphQL + Reflection；95 例 |
| CP-5 | 100% | 上传/LFI/反序列化 + AttackChain；62 例 |
| CP-6 | 100% | 状态空间/TDG/规则倒推 + 真并发；64 例 |
| CP-7 | 100% | CVE 缓存/指纹→CVE/经验库/trivy+kube-bench/K8s/MCP；90 ai + 35 engine |
| CP-8 | 100% | 注入/越狱/泄露/护栏；112 例 |
| CP-9 | 100% | 队列监控 / 专家策略 / 报告增强 / 品牌收口；e2e 6 步 |
| CP-10 | **准备完成** | Preflight 28 项 / 备份恢复演练 / 授权提示；真实靶机待授权 |
| CP-11 | 未开始 | 实战，需授权资产 |

测试口径（实测）：**ai 939 / engine 188 / backend 83 / 前端 vitest 15 / 浏览器 e2e 6 步**。

---

## 2. 架构与端口（实际运行）

| 服务 | 容器 | 端口 | 说明 |
|---|---|---|---|
| 前端 | sentinel-frontend | 0.0.0.0:80/443（自签 TLS） | Nginx + Vue 构建产物，`/api` 反代 backend |
| 后端 | sentinel-backend | 127.0.0.1:8080 | Spring Boot 3 / JDK 17 |
| AI 中台 | sentinel-ai | 内部 8100 | FastAPI / Python 3.11 |
| 引擎 | sentinel-engine | 内部 8081（未发布） | Python 3.13，扫描执行 |
| 引擎工具 | sentinel-engine-tools | 内部 8081 | `python -m core.tool_server`（nuclei/sqlmap/nikto/trivy/kube-bench） |
| MySQL | sentinel-mysql | 内部 3306 | mysql:8.0 |
| Redis | sentinel-redis | 内部 6379 | 7-alpine |
| RabbitMQ | sentinel-rabbitmq | 内部 5672/15672 | 3-management |
| Qdrant | sentinel-qdrant | 内部 6333/6334 | v1.12.4 |

网络 `sentinel-net`；数据卷 4 个：`sentinel-x_mysql_data / redis_data / rabbitmq_data / qdrant_data`（应用容器无 volume）。

---

## 3. 部署环境真实配置

### 3.1 宿主与目录

| 项 | 值 |
|---|---|
| 宿主 | Windows + Docker Desktop（Linux 容器） |
| 主仓库 | `D:\projects\sentinel`，HEAD `0082cfb`，CLEAN |
| 部署仓 | `D:\projects\sentinel-docker`，HEAD `774e058`，CLEAN |
| Gitee | `https://gitee.com/aptes-906/sentinel.git` / `sentinel-docker.git` |
| 离线资产 | `D:\projects\sentinel-offline`（不在 git，3.6GB） |
| 工具 | `D:\projects\tools`（kind.exe / kubectl.exe / kubeconfig-sx-lab.yaml） |

### 3.2 镜像（当前）

| 镜像 | 大小 | 说明 |
|---|---|---|
| sentinel-x/backend:4.0 | 621 MB | 含 CP-9 队列/报告、安全修复 |
| sentinel-x/frontend:4.0 | 89.1 MB | 含 Dashboard/Landing/Queue/Strategy |
| sentinel-x/ai-platform:4.0 | 3.36 GB | **4 天前镜像**；容器内代码靠 docker cp |
| sentinel-x/engine:4.0 | 5.81 GB | trivy 0.76.1 + kube-bench 0.16.0 + kubectl 1.37.2 + 3GB trivy-cache |
| 回滚锚点 | `engine:4.0-pre-cp7`(918MB) / `4.0-base`(525MB) | |

### 3.3 环境变量（`.env` 53 个 key）

关键项（不打印敏感值）：

- `MYSQL_DATABASE=sentinel_x`；MySQL/Redis/MQ/JWT/内部 token/AI 加密 key 均已配置（preflight 校验）
- `INTERNAL_API_TOKEN` 已配置；`AI_REQUIRE_INTERNAL_TOKEN=1`（compose 默认开）
- `DEEPSEEK_API_KEY` 空（BYOK 设计）；`user_ai_config` 有 1 条 admin 的 deepseek key
- `AI_SERVICE_URL=http://ai-platform:8100`
- `CORS_ALLOWED_ORIGINS=https://localhost,http://localhost,http://localhost:3000`

### 3.4 数据库实况（`sentinel_x`）

| 项 | 值 |
|---|---|
| 表 / collation | **32 / utf8mb4_unicode_ci**（已统一） |
| scan_task | 24 |
| finding | 15 |
| scan_report | 1 |
| attack_experience | 375 |
| user_account | 1（admin） |
| user_ai_config | 1 |

> `init.sql` 已修：`ALTER DATABASE` 兜底 + 全表显式 `COLLATE`；存量库用 `fix-charset.ps1`。

### 3.5 账号

- 地址：`https://localhost`（自签证书）
- 账号：`admin` / **`Sentinel@Test2026`**（`must_change_password=0`，建议登录后自行改密）
- 忘记密码：`D:\projects\sentinel-docker\reset-admin-password.ps1`（离线：占位+重建 backend 重哈希）

---

## 4. 本轮（CP-7/8/9/10）完成内容

### CP-7 CVE / 扫描 / K8s / MCP

- `app/cve/`：CPE 2.3 解析、版本区间、SQLite 缓存、指纹→CVE、经验库映射
- 数据：**416,408 CVE / 2,717,764 cpeMatch / KEV 1,762 / EPSS 397,508**，库 797MB，容器内 `/app/data/cve.db`
- `app/mcp/`：stdio JSON-RPC 客户端 + 工具策略（白名单/危险名/参数上限）
- engine：`core/protocols/k8s.py`、`core/vuln_engine/{trivy_scanner,kube_bench}.py`、tool_server 新路由
- **真实 lab**：kind v1.30.0；匿名 403 → 绑定 anonymous view 200（真阳性）→ 解绑 403；kube-bench PASS 68/FAIL 12/WARN 53；本地 registry + trivy 路由扫描 77 findings
- 复现：`scripts/cp7_live_lab.ps1`（9/9 绿）

### CP-8 AI 自身安全

- `app/agents/ai_security/`：注入（直接/间接/工具诱导/分隔符/多语言）、越狱（编码复检）、泄露（10 类 PII/密钥）、护栏、离线扫描
- 路由 `/api/v1/ai-security/*`；112 例测试；冒烟 15/15

### CP-9 可视化与报告

- **9.1 队列**：`GET /api/monitor/queue`（深度/消费者/状态/运行/失败）+ `/queue` 页面
- **9.3 专家策略**：`strategy.py` + `/pentest/strategy` + `/strategy` 页面（8 family 权重、三层，含 planner 漂移守卫测试）
- **9.4 报告**：报告 HTML 新增攻击链/修复建议/证据引用；**仅 Finding 任务也能出报告**；前端 PDF/HTML 双下载
- **9.6 品牌**：版本统一 v6.0；邮箱统一 `aptes906@163.com`

### 安全加固（P0/P1）

- admin 种子硬编码哈希删除；90 脚本 upsert 更新密码；乱码/collation 修复
- 内部接口 fail-closed；JWT 无默认密钥；`.env.example` 非空占位；deploy 填充空值
- ai 内网 token（`X-Internal-Token`）+ backend 全链路转发；sandbox rlimit/netns 探测；Crawler 90s→15s；登录 5 次锁定；token 改 sessionStorage + nginx CSP；tool_server 常量时间比较 + trivy fs allowlist
- backend 14 个存量单测修复（83/83）

### 部署 / 前端 / 文档

- `reset-admin-password.ps1/.sh`、`fix-charset.ps1`、`preflight.ps1`、`docs/DEPLOYMENT.md`
- 企业级工作台、Landing（含移动端走查修复）、队列/策略页
- `docs/使用手册.md`、`docs/SECURITY-FIXES-20261030.md`、`docs/cp7/cp8/cp9/cp10-*.md`

---

## 5. 验证结果（实测）

| 项 | 结果 |
|---|---|
| ai-platform | **939 passed** |
| engine | **188 passed** |
| backend | **83 passed** |
| 前端 vitest | **15 passed** |
| 浏览器 e2e | 6 步全 ok，无控制台异常 |
| cp2~cp8 verify | ALL GREEN |
| cp7_live_lab | 9/9 ALL GREEN |
| preflight | 28 项 ALL GREEN |
| 备份恢复演练 | 32 表、user/finding/task 行数一致、中文正常 |

---

## 6. 常用命令

```powershell
# 重建 backend / frontend
cd D:\projects\sentinel-docker
docker compose build backend frontend
docker compose up -d --no-deps --force-recreate backend frontend

# 重建 engine（增量，离线）
cd D:\projects\sentinel\engine
docker build -f Dockerfile.cp7 -t sentinel-x/engine:4.0 .
cd D:\projects\sentinel-docker
docker compose -f docker-compose.yml -f docker-compose.engine-tools.yml up -d --no-deps engine engine-tools

# admin 重置
cd D:\projects\sentinel-docker; .\reset-admin-password.ps1

# 字符集修复
.\fix-charset.ps1 -DryRun; .\fix-charset.ps1

# 备份
docker exec sentinel-mysql sh -c 'mysqldump -uroot -p"$MYSQL_ROOT_PASSWORD" --single-transaction --routines --triggers --default-character-set=utf8mb4 sentinel_x' > backup.sql

# 回滚
bash rollback.sh
```

---

## 7. 已知问题 / 新窗口必看

1. **ai 容器无 volume**：每次 `--force-recreate` 会丢容器内代码。同步方式：
   `robocopy ai-platform\app _stage /E /XD __pycache__` → `docker cp` → `chown` → `docker restart`。
   当前已同步（宿主 150 / 容器 150 个 py），`/app/data/cve.db` 797MB 也在容器内。
2. **pytest 不在 ai 镜像里**：当前容器是从宿主 Python310 拷进 `~/.local` 的（pytest 9.1.1 + pygments + dist-info）。
   若重建 ai 容器，需重新拷一次，否则测试报 `No module named pytest`。
3. **Docker Hub 直连 000**：daemon 未走代理；用 `docker.m.daocloud.io` 等镜像源，或给 Docker Desktop 配 `127.0.0.1:7897`。
4. **PowerShell 脚本必须 UTF-8 with BOM**，否则中文引号解析失败。
5. **FastAPI 路由顺序**：`/pentest/{task_id}` 会吞掉 `/pentest/strategy` 之类静态路由，静态路由必须声明在前。
6. **AI 内网鉴权**：compose `AI_REQUIRE_INTERNAL_TOKEN=1`；测试 `conftest.py` 置 0；backend `AiServiceClient`/`AgentProxyService` 必须带 `X-Internal-Token`（GET 也要带）。
7. **数据库乱码根因**：`MYSQL_DATABASE` 预建库用 0900 collation；已用 `ALTER DATABASE` + 显式 COLLATE 修复。
8. **ai 镜像 4 天前**：Playwright 内置可用；重建需联网。
9. **kind lab**：`sx-lab-control-plane` 仍在跑；`sx-registry` 已停止；清理 `kind delete cluster --name sx-lab` + `docker rm -f sx-registry`。
10. **报告**：`scan_report` 只有 1 条；Finding 的 `fix_suggestion` 多为空，修复建议章节会显示「暂无」。
11. **e2e Origin**：CORS 只放行 `https://localhost`，容器内用 host-resolver 规则。
12. **CP-10 授权凭证**：只提示不拦截（平台无核验手段），缺失时 backend/ai 打 WARN，任务照常启动。

---

## 8. 后续任务

### CP-10 收口（需授权靶机）

1. 真实 Web：IDOR/JWT/OAuth/GraphQL/上传/LFI/反序列化/业务状态；
2. 真实网络：RDP/SMB/WinRM/MSSQL；
3. 真实 K8s（非 kind）：API Server/RBAC/kubelet/etcd；
4. 性能基线：5/10/20 并发、≥2h continuous、大报告耗时；
5. 验收报告 + 证据链 + 回滚记录。

### CP-11 实战

按 `docs/cp10-readiness.md` Runbook：preflight → 资产登记 → 扫描 → 报告 → 复盘。

### 可继续打磨（无靶机）

- 剩余 P1/P2：Crawler 异步化、密码策略 min=6、登录失败提示、tool_server 绑 0.0.0.0（容器网络必需）、`.env` 明文备份、`deploy.sh source .env` 风险
- 报告模板/品牌继续统一；性能基准脚本化

---

## 9. Git 与提交

- sentinel：`0082cfb`（CLEAN，已推）——CP-9 报告/队列/策略、CP-10 preflight/备份/授权提示
- sentinel-docker：`774e058`（CLEAN，已推）——内部 token/CSP/fix.sql/部署文档
- 近期关键提交：`876c646`（CP-9 报告）、`a257a87`（CP-10 准备）、`0082cfb`（授权改提示）

---

## 10. 关键决策

- 确定性优先：authz/web/business/CVE 先规则，LLM 兜底
- 需要靶机的项统一「待授权」，不伪造
- 破坏性动作只做可行性判定
- 报告只排序 confirmed，不升级判定
- 授权凭证：只提示、不拦截（无核验手段）
- 内网鉴权：默认开启（compose），测试关闭（conftest）

---

## 11. 新增文件地图

| 区域 | 文件 |
|---|---|
| ai CVE | `app/cve/{cpe,feed,store,matcher,experience}.py`、`app/agents/cve_enrich.py` |
| ai MCP | `app/mcp/{client,policy}.py` |
| ai 安全 | `app/agents/ai_security/*`、`app/internal_auth.py`、`app/agents/strategy.py` |
| ai 路由 | `app/routers/{cve,ai_security}.py`、`agent.py`（strategy/plan） |
| engine | `core/protocols/k8s.py`、`core/vuln_engine/{trivy_scanner,kube_bench}.py`、`Dockerfile.cp7` |
| backend | `QueueStatsService`、`MonitorController`（/queue）、`AgentProxyService.getStrategy`、`ScanReportServiceImpl`（报告章节） |
| 前端 | `DashboardView`/`Layout`/`Landing`、`QueueMonitor.vue`、`ExpertStrategy.vue`、`StatCard/SeverityDonut/TrendChart` |
| 脚本 | `cp7_verify/cp7_live_lab/cp7_smoke`、`cp8_verify/cp8_smoke`、`preflight.ps1` |
| 文档 | `docs/cp7/8/9/10-*.md`、`docs/SECURITY-FIXES-20261030.md`、`docs/使用手册.md`、`docs/DEPLOYMENT.md` |
