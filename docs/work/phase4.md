# Phase 4 执行报告（trivy-db / MCP 三层 / pivot 写方法 / pivot 单次协议）

- 日期：2026-12-10
- 执行者：phase4-channel（后端/基础设施）
- 仓库：`D:\projects\AIAS`（应用）+ `D:\projects\AIAS-docker`（compose/卷）
- 宿主：Windows + Docker Desktop；python 3.10.10；栈内容器 `aias-ai` / `aias-engine-tools` / `aias-mysql` / `aias-redis`
- 证据日志（UTF-8）：`docs/work/verify_trivy.log`、`verify_mcp.log`、`verify_pivot.log`、`verify_proto.log`、`pytest_phase4.log`、`pytest_regression.log`

## 0. 结论一览

| 项 | 结果 | 一句话 |
|---|---|---|
| 4.1 trivy-db（N-20） | **PASS** | db 烘焙进镜像（3.35GB，库 1.98GB）；node:14 扫出 **1472 条**（含 CVE 号 + 严重度）；移库 → `tool_degraded`；过期 10 天 → 结果带 `db_age_days=10` + warning；现场已还原 |
| 4.2 MCP 三层（N-21） | **PASS**（7/7） | 清单默认 disabled + 启用命令原文；启用后只读可调/写类被拒；无 engagement 拒 + `mcp_denied`；调用写 `mcp_call`（含 `args_hash`）；清单外 fail-closed |
| 4.3 pivot 写方法（N-25 半） | **PASS**（5/5） | POST/PUT/PATCH 真打通并回显 body（raw/json/form）；DELETE 仍拒（`destructive=true`）；无 channel 仍 `channel_id_required` |
| 4.4 pivot 单次协议（N-25 半） | **PASS**（容器内 6/6 + 宿主 3/3） | gopher 写真 redis key（redis-cli 核对 `gopher-ok`）；mysql 读到已知表；**第二次请求必失败**；无服务 0.07s 明确 refused |
| 4.5 事件接线 | **PASS** | `proto_once` / `mcp_call` / `mcp_denied` 全走既有 `TaskRuntimeClient.append_event` |
| 新增测试 | **PASS** | 4 个文件 **77 passed**（宿主）；回归 5 个既有文件 **74 passed** |
| **残留（需你决策）** | **DEGRADED ×2** | 工具层两处未被允许的转发/装饰（`pivot_tools.py` / `platform_tools.py` 不在我的可改清单）——见 §6，补丁已写好 |

红线遵守：`app/runtime/{models,compile_args,arg_hints,tool_router,spec}.py` 未改；`docs/acceptance/matrix.json` 未改（它现在显示的 M 是别的 agent 改的）；`frontend/**`、`backend/**`、`docs/00-*`、`docs/PROMPT-*` 未改；无 git commit/push；没跑 `scripts/acceptance.ps1`。

---

## 1. trivy-db（N-20）

### 1.1 改了什么

| 文件 | 改动 |
|---|---|
| [engine/Dockerfile](../../engine/Dockerfile) | 新增前置 builder stage `trivy-db`：装 trivy 0.77.0 → `trivy image --download-db-only --cache-dir /root/.cache/trivy`，失败 `|| exit 1`，并 `test -s .../db/trivy.db` 二次校验；运行镜像用 `COPY --from=trivy-db --chown=10002:10002 /root/.cache/trivy/db /app/.trivy-cache/db` 单层搬入（不做 cp，避免翻倍）；`ENV TRIVY_CACHE_DIR=/app/.trivy-cache`；COPY 后再 `test -s` 自证 |
| [app/runtime/trivy_db.py](../../ai-platform/app/runtime/trivy_db.py)（新增） | 纯读盘自检 `db_state()`（只认 `<cache>/db/trivy.db` 真实存在且非 0 字节；`age_days` 走 mtime）；`startup_check()`（幂等、落 `data/trivy_db_state.json`）；`decorate()`（缺库 + 镜像扫描 → `ok=false`/`error=tool_degraded` + 修复提示；过期 → 保留结果 + `db_age_days` + `warning`；**缺库/过期时的空结果一律降级，绝不报"0 漏洞"**）；`scan()`（经 engine-tools `/internal/tool/trivy`，缺库时连请求都不发）；CLI `python -m app.runtime.trivy_db` |
| `D:\projects\AIAS-docker\docker-compose.yml` | engine-tools 加 volume `${TRIVY_DB_HOST_DIR:-./volumes/trivy-cache}:/app/.trivy-cache`；ai-platform 加同名只读 volume → `/opt/trivy-db-override:ro`，并加 env `TRIVY_CACHE_OVERRIDE` / `TRIVY_DB_MAX_AGE_DAYS` |

