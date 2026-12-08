# 下载补齐记录（2026-10-31，VPN）

> 对照 `artifacts/` 既有 1145 文件 / 约 4.7 GB 清单；本轮补齐 P1–P7 离线/域包/容器依赖。
> 二进制均放在 `artifacts/bin`、`artifacts/tools`、`artifacts/docker`、`artifacts/wheels`。

## 新增成功

| 文件 | 大小 | 版本/来源 |
|---|---|---|
| `artifacts/bin/kubectl-latest` | 59.0 MB | v1.37.2，dl.k8s.io |
| `artifacts/bin/trivy.tar.gz` | 50.2 MB | v0.76.1 |
| `artifacts/bin/syft.tar.gz` | 29.8 MB | v1.55.0 |
| `artifacts/bin/kube-bench.tar.gz` | 16.1 MB | v0.16.0 |
| `artifacts/bin/nuclei.zip` | 44.0 MB | v3.11.1 |
| `artifacts/bin/subfinder.zip` | 9.8 MB | v2.17.0 |
| `artifacts/bin/httpx.zip` | 18.3 MB | v1.12.0 |
| `artifacts/bin/naabu.zip` | 11.1 MB | v2.7.0 |
| `artifacts/bin/katana.zip` | 30.4 MB | v1.8.0 |
| `artifacts/bin/azure-cli.tar.gz` | 39.9 MB | 2.91.0 |
| `artifacts/tools/SysinternalsSuite.zip` | 357 MB | 官方 |
| `artifacts/docker/neo4j_4.4.tar` | 317.7 MB | neo4j:4.4 |
| `artifacts/docker/postgres_13.tar` | 154.0 MB | postgres:13 |
| `artifacts/wheels/slither_analyzer-0.11.6-py3-none-any.whl` | 1.3 MB | Web3 静态分析 |

`artifacts/bin/linux/` 下为解包后的可执行文件（trivy/syft/kube-bench/nuclei/subfinder/httpx/naabu/katana/gitleaks），供容器内扫描使用。

## 失败/未闭环

- `cosign`：v3.1.4 Windows amd64，191,066,624 bytes；GitHub API asset 302 下载成功；SHA256 `CBE953787074611F1334CBF37DC1CF953995BB8C45398EB4FC7BB781D29C1F2A`。
- `trivy` 漏洞库：`mirror.gcr.io` 超时、`ghcr.io` token 拒绝、ECR 仓库不存在；改用 OSV-Scanner + pip-audit。
- `kubectl` 1.28.2 旧包保留；最新 1.37.2 已单独下载。
- BloodHound 服务端镜像 `artifacts/docker/bloodhound.tar` 仍为旧包；Neo4j/Postgres 已补齐。

## 校验

```powershell
Get-ChildItem artifacts/bin -File | Select-Object Name,Length
docker run --rm -v "D:\projects\sentinel:/repo" debian:bookworm-slim /repo/artifacts/bin/kubectl-latest version --client
```
