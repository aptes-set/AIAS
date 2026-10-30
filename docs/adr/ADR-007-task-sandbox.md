# ADR-007 · 任务级执行环境（bwrap 命名空间 + overlay 根文件系统）

- 状态：**已接受**（2026-10-31，P4 开工）
- 约束阶段：P4（执行层重写）、P5（域包工具安装）
- 相关：ADR-004（唯一执行咽喉）、ADR-005（证据门禁）
- 落地文件：`ai-platform/app/sandbox/`、`ai-platform/docker/Dockerfile.runner`、`sentinel-docker/docker-compose.yml`

## 背景

P4 要把"单次 subprocess 沙箱"换成"任务级隔离环境"，让**装包 / 编译 / 起服务 / raw socket** 成为可能。
动手前实测了这台机器的真实约束（不是猜的）：

| 事实 | 证据 | 含义 |
|---|---|---|
| Docker 只有 Windows 命名管道 | `docker context ls` → `npipe:////./pipe/docker_engine`；宿主 `127.0.0.1:2375` 关闭 | Linux 容器**拿不到** `docker.sock`，无法"每任务 `docker run` 一个容器" |
| AI 容器以 `appuser`(uid 1000) 运行、无特权 | `id` → `uid=1000`；`CapEff: 0000000000000000` | 容器内 `unshare -n/-m/-p/-U` **全部 EPERM**（现有 `SANDBOX_STRICT=1` 因此让 `execute_code` 直接拒绝执行） |
| 同样的镜像以 root + `--privileged` 运行 | `unshare -{n,m,p,U}` 全 OK、`mount -t tmpfs` OK、`CapEff 000001ffffffffff` | 只要有一个"有特权的执行者"，命名空间环境可行 |
| Docker Hub 不可达，但 deb.debian.org / PyPI / GitHub 可达 | 容器内 TCP 探测：`registry-1.docker.io` 超时，其余 200 | 不能拉新基础镜像，但**可以**在本地基础镜像上装工具 |
| overlayfs 的 upperdir 不能放在容器 overlay 根上 | `mount -t overlay` → "filesystem on /t/upper not supported as upperdir" | 每个任务的上层必须放在 **Docker 卷**（实测 ext3/ext4 可用） |
| `bubblewrap 0.13.1`（trixie）在特权容器内可用 | `bwrap --dev-bind / / --unshare-net --unshare-pid` → `IN_SANDBOX` | 用 bwrap 做命名空间隔离，不需要 Docker API |

**结论**：这台机器上"每任务一个 Docker 容器"走不通；但"每任务一个**命名空间 + 独立可写根**"完全可行，
而交接文档 §7 第 1 项本来就写的是"容器/命名空间"。选后者，并把隔离边界写清楚。

## 决策

### 7.1 新增独立执行者：`sandbox-runner`

```
ai-platform (appuser, 无特权)  --HTTP+token-->  sandbox-runner (root, privileged)
                                                  └─ bwrap 命名空间 ×N（每任务一个）
                                                     └─ overlayfs: lower=/  upper=卷/task
```

- **独立容器** `sentinel-sandbox`，镜像 `sentinel-x/sandbox-runner:4.0`（= ai 镜像 + bubblewrap），
  `privileged: true`、`user: 0:0`。
- **独立网络** `sx-sandbox-net`：只有 `ai-platform` 与 `sandbox-runner` 加入。
  runner **不在** `sentinel-net` 上 → 它摸不到 MySQL/Redis/Qdrant/backend。
  另加 `sx-egress-net`（P4-6）：只有**靶标**与 runner 加入，让沙箱代理能访问靶场，
  同时 runner 依然不在 `sentinel-net`。
- **独立卷** `sx_task_workspaces` 挂到 runner 的 `/var/lib/sentinel/tasks`（overlay upper 必须落在卷上）。
- AI 侧**只**通过内核工具 `execute_code` 调 runner（`SANDBOX_BACKEND=runner`），token 用
  `INTERNAL_API_TOKEN`，与 backend 内部接口同一套；runner 永远看不到 prompt/LLM 上下文。