库体积实测（真实数字，和 PHASE-4 里"约 200-300MB"的估计不符）：传输 146.66 MiB，解压后 `trivy.db` = **1,978,114,048 B（1.84 GiB）**；镜像 `aias/engine:7.0` 从 1.01GB → **3.35GB**。

### 1.2 实测命令与输出（宿主）

```text
> docker build -t aias/engine:7.0 D:\projects\AIAS\engine      # exit 0
> docker run --rm --entrypoint ls aias/engine:7.0 -l /app/.trivy-cache/db
total 1931760
-rw-r--r-- 1 sentinel sentinel        153 Dec  9 19:49 metadata.json
-rw-r--r-- 1 sentinel sentinel 1978114048 Dec  9 13:45 trivy.db
> docker run --rm --entrypoint trivy aias/engine:7.0 --version
Version: 0.77.0
Vulnerability DB:
  Version: 2
  UpdatedAt: 2026-12-09 13:20:02.076774632 +0000 UTC
  NextUpdate: 2026-12-10 13:20:02.076774263 +0000 UTC
```

验收集中在 `python scripts/e2e/verify_trivy_db.py`（宿主编排 + 容器内断言），尾部真实输出：

```text
[seed] {"seeded": false, "path": "D:\\projects\\AIAS-docker\\volumes\\trivy-cache\\db\\trivy.db", "size": 1978114048}
[PASS] TRIVY-01 node:14 离线库扫描 → ≥1 条真 CVE（含 CVE 号 + 严重度） -> {"rc": 0, "count": 1472, "sample": [{"id": "CVE-2021-37600", "severity": "MEDIUM", "package": "bsdutils", "installed": "1:2.33.1-0.1"}, {"id": "CVE-2024-28085", "severity": "LOW", ...}, {"id": "CVE-2022-1304", "severity": "HIGH", "package": "comerr-dev", ...}]}
[inner] phase=present present=True age_days=0 stale=False path=/opt/trivy-db-override/db/trivy.db
[PASS] TRIVY-00b 平台路径（engine-tools HTTP）真扫出 CVE 且带 db 元数据 -> {"count": 1472, "cve_count": 1468, "db_age_days": 0, "first": {"id": "CVE-2021-37600", ...}}
[inner] phase=missing present=False ...
[PASS] TRIVY-02 db 移走 → 自检缺失 + 扫描 tool_degraded（不是 0 漏洞） -> {"state_present": false, "error": "tool_degraded", "count": 0, "reason": "漏洞库缺失，无法给出 CVE；... (a) ... `trivy image --download-db-only` ... 不会返回 `0 漏洞`。"}
[PASS] TRIVY-02b db 移走后引擎侧 trivy 也真失败（不是悄悄 0 漏洞） -> {"rc": 1, "count": 0, "stderr": "FATAL ... DB error: database error: --skip-db-update cannot be specified on the first run"}
[PASS] TRIVY-02c db 目录已还原（present 回来） -> {"inner_rc": 0}
[inner] phase=stale present=True age_days=10 stale=True ...
[PASS] TRIVY-03 db mtime 10 天前 → 照常出结果 + db_age_days>=9 + warning -> {"age_days": 10, "stale": true, "count": 1472, "warning": "trivy 漏洞库已过期 10 天（阈值 7 天，mtime=2026-11-30T04:00:14）：结果可用但可能漏掉新 CVE ..."}
[restore] db_present=True size=1978114048 mtime=2026-12-09T21:45:28
[PASS] TRIVY-04 恢复现场后复扫仍 ≥1 条 CVE（finally 还原有效） -> {"rc": 0, "count": 1472, ...}
PASS=7 FAIL=0
```

启动自检落盘证据（容器内 `/app/data/trivy_db_state.json`，还原后重跑一次 `--state-only`）：

```json
{"checked_at": "2026-12-10T04:01:11", "pid": 642,
 "state": {"cache_dir": "/opt/trivy-db-override", "present": true, "size_bytes": 1978114048,
           "mtime_iso": "2026-12-09T21:45:28", "age_days": 0, "stale": false,
           "metadata": {"Version": 2, "NextUpdate": "2026-12-10T13:20:02.076774263Z"},
           "source": "override"}}
```

### 1.3 结论

