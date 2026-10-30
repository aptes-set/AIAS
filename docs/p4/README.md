# P4 · 执行层重写（任务级沙箱）

> 目标（交接文档 §7）：把"单次 subprocess 沙箱"换成"**任务级隔离环境**"，让装包/编译/起服务/raw socket
> 成为可能，同时保住治理（scope / 审批 / egress / 审计）。
> 设计决策见 [ADR-007](../adr/ADR-007-task-sandbox.md)。

## 进度

| # | 工作项 | 状态 | 验收 |
|---|---|---|---|
| 1 | 任务级容器/命名空间（可装工具、任务结束销毁） | ✅ **完成**（P4-1） | 见 §2 |
| 2 | 快照/回滚（工作区 + 可写根，破坏性动作后可恢复） | ✅ **完成**（P4-2） | 见 §2.4 |
| 3 | egress 强制（唯一出口 + 白名单 + 记录） | ✅ **完成**（P4-3） | 见 §2.5 |
| 4 | ToolForge（生成/回归/注册临时工具） | ✅ **完成**（P4-4） | 见 §2.6 |
| 5 | 资源配额（CPU/内存/磁盘/时长，按 profile） | ✅ **完成**（P4-5） | 见 §2.7 |
| 6 | 与 P3 衔接：实现器改成"在任务容器里跑" | ✅ **完成**（P4-6） | 见 §2.8 |

## 1. 架构（P4-1 落地后）

```text
backend/engine ──(sentinel-net)──┐
                                 │
ai-platform (appuser, 无特权) ────┼── sx-sandbox-net ── sandbox-runner (root, privileged)
        │                        │                          └─ bwrap ×N：每任务一个命名空间
        │  execute_code          │                             └─ overlay：lower=镜像 / upper=卷
        └── POST /v1/exec ───────┘
```

- `sentinel-sandbox`（`sentinel-x/sandbox-runner:4.0`）= ai 镜像 + bubblewrap 0.13.1；
- 只加入 `sx-sandbox-net`（ai 也在），**不在** `sentinel-net` → 摸不到 MySQL/Redis/Qdrant/backend；
  另加入 `sx-egress-net`（P4-6，只有靶标与 runner），让沙箱代理能到靶场；
- 任务卷 `sx_task_workspaces` 挂到 `/var/lib/sentinel/tasks`，每任务一套 `upper/work/merged/workdir`；
- 任务内默认断网；`network=true` 只走每任务代理（P4-3），代理按 allowlist 放行。

代码：

```text
ai-platform/app/sandbox/
  profiles.py      standard/deep/aggressive/custom 档位（P4-5 的契约先行）
  bwrap.py         bwrap argv 构造（clearenv / unshare-* / 绑 /work / 遮任务卷 / resolv.conf / sys）
  overlay.py       per-task overlayfs（挂载、卸载、销毁；幂等）
  snapshots.py     快照/回滚（work / root / all 三层，tar + 原子替换）
  egress_proxy.py  每任务出站代理（CONNECT/HTTP，白名单 + Proxy-Authorization + JSON 审计）
  manager.py       生命周期、并发锁、超时、快照、egress、TTL sweep、health
  runner_api.py    /v1/health /v1/exec /v1/tasks/{id}[/snapshots|/restore|/egress]（token 鉴权）
  client.py        ai 侧 RunnerClient；execute_code 按 SANDBOX_BACKEND 选后端
app/security/audit.py  AI 侧出站/工具审计（JSONL，含 allow/deny/forge 事件）
app/forge/          ToolForge（生成 → 回归 → 注册临时工具，落盘 + 哈希校验）
ai-platform/docker/Dockerfile.runner     runner 镜像（FROM ai 镜像 + fixed deb）
ai-platform/docker/install_bwrap.py      固定 URL + sha256 安装 bubblewrap
ai-platform/tests/test_task_sandbox.py   22 个单测（不依赖特权内核）
ai-platform/tests/manual_task_sandbox.py 集成验收（对运行中的 runner）
scripts/build-sandbox-runner.ps1         离线构建 runner 镜像
```

## 2. 验收证据（P4-1 ~ P4-6，2026-10-31 实测）

环境：Docker Desktop 29.9.2 / WSL2 内核；`sentinel-sandbox` healthy；`bubblewrap 0.13.1`。

