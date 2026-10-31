# P1–P7 全量审计 / 扫描 / 下载记录（2026-10-31）

> 触发：用户开梯子，要求“P1–P7 需要的全都下载 + 全量代码审计/扫描/测试/升级整理，修补所有欠账”。
> 本文只记录**已执行并验证**的内容；未完成项在“残余风险/未闭环”明确列出，不做完成性宣称。

## 1. 下载补齐（对照既有 `artifacts/` 清单）

新增（`artifacts/bin`，均来自官方 GitHub Release / dl.k8s.io / Azure Release）：

| 文件 | 大小 | 版本/来源 |
|---|---|---|
| `kubectl-latest` | 59.0 MB | v1.37.2（stable.txt） |
| `trivy.tar.gz` | 50.2 MB | v0.76.1 |
| `syft.tar.gz` | 29.8 MB | v1.55.0 |
| `kube-bench.tar.gz` | 16.1 MB | v0.16.0 |
| `nuclei.zip` | 44.0 MB | v3.11.1 |
| `subfinder.zip` | 9.8 MB | v2.17.0 |
| `httpx.zip` | 18.3 MB | v1.12.0 |
| `naabu.zip` | 11.1 MB | v2.7.0 |
| `katana.zip` | 30.4 MB | v1.8.0 |
| `azure-cli.tar.gz` | 39.9 MB | 2.91.0 |
| `tools/SysinternalsSuite.zip` | 357 MB | 官方 Sysinternals |
| `docker/neo4j_4.4.tar` | 317.7 MB | BloodHound 图库依赖 |
| `docker/postgres_13.tar` | 154.0 MB | BloodHound 元数据库依赖 |
| `wheels/slither_analyzer-0.11.6` | — | Web3 静态分析 |

下载失败/未闭环：
- `cosign`：v3.1.4 Windows amd64，191,066,624 bytes；GitHub API asset 302 → release-assets 下载成功；SHA256 `CBE953787074611F1334CBF37DC1CF953995BB8C45398EB4FC7BB781D29C1F2A`；`cosign version` 可运行。
- `trivy` 漏洞库：`aquasec/trivy-db:2` 从 Docker Hub 拉取成功，DB 已解压到 `artifacts/trivy-cache/db/`；backend rootfs（去 jar）扫描：Ubuntu 22.04 143 包，patch 前 1 HIGH（libbrotli1 CVE-2026-111497）；用本地 `libbrotli1 1.2.0-4+b2` 补丁并重启后复扫 **0 HIGH / 27 MEDIUM / 16 LOW**，报告 `artifacts/audit/trivy-backend-os-patched.json`。Java DB 仍不可用，jar 依赖未由 trivy 覆盖。
- `kubectl` 1.28.2 旧包保留；最新 1.37.2 已单独下载。

## 2. 扫描结果（工具/证据）

| 扫描 | 结果 | 证据 |
|---|---|---|
| AI 单测 | **1425 passed** | `pytest tests -q` |
| backend 单测 | **152 passed** | `mvn -q test` |
| frontend 单测/构建 | **18 passed / build OK** | `npm test`、`npm run build` |
| preflight | **ALL GREEN（33/33）** | `scripts/preflight.ps1` |
| gitleaks | 全仓 `--no-git` 扫描 4.04 GB，**no leaks**（测试夹具允许） | `artifacts/audit/gitleaks-final2.json` |
| bandit | **0 HIGH**，11 MEDIUM（B108 `/tmp` 只读 lab 根 + B608 nosec SQL 占位符） | `artifacts/audit/bandit-final2.json` |
| pip-audit | requirements 解析依赖 **无已知漏洞**（kaptcha 移除/ldap3 新增后复跑） | `artifacts/audit/pip-audit-20261031.json` |
| OSV AI | requirements 修复后仅剩 `httpx2/httpcore2`（OpenAI 传递依赖，当前无修复版本） | `artifacts/audit/osv-ai-final.json` |
| OSV backend | 初扫 100+ 组；升级 Spring Boot/Netty/Jackson/Tomcat/Log4j/Rabbit/jsoup、移除 kaptcha 后剩 **2 条**：spring-webmvc 6.2.19（需 Spring 7） | `artifacts/audit/osv-backend-captcha.json` |
| npm audit | 初扫 12（5 high）；`audit fix` + happy-dom 21/test-utils 2.4.11 后 **0 high / 4 moderate（dev 传递依赖）** | `artifacts/audit/npm-audit-final.json` |

