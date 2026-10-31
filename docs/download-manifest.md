# 下载清单（2026-10-31，国内源优先 / 尽量不开梯子）

> 目标：把 P5/P6 要用的工具、依赖、镜像一次锁死；**能用国内源就不开梯子**。
> 原则：优先“同能力、可编程、可审计”的开源件；商业 GUI 工具只做人工补充，不进平台执行链。
> 当前已有离线资产：2.5 GB / 419 文件（Ghidra 12.2、rizin、jadx、apktool、foundry、frida-server、
> gitleaks、osv-scanner、SecLists、rockyou、401+ 个 Python 轮子），见 `docs/offline-artifacts.md`。

## 0. 国内源实测（2026-10-31 中午，未开梯子）

| 源 | 实测 | 结论 |
|---|---|---|
| 阿里云 PyPI `mirrors.aliyun.com/pypi/simple` | 206，~0.6s | ✅ 主用 |
| 中科大 PyPI `mirrors.ustc.edu.cn/pypi` | 206，~1.5s | ✅ 备用 |
| 清华 PyPI | 超时 | ❌ 不用 |
| npmmirror `registry.npmmirror.com` | 200，~0.4s | ✅ npm 包 |
| 腾讯 Android SDK `mirrors.cloud.tencent.com/AndroidSDK` | 206（repository2-3.xml、platform-tools） | ✅ Android SDK |
| 阿里云 Kali `mirrors.aliyun.com/kali` | 200（metasploit-framework 目录可访问） | ✅ Kali 工具链 |
| Docker Hub 镜像 `docker.1ms.run` | **实测 pull alpine 成功**；MSF manifest 正常 | ✅ 限 Docker Hub 镜像；第三方镜像，需按 digest 校验 |
| `docker.m.daocloud.io` | manifest 通，blobs 在 Cloudflare R2 超时 | ❌ 不用 |
| GitHub codeload（源码 zip） | 直连 200 | ✅ 源码下载/自编译 |
| GitHub release（`/releases/download/...`） | 直连 000/超时 | ❌ 需梯子或代理 |
| `ghproxy.net` | 200，但实测 ~0.26 MB/30s（≈9 KB/s） | ❌ 大文件不可用 |
| gh-proxy / ghfast / llkk / moeyy / gitmirror | 全部超时 | ❌ 不用 |
| `ghcr.nju.edu.cn` | `/v2/` 200；BloodHound 镜像路径未找到 | 🟡 可再找正确仓库名 |
| `goproxy.cn` | 206 | ✅ Go 源码构建 |
| `rsproxy.cn` | 200 | ✅ Rust 源码构建 |
| 阿里云 Maven | 200 | ✅ Java 构建 |
| USTC / 阿里云 RubyGems | 200 / 206 | ✅ gem 安装 |
| AWS CLI v2 `awscli.amazonaws.com` | 206（首字节偏慢） | ✅ 直连 |
| `dl.k8s.io` | 206 | ✅ kubectl |
| `get.helm.sh` | 206 | ✅ helm |
| `releases.hashicorp.com` | 206 | ✅ terraform |
| gcloud 国内镜像 | 未找到（阿里/腾讯路径 404） | ❌ 用 Python SDK 替代 |

## 1. 平替表（性能/覆盖不打折的才算 ✅）

> 口径：**平台自动化执行链**（CLI/API、可出 probe/control 证据）为准；GUI 手工体验另算。