### 2.1 隔离与生命周期（`manual_task_sandbox.py` 默认场景，8/8）

| 断言 | 实测 |
|---|---|
| health | `ok=true, bwrap=bubblewrap 0.13.1` |
| 同任务持久 | 任务 A 写 `/work/a.txt`，第二次执行读到 `A` |
| 跨任务隔离 | 任务 B 的 `/work` 里没有 `a.txt` |
| 默认断网 | `socket.create_connection(('1.1.1.1',80))` → `BLOCKED OSError` |
| 任务卷不可见 | 沙箱内 `/var/lib/sentinel/tasks` = `[]`（tmpfs 遮蔽） |
| 销毁幂等 | `DELETE` → `destroyed=true`；再删 → `false/not found` |

### 2.2 装工具并跑通（`--install` 5/5，累计 13/13）

```text
apt-get update: 10.2 MB / 22 s（SANDBOX_APT_MIRROR=阿里云；deb.debian.org 本机 10MB 会卡 460s+）
apt-get install hashcat ocl-icd-libopencl1 → hashcat v6.2.6
断网后同一任务：
  hashcat --version → v6.2.6 (RC=0)
  hashcat -m 0 -a 0 --force ... → 21 s 跑出 5f4dcc3b5aa765d61d8327deb882cf99:password（pocl CPU）
任务磁盘占用：2.89 GB（overlay upper，销毁即回收）
```

> 这说明任务环境真的**可装包、可编译依赖（pocl 拉了 clang-18）、装完断网可复用**，
> 而不是"执行一次就消失的临时目录"。

### 2.3 Ghidra：已用离线资产补测（2026-10-31）

- 之前不可验证的原因：Debian 无 ghidra 包，GitHub release 400MB 本机直连超时；
- 现在已把官方 release 抓进 `artifacts/`（见 [docs/offline-artifacts.md](../offline-artifacts.md)），
  在任务沙箱里**全程离线**验证：**Ghidra 12.2 + Temurin 25，`analyzeHeadless` 导入 `/bin/ls` → exit 0**
  （分析/保存/导入均成功）；`manual_task_sandbox.py --ghidra` 10/10；
- 坑：Ghidra 12.x 要 **JDK 25**（21 报 `unsupported java version`）；zip 解压后要
  `chmod +x support/*.sh`；tar 要 `--no-same-owner`；
- 同机制证据（`--re` 3/3）：binwalk 2.4.3 + gdb 16.3 + OpenJDK 21 断网可跑。

### 2.4 快照 / 回滚（P4-2，17/17 含隔离 8）

| 步骤 | 实测 |
|---|---|
| 准备 | 任务里写 `/work/data.txt=before`、`/etc/snap-marker=before`、建 `/work/keep/` |
| 自动快照 | 每次 exec 返回 `snapshot_before=work` + `snapshot_id=snap-...`（compose 默认） |
| 显式快照 | `POST /snapshots {scope: all}` → `snap-...` |
| 破坏 | 两个文件改成 `after`、`rm -rf /work/keep` |
| 回滚 | `POST /restore {snapshot_id, scope: all}` → `restored=true, layers=['work','root']` |
| 验证 | `DATA=before`、`MARKER=before`、`KEEP_OK`（目录也回来了） |
| 保留策略 | 每任务只保留最新 5 个（`SANDBOX_SNAPSHOT_KEEP`） |

回滚是**替换式**的：先解到临时目录、再原子 rename；解包失败会换回旧目录，不会留下半坏的任务。
root 层回滚前会先卸载 overlay，确认 `/proc/self/mountinfo` 里没了才替换 upper。
快照失败时**拒绝执行**（fail-closed），不会出现"以为是可回滚的，其实没有回滚点"。

### 2.5 egress 强制（P4-3，15/15 含隔离 8）

两层一起生效：

- **内核**：`EgressPolicy` 对带 `url`/`host` 的工具调用先校验（`check_url`/`check_egress`），拒绝返回
  `{"blocked": true, "rule": "egress.blocked"}`；放行/拒绝都写 `data/audit/audit-*.jsonl`。