## 3. 已修代码/配置

### P1 审批真正落库（关键缺口）
- 旧：`ApprovalPolicy` 只返回合成 `task:tool` id，不创建后端审批；批准后无法恢复。
- 新：`ApprovalPolicy` 在 `task_id` 为数字且有 user 时调用 `create_approval`，payload 带 args + `planHash`；失败仍挂起（不执行）。
- 后端 `ApprovalServiceImpl.create` 对同 task/action 且未过期的 pending 去重。
- 生产 compose 打开 `KERNEL_SCOPE_ENABLED=1`、`KERNEL_APPROVAL_ENABLED=1`、`KERNEL_BUDGET_ENABLED=1`（此前生产默认全关）。
- `BudgetPolicy` 增加按 `task_id` 共享的 ContextVar 计数：同一任务多次 `execute_tool` 累计，不再每次调用重置；无 task_id 的嵌入式调用保留原局部语义。
- 端到端验证：容器内 `execute_tool('execute_code',... task_id=999)` 返回 `pending_approval=4`，MySQL `approval_request` 出现 pending 行；已清理测试行。

### P1 Plan 冻结接入
- mission 输出 `plan_hash/plan_version`；orchestrator 用 ContextVar 注入内核，审批 payload 携带 `planHash`，任务结束 reset。

### 安全修复
- 验证码：彻底移除 kaptcha 2.3.2（CVE-2018-18531），改为 `CaptchaGenerator`：SecureRandom + Java2D 自绘 120x40 PNG；`/api/captcha` 实测返回 PNG base64。
- MD5/SHA1 非安全用途显式 `usedforsecurity=False`（embeddings、sandbox 目录 hash）。
- SQL f-string 处标注 `nosec B608` 并说明仅拼接 `?` 占位符。
- 依赖升级：Spring Boot 3.5.5→3.5.16；Tomcat 10.1.61；Jackson 2.21.8；Log4j 2.26.1；Rabbit 5.37.0；Netty 4.1.139；jsoup 1.23.2。
- Python 下限：pyjwt>=2.15.1、pillow>=13.0.0、certifi>=2026.10.23、httpx>=0.28.1。
- 前端 dev：happy-dom 21.0.4、@vue/test-utils 2.4.11；audit 0 high。

### 测试隔离
- 生产 compose 打开内核旗标后，单测容器继承 `KERNEL_APPROVAL_ENABLED=1` 导致沙箱用例被审批拦截；`tests/conftest.py` 显式关闭 scope/approval/budget，策略用例自行 monkeypatch。