| 原工具（商业/难下载） | 平替 | 等价度 | 说明 |
|---|---|---|---|
| Burp Suite Pro | **ZAP**（Kali apt 或 Docker）+ `ffuf`/`feroxbuster` + sqlmap/nuclei | 🟡 自动化接近，手工 UX 不如 | 你已有 Burp 许可证，手工仍可用；平台不集成 GUI |
| IDA Pro | **Ghidra 12.2 + rizin**（已下载） | 🟡 反编译接近，速度/UI 不如 | 二进制域已用 Ghidra 验证过 headless |
| Cobalt Strike | Sliver / Mythic（开源 C2） | ❌ 不等价，不建议平替 | 平台不需要 C2；不下载 CS |
| Nessus | OpenVAS/Greenbone + Nuclei/Trivy + 自研检查 | 🟡 覆盖/速度不等价 | 不整体平替；按检查项组合 |
| Metasploit Pro | **Metasploit Framework**（Kali apt） | ✅ 框架/exp 等价；🟡 Pro 的自动化/报告不等价 | 用 Framework 即可 |
| SharpHound | **bloodhound-python**（PyPI） | 🟡 多数边覆盖，ACL/特殊边不全 | 若不接受差异，SharpHound 走梯子 |
| Mimikatz / Rubeus | **Impacket**（secretsdump/GetUserSPNs）+ **Certipy** + NetExec | 🟡 多数凭据操作等价，部分模块缺 | 原生 Windows 二进制走梯子（可选） |
| Burp Intruder | **ffuf / feroxbuster**（Go 源码构建） | ✅ HTTP fuzz 速度更快；🟡 UI/逻辑不如 | 平台自动化足够 |
| Wireshark GUI | **tshark**（Kali apt） | ✅ CLI 等价 | GUI 你本机有，平台用 CLI |
| gcloud CLI | `google-cloud-*` Python SDK | 🟡 API 覆盖，CLI 体验无 | 云枚举用 SDK 即可 |
| Android Studio | **cmdline-tools + platform-tools + emulator**（腾讯镜像） | ✅ 自动化等价 | GUI 不需要 |
| MobSF Docker | **MobSF 源码**（codeload + pip） | ✅ 同一工具，性能一致 | Docker 镜像拉不到时用源码 |

## 2. 现在就能直接下载（不开梯子）

### 2.1 PyPI（阿里云/中科大，约 300–600 MB）

```
pwntools angr z3-solver sympy capstone keystone-engine unicorn ropper ROPgadget pyelftools
frida-tools objection volatility3
impacket certipy-ad netexec bloodhound-python ldap3 ldapdomaindump
slither-analyzer mythril web3
boto3 azure-identity azure-mgmt-* google-cloud-storage google-cloud-iam google-cloud-resource-manager
kubernetes checkov semgrep pip-audit safety
sherlock holehe maigret theHarvester
websockets graphql-core
```

- 源：`https://mirrors.aliyun.com/pypi/simple/`（备用 USTC）
- 方式：`pip download -d artifacts/wheels --no-deps ...` 或容器内 `pip install`
- 状态：✅ 实测 206；大文件速度待首批实测

### 2.2 Kali apt（阿里云 Kali，约 1.5–3 GB）

```
metasploit-framework exploitdb zaproxy
nmap masscan ffuf feroxbuster gobuster nikto sqlmap
john hashcat tshark gdb gcc binutils radare2 binwalk
steghide zsteg exiftool amass theharvester proxychains4 socat netcat-openbsd
ruby golang cargo
```

- 源：`http://mirrors.aliyun.com/kali`（Kali rolling）
- 状态：✅ 仓库可达；实际安装体积以 apt 为准（MSF 依赖较多）
- 说明：在 **Kali 容器/临时构建环境**里装，不污染宿主机

### 2.3 Docker Hub（`docker.1ms.run`，按需 0.5–3 GB）

```
docker.1ms.run/metasploitframework/metasploit-framework:latest   # 已确认 manifest
docker.1ms.run/library/neo4j:5                                    # BloodHound 后端（如用）
docker.1ms.run/library/postgres:16
docker.1ms.run/jenkins/jenkins:lts                                 # CI/CD lab（可选）
```

- 状态：✅ alpine pull 成功；MSF manifest 正常；ZAP/MobSF 镜像该镜像站暂未缓存（用 apt/源码）
- **信任**：第三方镜像，必须 `docker pull ...@sha256:<digest>` 固定 digest，只用于自控 lab；记录来源到清单

### 2.4 GitHub 源码（codeload 直连）+ 语言镜像（约 100–500 MB）

