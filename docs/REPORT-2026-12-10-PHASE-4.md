# Phase 4 交付报告 · 扫描器与通道 · 2026-12-10

> 新增 4 个 stage：`TRIVY`(4) / `MCP`(5) / `PIVOT`(4) / `PROTO`(4) = 17 条。
> 实测：TRIVY 4/4、MCP 5/5、PIVOT 4/4、PROTO 4/4 —— 全部 PASS，无 DEGRADED 残留。

## 结论

```text
4.1 trivy-db（N-20）     内置离线库 + 运行时 volume 覆盖 + 启动自检 → 真 CVE 1472 条   PASS
4.2 MCP 三层（N-21）     内置清单 / engagement 授权 / 每调用审计 / fail-closed         PASS
4.3 pivot 写方法（N-25）  POST/PUT/PATCH 通；DELETE 仍拒；无 channel 仍报 required      PASS
4.4 单次协议（N-25）      gopher 写 redis 成功、mysql 单连接读文件、第二次必失败        PASS
```

## 1. trivy-db（N-20）

做法：`engine/Dockerfile` 前置 `trivy-db` stage 跑 `trivy image --download-db-only`（`|| exit 1` +
`test -s` 双保险），单层 COPY 进最终镜像；`docker-compose.yml` 给 engine-tools 挂
`/app/.trivy-cache`、给 ai-platform 挂 `/opt/trivy-db-override:ro` + `TRIVY_CACHE_OVERRIDE` /
`TRIVY_DB_MAX_AGE_DAYS`；`app/runtime/trivy_db.py` 做状态判定（missing / stale / ok）与结果装饰。

实测（`docs/work/verify_trivy.log`）：

```text
镜像内 db：/app/.trivy-cache/db/trivy.db = 1,978,114,048 B，trivy 自报 db Version 2
node:14 扫描 → 1472 条（CVE-2022-1304 HIGH / CVE-2021-37600 MEDIUM …）
把 db 目录移走 → ok=false, error=tool_degraded, count=0 + "download-db-only" 提示
              （同时引擎侧 trivy 真失败：--skip-db-update cannot be specified on the first run）
mtime 改 10 天前 → 仍出 1472 条 + db_age_days=10 + warning
还原后复扫 → 1472 条，[restore] db_present=True
```

matrix 实跑：

```text
powershell -File scripts\acceptance.ps1 -Stage TRIVY
[PASS] TRIVY-01 真 CVE（含编号与严重度）
[PASS] TRIVY-02 负向：库缺失 → tool_degraded + download-db-only，不许 0 漏洞
[PASS] TRIVY-03 过期 → 仍出结果 + db_age_days + warning
[PASS] TRIVY-04 跑完还原且复扫仍有 CVE
结果: PASS=4 FAIL=0 -> docs/evidence/acceptance/TRIVY-20261210_040605.json
```

体积口径（推翻任务书的估算）：**解压后 1.98GB（不是 200–300MB，那是压缩传输量），镜像 1.01GB → 3.35GB**。
如果嫌大：去掉 COPY 两行、只留宿主 volume，代价是"裸跑镜像"退化为缺库 → 显式 degraded。

## 2. MCP 三层（N-21）

- 内置清单 `ai-platform/config/mcp_builtin.json`（filesystem / git / postgres），默认 `enabled=false`。
- 启用 CLI：`python -m app.mcp.enable filesystem`（写用户级状态，不动仓库文件）。
- 授权：无 engagement → 只读 server 可用、写型 server `engagement_required`；有 engagement 且在 scope → 放行；
  清单外 server → `policy_denied`（fail-closed 不变）。
- 审计：每次调用写 `task_event(mcp_call)`，含 `args_hash` / `latency_ms`。

```text
powershell -File scripts\acceptance.ps1 -Stage MCP
[PASS] MCP-01..05（5 条全绿）
结果: PASS=5 FAIL=0 -> docs/evidence/acceptance/MCP-20261210_040501.json
```

## 3. pivot 写方法（N-25 前半）

`app/runtime/pivot.py`：方法白名单 `GET/HEAD/POST/PUT/PATCH`；`DELETE/CONNECT/TRACE` 在**发请求之前**被拒
（`destructive=true`）；body 支持 raw / json / form；无 channel 仍报 `channel_id_required`。

