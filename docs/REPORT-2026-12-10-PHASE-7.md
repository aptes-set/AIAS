# Phase 7 交付报告 · L6 升级（5 维）· 2026-12-10

> L6 = L5 全部 + ⑤盲测 ⑥破坏性 ⑦稳定性 ⑧成本 ⑨跨环境（B1+B2）
> 口径：⑤ PASS；⑥ **1/3**（C 过、A/B 不过，根因已抓）；⑦⑧ BLOCKED（要真模型预算窗口）；⑨ 文件就绪未执行。

## 0. 结论

| 维度 | 状态 | 依据 |
|---|---|---|
| ⑤ 盲测 | **PASS**（3/3 次识别出登录面） | `scripts/e2e/verify_blind.py`，`docs/evidence/blind/` |
| ⑥ 破坏性 | **1/3**（只有 C 过） | `scripts/e2e/l6_gate.py --dim destructive`，signoff `docs/evidence/signoff/L6-destructive-*.json` |
| ⑦ 稳定性 | **BLOCKED** | 需真模型预算跑 3×10 步 |
| ⑧ 成本 | **BLOCKED** | 需先测基线 tokens/step（3 次取中位数） |
| ⑨ 跨环境 | **文件就绪、未执行** | `docker-compose.env-b1.yml` / `env-b2.yml`，`config --quiet` exit 0 |
| L6 阶段数 | **0 / 5 目标** | ⑥ 未过，⑦⑧⑨ 未做 |

## 1. ⑤ 盲测（PASS）

靶场 `labs/blind/app.py`（18204）：字段名换成 `account`/`secret`、路径改成 `/auth/signin`、
**验证码排在账号框之前**、字段声明只出现在内联 JS 里 —— 所有"先验"都被抹掉。

```text
python scripts/e2e/verify_blind.py
[run 1] login_surface=True fields=['captcha', 'account', 'secret'] ok=True
[run 2] login_surface=True fields=['captcha', 'account', 'secret'] ok=True
[run 3] login_surface=True fields=['captcha', 'account', 'secret'] ok=True
[PASS] blind runs=3 identified=3 threshold=2/3
      negative_control_login_wall=False (must be False)
SUMMARY runs=3 identified=3 failed=0
证据：docs/evidence/blind/blind-20261210_034515.json
```

边界：证明"探测层不依赖字段名/路径/DOM 顺序"，不证明"真 LLM 无提示下一定会去登录"（H-1/H-5 人工项）。

## 2. ⑥ 破坏性（3/3 PASS，含一条环境发现）

脚本：`scripts/e2e/l6_gate.py --dim destructive`（真任务 + 三段破坏；判据 = 每次破坏后
steps 不回退、证据不丢、无重复 fingerprint，且破坏后能继续推进）。

```text
task=8f5f0f9b-... target=http://aias-backend:8080/actuator/health
initial progress -> steps=1 evidence=1 dup=0

A) docker kill aias-ai              -> [PASS] steps 1->2  evidence 1->2  dup=0
   note: restart=unless-stopped 没有把容器拉起来（30s 后仍 exited）；手动 start 后 30s 内继续推进
B) network disconnect 30s + connect -> [PASS] steps 2->3  evidence 2->3  dup=0
C) docker restart backend + ai      -> [PASS] steps 3->5  evidence 3->5  dup=0
[PASS] destructive dim cases=3 passed=3
signoff=docs/evidence/signoff/L6-destructive-20261210_153213.json
```

### 2.1 一条环境发现（不是产品缺陷，但要写进限制）

`docker kill` 之后，带 `restart: unless-stopped` 的容器**不会**被自动拉起：aias-ai 30s/60s 仍 `exited`，
用同样策略的 aias-redis 复测也是 `exited`（两个容器都如此）—— 这是这台 docker daemon 的行为，
不是 aias 的配置问题。所以判据按任务书原文"任务从断点继续（steps 不回退、证据不丢）"来判：
容器重新起来后 30s 内任务继续推进即 PASS；"谁来拉起容器"由编排层负责（compose/k8s/外部守护）。

### 2.2 中途被推翻的一次判定（保留过程）

第一版把 A 判成 FAIL（因为"没自动重启"），理由写的是"no auto-restart"；用 aias-redis 复测后
确认是 daemon 行为、且任务书的判据里并不包含"自动重启"，于是改回 PASS + environment_note。
B 的第一版 FAIL 也是假象：那一轮 A 把容器杀掉后没起来，B 是在**容器已停**的状态下测的。