- ① 烘焙：PASS（build 失败即失败；镜像里真有库，`trivy --version` 自报 db 版本/更新时间）。
- ① 实测：PASS（node:14 → 1472 条，示例 `CVE-2022-1304 HIGH`、`CVE-2021-37600 MEDIUM`）。
- ② 移库：PASS（自检 `present=false`；扫描 `ok=false`/`error=tool_degraded`；**引擎侧 trivy 也真失败**，双重证据说明"不报 0 漏洞"不是包装）。
- ③ 过期：PASS（`age_days=10`、`stale=true`、结果照出 1472 条、warning 带修复命令）。
- ④ 还原：PASS（`[restore]` 行：目录在、size 一致、mtime 回到 `2026-12-09T21:45:28`；复扫仍有 1472 条）。
- **DEGRADED（见 §6-B）**：agent 工具 `container_image_scan` 还没调用 `trivy_db.decorate()`，所以 `db_age_days`/`warning` 目前只在 `python -m app.runtime.trivy_db` 这条新路径上生效。

### 1.4 还原方式

```text
# 1) 撤掉 volume 与 env（AIAS-docker/docker-compose.yml 里 N-20 那几行），然后
docker compose -f docker-compose.yml up -d engine-tools ai-platform
# 2) 删宿主库目录（可选，gitignore 已忽略 volumes/）
Remove-Item -Recurse -Force D:\projects\AIAS-docker\volumes\trivy-cache
# 3) 回到旧镜像（若需要）
docker tag aias/engine:7.0 aias/engine:7.0-n20 ; docker compose up -d engine-tools
```

`volumes/trivy-cache/db` 是唯一被写过的宿主路径；容器其它位置无改动。

---

## 2. MCP 三层（N-21）

### 2.1 改了什么

| 文件 | 作用 |
|---|---|
| [config/mcp_builtin.json](../../ai-platform/config/mcp_builtin.json)（新增） | 内置清单：filesystem / git / postgres 的规范实现（command/env/transport）、工具面（`allow` / `read_only_tools` / `deny`）、`target`、**全部 `enabled=false`**；`env.AIAS_MCP_SERVER` 是身份标签（进程 ↔ 清单项唯一对齐依据） |
| [app/mcp/catalog.py](../../ai-platform/app/mcp/catalog.py)（新增） | 读清单（缺文件/坏 JSON/缺字段 → 空表=fail-closed）、`is_read_only()`、`as_servers()`、`enable_hint()`（命令原文） |
| [app/mcp/state.py](../../ai-platform/app/mcp/state.py)（新增） | 用户级启用位 `~/.aias/mcp_state.json`（`MCP_USER_STATE` 可改），原子写；**不碰仓库文件** |
| [app/mcp/enable.py](../../ai-platform/app/mcp/enable.py)（新增） | CLI `python -m app.mcp.enable <name>` / `--disable` / `--list` / `--status` / `--dump-config`；不在清单里的名字直接拒 |
| [app/mcp/gate.py](../../ai-platform/app/mcp/gate.py)（新增） | 三道判定：清单内 → 已启用 → engagement + 任务 scope（复用 pivot 的 `roe_decision`/`scope_decision` 读同一个 `/tasks/{id}/scope`）；`current_*` 读内核 contextvars |
| [app/mcp/audit.py](../../ai-platform/app/mcp/audit.py)（新增） | `mcp_call` / `mcp_denied` 事件：`args_hash` + `latency_ms` + `ok`，入队后由后台线程用 `TaskRuntimeClient.append_event` 落到 `task_event`（task_id 在**调用方上下文**里解析，后台线程没有 contextvars） |
| [app/mcp/client.py](../../ai-platform/app/mcp/client.py)（改） | `start()` 过 `decide_start`（拒绝 → `McpError` 里带"怎么启用"）；`request("tools/call")` 过 `decide_call` + 计时 + 审计；未带标签且不在清单的进程按"未纳管"放行（**既有 MCP_CONFIG 白名单语义不变**）；`env` 改为与 `os.environ` 合并（原来整体顶替会丢 PATH，server 起不来） |
| `docker-compose.yml` | ai-platform 加 `MCP_CONFIG` / `MCP_BUILTIN_CONFIG=/app/config/mcp_builtin.json` 与 `ai-platform/config:/app/config:ro`（`config/` 不在镜像里，必须挂） |

### 2.2 实测（`docker exec -w /app -e PYTHONPATH=/app aias-ai python scripts/e2e/verify_mcp.py`）