- **沙箱**：runner 用 iptables 把 OUTPUT 收成"只放行代理 uid(1500) + 已建立连接 + lo 上的
  8101/8900-8999"，其余 REJECT；每个 `network=true` 的任务起一个**自己的**代理（token 鉴权、按
  allowlist 放行、写 `<task>/egress.jsonl`）。

| 步骤 | 实测 |
|---|---|
| 经代理取白名单主机 | `https://mirrors.aliyun.com/...` → `FETCH_OK 200` |
| 沙箱直连公网 | `1.1.1.1:80` → `ConnectionRefusedError`（iptables REJECT） |
| 经代理访问非白名单 | `example.com` → `403 egress blocked: host not in allowlist` |
| 审计 | 任务审计里同时有 `egress.allow(mirrors.aliyun.com)` 与 `egress.deny(example.com)` |
| 白名单来源 | 任务目标（`set_task_targets`）+ runner 全局 `SANDBOX_EGRESS_ALLOW`（镜像源） |
| 装包回归 | `--install` 13/13：apt 经代理走阿里云镜像，装完 hashcat 断网仍能真爆破 |

跨任务隔离：每任务代理有独立端口与 `Proxy-Authorization` token；不知道 token 用不了别人的白名单。
没有白名单时 `network=true` 直接拒绝（fail-closed）。

### 2.6 ToolForge（P4-4，12/12 含隔离 8）

规则：**脚本必须过回归才注册**；注册只发生在任务沙箱执行过的代码上，且全程审计。

| 步骤 | 实测 |
|---|---|
| 提交脚本 + 2 个用例 | `forge_manual_double`（入参 JSON 从 stdin 进，`n*2` 出 stdout） |
| 回归 | 两个用例各 0.07s：`{"n":21}` → `42`、`{"n":0}` → `0`；全过 → 注册 |
| 注册后调用 | 经内核 `execute_tool("forge_manual_double", {"n":21})` → 沙箱返回 `42` |
| 反例 | 期望 `9999`、实际 `nope` → `registered=false, failed=['c']`，**没有注册** |
| 审计 | `data/audit/audit-*.jsonl` 里同时有 `forge.register` 与 `forge.reject` |
| 落盘 | `data/forge/registry.json` 存代码 + sha256；重启按哈希校验恢复（篡改则拒绝加载） |

动态工具同时挂到 `ALL_TOOLS`/`TOOL_NAMES`（LLM 当轮可见）与内核注册表；名字必须以 `forge_` 开头，
不能覆盖内置工具。执行仍走 `execute_code`（任务沙箱、默认断网），并写 `forge.execute` 审计。

### 2.7 资源配额（P4-5，11/11 含隔离 8）

按 profile 下发 rlimit（本机 cgroup v2 无法给子 cgroup 开控制器，`subtree_control` 写入 EBUSY，实测）：

| profile | CPU | 内存(AS) | 磁盘(软配额) | 墙钟超时 |
|---|---|---|---|---|
| standard | 120s | 1024MB | 4096MB | 120s |
| deep | 600s | 4096MB | 8192MB | 600s |
| aggressive | 1200s | 8192MB | 16384MB | 1200s |

| 步骤 | 实测 |
|---|---|
| standard 申请 1.3GB | `MemoryError`，返回 `resource_exceeded=memory`，`limits.memory_mb=1024` |
| deep 申请 1.3GB | `ALLOC_OK`，`limits.memory_mb=4096` |
| 磁盘用量 | 执行前检查 upper+workdir；超限直接拒绝（错误带 used/limit/profile） |
| 超时 | `resource_exceeded=timeout` + limits（不再是裸 `timeout`） |
| 真实工具 | deep 4G 下 hashcat 装完断网真爆破仍成功（21s） |

`resource_exceeded` 取值：`timeout / cpu / memory / disk`；`resource_detail` 写明 profile 与限值。

### 2.8 实现器在沙箱里跑（P4-6，11/11 含隔离 8）

- 新增内核工具 `sandbox_http`：请求在任务沙箱内发出（`bwrap` + 每任务代理）；
  cookie jar 落 `/work/.cookies.txt`，所以"登录 → 上传"这类多步链仍有会话。