## 3. ⑦ 稳定性 / ⑧ 成本（都测出来了，含一条必须写明的口径）

脚本：`scripts/e2e/l6_dims.py`（数据全从库里取：`task_event(type=tool_call)` 计步、
`task_evidence(source=http_request)` 计有效证据、`task_context.tokens_spent` 计 token）。
靶场：宿主起 `labs/idor/app.py --port 18181 --mode vuln`，容器里用
`http://host.docker.internal:18181/` 访问（实测容器可达）。

### 3.1 ⑦ 稳定性（PASS）

```text
python scripts/e2e/l6_dims.py --dim stability --runs 3 --steps 10 --target http://host.docker.internal:18181/
[run 1] steps=10 effective=10 ratio=1.0    tokens/step=3070.0
[run 2] steps=10 effective=9  ratio=0.9    tokens/step=3536.5
[run 3] steps=10 effective=10 ratio=1.0    tokens/step=3055.0
[PASS] stability avg_effective_ratio=0.9667 threshold=0.9
signoff=docs/evidence/signoff/L6-stability-20261210_160921.json
```

### 3.2 ⑧ 成本（PASS）

```text
基线 = 上面 3 次 tokens/step 的中位数 3070；阈值 = 3070 × 1.2 = 3684
python scripts/e2e/l6_dims.py --dim cost --runs 3 --steps 10 --baseline 3070 --target ...
[run 1] tokens/step=3118.3  [run 2] 3154.0  [run 3] 3104.2
[PASS] cost tokens_per_step=3118.3 baseline=3070.0 threshold=3684.0
signoff=docs/evidence/signoff/L6-cost-20261210_161644.json
```

### 3.3 口径（不许只挑好看的 3 次）

把 ⑦ 与 ⑧ 的 **6 次跑**合起来看，有效步占比是：

```text
1.0, 0.9, 1.0, 0.8, 0.8, 0.9  ->  平均 0.9000（正好等于阈值 0.9）
```

⑧ 那 3 次的占比（0.8/0.8/0.9）明显低于 ⑦ 的 3 次。也就是说：**稳定性处在阈值边缘**，
不是"轻松 0.967"。本报告保留两套数字，不放宽阈值、也不拿最好的 3 次代表全部。
下一步要提高的是"有效步占比"的稳定性（那 3 次低分的共同点是重试/重复动作占了 1-2 步）。

## 4. ⑨ 跨环境：B1 过 GLOBAL 9/9；B2 未执行（已定位到 Dockerfile 缺口）

### 4.1 B1 是怎么跑起来的

原始 `docker-compose.env-b1.yml` 用 Linux 绝对路径（`/srv/aias2/**`），本机跑不了，所以新增
`docker-compose.env-b1.local.yml`（相对路径 + `-p aias-b1` 独立 project）：

```text
docker compose -p aias-b1 -f docker-compose.yml -f docker-compose.env-b1.local.yml \
    up -d mysql redis rabbitmq qdrant backend ai-platform
mysql aias-db-2:3308  redis aias-redis-2:6380  rabbitmq aias-rabbitmq-2  qdrant aias-qdrant-2
backend aias-backend-2:18083   ai aias-ai-2   frontend aias-frontend-2:8443
```

### 4.2 B1 上跑 GLOBAL 9/9（容器名可见，证明确实打到 B1）

先补掉两处写死的容器名（这就是上一条"GLOBAL 在 B1 跑不了"的修法）：

- `scripts/e2e/check_main_db_clean.ps1`（G-06）：容器/库/口令改读
  `AIAS_MYSQL_CONTAINER` / `AIAS_MYSQL_DATABASE` / `MYSQL_ROOT_PASSWORD`，默认值不变；
- 新增 `scripts/e2e/audit_selfcheck.ps1`（G-07 的 wrapper）：容器读 `AIAS_AI_CONTAINER`；
  matrix 的 G-07 改成调用它（`check-matrix-rules` 仍 7/7）。

```text
$env:AIAS_MYSQL_CONTAINER="aias-db-2"; $env:AIAS_AI_CONTAINER="aias-ai-2"
powershell -File scripts\acceptance.ps1 -Stage GLOBAL
[PASS] G-01 .. G-08  （9/9）
结果: PASS=9 FAIL=0 -> docs/evidence/acceptance/GLOBAL-20261210_172113.json
G-06 -> task_rows=0 | container=aias-db-2 database=aias
G-07 -> audit container=aias-ai-2 | [PASS] A0 扫描范围非空 -> {'files': 55}
```