### P5 Web3/ICS/AD/Endpoint 域工具
- `web3_tools.py`：`solidity_scan`（tx.origin 授权、delegatecall、selfdestruct、unchecked、timestamp 随机、低级 call）、`web3_rpc`（只读 JSON-RPC）。
- `ics_tools.py`：`modbus_read`（功能码 3/4 只读、单请求、超时/egress）、`modbus_parse`（异常/寄存器解析）。
- `ad_endpoint_tools.py`：`ldap_filter_check`（注入检测 + RFC4515 转义）、`adcs_web_check`（/certsrv 暴露）、`ldap_search`（只读绑定+查询）、`windows_persistence_scan`、`linux_persistence_scan`、`endpoint_file_scan`（本地文件只读扫描）。
- `privacy_tools.py`：`privacy_text_scan` / `privacy_file_scan`（PII/密钥扫描，证据脱敏）。
- 工具总数 81；AI **1418 passed**；新增 25 个测试。
- **P5 早期离线 lab 报告**：ad/endpoint/web3/ics 的 5 条离线报告保留；后续已有真实本地 lab 覆盖 AD/Endpoint/Web3/ICS。
- **P5 Web 真实靶场**：`sx-lab-web` 的 30 条行为断言 **30/30 PASS**（IDOR/JWT/竞态/上传/LFI/SSRF/反序列化/负向对照）；报告 `2026-10-31-P5-web.json` + `-verify.txt`。
- **P5 Cloud/Network 本机真实服务 lab**：本地 HTTP(S3/K8s/Registry) + TCP/DNS，Cloud 5/5、Network 5/5；报告 `2026-10-31-P5-cloud.json`、`P5-network.json`。
- **P5 Web3 真实链 lab**：本地 anvil（Foundry）+ `web3_rpc` 只读 JSON-RPC，chainId/blockNumber/balance/getCode/写方法拒绝 **5/5**；报告 `2026-10-31-P5-web3-real.json`。
- **P5 ICS 真实 Modbus/TCP lab**：本地 Modbus 模拟器 + `modbus_read` 真 socket，读保持/输入寄存器、异常、拒绝写功能码、关闭端口 **5/5**；报告 `2026-10-31-P5-ics-real.json`。
- **P5 AD 真实 LDAP lab**：本地 OpenLDAP 容器 + `ldap_search` 真绑定/查询，管理员绑定、organization/dcObject 过滤、错误口令、不存在 cn **5/5**；报告 `2026-10-31-P5-ad-real.json`。
- **P5 Endpoint 真实文件 lab**：实际落盘 cron/systemd/authorized_keys/rc.local/clean 文件 + `endpoint_file_scan` 只读扫描 **5/5**；报告 `2026-10-31-P5-endpoint-real.json`。
- **P5/P7 CTF 真实本地平台 lab**：本地 HTTP 平台（login/list/attachment/submit）+ 内核 `ctf_*` 工具 + `CTFWorkflow`，登录、选题、附件、提交 flag、错误口令 **5/5**；报告 `2026-10-31-P5-ctf-real.json`。
- **P7 CLI/API 入口**：CLI `python -m app.ctf.cli ... --flag ...`；HTTP `POST /api/v1/ctf/run`（Pydantic 校验 + egress 检查，内网鉴权开启时受 token 保护）。本地真实平台测试 `status=submitted`。
- **P7 solve 超时**：`CTFWorkflow(solve_timeout_s=...)` 对 `solve_fn` 加 `asyncio.wait_for`，超时返回 `solve_timeout`，CLI `--solve-timeout` / API `solveTimeoutS` 可配；新增测试。
- **P7 附件上限**：`CTFWorkflow(max_attachments=20)` 限制每次选题下载数，避免恶意/异常挑战返回无限附件；新增测试。
- **P7 solve 结果契约**：`solve_fn` 可返回 `str` 或 `{"flag":..., "confidence":...}`；字典结果的非 flag 字段进 `solve_meta`，便于 agent 记录置信度/说明。
- **P5 API 真实靶场 lab**：`sx-lab-web` + 内核 `http_request`，healthz、alice 登录、IDOR 读 bob、普通用户拒 admin、错误口令 **5/5**；报告 `2026-10-31-P5-api-real.json`。
- **P5 Container 真实服务 lab**：本地 S3/K8s/Registry HTTP 服务 + 工具请求 **5/5**；报告 `2026-10-31-P5-container-real.json`。
- **P5 Ops 真实文件 lab**：实际 IaC 文件 public ACL/open ingress/wildcard principal/unencrypted/clean + `scan_iac` **5/5**；报告 `2026-10-31-P5-ops-real.json`。
- **P5 Privacy 真实文件 lab**：实际 PII/密钥文件 email/AWS key/JWT/phone/clean + `privacy_file_scan` **5/5**；报告 `2026-10-31-P5-privacy-real.json`。
- **P5 Social 真实 HTTP lab**：本地情报页 + `http_request`/`ioc_extract`/`extract_urls` **5/5**；报告 `2026-10-31-P5-social-real.json`。
- **P5 Binary 真实文件 lab**：实际 ELF `/bin/ls` + file_type/hash/strings/elf_info **5/5**；报告 `2026-10-31-P5-binary-real.json`。
- **P5 Forensics 真实文件 lab**：实际 zip/pcap/log 文件 + zip_list/pcap_summary/log_timeline/ioc **5/5**；报告 `2026-10-31-P5-forensics-real.json`。
- **P5 Crypto 真实计算 lab**：Caesar/XOR/JWT/hash/base64 **5/5**；报告 `2026-10-31-P5-crypto-real.json`。
- **P5 结论**：16 个域包均 ≥5 条检查，且均有真实本地靶场/服务/文件/计算 lab（Binary/Crypto/Forensics 为本地文件/计算，不是远程靶机）。