```
chisel            # pivot/隧道（P5）
ligolo-ng         # pivot/隧道（P5）
ffuf              # Web fuzz
feroxbuster       # Web 目录
kerbrute          # AD 用户枚举
Responder         # LLMNR/NBT-NS（仅 lab）
theHarvester      # OSINT
sliver            # C2（可选，不替代 CS）
```

- 源码：`https://codeload.github.com/<owner>/<repo>/zip/refs/heads/main`（直连 200）
- Go：`GOPROXY=https://goproxy.cn,direct go install ...`
- Rust：`RUSTUP_DIST_SERVER=https://rsproxy.cn` / `CARGO_REGISTRIES_CRATES_IO_PROTOCOL=sparse`
- 状态：✅ codeload 直连；Go/Rust 镜像可达

### 2.5 Android SDK（腾讯镜像，约 0.5–2.5 GB）

```
cmdline-tools（latest）
platform-tools
build-tools;34.0.0
emulator（可选）
system-images;android-34;google_apis;x86_64（可选，约 1.5 GB）
```

- 源：`https://mirrors.cloud.tencent.com/AndroidSDK/`
- 状态：✅ repository XML / platform-tools / build-tools 实测 206；emulator/系统镜像路径需按 XML 解析
- 说明：只做 APK 静态/动态分析可先不装 emulator 和系统镜像

### 2.6 直连二进制（约 150 MB）

```
AWS CLI v2             https://awscli.amazonaws.com/awscli-exe-linux-x86_64.zip   ✅ 206
kubectl                https://dl.k8s.io/release/stable.txt                     ✅ 206
helm                   https://get.helm.sh/helm-v3.16.3-linux-amd64.tar.gz       ✅ 206
terraform              https://releases.hashicorp.com/terraform/1.9.8/...        ✅ 206
```

### 2.7 npm（npmmirror，约 50–150 MB）

```
solc（solcjs，替代 GitHub solc 二进制）
cyberchef（可选）
graphql tools（可选）
```

- 源：`https://registry.npmmirror.com`
- 状态：✅ 200

## 3. 需要梯子的（尽量压到最小）

| 项 | 为什么需要梯子 | 是否必须 | 估算 |
|---|---|---|---|
| SharpHound.exe | 只有 GitHub release，C# 预编译 | 可选（先用 bloodhound-python） | ~50 MB |
| Mimikatz / Rubeus / Certify 预编译 | GitHub release | 可选（Impacket/Certipy 覆盖多数） | ~100 MB |
| BloodHound CE 镜像（ghcr） | nju 路径未找到，ghcr 直连不通 | 可选（bloodhound-python + Neo4j 可先做图分析） | 1–2 GB |
| ZAP / MobSF Docker 镜像（若坚持 Docker） | 1ms 镜像站暂未缓存 | 可选（Kali apt / 源码） | 1–2 GB |
| gcloud CLI | 无国内镜像 | 可选（Python SDK） | ~150 MB |
| 其他只有 release、无源码构建的二进制 | GitHub release 被墙 | 视具体工具 | 不定 |

**结论：P5 的 Web/API、AD（用 Impacket/Certipy/bloodhound-python）、云/K8s（SDK+CLI）、
二进制（Ghidra/rizin/pwntools/angr）、Android（腾讯 SDK）、Web3（foundry + solcjs）都可以
不开梯子完成。** 只有“必须用 SharpHound 原生收集器 / BloodHound CE UI / 原生 Windows 二进制”
时才需要梯子。

## 4. 建议的分批执行

| 批次 | 内容 | 预计 | 是否需梯子 |
|---|---|---|---|
| A | PyPI 轮子 + npm 包 | 15–25 min | 否 |
| B | Kali apt 工具（容器内） | 30–60 min | 否 |
| C | Docker 镜像（MSF/neo4j/postgres/jenkins，按需） | 20–40 min | 否 |
| D | Android SDK（按需） | 15–30 min | 否 |
| E | codeload 源码 + Go/Rust 构建 | 20–40 min | 否 |
| F | 校验（sha256/`--version`/`docker load`/导入测试） | 10–15 min | 否 |
| G | 梯子补漏（仅第 3 节勾选项） | 10–30 min | 是 |