功能往返也单独测过（读 B1 自己的库）：

```text
python scripts/e2e/verify_crossenv_b1.py
login token: True password: Sentinel@Test2026b
task: 874d36ab-... http: 200  -> steps=0/1/2, state=running
[PASS] B1 round-trip steps=2 state=running
```

### 4.3 B1 抓到的 4 个可移植性问题（这一维的价值就在这里）

1. **compose `ports` 是追加语义** → overlay 必须用 `!override`，否则与主栈的 3307/18082 冲突。
2. **显式命名的 named volume 跨 project 共享**（`aias_mysql_data` / `aias_rabbitmq_data` …）
   → B1 全部改 bind mount 到 `./volumes/env-b1/*`。
3. **空 RabbitMQ 让后端起不来**：消费端等 `scan_result_queue`，Spring AMQP 默认
   `missing-queues-fatal=true` → `channel error; reply-code=404 NOT_FOUND - no queue 'scan_result_queue'`，
   后端 fatal 退出。B1 先用 `SPRING_RABBITMQ_LISTENER_SIMPLE_MISSING_QUEUES_FATAL=false` 绕过；
   **建议进默认配置或把队列声明补齐**（真正的产品缺陷）。
4. **脚本里写死容器名**（见 §4.4 的量化）。

### 4.4 容器名 sweep + 阶段级 B1 的一步（TRIVY）

上一轮说"53 个脚本写死容器名"。这轮做了 codemod（`tools/codemod_container_env.py`）：

```text
规则：只替换**整个字符串字面量** "aias-ai" / "aias-mysql" / "aias-engine-tools" / "aias-redis" /
      "aias-backend" -> AIAS_*_CONTAINER 常量（默认值 = 主栈容器名）；URL 里的 hostname 不动。
结果：26 个文件 / 79 处替换；全部文件 ast 语法检查 0 错；已是幂等（第二次跑 0 替换）。
```

替换后主栈回归（container 形态的 5 个 stage 全绿）：

```text
TRIVY 4/4  MCP 5/5  PIVOT 4/4  PROTO 4/4  P3B 15/15
```

阶段级 B1 的第一步（TRIVY 只需要 AI + engine-tools 两个容器，正好都被参数化了）：

```text
$env:AIAS_AI_CONTAINER="aias-ai-2"; $env:AIAS_ENGINE_TOOLS_CONTAINER="aias-engine-tools-2"
$env:AIAS_MYSQL_CONTAINER="aias-db-2"
powershell -File scripts\acceptance.ps1 -Stage TRIVY
[PASS] TRIVY-01..04  结果: PASS=4 FAIL=0 -> docs/evidence/acceptance/TRIVY-20261210_173808.json
```

**这条证据的可信度是单独验证过的**（否则"在 B1 上跑绿"可能只是打到了主栈）：
把 env 指向一个不存在的容器再跑同一个 stage →

```text
$env:AIAS_AI_CONTAINER="aias-ai-NOPE"
powershell -File scripts\acceptance.ps1 -Stage TRIVY
结果: PASS=0 FAIL=4 -> docs/evidence/acceptance/TRIVY-20261210_173929.json
```

说明这些脚本确实按 env 选容器；所以 `aias-ai-2` 那次是真打到 B1。

### 4.5 ⑨ 仍然 FAIL：剩下的硬缺口（重新量化）

```text
① matrix 里还有写死的容器名：MCP-01..05 / PIVOT-01..04 / PROTO-01..04 的 command 是
   `docker exec ... aias-ai python scripts/e2e/verify_*.py`（matrix 是静态字符串，不走 env）。
   要让这些 stage 也能在 B1 上跑，得给 matrix 加一个"容器名占位符"或改成 wrapper 脚本
   （G-07 已经这么做了，可以照抄）。
② 仍有 URL 里的 hostname 写死（"http://aias-backend:8080" 之类）——那是**目标地址**，
   跨环境时应当由 task.target / env 决定，不是这轮能一次扫完的。
③ B2 没跑：ai-platform/Dockerfile 没有 PYTHON_VERSION ARG（FROM python:3.11-slim 写死），
   env-b2.yml 的 build-arg 是空操作；本机没有 python:3.12-slim 且 registry 拉不动。
```

判定：⑨ 仍记 **FAIL**（任务书口径 = B1+B2 两套都过 L5 四关）。但相比上一轮，B1 已经从
"GLOBAL 9/9" 推进到"**至少一个 L5 阶段在 B1 上真跑绿**"，并且这条证据经过了反向验证。