- 自动链里 `http_request` 自动改走 `sandbox_http`（`SANDBOX_BACKEND=runner` 且
  `SANDBOX_HTTP_IN_TASK=1`，默认开）；`SANDBOX_HTTP_IN_TASK=0` 可回退。
- 网络拓扑：runner 额外加入 `sx-egress-net`（只有靶标与 runner 加入），
  因此代理能到 `sx-lab-web`，而 runner 仍然**不在** `sentinel-net`（摸不到 backend/mysql/redis）。

| 断言 | 实测 |
|---|---|
| 沙箱内请求 | `sx-lab-web:8080/api/download?name=secret.txt` → `200`，body 含 `FAKE-db-pass` |
| 不是 ai 出网栈 | 返回 `sandbox=bwrap`、`egress={proxy_port: 8900, uid: 1500}` |
| 审计 | 任务 `egress.jsonl`：`egress.allow host=sx-lab-web` |
| 三条基准链 | `manual_chain_smoke.py`：LFI / pickle RCE / SSRF 云凭据 / 上传链 **全部 ok** |
| 断点 | high_risk 仍在执行前停（steps=0, next=cloud.metadata） |

### 2.9 P4 收口

六项全部完成（P4-1..P4-6）。收口时一次性全跑：

```text
manual_task_sandbox.py --install --snapshot --egress --forge --quota --sandbox-http --re
  → 43 项检查，0 失败
全量单测：1283 passed
preflight：33/33 ALL GREEN
manual_chain_smoke：四条链全部 signal_without_control（沙箱内出网）
```

P4 之后没做的仍是 P5 域覆盖与 P6 学习闭环，见交接文档 §3/§4。

## 3. 怎么用

```powershell
# 构建（前提：sentinel-x/ai-platform:4.0 在本地）
powershell -NoProfile -File scripts\build-sandbox-runner.ps1

# 启动（sentinel-docker 目录）
docker compose up -d sandbox-runner ai-platform

# 验收
docker exec -w /app -e PYTHONPATH=/app sentinel-ai python /app/tests/manual_task_sandbox.py
docker exec -w /app -e PYTHONPATH=/app sentinel-ai python /app/tests/manual_task_sandbox.py --install
docker exec -w /app -e PYTHONPATH=/app sentinel-ai python /app/tests/manual_task_sandbox.py --snapshot
docker exec -w /app -e PYTHONPATH=/app sentinel-ai python /app/tests/manual_task_sandbox.py --egress
docker exec -w /app -e PYTHONPATH=/app sentinel-ai python /app/tests/manual_task_sandbox.py --forge
docker exec -w /app -e PYTHONPATH=/app sentinel-ai python /app/tests/manual_task_sandbox.py --sandbox-http
docker exec -w /app -e PYTHONPATH=/app sentinel-ai python /app/tests/manual_task_sandbox.py --re
```

```powershell
# 手动快照/回滚（对运行中的 runner）
$h = @{ "X-Internal-Token" = $env:INTERNAL_API_TOKEN }
Invoke-RestMethod -Method Post -Uri http://sandbox-runner:8101/v1/tasks/<id>/snapshots -Headers $h -Body '{"scope":"all","label":"before-rm"}'
Invoke-RestMethod -Method Post -Uri http://sandbox-runner:8101/v1/tasks/<id>/restore -Headers $h -Body '{"snapshot_id":"latest","scope":"work"}'
```

开关（compose 已配）：

