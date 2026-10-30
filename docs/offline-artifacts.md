# 离线资产（P5 前置 / P4 补测）

> 目的：本机到 GitHub / Docker Hub / PyPI 的直连时好时坏（实测 `github.com` 会 TLS EOF，
> 开梯子后又正常）。所以把"要什么、从哪拿、怎么校验"固定成脚本，**一次抓全、离线复用**。
>
> 目录：`D:\projects\sentinel\artifacts`（已在 `.gitignore`，**不入库**）
> 清单：`artifacts/MANIFEST.json`（每个文件的 url / bytes / sha256 / verified）

## 1. 怎么刷新 / 校验

```powershell
# 开梯子后一次性抓（幂等：已存在且非空的文件会跳过）
docker run --rm --user 0:0 -v D:\projects\sentinel\artifacts:/artifacts `
  -v D:\projects\sentinel\scripts:/scripts:ro sentinel-x/ai-platform:4.0 `
  python /scripts/fetch_artifacts.py --root /artifacts

# 补抓分组（ghidra/tools/wheels/wordlists/extra/wheels-extra/jdk）
... --groups extra,wheels-extra

# 校验 + 补全 MANIFEST（zip 逐成员 CRC、tar 逐成员遍历）
docker run --rm --user 0:0 -v D:\projects\sentinel\artifacts:/artifacts `
  -v D:\projects\sentinel\scripts:/scripts:ro sentinel-x/ai-platform:4.0 `
  python /scripts/verify_artifacts.py --root /artifacts
```

**下载器行为**：断点续传（`.part` + Range）、4 次重试、失败不假装成功、成功后写 sha256。
没有梯子时联通性预检会直接报错退出（不会留半截文件当成功）。

## 2. 清单（2026-10-31 实测）

| 路径 | 大小 | 用途 |
|---|---|---|
| `ghidra/ghidra_12.2_PUBLIC_20261016.zip` | 543.3 MB | 二进制/逆向（Ghidra 12.2，需 JDK 25） |
| `jdk/temurin25-jdk-linux-x64.tar.gz` | 134.8 MB | Ghidra 12.x 的离线 JDK（apt 也有 openjdk-25） |
| `tools/rizin/rizin-v0.9.1-static-x86_64.tar.xz` | 131.3 MB | 二进制分诊（静态版） |
| `tools/foundry/foundry_v1.8.7_linux_amd64.tar.gz` | 112.3 MB | Web3（forge/cast/anvil/chisel） |
| `tools/jadx/jadx-1.5.6.zip` | 69.3 MB | Android 反编译 |
| `tools/apktool/apktool_3.0.3.jar` | 14.8 MB | APK 解包/重打包 |
| `tools/gitleaks/gitleaks_8.30.1_linux_x64.tar.gz` | 7.8 MB | 供应链/密钥泄露 |
| `tools/osv-scanner/osv-scanner_linux_amd64` | 55.1 MB | 依赖漏洞扫描 |
| `tools/frida/frida-server-17.25.0-android-x86_64.xz` | 42.8 MB | 移动动态分析（Android x86_64） |
| `tools/nuclei-templates.zip` | 18.5 MB | 模板库 |
| `tools/RsaCtfTool.zip` | 4.5 MB | 密码学（RSA 攻击） |
| `wordlists/SecLists.zip` | 679.5 MB | Web 字典（完整仓库） |
| `wordlists/rockyou.txt` | 133.4 MB | 口令字典 |
| `wordlists/PayloadsAllTheThings.zip` | 7.6 MB | Payload 合集 |
| `wheels/`（402 个） | 617.2 MB | Python 离线轮子（见下）；含 `qdrant_client-1.12.2`（与 server 1.12.4 对齐） |
| `docker/*.tar`（3 个） | 110.0 MB | 基础镜像（kali-rolling / debian bookworm-slim / ubuntu 24.04） |

Python 轮子覆盖：pwntools、angr、z3、capstone/keystone/unicorn、ropper/RopGadget、
frida-tools、volatility3、impacket、certipy-ad、bloodhound、slither-analyzer、web3、
semgrep、scapy、awscli、scoutsuite、pacu、mythril、gmpy2、sympy、bandit、pip-audit 等。

## 3. 沙箱里怎么用

- runner 通过 compose 只读挂载：`artifacts:/artifacts:ro`；
- `bwrap` 在启动参数里把 `/artifacts` **只读**绑进任务沙箱（存在才绑）；
- 任务里直接：`/artifacts/ghidra/...`、`/artifacts/wheels`、`/artifacts/wordlists`。

## 4. 实测（2026-10-31，离线状态也能跑）

在任务沙箱 `offline-tools` / `manual-ghidra` 里验证（**全程离线，不依赖梯子**）：

```text
Ghidra 12.2 + Temurin 25（解压 /artifacts/jdk）：analyzeHeadless 导入 /bin/ls → GHIDRA_EXIT=0
  （JDK 21 会报 "unsupported java version"，Ghidra 12.x 要 25）
rizin 0.9.1：rizin -v → rizin 0.9.1 @ linux-x86-64
foundry 1.8.7：forge --version → forge Version: 1.8.7
jadx 1.5.6：jadx --version → 1.5.6
apktool 3.0.3：java -jar apktool_3.0.3.jar --version → 3.0.3
gitleaks 8.30.1 / osv-scanner 2.7.0：版本输出正常
```

## 5. 抽取坑（记下来，别再踩）

1. **Python `zipfile` 不恢复执行位** → 抽完要 `chmod +x`（Ghidra 的 `support/*.sh`、
   `jadx/bin/*` 都踩过，表现为 exit 126 / Permission denied）。
2. **`tar` 默认会 chown**，userns 里 uid 不映射 → 用 `tar --no-same-owner`。
3. 沙箱基础镜像**没有 xz 命令** → 用 Python `tarfile` 解 `.tar.xz`（或先装 xz-utils）。
4. Ghidra 12.2 需要 **JDK 25**；Debian 13 默认 JRE/JDK 是 21，装 `default-jre` 不够。
   离线用法：解压 `jdk/temurin25-jdk-linux-x64.tar.gz` 后 `export JAVA_HOME=/work/jdk-25...`；
   联网也可 `apt-get install openjdk-25-jdk-headless`。
5. Ghidra/Java 占地址空间大：`deep`(4G) 下 JVM 起线程会 EAGAIN，用 `aggressive`(8G) 或
   `-XX:ActiveProcessorCount=2`。

## 6. 没包含（需要时再抓）

- Windows AD 二进制（Mimikatz/Rubeus/SharpHound 等）：默认不放，需要时按授权单独取；
- Android SDK/模拟器、IDA Pro（商业）、Burp Suite（商业）；
- Docker Hub 之外的镜像（ghcr/quay）：用 `docker pull` 即可，清单里只存了 3 个基础镜像。