```text
[PASS] MCP-01 默认未启用：mcp_call 拒绝且给出启用命令原文 -> {"error": "mcp_error", "reason": "mcp_disabled: MCP server `filesystem` 未启用：内置清单默认 enabled=false\nMCP server `filesystem` 未启用（内置清单默认 enabled=false）。启用方式：\n  cd ai-platform && python -m app.mcp.enable filesystem\n  容器内：docker exec -w /app -e PYTHONPATH=/app aias-ai ..."}
[PASS] MCP-02 启用 filesystem：只读工具可调，写类工具被拒 -> {"cli_rc": 0, "cli_out": "已启用 filesystem（state: /tmp/n21_mcp_state.json）", "read_ok": true, "write_error": "mcp_error", "write_reason": "engagement_required: 工具 `edit_file` 不是只读：没有 engagement 时只允许只读工具（filesystem 读 / git log）"}
[PASS] MCP-03 无 engagement 调 postgres：拒绝 + 写 mcp_denied 事件 -> {"error": "mcp_error", "denied_events": [{"code": "engagement_required", "server": "postgres", "args_hash": "28000413262d3cf9", "reason": "MCP server `postgres` 不是只读（含写类工具），必须绑定 engagement 才能连 ..."}]}
[PASS] MCP-04 每次调用写 task_event(mcp_call)，含 args_hash + latency_ms -> {"gate_result": true, "events": [{"ok": true, "tool": "echo", "server": "postgres", "args_hash": "a537cb7543f75aec", "latency_ms": 0}]}
[PASS] MCP-04b 绑定 engagement + 目标在 scope 内：非只读 server 放行 -> {"ok": true, "reason": "通过 MCP server postgres 调用 echo 成功（策略已放行）"}
[PASS] MCP-05 清单外 server：拒绝连接（fail-closed 不变） -> {"error": "policy_denied", "reason": "MCP server 不在白名单: kubernetes（已配置: ['filesystem', 'git', 'postgres']）"}
[PASS] MCP-06 危险工具名不会因为本次改动被放行 -> {"error": "policy_denied"}
[cleanup] tasks=2 engagements=1 main_task_rows_left=2
PASS=7 FAIL=0
```

`main_task_rows_left` 非 0 是**并行 agent** 的任务（全是 `http://127.0.0.1:18182/`），本脚本建的两个任务已删净。

### 2.3 结论

PASS 5/5（+2 条附加：MCP-04b 正向放行、MCP-06 危险工具仍拒）。要点：

- "默认未启用"不是沉默失败：错误里给出 `cd ai-platform && python -m app.mcp.enable filesystem` 原文；
- 只读/写类分界在**工具级**（`read_only_tools`），不是"整个 server 一刀切"；
- 授权绑定用**任务 scope + ROE**（后端真接口），超 scope / 查不到 scope 一律回 `out_of_scope`（fail-closed）；
- 审计走 `task_event`，字段 `{server, tool, args_hash, ok, latency_ms}`，拒绝另写 `mcp_denied`。

### 2.4 还原方式

```text
# 用户级 state（唯一写入的用户目录）：删掉或停用
python -m app.mcp.enable --disable filesystem
python -m app.mcp.enable --disable postgres
Remove-Item $HOME\.aias\mcp_state.json
# 容器内的临时 state（验收脚本自己写在 /tmp）
docker exec aias-ai rm -f /tmp/n21_mcp_state.json /tmp/n21_catalog.json /tmp/n21_mcp_servers.json
```

---

## 3. pivot 放开 POST/PUT/PATCH（N-25 前半）

### 3.1 改了什么

[app/runtime/pivot.py](../../ai-platform/app/runtime/pivot.py)：

- `CHANNEL_METHODS = ("GET","HEAD","POST","PUT","PATCH")`；`DESTRUCTIVE_METHODS = ("DELETE","TRACE","CONNECT")` 仍默认拒，返回 `method_not_supported_by_channel` + `destructive=true` + `allowed_methods`；
- body 三种编码：`json_body` → `application/json`；`form` → `x-www-form-urlencoded`；`body` → raw（`content_type` 可覆盖）；GET/HEAD 带 body → `body_not_allowed_for_method`；`MAX_BODY=64KB` 上限；
- 结果里多带 `method` / `body_encoding` / `request_body_bytes`；
- 只有真带 body 才传 `content=`（GET/HEAD 的调用形状与旧版逐字一致，既有测试替身不受影响）；
- 无 channel 仍先返回 `channel_id_required`（负向不回归）。

### 3.2 实测（容器内，真 backend + 真 scope/ROE + 18206 回显靶场）