### 7.2 一个任务 = 一个命名空间 + 一个可写 overlay 根

每次执行：

```text
bwrap --die-with-parent --new-session --unshare-pid --unshare-uts --unshare-ipc
      --unshare-user --uid 0 --gid 0
      --bind <merged-root> /          # overlay：lower=/（镜像只读） upper=卷/<task>/upper
      --dev /dev --proc /proc --tmpfs /tmp
      --tmpfs /var/lib/sentinel/tasks # 遮住自己的 overlay 目录，防止任务间互看
      --bind <卷>/<task>/workdir /work --chdir /work
      --clearenv --setenv PATH=... HOME=/work ...
      [--unshare-net]                 # 默认断网
      -- python -u /work/.sx/exec-xxx.py
```

- **装包持久**：apt/pip 写 `/usr`、`/var` 落到本任务的 upper，任务内多次执行可见；**任务销毁即消失**。
- **跨任务不可见**：每个任务不同的 merged/upper；`/var/lib/sentinel/tasks` 在沙箱里被 tmpfs 遮住。
- **默认断网**：不传 `--unshare-net` 就等于"放行网络"，所以默认必须传；需要装包时显式 `network=true`
  （P4-3 会把它收敛到唯一出口代理）。
- **环境变量白名单**：`--clearenv` + 固定 PATH/HOME/LANG/PYTHON*；API key、DB 口令一律不进去。

### 7.3 生命周期

| 事件 | 动作 |
|---|---|
| 任务首次 `execute_code` | 建 `<task>/{upper,work,merged,workdir}`，挂 overlay（幂等） |
| 后续执行 | 复用同一个 overlay（装过的包还在） |
| 任务结束 / 删除 | `DELETE /v1/tasks/{id}` → `umount` + 删目录 |
| 无 task_id 的临时调用 | 用 `adhoc-<uuid>`，执行完**立刻销毁**（保持旧沙箱语义） |
| 崩溃残留 | runner 启动时 + 每 10 分钟 `sweep`：超过 `SANDBOX_TTL_SECONDS`（默认 24h）未用即销毁 |

### 7.4 快照 / 回滚（P4-2 落地）

一次任务有两层可变状态，都要能回到"破坏性动作之前"：

| 层 | 内容 | 快照方式 |
|---|---|---|
| `work` | 沙箱内 `/work`（任务数据、脚本、下载物） | `tar.gz` 整个 workdir |
| `root` | overlay 的 upper（装过的包、改过的 `/etc`、编译产物） | `tar.gz` upper，排除 apt 缓存/lists（可再生产） |

- 快照存 `<task>/snapshots/<id>/`，与任务同生命周期；每任务只保留最新 `SANDBOX_SNAPSHOT_KEEP`（默认 5）个。
- `exec` 支持 `snapshot_before=none|work|root|all`；默认值由 runner 的 `SANDBOX_SNAPSHOT_BEFORE` 决定
  （compose 用 `work`）。**快照失败即拒绝执行**（fail-closed），否则"可回滚"是空话。
- 回滚是**替换式**的：先解到临时目录，再原子 `rename` 覆盖；失败换回旧目录。
  root 层回滚前必须先 `unmount` overlay，确认 `/proc/self/mountinfo` 里没了才替换 upper。
- 接口：`POST /v1/tasks/{id}/snapshots`、`GET .../snapshots`、
  `POST .../restore {snapshot_id|latest, scope}`、`DELETE .../snapshots/{sid}`。

**同一条边界**：root 快照大小 ≈ 任务装包体积（hashcat 任务约 2.9GB），所以默认不自动快照 root；
总量配额与任务磁盘限额一起在 P4-5 做。

### 7.5 唯一出口（P4-3 落地）

两层各管一段，缺一层都不成立：

