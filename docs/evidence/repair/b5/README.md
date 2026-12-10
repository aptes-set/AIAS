# B5 证据（N-14 由 lead；N-15 / N-18 / N-37 由本会话）

## N-37 engine 镜像瘦身 + 有无库判定（A5-5 / A5-6）

| 文件 | 内容 |
|---|---|
| `engine-build.log` | `docker build ... --build-arg WITH_TRIVY_DB=0` 全量日志；关键行 `[N-37] WITH_TRIVY_DB=0 -> skip trivy download` / `no trivy db baked` / `naming to docker.io/aias/engine:7.0-slim-b5` |
| `docker-images.txt` | `aias/engine:7.0-slim-b5 1.22GB` vs 基线 `aias/engine:7.0 3.35GB` |
| `image-scan-gate.log` | `scripts/e2e/verify_image_scan_gate.py` 输出：有库 `[PASS]`（count=1472 / CVE=1468 / exit 0），无库 `[DEGRADED]`（ok=false、degraded=true、error=tool_degraded、count=0） |
| `image-scan-gate-*.json` | 两条判定的汇总（含 engine 镜像名、被扫镜像、结果数组） |
| `image-scan-with-db-*.json` | 有库扫描原始结果（findings 已截断到 10 条，`findings_total=1472`） |
| `image-scan-degraded-*.json` | 无库扫描原始结果（`ok=false` / `error=tool_degraded` / `reason` 指向 db 缺失） |

判据实现位置：`engine/core/vuln_engine/trivy_scanner.py` 的 `_db_ready()` + `scan_image()`（库缺失 → `_degraded()`），
以及 `ai-platform/app/runtime/trivy_db.py::decorate`（双保险）。**没有放宽任何阈值**：
有库时仍然要 `exit_code==0 且 count>0 且有 CVE-`；无库时强制 `count=0`。

## N-18 BYOK 真栈用例（A5-4）

| 文件 | 内容 |
|---|---|
| `byok-n18-final.log` | 干净一次：`state=waiting_user`、`missing_events=1`、`env_restored=True`、`container_stable=True`、exit 0 |
| `byok-n18-20261211_070805.json` | 上面那次的结构化证据（含容器 Id/StartedAt 前后一致、env 指纹 `ee5c0cce…` 前后一致） |
| `byok-n18-run-all.log` | `--run-all`：本用例 + `python scripts/e2e/verify_byok.py --all` → `rc=0 SUMMARY cases=4 failed=0`（A5-4 的"还原后全量仍绿"） |
| `byok-n18-20261211_070518.json` | 一次 **DEGRADED** 现场：用例执行期间 `aias-ai` 被外部重启（`StartedAt=2026-12-10T23:04:59Z`，容器内 tick 被 SIGKILL，`exec_rc=137`），脚本按"容器被换掉"判 DEGRADED 而不是 FAIL |

用例脚本：`scripts/e2e/verify_byok_nokey.py`（宿主编排）+ `scripts/e2e/byok_nokey_in_container.py`（容器内那半段）。
还原机制：`docker exec -e KEY=` 只覆盖 exec 进程 env（容器主进程 env 从不动），前后 env 指纹 + 容器身份双层断言。

## N-15 OOB DNS 文档（A5-3）

`D:\projects\AIAS-docker\docs\DEPLOY.md` §1：DNAT 53→5353（iptables/nftables/云 NAT）与
`<token>.oob.<domain>` 解析到 5353（CoreDNS 片段）两条路 + 可复制
`dig @<host> -p 5353 test.oob.example`（Windows 等价 `Resolve-DnsName -Port 5353`）+ 故障表。
`DEPLOYMENT.md` §9 加交叉引用。

## 未在本会话执行（需 lead）

- `docker compose build engine`（正式标签 `aias/engine:7.0`，当前只有 `aias/engine:7.0-slim-b5` 是瘦版）
- `docker compose up -d engine engine-tools`（让主栈跑瘦镜像；会重启这两个容器）
- N-14 PDF 降级（lead 负责 backend）