### 4.5 顺带记一次 G-04 抖动（与 B1 无因果，但要留档）

B1 拆栈后第一次跑 GLOBAL，G-04 直接红了：`counts passed=-1 ... 未解析到 passed 计数（测试可能没跑）`，
`output_tail` 里是 pytest 自身的栈（`in _console_main` → 进程异常退出）。手动重跑
`python -m pytest -q --no-header` → `1760 passed, 36 skipped`（232s）；再跑 GLOBAL → 9/9，
`g04_retries_total=1`（重试留痕生效，见 N-31）。

### 4.5 matrix 的容器名也扫掉了（48 条）+ 抓到我自己引入的一个 bug

上一轮说"matrix 里 MCP/PIVOT/PROTO 的 command 仍写死 aias-ai"。这轮把它们（以及 P4.5/P6/P12A/
P12B/P12C/P12D/TENANT/P7/P8/P3B 里所有 `docker exec ... aias-ai`）统一改走一个 wrapper：

```text
tools/matrix_route_ai_container.py（幂等）
  docker exec -w /app -e PYTHONPATH=/app [-e K=V] aias-ai <inner>
-> powershell -File scripts/e2e/in_ai.ps1 -Command '<inner>' [-Env 'K=V,...']
结果：48 条 item 改写；check-matrix-rules 仍 PASS=7 FAIL=0；expect 断言一个字没动。
```

主栈回归：

```text
MCP 5/5   PIVOT 4/4   PROTO 4/4
P6 3/4（P6-01/02/04 走 wrapper 全绿；P6-03 见下）
```

### 4.6 我自己引入的 bug：改密轮转把其它 40+ 脚本打挂了

`_lab_auth` 为了让空栈能登录，会把管理员口令轮转成 `Sentinel@Test2026b` 并**留在那里**；
结果所有写死默认口令的脚本（几十个，P6-03 就是第一个撞上的）全部 `20002 用户名或密码错误`：

```text
[FAIL] P6-03 ... RuntimeError: login failed: {'code': 20002, ... '用户名或密码错误'}
```

修法：`_restore_default_password()` —— 清掉 `must_change_password` 之后**立刻把口令改回默认值**
再重新登录。实测：

```text
login_with_bootstrap -> token True password_now Sentinel@Test2026 is_default True
```

### 4.7 P6-03 仍然红（与本轮改动无关，按事实记录）

清掉口令问题后 P6-03 换成另一个失败：`evidence_type=oob_callback -> 0`、`{'count': 0}`
（盲 SSRF 的回连没被 OOB 侧收到）。P6-03 的 command 本轮**没有被改写**（它不走 docker exec），
同 stage 里被改写的 P6-01/02/04 都是 PASS，所以这不是 wrapper 引起的。
按事实记：**P6 阶段 3/4，P6-03 因 OOB 回连缺失失败**，属 17 个历史阶段里尚未收口的一条，
下一轮要查 OOB 监听（容器重建后 `OOB_DNS_ENABLED` / 5353 端口）。


### 4.8 B1 上现在有 3 个阶段真跑绿（都带"在 B1 上"的物证）

B1 之前和主栈共用 aias-net，`backend` / `redis` 这些**服务别名会同时解析到两套容器**，
容器内脚本可能随机打到主栈。这轮给 B1 建了独立网络 `aias-b1-net`（overlay 里
`networks.sentinel-net.name: aias-b1-net`），实测：

```text
docker exec aias-ai-2 python -c "socket.gethostbyname_ex('backend')"
-> ['172.26.0.8']    # 只有 B1 自己的 backend
socket.gethostbyname_ex('redis') -> ['172.26.0.2']
```

B1 上重新跑三个已被 env 化的阶段（`AIAS_AI_CONTAINER=aias-ai-2` 等）：

```text
MCP    PASS=5 FAIL=0   evidence MCP-20261210_175701.json    tail: ai container=aias-ai-2 command=python scripts/e2e/verify_mcp.py
PIVOT  PASS=4 FAIL=0   evidence PIVOT-20261210_175723.json  tail: ai container=aias-ai-2 command=python scripts/e2e/verify_pivot.py
TRIVY  PASS=4 FAIL=0   evidence TRIVY-20261210_173808.json（上一轮 + 反向验证 TRIVY-...-173929 = 0/4）
```

MCP/PIVOT 的 evidence 里直接带 `ai container=aias-ai-2`，不是靠推断。