### 全量测试稳定性
- 修复 `McpClient._write` 未捕获 `BrokenPipeError` 导致全量 suite 偶发失败；单独/全量均通过（14/1402）。

### P1 审批续跑 / 只读补充（同日复审）
- 旧：`ExploitAgent._resume_after_approval` 审批通过后直接重试，未把 approved/once 注入上下文 → `ApprovalPolicy` 会再次挂起，自动续跑实际不可用。
- 新：审批通过后临时 `set_approved_actions({tool})`；非 task scope 同时 `set_once_approvals({tool: approval_id})`；重试后 reset。新增测试验证上下文注入与清理。
- 旧：`ReadOnlyPolicy` 只看 `spec.side_effects`，而 `http_request`/`sandbox_http` 统一标 `read`，ROE 只读仍可 POST/PUT/PATCH；`raw_http` 也可绕。
- 新：只读时按实际 `method` 拦非 GET/HEAD/OPTIONS/TRACE；`raw_http` 整类拒绝。新增 2 个测试。
- 验证码：`CaptchaGenerator` 单测覆盖 4 位字符与 120x40 PNG；`/api/captcha` 实测返回 PNG base64。
- 审批 UI：`ApprovalCenter` 增加“只批这次 / 本任务同类都批”作用域选择，`/approvals/{id}/decide` 透传 `scope`。
- B09b：`BLOCKED_PATH_HINTS` 裸 `solution` 误伤 NVD JSON；改为 `/solution`、`solution/` 后 10/10（报告 `2026-10-31-B09b-final.json`），B09 合计 20/20。

## 4. 残余风险 / 未闭环

1. **spring-webmvc 6.2.19 两条 9.8**：修复版本 7.0.9，需 Spring Boot 4/Spring 7 大版本迁移；当前 Boot 3.5 线无法消除。缓解：项目未使用 `XsltView`；SSE 由 `HttpServletResponse` 手写，不走 Spring `SseEmitter`。
2. **httpx2/httpcore2**：OpenAI 3.42 传递依赖，PyPI 最新 2.16.0 仍未修复；无上游修复版本。
3. **trivy Java DB 不可用**：jar 依赖未由 trivy 覆盖，继续由 OSV/pip-audit 覆盖；OS 层 HIGH 已用 libbrotli1 1.2.0 本地补丁清零。
4. **P5 真实 lab 覆盖**：16 个域均已有真实本地靶场/服务/文件/计算 lab；但 AD/ICS/Web3 等是本地自建靶场，不是客户生产环境。
5. **P7 自动编排**：`CTFWorkflow` 已在本地真实 HTTP 平台跑通登录/选题/附件/提交；CLI 与 `POST /api/v1/ctf/run` 已接入，但 `solve_fn` 仍由调用方注入（CLI/API 用 `flag` 演示）。
6. **frontend 源码镜像**：`Dockerfile` 在 node:20/22 alpine 上 `npm install` 后仍缺 `vue-tsc`；已用 `Dockerfile.runtime` + dist 构建并重建容器，HTTPS 200、审批作用域 UI 已验证。源码构建需单独修 npm devDependencies 安装。

## 5. 复现命令

```powershell
# tests
docker exec -w /app -e PYTHONPATH=/app sentinel-ai python -m pytest tests -q
cd backend; mvn -q test
cd frontend; npm test; npm run build
powershell -File scripts/preflight.ps1

# scans
docker run --rm -v "D:\projects\sentinel:/repo" debian:bookworm-slim sh -c "chmod +x /repo/artifacts/bin/linux/gitleaks && /repo/artifacts/bin/linux/gitleaks detect --source /repo/ai-platform --no-git --config /repo/.gitleaks.toml"
docker run --rm -v "D:\projects\sentinel:/repo" python:3.11-slim sh -c "pip install -q --no-index --find-links /repo/artifacts/wheels bandit && bandit -q -r /repo/ai-platform/app -f json"
docker run --rm -v "D:\projects\sentinel:/repo" debian:bookworm-slim sh -c "chmod +x /repo/artifacts/tools/osv-scanner/osv-scanner_linux_amd64 && /repo/artifacts/tools/osv-scanner/osv-scanner_linux_amd64 scan --lockfile /repo/backend/pom.xml"
```