**A–F 总计约 1.5–3 小时，全程不用梯子。**

## 5. 校验与信任

- PyPI：`pip download` 后对 wheel 做 sha256，写 `artifacts/wheels/MANIFEST.json`；
- apt：Kali 源有签名，装完记录版本（`dpkg-query -W`）；
- Docker：按 `@sha256:` 固定 digest，并记录来源 `docker.1ms.run`（第三方镜像，仅 lab）；
- 源码：固定 tag/commit，构建产物记录 `--version` 与 sha256；
- 所有下载写入 `artifacts/`（不入库），沿用现有 MANIFEST 机制。

## 6. 本次执行结果（2026-10-31）

- **已下载并校验：4.36 GB / 1134 文件**（`artifacts/download-manifest-20261031.json`，逐文件 sha256）
  - `wheels/` 532 个（720.7 MB）：二进制/AD/Web3/云/安全/OSINT/移动 Python 工具
  - `apt/` 590 个 `.deb`（1.38 GB）：MSF 6.5.7、ZAP 2.17.0、exploitdb、nmap/ffuf/gobuster、
    sqlmap/nikto、john/hashcat、tshark/gdb/gcc、radare2/binwalk、steghide/exiftool、
    amass/theharvester、proxychains、ruby/golang、netexec 1.5.1
  - `android/` 5 个 zip（2.23 GB）：cmdline-tools、platform-tools 37.0.1、build-tools 36、
    emulator、API35 google_apis x86_64
  - `bin/` 2 个（26.4 MB）：helm 3.16.3、kubectl 1.28.2 deb
  - `src/` 5 个（1.7 MB）：chisel、ligolo-ng、ffuf、kerbrute、Responder
- **未完成**：terraform 1.9.8、AWS CLI v2（源站 0 字节/超时）；kubectl 最新版二进制被 GCS 跳转卡住，
  改用阿里云 Kubernetes apt 的 1.28.2 deb；Docker 镜像（MSF/neo4j）未拉取（MSF/ZAP 已由 apt 覆盖）；
  gcloud 无国内镜像（用 Python SDK）；sliver/zsteg 未下载（C2 非必需 / Ruby gem 后补）。
- 所有下载**只落盘，未安装/未编译**。

## 7. 开梯子补下载（2026-10-31 下午）

| 项 | 结果 |
|---|---|
| SharpHound | `ad/SharpHound_windows_x86.zip`（2.55 MB，含 SharpHound.exe/.ps1） |
| Mimikatz | `ad/mimikatz_trunk.zip`（1.2 MB，Win32/Win64 + mimilib） |
| Rubeus / Certify | GitHub 无 release 二进制，已下源码 zip（`Rubeus-src.zip`、`Certify-src.zip`），需 .NET 编译 |
| BloodHound CE | `docker/bloodhound.tar`（67 MB，镜像 195 MB，来自 Docker Hub `specterops/bloodhound`） |
| gcloud CLI | `bin/google-cloud-cli.tar.gz`（94.4 MB） |
| Terraform | `bin/terraform.zip`（27.0 MB，1.9.8 linux amd64） |
| AWS CLI v2 | `bin/awscli.zip`（74.7 MB） |
| kubectl | 最新二进制 `dl.k8s.io` 仍超时；保留阿里云 apt 的 **1.28.2 deb** |
| BloodHound 依赖镜像 | postgres 18 / neo4j 4.4.42 拉取超时；服务器镜像已在，DB 镜像后续可补 |
| GitHub Release 直链 | `github.com/.../releases/download` 仍 000；改用 **GitHub API asset**（`api.github.com/repos/.../releases/assets/<id>`）下载成功 |

**更新后总量：4.73 GB / 1145 文件**（`artifacts/download-manifest-20261031.json`，逐文件 sha256）。