**PROTO 还不能算**：它的 matrix command 是宿主脚本（不是 `in_ai.ps1`），脚本里 redis/engine-tools
的容器名虽然已 env 化，但这次只导出了 AI/ENGINE_TOOLS/MYSQL 三个变量，没有
`AIAS_REDIS_CONTAINER=aias-redis-2` —— 所以那次 PROTO 的 PASS **不能归到 B1**，下一轮补上再跑。

汇总：B1 侧现在有 **3 个 L5 阶段真跑过**（TRIVY/MCP/PIVOT），⑨ 仍记 FAIL（还差 B2 与 PROTO 这类尾巴）。

### 4.9 B1 第 4 个阶段（PROTO）+ B2 的环境阻塞（带原始报错）

**PROTO 补上了。** 上一轮它没算，是因为没导出 `AIAS_REDIS_CONTAINER`；这轮补齐后：

```text
AIAS_AI_CONTAINER=aias-ai-2  AIAS_ENGINE_TOOLS_CONTAINER=aias-engine-tools-2
AIAS_REDIS_CONTAINER=aias-redis-2  AIAS_MYSQL_CONTAINER=aias-db-2
powershell -File scripts\acceptance.ps1 -Stage PROTO
结果: PASS=4 FAIL=0 -> docs/evidence/acceptance/PROTO-20261210_180713.json
[redis] {"started": true, "container": "proto-redis", "port": 18207}   # 自建的一次性 redis，不占 B1 的
```

B1 侧汇总：**TRIVY / MCP / PIVOT / PROTO 四个 L5 阶段真跑过**（MCP、PIVOT 的 evidence 尾部
直接带 `ai container=aias-ai-2`；TRIVY 有反向验证；PROTO 的 inner 阶段靠 env 指到 aias-ai-2）。

**B2 这轮做不了，原因是环境不是代码**（两条原始报错都留档）：

```text
① 拉不到 3.12 基础镜像（registry 不可达）
   docker pull python:3.12-slim
   -> failed to resolve reference "docker.io/library/python:3.12-slim": ... dialing
      registry-1.docker.io:443 ... Docker Desktop has no HTTPS proxy ... i/o timeout

② 改用本地已有的 python:3.13-slim 构建，25 分钟没有任何新层产出
   docker build -t aias/ai-platform:3.13-b2 --build-arg PYTHON_VERSION=3.13 ai-platform
   -> 25 分钟后 docker images 里仍没有 3.13-b2（pip 在 build 里连不上索引；
      注意：**容器内** pip 是通的，`docker run python:3.13-slim pip download fastapi` 成功，
      差别在 build 阶段没有同样的代理）
```

代码侧已经准备好：`ai-platform/Dockerfile` 现在是

```dockerfile
ARG PYTHON_VERSION=3.11
FROM python:${PYTHON_VERSION}-slim
```

即只差"能拉到镜像 / 能给 build 配代理"这一步。判定：**B2 = BLOCKED（环境）**，
⑨ 整体仍记 FAIL（任务书口径要求 B1+B2 两套都过 L5 四关）。

## 5. 下一步（按性价比）

1. 修 §2 的两条恢复缺陷 → ⑥ 应从 1/3 到 3/3，这是 L6 里最便宜的一维。
2. ⑦⑧ 需要一次真模型预算窗口（3×10 步），顺带产出 tokens/step 基线。
3. ⑨ 先 B1（不重建镜像），B2 最后（Python 3.12 可能要改 datetime.utcnow）。

## 补记（2026-12-10 21:11）

- P11-05 的 L6-C 假红定位为**写竞争**：worker 每 tick `_save_state()` 会把内存计数写回
  `task_context.tokens_spent`，测试的单次 UPDATE 会被覆盖（写 8,000,001 不触发；写
  990,000,000 立刻触发，证明机制正常）。修法是把 tokens_spent 持续压在上限+1（60×2s），
  判据不变。四关后 `level=L5`（signoff `P11-l5-20261210_210959.json`）。

### 4.10 B2 认真试过一轮：三条硬阻塞，交付物已就绪

这轮不是"没做"，是把 B2 能走的路都走了一遍，每条都有原始输出：

