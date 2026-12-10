# B7-4 测试基建三小条 · 证据

日期：2026-12-11　执行：qa-b7　范围：`AIAS/ai-platform/tests`、`AIAS-docker/docker-compose.yml`（ai-platform 服务一行挂载）、`AIAS/docs`

| 条目 | 处置 | 关键数字 | 证据文件 |
|---|---|---|---|
| N-31 G-04 抖动 | 加 ready 探测 + 读完未读请求体，删掉"重试一次"补丁 | 改前 600 次并发触发 97 次 `[g04-retry]`；改后 600 次 0 失败 0 重试 | `stress-old-code.log`、`stress-new-code.log`、`old-retries.jsonl`、`matrix-run-1..3.log`、`host-pytest-full-g04*.log` |
| N-41 容器内 21 skip | `docker-compose.yml` 的 ai-platform 服务加 `${SOURCE_DIR:-../AIAS}/labs:/app/labs:ro` | skip 23 → 2；passed 1787 → 1809；那 4 个文件容器内 72 passed / 0 skipped | `container-pytest-before.log`、`container-pytest-after.log`、`container-labs-files-only.log`、`container-labs-mount.txt` |
| N-17 旧靶场引用 | `test_bench_p6.py` 里 `sx-lab-web` 的 opt-in 开关改成显式 skip + 原因（现役靶场已核实为 `labs/L1` / `lab-l1:18100`） | `pytest -q tests/test_bench_p6.py` = 19 passed / 2 skipped，无旧靶场噪声 | `bench-p6.log` |

## N-31

- 根因（实测确认，不是"启动慢"）：`test_graphql_non_json_endpoint_is_explained` 的 `/page` handler
  只回 HTML、不读 POST 体；`http.server` 关闭一个还有未读数据的 socket 时内核发 RST 而不是 FIN，
  客户端可能连已收到的响应一起丢掉 → `ReadError`。
- 改动（`ai-platform/tests/test_authz_tools.py`）：
  1. `local_server()` 起线程后先做 ready 探测：`_wait_until_ready()` 轮询内置 `/__ready__`，
     最多 5s、间隔 20ms，不 ready 就抛 `RuntimeError`（不把半启动的 server 交给用例）；
  2. `_Router._drain_request_body()` 在关闭前读完 handler 没读的请求体；
  3. 删掉 `_record_retry()` / `test_retry_is_observable` 与用例里的"读失败再跑一次"补丁，
     换成 `test_local_server_is_ready_before_handoff` / `test_ready_probe_really_times_out_on_dead_port`。
- 对照实测（同一台机器、4 线程 × 150 次 = 600 次，脚本 `stress_g04_ready_probe.py`）：
  - 改前（`old_test_authz_tools_head.py`，即 HEAD 版本）：97 次 `[g04-retry]`（`old-retries.jsonl` 97 行），
    其中若干次重试仍失败 → 退出码 1；
  - 改后：`runs=600 failures=0`，`docs/evidence/acceptance/g04-retries.jsonl` 字节数前后不变（403）。
- 矩阵闸门连跑 3 次：`summary: PASS=7 FAIL=0`，exit=0（`matrix-run-1..3.log`）。
- 宿主全量（G-04 等价）：`1778 passed, 36 skipped, 0 failed`，日志里 `g04-retry` 出现 0 次；
  基线（`docs/acceptance/known-red.json`：passed≥1473 / skipped≤36）未漂移。

## N-41

- 改动（`AIAS-docker/docker-compose.yml`，ai-platform 服务 volumes，仅一行挂载 + 3 行注释）：
  `${SOURCE_DIR:-../AIAS}/labs:/app/labs:ro`（宿主 `D:\projects\AIAS\labs` → 容器 `/app/labs`，只读）。
- 生效方式：`cd AIAS-docker; docker compose up -d ai-platform`（未 `--build`）。
  实测容器 label `config-hash=e046c53c…`、mount `D:\projects\AIAS\labs -> /app/labs rw=False`。
- 容器内那 4 个文件：`72 passed in 7.58s`（宿主同样 72 passed）。
- 全量对比（`docker exec aias-ai python -m pytest -q`）：
  - 挂载前：`3 failed, 1787 passed, 23 skipped`（21 条 labs skip）
  - 挂载后：`3 failed, 1809 passed, 2 skipped`（0 条 labs skip；剩 2 条与本条无关：
    `test_report_pdf` 无 pypdf、`test_bench_p6` 旧靶场 bench）
  - 那 3 条 failed 是容器内既有的 `test_mcp_layers`（`MCP server closed stdout`，容器没有
    stdio MCP fixture 依赖），挂载前后同一条，不是本批引入。
- 挂载是 `:ro`；这几个用例要写的文件都落在 pytest `tmp_path`，不会写宿主。

## N-17

- 核实：现役靶场是 `labs/L1` —— 容器 `aias-lab-l1`、容器内 `http://lab-l1:18100`、
  宿主 `127.0.0.1:18100`、启动 `scripts/labs/start_lab_l1.ps1`、健康检查 `/healthz`
  （`labs/L1/README.md`、`labs/L1/docker-compose.lab-l1.yml`）。
- 但它不能直接顶替 `sx-lab-web`：`app/bench/p5_api_real.py` 的 5 条用例按 sx-lab-web 契约写
  （`POST /login alice/alice123`、`GET /api/profile?user_id=2` 读 bob、`GET /api/admin` 拒绝），
  L1 只有 GraphQL / JWT / OAuth / JS 提取 / 盲 SSRF 端点。改 `app/bench` 不在 B7-4 范围，
  所以选"显式 skip + 写清原因"，并删掉探已不存在主机的 `P5_REAL_LAB` 开关。
- 结果：`pytest -q tests/test_bench_p6.py` → `19 passed, 2 skipped`，无 "fixture not found" /
  "no such host" 噪声（`bench-p6.log`）。

## 备注（并发副作用，如实记录）

- 宿主全量（G-04 等价）跑了 2 次完整读数：`host-pytest-full-g04.log` 与 `...-run2.log`，
  都是 `1778 passed, 36 skipped, 0 failed`、`g04-retry` 出现 0 次；第 3 次
  （`...-run3.log`）在 A0-4 栈重置窗口内被主动中止，只有前 24 行，不作为读数。
- `docs/evidence/acceptance/g04-retries.jsonl` 里现有 2 行是 2026-12-10 修复**前**的历史记录
  （文件字节数本批前后不变 403）；写这个文件的代码路径随重试补丁一起删除了，
  所以以后不会再增长。
- 本机同一时间有别的批次在改 `AIAS-docker/docker-compose.yml`（N-37 的 `WITH_TRIVY_DB`）。
  我执行 `docker compose up -d ai-platform` 时，compose 顺带把配置已变的 `aias-sandbox`、
  `aias-engine-tools` 依赖重建了一次（未 `--build`），三个容器随后都 healthy。
- 期间有一次 `docker exec … pytest` 被并发 `up` 重建容器打断（exit 137）；上表的容器读数
  是重建完成后重测的，且读数前已确认 `config-hash=e046c53c…` 与 `/app/labs` 挂载在位。
- A0-4（`docker compose down -v` + deploy）会重置整套栈。重置后若要复验本批容器口径，
  用一次性命令即可：
  `cd D:\projects\AIAS-docker; docker compose up -d ai-platform; docker exec aias-ai python -m pytest -q -rs | tail -5`
  期望 `2 skipped`（21 条 labs skip 不再出现）。