| 变量 | 默认 | 说明 |
|---|---|---|
| `SANDBOX_BACKEND` | `runner`（compose）/ `process`（单测） | 切回旧 subprocess 只改这一行 |
| `SANDBOX_RUNNER_URL` | `http://sandbox-runner:8101` | ai → runner |
| `SANDBOX_RUNNER_TOKEN` | 取 `INTERNAL_API_TOKEN` | 两处必须同源 |
| `SANDBOX_APT_MIRROR` | `https://mirrors.aliyun.com/debian` | 本机大包下载会断，换镜像；留空=镜像默认源 |
| `SANDBOX_MAX_TASKS` | 8 | 同时存活的任务环境上限 |
| `SANDBOX_TTL_SECONDS` | 86400 | 闲置任务自动销毁 |
| `SANDBOX_MAX_TIMEOUT` | 1200 | 单次执行上限 |
| `SANDBOX_SNAPSHOT_BEFORE` | `work` | 每次 exec 前的快照层（none/work/root/all） |
| `SANDBOX_SNAPSHOT_KEEP` | 5 | 每任务保留的快照数 |
| `SANDBOX_EGRESS_ENABLED` | 1 | 唯一出口（iptables + 每任务代理） |
| `SANDBOX_EGRESS_UID` | 1500 | 唯一被 iptables 放行出网的 uid（代理专用） |
| `SANDBOX_EGRESS_PORT_BASE` | 8900 | 每任务代理端口起点（跨度 100） |
| `SANDBOX_EGRESS_ALLOW` | `mirrors.aliyun.com,deb.debian.org,security.debian.org` | 全局出站白名单（装包镜像源） |
| `KERNEL_EGRESS_ENABLED` | 1 | 内核 EgressPolicy（工具调用统一检查 + 审计） |
| `AUDIT_LOG_DIR` | `data/audit` | 内核查/拒/forge 审计 JSONL 目录 |
| `FORGE_DIR` | `data/forge` | ToolForge 注册表（registry.json） |
| `SANDBOX_HTTP_IN_TASK` | 1 | 自动链 `http_request` 改走 `sandbox_http`（0=回退） |

## 4. 已知边界（P4-1 ~ P4-5 收口时明确）

1. 这是**命名空间隔离**，不是微虚机；内核 0day 面前不是强隔离。
2. 沙箱内是 userns root：apt 的 `_apt` 降权不可用 → 用 `APT_CONFIG` 关掉（`APT::Sandbox::User root`）；
   镜像里 `_apt` 私有的 `/var/cache/apt/archives/partial` 会在任务 upper 里用 root 重建。
3. `network=true` 时沙箱在 runner 的 netns 里，但 iptables 只放行代理 uid 与代理端口；
   ai:8100 与公网都直连不了（代理按白名单放行）。
4. 任务环境跨 runner 重启**保留**（shutdown 只卸载不删）；跨容器重建（`docker compose up --force-recreate`）
   时卷仍在，但 overlay 需重新挂载（自动）；只有显式 `DELETE` / TTL sweep 才真正删数据。
5. 磁盘配额是**软配额**（P4-5）：执行前按 upper+workdir 检查、超限拒绝；写入过程中不硬拦。
   单文件有 `RLIMIT_FSIZE=512MB` 兜底，但**不是**总量兜底。
6. 快照也占卷空间：`work` 很小，但 `root` 会把装过的包一起打包（hashcat 任务约 2.9GB）。
   默认只自动快照 `work`；`root/all` 需显式指定，快照不计入磁盘软配额，只保留最新 5 个。
7. `network=true` 只有 **HTTP(S) 代理**通道：raw socket（nmap 原始包等）会被 iptables REJECT。
   需要原始套接字时应在 P5 给"显式例外 + 审计"，而不是放开整条链路。
8. 代理审计落任务目录 `egress.jsonl`（`GET /v1/tasks/{id}/egress` 可查），暂未写 `operation_log`。
9. ToolForge 的临时工具跨重启**只校验代码哈希**（不重跑回归）；生产环境应把
   `data/forge/registry.json` 当受信配置管理，修改需走发布流程（否则等于绕过回归门禁）。
10. 配额用 rlimit 而不是 cgroup：本机 cgroup v2 根已有进程，`subtree_control` 写入 EBUSY（实测）。
   磁盘是软配额（执行前检查 + 下次拒绝），单文件有 512MB 兜底；`profile.pids` 暂未强制。
   真实工具的地址空间需求不小（hashcat/pocl 在 2G 下起线程失败），所以 deep/aggressive 定为 4G/8G。
11. P4-6 之后 runner 额外加入 `sx-egress-net`（只有靶标与 runner）：这是"沙箱代理能到靶场"的必要条件。
   runner 仍**不在** `sentinel-net`。部署顺序：先 `docker compose up -d` 建网，再
   `docker compose -f labs/docker-compose.labs.yml up -d` 让靶标加入。
12. `sandbox_http` 有独立的 cookie jar（`/work/.cookies.txt`），与 ai 侧 `http_request` 的会话互不相通；
   混用两种工具做"登录→验证"会丢会话（自动链已统一走沙箱，故不受影响）。