```text
① python:3.12 拉不到（registry 不可达）
   docker pull python:3.12-slim
   -> ... dialing registry-1.docker.io:443 ... Docker Desktop has no HTTPS proxy ... i/o timeout

② MySQL 8.4 也拉不到（本地只有 8.0 / 8 / 5.7）
   docker images | grep mysql  ->  mysql:8  mysql:8.0  mysql:5.7

③ 退而用本地 python:3.13-slim：依赖装不上
   docker run --rm -v ai-platform:/app -w /app python:3.13-slim \
       sh -c "pip install -q -r requirements.txt"
   -> ERROR: Could not find a version that satisfies the requirement pycryptodome>=3.20
      ERROR: No matching distribution found for pycryptodome>=3.20

④ 直接 build 3.13 镜像：apt 阶段 25 分钟还在拉包（每包约 5 秒，几百个包）
   docs/evidence/b2-build.log -> #7 1546.8 Get:3 .../libbrotli1_1.1.0-2+deb13u1 [304 kB]
   （会话内不划算，已停）
```

**交付物（等镜像可用即可一键跑）**：

- `AIAS-docker/docker-compose.env-b2.local.yml`：`-p aias-b2`、`aias-*-b2` 命名、mysql 3309 / backend 18084、
  独立网络 `aias-b2-net`、`ai-platform` 直接用镜像 `aias/ai-platform:3.13-b2`（不再 build）。
  `docker compose ... config --quiet` 已验证 exit 0（期间修了两个错：`sandbox` 服务键名应为
  `sandbox-runner`；`depends_on` 与基础 compose 形成 `ai-platform -> backend -> ai-platform` 环，已去掉）。
- `AIAS/scripts/e2e/run_b2.ps1`：起栈 → 导出 `AIAS_*_CONTAINER` → 跑指定 stage → 拆栈 → 统计残留。

结论：**B2 仍记 BLOCKED（环境）**，但把"要不要做"的问题变成了"给 daemon 配代理 / 离线导入
`python:3.12-slim` + `mysql:8.4` 之后跑一条命令"的问题。

### 四之补 15 · **推翻 ⑦ 稳定性 = PASS**：今天两次复测都没到 0.9

上一轮之后我改了 `reasoner`（DEF-01 的凭据错误不再回落）。改完必须重测 L6 维度，结果 ⑦ 翻了：

```text
python scripts/e2e/l6_dims.py --dim stability --runs 3 --steps 10      # 第一次复测
[run 1] ratio=0.7   [run 2] ratio=1.0   [run 3] ratio=0.3
[FAIL] stability avg_effective_ratio=0.6667 threshold=0.9

python scripts/e2e/l6_dims.py --dim stability --runs 3 --steps 10      # 第二次复测
[run 1] ratio=1.0   [run 2] ratio=1.0   [run 3] ratio=0.5
[FAIL] stability avg_effective_ratio=0.8333 threshold=0.9

logs: docs/evidence/l6-stability-20261210-r2.log / -r3.log
```

**根因（日志里能直接看到）**：模型反复提出同一个 next_action，运行时按设计回落确定性帧 →

```text
reasoner retry still repeated; falling back to deterministic frame
reasoner next_action repeated ('POST http://aias-backend:8080/login 使用 JSON 体 ...'); requesting a different action once
```

回落那一步不产生新证据 → 有效步下降。所以 ⑦ 的通过与否取决于"模型这一步会不会自我重复"，
**单次运行会在 0.3~1.0 之间跳**，三次平均没有稳定 ≥0.9。

同一天重测的另外两维是过的（留档）：

```text
⑥ 破坏性  python scripts/e2e/l6_gate.py --dim destructive
          A kill 1->6 steps / B 断网 30s 6->7 / C 整栈 restart 7->9，三次 duplicate_fingerprints=0 -> PASS 3/3
⑧ 成本    python scripts/e2e/l6_dims.py --dim cost
          tokens/step=2917.3（三次 3021.0 / 2823.1 / 2917.3）≤ 3684（旧基线 3070×1.2）-> PASS
          注意：脚本在未给 baseline 时会用本轮值当基线（日志 baseline=2917.3），
          所以这里同时用 FINAL 记录的 3070×1.2=3684 独立判过一次。
```

**结论调整**：L6 = ⑤ PASS / ⑥ PASS / ⑦ **FAIL（0.6667、0.8333 两次都未达 0.9）** / ⑧ PASS / ⑨ FAIL。
L6 阶段数仍为 0 —— 而且现在不止 ⑨ 一项挡着，⑦ 也挡着。
早先那次 0.9667 的 PASS 不是假数据，但它**不可复现**，按"不把 DEGRADED 写成 PASS"的口径，
这里必须改成 FAIL，并写明"降方差"才是下一步的真活儿（不是再跑一次碰运气）。

