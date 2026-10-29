# CP-7 能力矩阵（CVE 数据源 / 指纹→CVE / 经验库 / 容器扫描 / K8s / MCP）

口径：以实际代码与实测为准；需要真实集群/真实镜像仓库的项标「待验证」，不伪造结论。
日期：2026-10-30

## 总览

| 子项 | 能力 | 实现位置 | 测试 | 状态 |
|---|---|---|---|---|
| 7.1 CVE 数据源 | NVD 2.0 feed 解析 + SQLite 离线缓存 + KEV/EPSS 回填 | `ai-platform/app/cve/{feed,store}.py`、`scripts/build_cve_cache.py` | `test_cve_store.py`(13) | ✅ 离线可用 |
| 7.2 指纹→CVE | CPE 2.3 解析、版本区间匹配、置信度、误报抑制、排序；**已接 Planner**（fingerprints → `cve` 块 + 分支 `cve_hints`） | `app/cve/{cpe,matcher}.py`、`app/agents/cve_enrich.py` | `test_cve_cpe.py`(20)、`test_cve_matcher.py`(15)、`test_cve_planner.py`(9) | ✅ 离线可用 |
| 7.3 经验库增强 | CWE→pattern、召回关键词、KEV/EPSS 排序权重 | `app/cve/experience.py` | `test_cve_experience.py`(10) | ✅ 离线可用 |
| 7.4 kube-bench/trivy | 二进制 + 离线 DB 进镜像；结果归一化；tool_server 路由；支持私有 registry（`insecure`） | `engine/core/vuln_engine/{trivy_scanner,kube_bench}.py`、`Dockerfile.cp7` | `test_trivy_scanner.py`(10)、`test_kube_bench.py`(7)、`test_cp7_tooling.py`(8) | ✅ 真实 lab 实跑 |
| 7.5 K8s 攻击面 | API Server / kubelet / etcd 只读探测 | `engine/core/protocols/k8s.py` | `test_k8s_probe.py`(10) | ✅ kind v1.30.0 真集群验证 |
| 7.6 MCP 接入 | stdio JSON-RPC 客户端 + 工具策略 | `app/mcp/{client,policy}.py` | `test_mcp_client.py`(14) | ✅ 离线可用（假 server） |

测试合计：ai-platform **90**（67 CVE + 14 MCP + 9 Planner 衔接）；engine **35**（CP-7 四文件）。

## 真实 Lab 验证（2026-10-30，kind）

| 项 | 结果 |
|---|---|
| 集群 | kind `sx-lab`，K8s **v1.30.0**，control-plane Ready |
| K8s 探针（匿名） | `/version` 200、`/api/v1/namespaces` **403** → `vulnerable=false`（正确） |
| K8s 探针（绑定 `system:anonymous` view 后） | namespaces **200**，`namespace_count=1` → `vulnerable=true`（真阳性） |
| 解绑后复测 | 403，回到 `vulnerable=false`（真阴性） |
| kube-bench（真实节点内） | 5 controls：**PASS 68 / FAIL 12 / WARN 53**，归一化 65 findings |
| 本地 registry | `registry:2` push `sx/frontend:cp7`，catalog 可读 |
| trivy 真实 registry 扫描 | 经 tool_server 路由，**77 findings（3 CRITICAL / 15 HIGH）**，exit 0 |

复现：`powershell -File scripts/cp7_live_lab.ps1`（可 `-SkipKind` 只跑 registry 部分）。

## 7.1 数据源与缓存

- 输入（离线，见 `D:\projects\sentinel-offline`）：
  - NVD CVE 2.0：27 个 feed（2002–2026 + recent + modified），248 MB gz / 4.94 GB JSON，逐文件 SHA-256 与官方 meta 一致。
  - CPE Dictionary 2.0：18 个 chunk，936 MB payload，1,864,760 条 CPE，SHA-256 与官方 meta 一致。
  - CISA KEV（2026.10.28，1762 条）、EPSS（2026-10-29）。
- 表：`cve` / `cpe_match` / `meta`；索引 `(vendor, product)`、`cve_id`。
- 构建：`py -3.10 scripts/build_cve_cache.py --nvd-dir ... --cpe-dir ... --kev ... --epss ...`
  - 实测：2021 单年 feed → 23,481 CVE / 191,387 cpeMatch / 6.9s。