| 层 | 机制 | 管什么 |
|---|---|---|
| 内核 | `EgressPolicy`（`app/security/egress.py`） | **工具调用**：带 `url`/`host` 的调用先查，拒绝返回 `blocked`；放行/拒绝写 `data/audit/audit-*.jsonl` |
| 沙箱 | runner 的 iptables 链 `SX_EGRESS` + 每任务代理 | **进程出网**：除代理 uid(1500) 外一律 REJECT；`network=true` 的进程只能连 `127.0.0.1:<代理端口>` |

- iptables 规则顺序：`ESTABLISHED,RELATED` → 代理 uid → lo 的 8101 与 8900-8999 → lo 其余 REJECT → 其余 REJECT。
  第一行必须存在，否则 runner 自己的入站回包也会被拒。
- Docker DNS 在 `127.0.0.11`（loopback），如果放行整段 lo，沙箱就能用 DNS 外联；因此 lo 只放行代理端口。
- 每任务一个代理端口 + `Proxy-Authorization` token：任务 A 即使连到任务 B 的代理端口，也不知道 token。
- 代理只做 HTTP(S)（`CONNECT` 隧道 + 绝对 URI 转发）；**raw socket 不走代理**，在 `network=true` 下会被 REJECT——
  需要原始套接字时应在 P5 域包里显式开例外并留审计。

### 7.6 ToolForge（P4-4 落地）

流水线：**propose → 回归（在任务沙箱里跑）→ 注册 → 调用 → 可移除**。

- 门禁：至少 1 个用例，`exit_code` 与 `stdout`（包含/正则）全部符合才注册；任一失败不注册并返回失败用例。
- 命名：`^forge_[a-z][a-z0-9_]{2,40}$`，不得与既有工具重名（防止覆盖内置工具）。
- 注册同时改两处：内核 `registry`（能执行）与 `ALL_TOOLS`/`TOOL_NAMES`（LLM 能看见）。
  **必须原地修改列表/集合**（`list[:] = ...` / `set.add`），否则 planner 持有的引用会看不到新工具。
- 持久化：`data/forge/registry.json` 存代码 + sha256；重启按哈希校验恢复，篡改的条目拒绝加载并审计。
- 审计事件：`forge.propose / forge.regression / forge.register / forge.reject / forge.execute / forge.remove`。
- 边界：工具代码只在任务沙箱执行（`execute_code`，默认断网、`forge.tool` 不拿 host 权限）；
  重启恢复**只校验哈希、不重跑回归**——注册表要按受信配置管理。

### 7.7 资源配额（P4-5 落地）

按 profile 下发 rlimit（本机 cgroup v2 不可委派：根 cgroup 里已有进程，`subtree_control` 写入 EBUSY）：

| 资源 | 机制 | 超限表现 |
|---|---|---|
| CPU | `RLIMIT_CPU` | SIGKILL（exit -9）→ `resource_exceeded=cpu` |
| 内存 | `RLIMIT_AS` | `MemoryError` → `resource_exceeded=memory` |
| 单文件 | `RLIMIT_FSIZE` | 写入失败；`RLIMIT_CORE=0` |
| 时长 | 墙钟 `wait_for` | `resource_exceeded=timeout` |
| 磁盘总量 | 执行前 du（upper+workdir）软配额 | 下次执行被拒（`resource_exceeded=disk`） |

- profile：standard 120s/1G/4G；deep 600s/4G/8G；aggressive 1200s/8G/16G。
  （deep/aggressive 内存偏大是实测需要：hashcat/pocl 在 2G 地址空间下 `pthread_create` EAGAIN。）
- 所有失败都带 `limits` 与 `resource_exceeded`（"超限可解释"）；普通失败不带该字段。
- 已知：磁盘是软配额（不硬拦写入）、`profile.pids` 暂未强制（RLIMIT_NPROC 对 root 无效）。

### 7.8 实现器的 HTTP 在沙箱里跑（P4-6 落地）

- 新增内核工具 `sandbox_http`：请求由 runner 在任务沙箱内执行（`/v1/http`），
  返回 `{status, headers, body, set_cookies}` + `sandbox=bwrap` + `egress` 证据。