```text
[PASS] PIVOT-01 POST 到回显入口 → 200 且 body 原样回显 -> {"status": 200, "method": "POST", "encoding": "raw", "preview": "marker=n25-post-d7fc7246&role=admin"}
[PASS] PIVOT-02 PUT（json body）→ 200 且回显 json -> {"status": 200, "encoding": "json", "preview": "{\"marker\": \"n25-post-d7fc7246\", \"role\": \"admin\"}"}
[PASS] PIVOT-03 DELETE 仍被拒（destructive=true，未发出请求） -> {"error": "method_not_supported_by_channel", "reason": "通道只代理 ['GET', 'HEAD', 'POST', 'PUT', 'PATCH']；DELETE 是破坏性方法，默认拒绝"}
[PASS] PIVOT-04 无 channel 调 pivot_exec → 仍报 channel_id_required -> {"error": "channel_id_required", "reason": "pivot_exec needs a channel_id from pivot_open"}
[PASS] PIVOT-05 PATCH（form body）→ 200 且编码为 form -> {"encoding": "form", "preview": "marker=n25-post-d7fc7246&op=patch"}
[cleanup] tasks=1 engagements=1 main_task_rows_left=3
PASS=5 FAIL=0
```

### 3.3 结论

PASS。PIVOT-01/02/03/04 与 PHASE-4 §4.3 的四条一一对应；PATCH 作为附加项（§4.3 没单列，但 N-25 要求"放开 POST/PUT/PATCH"）。

### 3.4 说明：改了一条既有测试断言（已在此披露）

`tests/test_pivot_tools.py::test_exec_channel_rejects_write_methods` 断言"POST/PUT/PATCH 必须被拒"——这条断言正是 N-25 要推翻的旧契约。改为 `test_exec_channel_rejects_destructive_methods`：`DELETE/CONNECT/TRACE` 仍必须**在发请求之前**被拒且 `destructive=true`（"不支持的动词一个请求都不许发出去"的原断言保留）。写方法放开的正面用例在新文件 `tests/test_pivot_post.py`。这不是"改断言凑绿"，而是契约变更后测试必须跟随；如不同意，回滚这一个函数即可（其它代码不受影响）。

---

## 4. pivot 第二层：单次协议请求（N-25 后半）

### 4.1 改了什么

| 文件 | 内容 |
|---|---|
| [app/runtime/proto_once.py](../../ai-platform/app/runtime/proto_once.py)（新增） | `OnceConnection`（一条 TCP，只准 `send_once` 一次，第二次必抛 `ProtoClosed`）；`gopher_once`；`redis_once`（RESP 编解码 + `RespReader`）；`mysql_read_file`（pymysql 单连接，`LOAD_FILE` 或 `sql:` 前缀查询）；`as_event()`；全部结构化返回，永不抛 |
| `app/runtime/pivot.py` | 新增 `exec_proto()` 与 `exec_channel(mode="proto", proto=gopher|redis|mysql, ...)` 挂载点：先 ROE → egress → **任务 scope**（把 `host:port` 拼成 `http://host:port/` 走既有 `check_target`），再发一次，最后写 `proto_once` 事件 |

### 4.2 实测（`python scripts/e2e/verify_proto.py`，宿主起真 redis 18207，容器内跑断言）

```text
[redis] {"started": true, "container": "proto-redis", "port": 18207}
PROTO_KEY=n25:ad8f15fe
[PASS] PROTO-01 gopher 单次请求写 redis key（真协议） -> {"ok": true, "sent": 47, "recv": 5, "preview": "+OK\\r\\n"}
[PASS] PROTO-02 mysql_read_file 单次连接读到已知表内容 -> {"ok": true, "content": "6"}          # SELECT COUNT(*) FROM mysql.user
[info] LOAD_FILE('/etc/passwd') → ok=True null=True preview=''                                   # secure_file_priv=NULL，属预期
[PASS] PROTO-03 第二次请求必须失败（单次连接，不建持久隧道） -> {"second_error": "单次协议请求：本条连接已经用完并关闭，第二次请求必须失败（要再发请新建一次 OnceConnection；本层不维护会话）"}
[PASS] PROTO-04 目标无服务：明确 refused/timeout，且不挂住 -> {"error": "proto_error", "reason": "host.docker.internal:18299 拒绝连接", "elapsed_s": 0.07}
[PASS] PROTO-05 redis_once 用 RESP 发一次、读回一个回复 -> {"ok": true, "reply": "resp-ok", "sent": 83, "recv": 18}
[PASS] PROTO-06 每次 proto 调用写 task_event(proto_once)，含 bytes_sent/bytes_recv -> {"count": 4, "sample": [{"proto": "gopher", "target": "host.docker.internal:18207", "bytes_sent": 47, "bytes_recv": 5}, {"proto": "mysql", "target": "mysql:3306", "bytes_sent": 31, "bytes_recv": 1}]}
[cleanup] tasks=1 engagements=1 main_task_rows_left=3
INNER PASS=6 FAIL=0
[PASS] PROTO-01b redis-cli 核对 key 存在：n25:ad8f15fe -> {"value": "gopher-ok", "rc": 0}
[PASS] PROTO-01b redis-cli 核对 key 存在：n25:resp:cbab5b -> {"value": "resp-ok", "rc": 0}
[PASS] PROTO-inner 容器内协议层断言全绿 -> {"rc": 0}
[cleanup] 已删除 redis 容器 proto-redis
PASS=3 FAIL=0
```

