# AIAS 7.0 P1–P7 最终状态清单（2026-10-31）

> 用途：把本轮全量审计/升级/测试的结果收敛成一份可核验清单。
> 原则：不删减能力、不放宽断言；P8 不做；未闭环项单独列出。

## 1. 测试与部署

| 项 | 结果 | 证据 |
|---|---|---|
| AI 单测 | **1431 passed** | `docker exec -w /app aias-ai python -m pytest tests -q` |
| backend 单测 | **152 passed** | `cd backend && mvn -q clean test`（Boot 4 / Spring 7） |
| frontend 测试/构建 | **18 passed / build OK** | `cd frontend && npm test && npm run build` |
| preflight | **ALL GREEN** | `scripts/preflight.ps1` |
| 容器 | aias-* healthy | `docker ps` |
| 工具数 | **81** | `app.agent.executor.TOOL_NAMES` |

## 2. 安全扫描

| 扫描 | 结果 | 报告 |
|---|---|---|
| gitleaks | 全仓 4.04 GB，**no leaks** | `artifacts/audit/gitleaks-final2.json` |
| bandit | **0 HIGH**，11 MEDIUM（B108 `/tmp` 只读根、B608 nosec） | `artifacts/audit/bandit-final2.json` |
| pip-audit | requirements **0 漏洞** | `artifacts/audit/pip-audit-20261031.json` |
| OSV backend | Spring Boot 4.1.2 / Spring 7.0.9 迁移后 **spring-webmvc 0 条** | 迁移扫描 |
| trivy OS | libbrotli1 补丁后 **0 HIGH / 27 MEDIUM / 16 LOW** | `artifacts/audit/trivy-backend-os-patched.json` |
| trivy jar | Spring 7 jar **0 CRITICAL / 1 MEDIUM**（OGNL 3.4.4 误报，jar 内为 3.4.13） | `artifacts/audit/trivy-backend-spring7-final.json` |
| npm audit | **0 high / 4 moderate（dev）** | 前端 |

## 3. 下载资产

- kubectl v1.37.2、kube-bench、trivy 0.76.1、syft
- nuclei / subfinder / httpx / naabu / katana
- azure-cli、neo4j 4.4、postgres 13/18、Sysinternals、slither
- **cosign v3.1.4**（191,066,624 bytes，SHA256 `CBE953787074611F1334CBF37DC1CF953995BB8C45398EB4FC7BB781D29C1F2A`）
- trivy DB：`aquasec/trivy-db:2`，缓存在 `artifacts/trivy-cache/db/`

清单：`docs/audit/download-additions-20261031.md`；完整性核验：`docs/audit/asset-integrity-20261031.md`（主清单 1145 条，0 缺失/0 大小不一致）。

## 4. P1–P7 关键修复

### P1 内核
- 审批真正落 backend `approval_request`；once/task scope；自动续跑注入 approved/once。
- 只读 ROE 按 HTTP method 拦写请求；`raw_http` 整类拒绝。
- `BudgetPolicy` 按 `task_id` 共享 ContextVar 计数。
- 生产 compose 默认打开 scope/approval/budget/egress。
- kaptcha 2.3.2 移除，改 `CaptchaGenerator`（SecureRandom + Java2D）。

### P2/P3
- 无题解护栏修复：裸 `solution` 不再误伤 NVD JSON；B09b 10/10。
- 循环/预算/经验复用已有测试覆盖。

### P4
- sandbox runner / 只读 ROE / egress 策略测试通过。

### P5
- **16/16 域 ≥5 条 lab**：
  - 真实本地靶场/服务：Web、Cloud、Network、ICS、Web3、AD、Endpoint、CTF、API、Container、Ops、Privacy、Social
  - 本地文件/计算：Binary、Forensics、Crypto
- 工具 81；报告 `docs/p0/benchmarks/runs/2026-10-31-P5-*.json`。

### P6
- B10 12/12；B09a 10/10 + B09b 10/10 = 20/20；假 CVE 5/5 拒绝。

### P7
- `CTFWorkflow`：登录→选题→附件→solve→提交；solve 超时、附件上限、字符串/字典结果契约。
- CLI：`python -m app.ctf.cli`（`--auto` 使用 AgentSolver）。
- HTTP：`POST /api/v1/ctf/run`（Pydantic + egress + 内网 token，`auto` 可选）。
- 本地真实平台 `status=submitted`。
- `AgentSolver` 云端 LLM 实测：合成题目返回 `flag{4}`，confidence=0.99。
- DASCTF 真实题 `[0CTF 2016]piapiapia` 已解出并提交：`is_correct=true / is_solved=true`，靶机已删除；接口适配器见 `app/ctf/dasctf.py`。
- 线上题需要用户登录 token；记录在 `docs/audit/DASCTF-RUN.md`（token 未入库）。

## 5. 未闭环 / 边界

1. **Spring 7 已完成**：Boot 4.1.2 / Spring 7.0.9；trivy jar 0 CRITICAL，OGNL 仅版本识别误报。
2. **OpenAI SDK 已移除**：业务 Provider 用 httpx 直连兼容协议，无 `openai` import；`requirements.txt` 删除 `openai`，当前 AI 容器已 uninstall openai/httpx2/httpcore2；重建镜像后依赖树不再包含。
3. **trivy Java DB**：已下载；jar 由 trivy 覆盖，OSV/pip-audit 仍保留。
4. **libbrotli 官方包**：已下载 Ubuntu `libbrotli1_1.0.9-2ubuntu0.1_amd64.deb`，重建 backend 镜像并确认 `dpkg -s` 版本为 `1.0.9-2ubuntu0.1`；不再使用 Kali 本地包。
5. **P7 solver**：`AgentSolver` 已实现；DASCTF `piapiapia` 已真实解出并提交，另有多题未跑；BUUCTF 是独立平台，需要单独 token/API。
6. **frontend 源码镜像**：按用户决策，部署用 host `npm ci && npm run build` + runtime 镜像；源码 Dockerfile 已在 CI 待验证。
7. **P5 边界**：16 域是本地自建靶场/样本，不是客户生产环境；真实客户环境需授权后接入。
8. **cosign/trivy 二进制在 `artifacts/`**（git-ignored），发布时需按文档重新下载。
9. **一键部署**：`scripts/bootstrap.ps1` 已验证幂等；全新 volume 的 `init.sql` 已用临时 MySQL 验证 38 表 + admin；完整全新栈验收建议在独立主机再跑一次。

## 6. 复现

```powershell
cd D:\projects\sentinel
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\preflight.ps1
docker exec -w /app aias-ai python -m pytest tests -q
cd backend; mvn -q clean test
cd ../frontend; npm test; npm run build
```