- cookie jar 落 `/work/.cookies.txt`，多步链（登录 → 上传 → 回读）在沙箱内保持会话。
- 自动链里 `http_request` 自动映射为 `sandbox_http`（`SANDBOX_BACKEND=runner` 且
  `SANDBOX_HTTP_IN_TASK=1`）；`http_request` 本体仍保留给 ai 侧的原始报文场景。
- 治理不变：`sandbox_http` 是普通内核工具 → Scope/Approval/Egress 策略先跑；
  runner 侧还有代理 allowlist（URL host 自动加入 + 任务目标）。
- 网络依赖：runner 必须在 `sx-egress-net` 上与靶标同网；否则代理 `502`（P4-6 首轮实测）。

## 后果

**好处**

- 装包/编译/长任务变成可能，且**每个任务互不可见**；
- 治理边界清晰：特权进程只暴露 4 个 HTTP 接口、只接受 token、只能写自己的任务目录；
- AI 容器保持非特权（不把"能创建命名空间"的能力塞进跑 LLM 的进程）；
- 不依赖 Docker Hub / Docker API，离线环境可复现（bubblewrap 用固定 sha256 的 deb 安装）。

**代价 / 已知边界**

- `sandbox-runner` 是新的特权信任边界。缓解：独立网络、token、无 host 挂载、接口只做"执行/销毁/查询"、
  bwrap 内部不 `--cap-add`；**它不接受任何 LLM 输入**，只接受内核调用。
- 命名空间隔离 ≠ 微虚机。内核 0day 面前不是强隔离；这是 P4 的既定边界（交接文档原话"容器/命名空间"）。
- 沙箱内 `network=true` 时，进程与 runner 同在 `sx-sandbox-net`，能看到 ai 的 8100 端口；
  P4-3 用 iptables + 代理收敛（本 ADR 不宣称已解决）。

## 被否掉的方案

| 方案 | 为什么否 |
|---|---|
| 挂 `docker.sock` 进 ai 容器 | Docker Desktop 只有 Windows 命名管道，Linux 容器无法挂载 |
| 打开 Docker Desktop 的 TCP 2375 | 绑定在宿主回环，容器经 `host.docker.internal` 连不上；且是全局安全降级 |
| 把 ai 容器改成 `privileged` + root | 跑 LLM/prompt 的进程直接拿到宿主级能力，爆炸半径不可接受 |
| DinD（`docker:dind`） | 需要 privileged + 拉镜像，Docker Hub 不可达；且要在里面再装工具，等于两层嵌套 |
| 继续用 `unshare`（现有 `sandbox.py`） | 非特权 ai 容器里 EPERM，实测不可用 |

## 验收条件（P4-1）

1. runner 健康检查通过，且**只有** ai 容器能连通（从 backend 容器 curl 应失败/超时）；
2. 任务 A 里 `echo secret > /work/a.txt`，任务 B 读不到；两个任务装不同的包互不影响；
3. 在任务里 `apt-get install -y hashcat`（或等价离线 deb）后**同一任务**再执行能跑起来；
   `ghidra` 以"解压即用 + JDK"方式验证（镜像里没有 JDK 时先用 apt 装 headless JRE）；
4. 断网任务里 `curl`/`socket.connect` 失败，且 `network_isolated=true`；
5. `DELETE` 后卷上目录消失、mount 消失；TTL 清扫幂等；
6. 现有 1223 个 AI 测试全绿（默认 `SANDBOX_BACKEND=process`，行为不变）。

## 推翻条件

- 若 bwrap 在目标内核上不稳定（OOM/挂载残留），改用 `nsjail`/`runc` 同构替换，接口不变；
- 若将来 Docker API 可达（如改 Linux 宿主），把 `manager.py` 的后端换成"每任务一个容器"，
  HTTP 契约与测试不改——这也是把执行后端藏在 `/v1/exec` 后面的原因。