"第二次请求必须失败"的含义（写进报告的正式口径）：**本层不维护会话**。一次调用 = 一条连接 + 一次收发 + 立即关闭；再想发就必须新建一条连接（新的一次请求）。`OnceConnection.send_once` 的第二次调用一定 `ProtoClosed`，所以"SSRF→Redis 连续交互"这种用法在这里**故意做不到**——需要它的场景应另立工具，而不是在本层偷偷加状态。

### 4.3 结论

PASS。①gopher 写 key（redis-cli 二次核对）②mysql 读已知表 ③第二次请求失败 ④无服务快速拒绝，四条全部真跑。

### 4.4 还原方式

```text
docker rm -f proto-redis          # 脚本 finally 已自动删；手动兜底
# 任务/交战行由脚本 pymysql 直连清理（tasks=1 engagements=1 已删）
```

---

## 5. 事件/接口接线

- `proto_once`：`pivot.exec_proto` → `_emit_event()` → `TaskRuntimeClient.append_event(task_id, "proto_once", {proto,target,bytes_sent,bytes_recv,ok,error,elapsed_ms})`。
- `mcp_call` / `mcp_denied`：`app/mcp/audit.py` → 队列 + 后台线程 → 同一个 `append_event`。
- 没有新表、没有第二套事件存储；两处都复用 `POST /api/internal/v1/tasks/{id}/events`。
- 落库证据：上面的 `PROTO-06` / `MCP-04` 断言都是**直接查 `task_event` 表**读出来的，不是读内存。

---

## 6. 残留与需要你决策的两处补丁（DEGRADED）

这两处都在**不在我可改清单**的文件里（`app/agent/pivot_tools.py`、`app/agent/platform_tools.py`）。代码已就位，只差各自 4~6 行转发。

**A. `pivot_exec` 工具层未转发 `mode/proto/body`** → `pivot_exec(mode="proto")` 从工具入口进不来（`app/runtime/pivot.py::exec_channel` 已支持，测试与验收集直接调用它验证）。

```python
# app/agent/pivot_tools.py — TOOL_PIVOT_EXEC["function"]["parameters"]["properties"] 追加
"mode": {"type": "string", "enum": ["http", "proto"], "description": "http (default) or single-shot proto"},
"proto": {"type": "string", "enum": ["gopher", "redis", "mysql"]},
"proto_target": {"type": "string", "description": "host:port for mode=proto"},
"payload": {"type": "string", "description": "gopher raw payload"},
"commands": {"type": "array", "description": "redis RESP commands, e.g. [[\"SET\",\"k\",\"v\"]]"},
"db_user": {"type": "string"}, "db_passwd": {"type": "string"}, "db_path": {"type": "string"},
"body": {"type": "string"}, "json_body": {"type": "object"}, "form": {"type": "object"},
"content_type": {"type": "string"},

# _pivot_exec() 里 exec_channel(...) 调用追加
mode=str(args.get("mode") or "http"), proto=str(args.get("proto") or ""),
proto_target=str(args.get("proto_target") or ""), payload=args.get("payload"),
commands=args.get("commands"), db_user=str(args.get("db_user") or ""),
db_passwd=str(args.get("db_passwd") or ""), db_path=str(args.get("db_path") or ""),
body=args.get("body"), json_body=args.get("json_body"), form=args.get("form"),
content_type=str(args.get("content_type") or ""),
```

（另注：`_pivot_exec` 目前对 `mode="proto"` 会先卡在 `channel_id_required`——proto 不需要 channel。若采纳上面的补丁，请把 channel 检查改成 `if mode != "proto" and not channel_id: ...`。）

**B. `container_image_scan` 未调用 `trivy_db.decorate()`** → agent 工具拿不到 `db_age_days`/`warning`（缺库时仍由既有 `exit_code != 0` 兜成 `tool_degraded`，所以**不会**误报"0 漏洞"，只是少了元数据）。

```python
# app/agent/platform_tools.py — container_image_scan() 里
from app.runtime.trivy_db import decorate, startup_check
...
result = normalize_trivy(payload)          # 既有
result = decorate({**result, "target_type": body["target_type"]},
                  target_type=body["target_type"])
```

其余需要知道的：

