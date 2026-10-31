# 资产完整性核验（2026-10-31）

> 核验对象：`artifacts/download-manifest-20261031.json` 中 1145 个条目 + 本轮 additions。
> 方法：逐条检查路径存在与 bytes 一致；Cosign 额外核 SHA256。

## 1. 主清单

| 项 | 结果 |
|---|---|
| 条目数 | **1145** |
| 缺失 | **0** |
| 大小不一致 | **0** |

覆盖 wheels、bin、docker、tools、src、apt、android 等分类。

## 2. 本轮 additions

- kubectl v1.37.2 / 59 MB
- trivy / syft / kube-bench
- nuclei / subfinder / httpx / naabu / katana
- azure-cli / Sysinternals / neo4j 4.4 / postgres 13 / slither
- **cosign v3.1.4**：191,066,624 bytes
  - SHA256 `CBE953787074611F1334CBF37DC1CF953995BB8C45398EB4FC7BB781D29C1F2A`
- **trivy DB**：`artifacts/trivy-cache/db/trivy.db` + `metadata.json`

清单文件：
- `artifacts/download-manifest-20261031.json`
- `artifacts/download-manifest-additions-20261031.json`

## 3. 二进制可执行性抽检

| 工具 | 验证 |
|---|---|
| cosign.exe | `cosign version` → v3.1.4 |
| trivy | 容器内 `trivy --version` → 0.76.1，可加载缓存 DB |
| gitleaks | 容器内扫描 4.04 GB，无 leak |
| kubectl-latest | 61,890,722 bytes，哈希在 additions 清单 |
| anvil/cast | Foundry 解压后可启动本地链 |

## 4. 未纳入

- `cosign`/`trivy DB` 是主清单生成后补的，记录在本文件与 additions 文档。
- `artifacts/` 为 git-ignored，发布/迁移需按清单重新下载。