- 降级：DB 缺失时 API 返回 `503 CVE_DB_MISSING`，`CveStore.available=False`，不伪造结果。

## 7.2 指纹→CVE

- CPE 2.3 解析（含 `cpe:/` 2.2 兼容、转义字段）。
- 版本比较：数字段数值比较、数字优先于字母、缺失段补 0（`1.0 == 1.0.0`、`2.4.9 < 2.4.49`、`1.0.0-beta < 1.0.0`）。
- 区间：`versionStartIncluding/Excluding`、`versionEndIncluding/Excluding`。
- 置信度：`exact`(1.0) > `range`(0.9) > `wildcard`(0.3)，默认 `min_confidence=0.5` 过滤通配误报。
- 排序分：`CVSS*10 + KEV*15 + EPSS*10 + conf*5`（仅用于召回排序，不代表真实可利用性）。
- 实测：`apache/http_server 2.4.49` → CVE-2021-41773 / 42013（exact，KEV，EPSS≈1.0），并正确带出区间命中的 44790/44224。

## 7.3 经验库增强

- `CWE-22/23 → path_traversal`、`CWE-89/564 → sqli`、`CWE-79 → xss`、`CWE-502 → deserialization`、`CWE-918 → ssrf`、`CWE-434 → upload`、`CWE-639 → idor`、`CWE-287/306 → auth_bypass` 等 30 条映射。
- `recall_terms`：CVE 号 + CWE + CWE 名称 + pattern，供 `attack_experience` 召回。
- `rank_boost`：KEV 权重 1.0 + EPSS + CVSS/10*0.5。

## 7.4 容器内扫描

- 镜像 `sentinel-x/engine:4.0` 现内置：`trivy 0.76.1`、`kube-bench 0.16.0`、`kubectl v1.37.2`、
  `/app/.trivy-cache`（trivy.db 1.5GB + java-db 1.5GB），`ENV TRIVY_CACHE_DIR=/app/.trivy-cache`。
- 实测：`trivy fs --skip-db-update --skip-java-db-update /app/core` exit 0；`kube-bench version` 0.16.0。
- 真实镜像扫描（无 registry）：`docker save sentinel-x/frontend:4.0` → `trivy image --input ...`，实测 77 个漏洞（3 CRITICAL / 15 HIGH），已纳入 `cp7_verify` 的 `G2_real_image_scan`。
- tool_server 新增 `POST /internal/tool/trivy`（image/fs/config）与 `POST /internal/tool/kube-bench`；
  两者都 fail-closed（无 `X-Internal-Token` → 401），工具缺失返回结构化错误而非异常。
- 归一化：vuln → `{id,severity,title,target,package,installed,fixed,url}`；misconfig 单独 type；
  kube-bench → FAIL=HIGH / WARN=MEDIUM，附 remediation。

## 7.5 K8s 攻击面（只读）

- `k8s.probe`：`/version`、`/api/v1/namespaces`（匿名读=漏洞）、`/healthz`；附加 kubelet `10250/pods`、etcd `2379/health`。
- 6443 不通时回退 8080（kubectl proxy）一次。
- 不做任何写操作；不执行 `psexec` 类动作。
- 已用 kind 验证匿名/RBAC 行为；kubelet 认证模式与 etcd 客户端证书仍属「需真实生产集群」的项。

## 7.6 MCP

- 自研 stdio JSON-RPC 客户端：`initialize` / `tools/list` / `tools/call`，逐行 JSON、id 匹配、超时、忽略非 JSON 噪声。
- 策略 `ToolPolicy`：白名单（空=全拒，fail-closed）、危险名（shell/exec/eval/write/delete…）拒绝、参数大小上限。
- 不引入官方 SDK 依赖；`wheels/mcp_py311` 已备份，后续需要完整 SDK 能力时可离线安装。

## 风险与边界

1. 版本比较是通用确定性实现，不覆盖 vendor 特定语义（Debian epoch、RedHat release 后缀）。
2. KEV/EPSS 是"利用可能性"信号，不是目标可利用性证明。
3. 无真实集群/镜像仓库：7.4 的镜像扫描与 7.5 的集群探测只证明"协议与工具链正确"。
4. CPE 字典只用于名称归一与统计；CVE↔CPE 关联仍以 NVD `cpeMatch` 为准（避免字典与 CVE 数据版本错位）。