- **库体积**：1.98GB（不是 200-300MB），镜像 3.35GB。若嫌大，可以把 db 留在宿主 volume 里、镜像不烘焙（去掉 COPY 那两行即可），代价是"裸跑镜像"退化为缺库 → 显式 degraded。
- **volume 会盖住镜像内的库**（bind mount 语义）：空目录必须 seed，否则 trivy 立刻缺库。`verify_trivy_db.py` 的 `seed_volume()` 已做幂等 seed；部署时等价命令见 §7。
- **`docker-compose.engine-tools.yml` 未改**：该文件自身注释声明"保留成空壳，不要在这里重新定义 engine-tools，否则会和基础文件形成第二份定义"。在那里加 volume 恰好违反它的约定，所以 N-20 的 volume 只加在 `docker-compose.yml`。
- 并发 agent：验收期间主库里有别的任务（`http://127.0.0.1:18182/`），我的脚本 cleanup 只删自己建的行；最终"主库 task=0"要在所有 agent 收工后统一确认。

---

## 7. 还原手册（按顺序）

```text
# N-20
Remove-Item -Recurse -Force D:\projects\AIAS-docker\volumes\trivy-cache
# 从 AIAS-docker/docker-compose.yml 删掉 N-20 的 volume/env（engine-tools 的 volumes、ai-platform 的
# /opt/trivy-db-override、TRIVY_CACHE_OVERRIDE、TRIVY_DB_MAX_AGE_DAYS），engine/Dockerfile 回退 trivy-db stage
docker compose -f docker-compose.yml up -d engine-tools ai-platform
# 若要重新 seed（保留 volume 的情况）：
docker run --rm -v D:\projects\AIAS-docker\volumes\trivy-cache:/seed --entrypoint cp aias/engine:7.0 -a /app/.trivy-cache/db /seed/db

# N-21
Remove-Item $HOME\.aias\mcp_state.json            # 用户级启用位
# compose 删 MCP_CONFIG / MCP_BUILTIN_CONFIG / ai-platform/config 挂载，然后
docker compose -f docker-compose.yml up -d ai-platform

# N-25
docker rm -f proto-redis                          # 若残留
docker exec aias-ai rm -f /tmp/n21_mcp_state.json /tmp/n21_catalog.json /tmp/n21_mcp_servers.json
```

---

## 8. 测试

```text
> cd D:\projects\AIAS\ai-platform
> python -X utf8 -m pytest tests/test_proto_once.py tests/test_pivot_post.py tests/test_mcp_layers.py tests/test_trivy_db_state.py -q
77 passed, 5 warnings in 15.23s

> python -X utf8 -m pytest tests/test_mcp_client.py tests/test_pivot_tools.py tests/test_p12d_mechanisms_platform.py tests/test_runtime_args_compile.py tests/test_egress.py -q
74 passed in 1.70s
```

（5 条 warning 是 pivot 里既有的 `httpx` per-request cookies 弃用提示，改动前就在。）

---

## matrix items

> 约定：`cwd` 相对仓库根 `D:\projects\AIAS`；命令里只用 `>` 重定向之外的普通参数，不含 `;` `&&` `||`；`expect.contains` 为 ASCII 子串（大小写敏感）。
> 说明：TRIVY-01..04 共用同一条命令（一次运行覆盖四个断言，单次约 3~4 分钟，因为要对 `node:14` 真扫三遍）；MCP/PIVOT/PROTO 同理。

- TRIVY-01
  - title: trivy image scan with baked offline DB returns real CVEs (id and severity)
  - level: L3
  - kind: cmd
  - cwd: .
  - command: python scripts/e2e/verify_trivy_db.py
  - expect: {"exit": 0, "contains": ["TRIVY-01", "CVE-", "severity"]}

- TRIVY-02
  - title: missing trivy DB returns tool_degraded instead of zero vulnerabilities
  - level: L3
  - kind: cmd
  - cwd: .
  - command: python scripts/e2e/verify_trivy_db.py
  - expect: {"exit": 0, "contains": ["TRIVY-02", "tool_degraded", "download-db-only"]}

- TRIVY-03
  - title: stale trivy DB still returns findings plus db_age_days and warning
  - level: L3
  - kind: cmd
  - cwd: .
  - command: python scripts/e2e/verify_trivy_db.py
  - expect: {"exit": 0, "contains": ["TRIVY-03", "db_age_days", "stale"]}

- TRIVY-04
  - title: trivy DB state restored after acceptance run and scan still finds CVEs
  - level: L3
  - kind: cmd
  - cwd: .
  - command: python scripts/e2e/verify_trivy_db.py
  - expect: {"exit": 0, "contains": ["TRIVY-04", "restore", "PASS=7 FAIL=0"]}