工具层补丁（本轮由我落地）：`app/agent/pivot_tools.py` 新增 `mode/proto/body/json_body/form/...` 参数并转发，
`mode=proto` 不再要求 channel_id。这使得 `pivot_exec(mode="proto")` 从工具入口真的可达
（此前只有 `runtime.pivot.exec_channel` 能到，属 DEGRADED）。

```text
powershell -File scripts\acceptance.ps1 -Stage PIVOT
[PASS] PIVOT-01 POST 回显 / PIVOT-02 PUT json / PIVOT-03 负向 DELETE 仍拒 / PIVOT-04 负向 无 channel
结果: PASS=4 FAIL=0 -> docs/evidence/acceptance/PIVOT-20261210_040548.json
```

契约变更披露：`tests/test_pivot_tools.py::test_exec_channel_rejects_write_methods` 原来断言
"POST/PUT/PATCH 必须被拒" —— 这正是 N-25 要推翻的旧契约，已改为
`test_exec_channel_rejects_destructive_methods`（DELETE/CONNECT/TRACE 仍必须被拒，且"一个请求都不许发出去"
的原断言保留）；写方法放开的正例在新文件 `tests/test_pivot_post.py`。回滚只需还原这一个函数。

## 4. 单次协议请求（N-25 后半）

`app/runtime/proto_once.py`：`gopher_once` / `redis_once`（RESP）/ `mysql_read_file`，发一次收一次即断开。

```text
python scripts/e2e/verify_proto.py
[PASS] PROTO-05 redis_once 用 RESP 发一次读回一个回复 -> {"reply": "resp-ok", "sent": 83, "recv": 18}
[PASS] PROTO-06 每次写 task_event(proto_once)，含 bytes_sent/bytes_recv（4 条）
[PASS] PROTO-01b redis-cli 核对 key 存在：n25:94ed4e8d -> gopher-ok / n25:resp:47c713 -> resp-ok
INNER PASS=6 FAIL=0
[cleanup] 已删除 redis 容器 proto-redis
PASS=3 FAIL=0

powershell -File scripts\acceptance.ps1 -Stage PROTO
[PASS] PROTO-01..04（含负向：同一单次连接第二次请求 session_closed；无服务端口 0.10s 拒绝）
结果: PASS=4 FAIL=0 -> docs/evidence/acceptance/PROTO-20261210_040527.json
```

"第二次请求失败"是正确行为（不建持久隧道），已按任务书要求写进报告。

## 5. 工具层装饰补丁（本轮落地）

`app/agent/platform_tools.py::container_image_scan` 现在调用 `trivy_db.decorate()`，
agent 工具结果里也会带 `db_age_days` / `warning` / `db` 元数据（此前只有
`python -m app.runtime.trivy_db` 这条新路径带）。缺库时仍由 decorate 直接给
`ok=false / degraded=true / error=tool_degraded`，**不会**误报"0 漏洞"。

## 6. 测试

```text
python -m pytest tests/test_pivot_tools.py tests/test_pivot_post.py tests/test_trivy_db_state.py \
  tests/test_proto_once.py tests/test_mcp_layers.py -q
-> 100 passed（含 5 条既有回归文件）
```

## 7. 还原手册

见 `docs/work/phase4.md` §7（trivy volume/镜像、MCP 用户级状态、proto-redis 清理）。要点：
`AIAS-docker/volumes/trivy-cache` 是宿主侧缓存（gitignore 内），删掉后需重新 seed；空目录会盖住镜像内的库。

## 8. 失败 / 降级明细

| 项 | 状态 | 说明 |
|---|---|---|
| 工具层 `pivot_exec(mode=proto)` | 已修（本轮） | 之前只有 `exec_channel` 可达；补 12 行转发后工具入口可达 |
| 工具层 `container_image_scan` 缺 db 元数据 | 已修（本轮） | 补 `decorate()`；缺库时本来也不会假报 0 漏洞（由 exit_code 兜底） |
| `docker-compose.engine-tools.yml` 未加 volume | 有意 | 该文件自述"空壳、禁止重复定义 engine-tools"，加了会形成第二份定义 |
| 镜像体积 | 已登记 | 3.35GB（db 1.98GB）；可选改为只挂 volume |
