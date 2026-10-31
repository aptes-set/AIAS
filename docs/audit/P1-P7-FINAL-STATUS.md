# Sentinel-X P1–P7 最终状态清单（2026-10-31）

> 用途：把本轮全量审计/升级/测试的结果收敛成一份可核验清单。
> 原则：不删减能力、不放宽断言；P8 不做；未闭环项单独列出。

## 1. 测试与部署

| 项 | 结果 | 证据 |
|---|---|---|
| AI 单测 | **1425 passed** | `docker exec -w /app sentinel-ai python -m pytest tests -q` |
| backend 单测 | **152 passed** | `cd backend && mvn -q test` |
| frontend 测试/构建 | **18 passed / build OK** | `cd frontend && npm test && npm run build` |
| preflight | **ALL GREEN** | `scripts/preflight.ps1` |
| 容器 | backend/ai/frontend 等 healthy | `docker ps` |
| 工具数 | **81** | `app.agent.executor.TOOL_NAMES` |

## 2. 安全扫描

| 扫描 | 结果 | 报告 |
|---|---|---|
| gitleaks | 全仓 4.04 GB，**no leaks** | `artifacts/audit/gitleaks-final2.json` |
| bandit | **0 HIGH**，11 MEDIUM（B108 `/tmp` 只读根、B608 nosec） | `artifacts/audit/bandit-final2.json` |
| pip-audit | requirements **0 漏洞** | `artifacts/audit/pip-audit-20261031.json` |
| OSV backend | **2 条** spring-webmvc 6.2.19（需 Spring 7） | `artifacts/audit/osv-backend-captcha.json` |
| trivy OS | libbrotli1 补丁后 **0 HIGH / 27 MEDIUM / 16 LOW** | `artifacts/audit/trivy-backend-os-patched.json` |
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
- CLI：`python -m app.ctf.cli`。
- HTTP：`POST /api/v1/ctf/run`（Pydantic + egress + 内网 token）。
- 本地真实平台 `status=submitted`。

## 5. 未闭环 / 边界

1. **spring-webmvc 6.2.19 两条 9.8**：需 Spring 7/Boot 4 大版本迁移；VPN 已关，未做。
2. **httpx2/httpcore2**：OpenAI 传递依赖，无上游修复版本。
3. **trivy Java DB**：不可用，jar 依赖由 OSV/pip-audit 覆盖；OS 层 0 HIGH。
4. **P7 solver**：`solve_fn` 仍由调用方注入（LLM/agent/人工）；已有超时/上限/结果契约。
5. **frontend 源码镜像**：`npm install` 在 node:20/22 alpine/slim 均缺 `vue-tsc` devDependencies；运行时镜像用 `Dockerfile.runtime` + dist。
6. **P5 边界**：16 域是本地自建靶场/样本，不是客户生产环境；真实客户环境需授权后接入。
7. **cosign/trivy 二进制在 `artifacts/`**（git-ignored），发布时需按文档重新下载。

## 6. 复现

```powershell
cd D:\projects\sentinel
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\preflight.ps1
docker exec -w /app sentinel-ai python -m pytest tests -q
cd backend; mvn -q test
cd ../frontend; npm test; npm run build
```