- MCP-01
  - title: MCP server disabled by default and error carries the enable command
  - level: L3
  - kind: cmd
  - cwd: .
  - command: docker exec -w /app -e PYTHONPATH=/app aias-ai python scripts/e2e/verify_mcp.py
  - expect: {"exit": 0, "contains": ["MCP-01", "mcp_disabled", "app.mcp.enable"]}

- MCP-02
  - title: enabled read-only MCP server allows read tools and denies write tools
  - level: L3
  - kind: cmd
  - cwd: .
  - command: docker exec -w /app -e PYTHONPATH=/app aias-ai python scripts/e2e/verify_mcp.py
  - expect: {"exit": 0, "contains": ["MCP-02", "engagement_required", "read_ok"]}

- MCP-03
  - title: MCP write server without engagement is denied and emits mcp_denied
  - level: L3
  - kind: cmd
  - cwd: .
  - command: docker exec -w /app -e PYTHONPATH=/app aias-ai python scripts/e2e/verify_mcp.py
  - expect: {"exit": 0, "contains": ["MCP-03", "denied_events", "engagement_required"]}

- MCP-04
  - title: every MCP tool call writes task_event mcp_call with args_hash
  - level: L3
  - kind: cmd
  - cwd: .
  - command: docker exec -w /app -e PYTHONPATH=/app aias-ai python scripts/e2e/verify_mcp.py
  - expect: {"exit": 0, "contains": ["MCP-04", "args_hash", "latency_ms"]}

- MCP-05
  - title: MCP server absent from the catalog is refused (fail-closed)
  - level: L3
  - kind: cmd
  - cwd: .
  - command: docker exec -w /app -e PYTHONPATH=/app aias-ai python scripts/e2e/verify_mcp.py
  - expect: {"exit": 0, "contains": ["MCP-05", "policy_denied", "kubernetes"]}

- PIVOT-01
  - title: pivot channel proxies POST and echoes the request body
  - level: L3
  - kind: cmd
  - cwd: .
  - command: docker exec -w /app -e PYTHONPATH=/app -e ALLOW_INTERNAL_TARGETS=1 aias-ai python scripts/e2e/verify_pivot.py
  - expect: {"exit": 0, "contains": ["PIVOT-01", "POST", "200"]}

- PIVOT-02
  - title: pivot channel proxies PUT with json body
  - level: L3
  - kind: cmd
  - cwd: .
  - command: docker exec -w /app -e PYTHONPATH=/app -e ALLOW_INTERNAL_TARGETS=1 aias-ai python scripts/e2e/verify_pivot.py
  - expect: {"exit": 0, "contains": ["PIVOT-02", "json", "role"]}

- PIVOT-03
  - title: pivot channel still rejects DELETE as destructive
  - level: L3
  - kind: cmd
  - cwd: .
  - command: docker exec -w /app -e PYTHONPATH=/app -e ALLOW_INTERNAL_TARGETS=1 aias-ai python scripts/e2e/verify_pivot.py
  - expect: {"exit": 0, "contains": ["PIVOT-03", "method_not_supported_by_channel", "destructive"]}

- PIVOT-04
  - title: pivot exec without channel still reports channel_id_required
  - level: L3
  - kind: cmd
  - cwd: .
  - command: docker exec -w /app -e PYTHONPATH=/app -e ALLOW_INTERNAL_TARGETS=1 aias-ai python scripts/e2e/verify_pivot.py
  - expect: {"exit": 0, "contains": ["PIVOT-04", "channel_id_required"]}

- PROTO-01
  - title: gopher single-shot request writes a redis key verified by redis-cli
  - level: L3
  - kind: cmd
  - cwd: .
  - command: python scripts/e2e/verify_proto.py
  - expect: {"exit": 0, "contains": ["PROTO-01", "gopher-ok", "redis-cli"]}

- PROTO-02
  - title: mysql_read_file reads a known table over a single connection
  - level: L3
  - kind: cmd
  - cwd: .
  - command: python scripts/e2e/verify_proto.py
  - expect: {"exit": 0, "contains": ["PROTO-02", "mysql", "content"]}

- PROTO-03
  - title: second request on the same single-shot connection must fail
  - level: L3
  - kind: cmd
  - cwd: .
  - command: python scripts/e2e/verify_proto.py
  - expect: {"exit": 0, "contains": ["PROTO-03", "session_closed"]}

- PROTO-04
  - title: proto target without service fails fast with refused or timeout
  - level: L3
  - kind: cmd
  - cwd: .
  - command: python scripts/e2e/verify_proto.py
  - expect: {"exit": 0, "contains": ["PROTO-04", "proto_error", "elapsed_s"]}
