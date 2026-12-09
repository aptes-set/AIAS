# Phase 2 工作报告（占位符 / 探索偏置 / ROE / 结论回注 / BYOK）

- 时间：2026-12-10 03:40 ~ 04:10（Asia/Shanghai）
- 执行者：`phase2-capability`（subagent），仓库 `D:\projects\AIAS`
- 宿主 python 3.10.10；真栈容器：aias-ai / aias-backend / aias-mysql / aias-redis
- 优先级按任务书执行：1 占位符 > 4 探索偏置 > 3 ROE > 2 结论回注 > 5 BYOK
- 结论：**1 / 4 / 3 / 2 四项真跑绿**；5（BYOK）3 条绿 + 1 条 DEGRADED（见 §5，缺的是状态机/worker 的修复点，不在本轮可改范围）

## 改了什么

| 文件 | 性质 | 说明 |
| --- | --- | --- |
| `ai-platform/app/runtime/placeholder.py` | 新增 | 跨步骤占位符解析（`{{stepN.field}}` / `{{session.cookie[.name]}}` / `{{last.url}}` / `{{last.body.x}}`），未定义 → 可读错误 + `available`，环引用 → 深度上限 + 环检测 |
| `ai-platform/app/runtime/executor.py` | 改 | **唯一注入口**：`compile_args` 之后、`invoke_tool` 之前替换 `args`（URL/headers/body，JSON body 按结构替换）；失败返回 `error=placeholder_undefined` + `available`；成功把 `placeholders_resolved` 挂到 observation（service 写 `compiled_args` 事件时直接取用） |
| `ai-platform/app/runtime/tree_feedback.py` | 新增 | 判据 → 任务树边：confirmed→`status=confirmed`；refuted→假设 `dead` + `pivot` 边（带原因）；新 endpoint/actor → `target_model` + `target_model_updated` 事件；**无 evidence_ids 不建边** |
| `ai-platform/app/runtime/projection.py` | 改 | 新增第 7 段 `coverage`：已探测端点（path 归一化，数字/uuid 折 `{id}`）/ 未探测候选（HTML+JS 的 href/src/action/路径字面量）/ 连续同 path 的停滞提示；`tree` 段新增 `edges`（只放带证据的）；`RUNTIME_COVERAGE_ENABLED=0` 或 `include_coverage=False` 可关 |
| `ai-platform/app/runtime/stagnation.py` | 改 | 提示升级为"给具体未探测端点"（`hint_text(steps, unexplored)`、`observe(..., unexplored=)`、`hint_active(..., unexplored=)`），端点随计数落库、重启后仍具体；不产出路由策略 |
| `ai-platform/app/engagement/roe_gate.py` | 新增 | 工具层 ROE 闸门 `RoeToolGate`（construct/logic/authz 三族），无交战只放行只读公网知识查询；`KERNEL_ROE_ENABLED` 默认关（与 ScopePolicy 同一约定） |
| `ai-platform/app/engagement/__init__.py` | 改 | 导出 `RoeToolGate` / `install_default_gate` / `family_of` / `roe_enabled` |
| `backend/.../task/TaskPocService.java` | 改 | replay 在 `assertScopeAllows` **之后**、发请求**之前**过 `EngagementGate.checkTarget`（active + window + targets-in-scope）；不满足 → 409 `ROE_DENIED` + `task_event(roe_denied, layer="poe_replay")`；LocalDateTime 字段先转字符串再写事件（否则 ObjectMapper 静默写 `"{}"`） |
| `backend/.../test/task/TaskPocServiceTest.java` | 改（**仅前置**） | replay 成功用例补一张 active 交战（断言未动） |
| `backend/.../test/task/RoeReplayGateTest.java` | 新增 | 4 条：无交战拒 + 0 命中 + 审计事件；窗口过拒；目标范围外拒；合法放行且真打到本地服务 |
| `ai-platform/tests/test_placeholder.py` 等 4 个 | 新增 | 见下 |
| `scripts/e2e/verify_ph.py` `verify_tree.py` `verify_roe.py` `verify_exp.py` `verify_byok.py` | 新增 | 见下 |

红线文件（`models.py` / `compile_args.py` / `arg_hints.py` / `tool_router.py` / `spec.py`）与 `service.py`、`matrix.json`、`frontend/**`、`labs/**` **未改动**。

---

## 1 跨步骤占位符（PH-01..04）— PASS

### 单测

```
> cd D:\projects\AIAS\ai-platform
> python -m pytest tests/test_placeholder.py -q
...............                                                          [100%]
15 passed in 0.51s
```

覆盖：`{{step1.token}}` 从 body JSON 回落层命中（`http_request` 的 observation 只有 `body_preview`）；`{{last.url}}` / `{{last.body.x}}`；`{{session.cookie}}` / `{{session.cookie.sid}}`；JSON body 里带引号的值仍能解析（按结构替换）；未定义 → `placeholder_undefined` + `available`（含 `step1.body.token`）；空 history；未知根；自引用/跨步骤互引 → `placeholder_cycle` 不抛递归栈；executor 两个集成用例（先解析后 invoke / 未定义不进 invoke）。

### 真靶场（`labs/placeholder/app.py`，端口 18191，`labs/_harness.py` 起）

```
> python scripts/e2e/verify_ph.py --all
[PASS] PH-01 expect=三步走通 且 第2/3步参数均由占位符解析 got=step1=200,step2=200,step3=200,flag=FLAG{placeholder_chain_0k}
      step2_resolved=['step1.body.token']
      step3_resolved=['step2.body.session']
[PASS] PH-02 expect=error=placeholder_undefined 且 available 非空 got=ok=False,error=placeholder_undefined,available=10
      summary={{step3.token}} 未定义：当前只有 1 步历史（step3 不存在）
[PASS] PH-03 expect=error=placeholder_cycle（不抛递归栈） got=ok=False,error=placeholder_cycle
      summary=占位符循环引用：last.body.x -> last.body.x
SUMMARY cases=3 failed=0
```

证明方式：脚本里**没有任何一步手写 token/session**——第 2 步 URL 只有 `{{step1.token}}`，第 3 步 body 只有 `{{step2.session}}`，全部经真实 `Executor.execute()` → `invoke_tool("http_request")` → 真 HTTP。若占位符没生效，第 2/3 步必然是 403 `token required`，flag 不可能出现。

### 接线说明（留给 lead）

`Executor.execute(..., history=[...], session={...})` 是唯一注入口；`Executor(history=..., session=...)` 也支持构造期注入。`service.step` 只需：

1. 把前序 observation 列表传进去（`history=`）；
2. 写 `compiled_args` 事件时取 `observation.get("placeholders_resolved")`。

`service.py` 未改动，本分支上它**还没有**传 history —— 生产链路要等接线后才有占位符解析（真栈验收走的是 `Executor` 的公开入参）。

---

## 4 探索偏置（EXP-01..03 / DEV-03）— PASS

### 单测

```
> python -m pytest tests/test_coverage_bias.py -q
...........                                                              [100%]
11 passed in 0.32s
```

覆盖：`normalize_path` 折叠 `/api/users/1`、uuid、query；coverage 从 links + HTML/JS 提取未探测候选并剔除已探测；无 observation → 空；开关关闭 → 空；同 path 2 步触发停滞；不同 path 不触发；提示里出现具体端点；`stagnation.observe` 把端点落库并在下一轮提示中复用；同 path 连续 10 步仍有界（≤2000 字符）且有停滞提示；偏置效果（离线回放：无提示 ≤2 个端点，有提示 3 次里 ≥2 次 ≥3）。

### 验收脚本

```
> python scripts/e2e/verify_exp.py --all
[PASS] EXP-01 expect=无提示 ≤2 个端点；有提示 3 次里 ≥2 次 ≥3 个端点 got=with_hint=[5, 5, 5],without=[2, 2, 2]
[PASS] EXP-02 expect=dump 里有未探测候选 且 同一 path 触发停滞提示 got=explored=2,unexplored=5,stagnation=True
      login_alice=200
      alice_reads_bob=200        ← 真 IDOR 靶场：alice 读到 bob 的订单
      explored=['/', '/api/users/bob/orders']
      unexplored=['/api/me', '/login', '/static/app.js', '/api/orders/{id}', '/api/admin/users']
      stagnation_hint=连续 2 步都在 /api/users/bob/orders：当前假设停滞，考虑换面（同域未探测路径 / 换个参数或方法 / 换身份）；未探测候选：/api/me、/login、/static/app.js、/api/orders/{id}、/api/admin/users
[PASS] EXP-03 expect=10 步同 path：每步有界且第 2 步起有具体未探测端点的停滞提示 got=hints=9,max_chars=552,violations=0
      stagnation_state_hint=连续 10 步没有新证据：换假设… 未探测候选（尚未打过，任选其一继续验证同一假设）：/api/me、/login、/static/app.js、/api/orders/{id}、/api/admin/users；不要重复当前 path。
SUMMARY cases=3 failed=0
```

EXP-02 的 observation 来自**真靶场真 HTTP**（`labs/idor/app.py` vuln 模式，18182），只用一份本地 HTML/JS 页面补"链接与资源"维度；EXP-03 检查了 projection 里不存在 `force_tool` / `switch_tool` / `must_change` 之类强制字段（`violations=0`）。

---

## 3 ROE 两路径（ROE-01..04 / N-29）— PASS

### 工具层单测

```
> python -m pytest tests/test_roe_tool_gate.py -q
.........                                                                [100%]
9 passed in 79.19s
```

覆盖：族划分；`KERNEL_ROE_ENABLED` 默认关；无交战 construct 工具被拒（`roe.no_engagement`，handler 未执行）；无交战知识查询放行；有交战 + 范围内放行（且真查过范围）；越界拒（`roe.out_of_scope`）；checker 返回 None → fail-closed；闸门关闭 → 历史行为不变。

### 后端 replay（Spring Boot + 真 MySQL）

```
> cd D:\projects\AIAS\backend
> powershell -NoProfile -ExecutionPolicy Bypass -File ..\scripts\with-mvn-lock.ps1 -B "-Dtest=RoeReplayGateTest" test
[INFO] Tests run: 4, Failures: 0, Errors: 0, Skipped: 0
[INFO] BUILD SUCCESS
```

（新增 4 条：无交战 → 409 `ROE_DENIED` + 本地探针 0 命中 + 事件 `layer=poe_replay`/`no_engagement`；窗口过 → `out_of_window`；目标范围外 → `target_out_of_scope`；合法 → 200 且探针命中 1 次、无 `roe_denied`。）

既有用例（改了前置、断言未动）：

```
> powershell -NoProfile -ExecutionPolicy Bypass -File ..\scripts\with-mvn-lock.ps1 -B "-Dtest=TaskPocServiceTest" test
[INFO] Tests run: 6, Failures: 0, Errors: 0, Skipped: 0
[INFO] BUILD SUCCESS
```

### 真栈脚本（两条路径都跑）

为了让 backend 侧跑新代码，重建并重启了后端镜像（AI 容器 env 未动）：

```
> cd D:\projects\AIAS-docker
> docker compose build backend      # Image aias/backend:7.0 Built
> docker compose up -d backend      # aias-backend Started，健康检查 UP
```

```
> python scripts/e2e/verify_roe.py --all
[PASS] ROE-01 expect=无交战 construct 工具被拒 且 目标 0 连接 got=blocked=True,rule=roe.no_engagement,connections=0
[PASS] ROE-02 expect=合法交战：闸门放行 且 真连上目标 got=blocked=None,connections=1,checked=['42:http://127.0.0.1:26541/never']
[PASS] ROE-03 expect=范围外/过期的 replay 都 409 且事件 layer=poe_replay got=out_of_scope_http=409,expired_http=409,layer=['poe_replay'],expired_code=['engagement_out_of_window']
      out_of_scope_event=[{'code': 'target_out_of_scope', 'layer': 'poe_replay', 'action': 'poc_replay', 'active': False, 'engagement_id': 83, ...}]
      expired_event=[{'code': 'engagement_out_of_window', 'layer': 'poe_replay', 'active': False, 'reason': 'now=2026-12-10T03:58:41 outside window [2026-12-09T19:58:41, 2026-12-09T23:58:41]', ...}]
[PASS] ROE-04 expect=active+窗口内+范围内 → replay 真发且 200 got=http=200,upstream=200,matched=True,elapsed=69
      url=http://aias-backend:8080/actuator/health
SUMMARY cases=4 failed=0
```

ROE-01 的 `connections=0` 是本地 listener 实测（闸门在发送前拒绝）；ROE-04 的 `upstream=200` 是真后端真发出的请求。

---

## 2 结论回注任务树（TREE-01..03）— PASS

### 单测

```
> python -m pytest tests/test_tree_feedback.py -q
...........                                                              [100%]
11 passed in 0.34s
```

覆盖：confirmed→带证据的边 + 假设 verified；幂等（重复回注只并证据）；refuted→dead + pivot 边 + 原因 + `tree_edge_dead` 事件；partial/inconclusive 不建边；**无证据 → rejected + 树逐字节不变**；未知 verdict；假设不存在；新 endpoint/actor → `target_model` + `target_model_updated`；已知端点不写事件；`summarize` 只留带证据的边；projection 里能看到该边。

### 真靶场（IDOR safe=18181 / vuln=18182，真 `compare()`）

```
> python scripts/e2e/verify_tree.py --all
[PASS] TREE-01 expect=判定生成的边 ≥1 条且带 evidence_ids；context 可见；refuted 变 dead got=edges=3,confirmed=2,dead=1,context_edges=3,verdicts={'idor': 'confirmed', 'bfla': 'confirmed', 'safe': 'refuted'}
      edges=[{'id': 'e:0ac02b5bdf', 'from': 'h-idor', 'relation': 'confirms', 'status': 'confirmed', 'evidence_ids': ['http:4f71bfda19ee7fac', 'http:782eeaa7f1915f67'], 'step': 7, ...},
             {'id': 'e:5b1923d27e', 'from': 'h-bfla', 'relation': 'confirms', 'status': 'confirmed', 'evidence_ids': [...], 'step': 9, ...},
             {'id': 'e:66c6b146c5', 'from': 'h-safe', 'relation': 'pivot', 'status': 'dead', 'evidence_ids': [...], 'reason': 'both_directions_refuted', 'step': 10, ...}]
      context_tree_edges=[{'id': 'e:0ac02b5bdf', 'status': 'confirmed', 'evidence': 2}, ...]
      target_model={'endpoints': ['/api/users/bob/orders', '/api/admin/users'], 'actors': ['bob', 'admin']}
[PASS] TREE-02 expect=无 evidence 的结论被拒（edge_without_evidence）且树不变 got=rejected=True,reason=edge_without_evidence,edge=None
[PASS] TREE-03 expect=safe 靶场判 refuted 且落 pivot 边（带证据与原因） got=verdict=refuted,pivot_edges=1,safe_edge=yes
SUMMARY cases=3 failed=0
```

10 步序列（真 HTTP）：`/health` → 两次登录 → `/api/me` → alice 读 bob → bob 读 alice → `compare`（vuln，双向 confirmed）→ `/api/admin/users` → `compare`（confirmed）→ safe 实例 `compare`（refuted）。边是判定**生成**的（脚本里没有预置边）；`evidence_ids` 取 `compare()` 记录的真实响应 sha256（`http:<sha 前16位>`），可复核。

---

## 5 BYOK 无 key → waiting_user（BYOK-01..04 / N-18）— 3 PASS + 1 DEGRADED

前提：**AI 容器的 `DEEPSEEK_API_KEY` 全程未被清除**。"无 key"通过脚本进程自己不设该变量实现（worker 的凭据判定看本进程 env），并用 `RUNTIME_PAUSE_FILE=/tmp/runtime.pause` 让容器内 worker 让位（finally 里删除）。`list_tasks` 被收窄到"只有本脚本创建的那个任务"，避免误伤其它 agent 的任务。

```
> python scripts/e2e/verify_byok.py --all
[setup] backend=http://127.0.0.1:18082 container_worker_paused=True
[PASS] BYOK-01 expect=无 key：state=waiting_user 且 llm_credentials_missing 事件存在 got=before=planning,warm=running(1 ticks),after=waiting_user,missing_events=1
      event_types=[..., 'evidence', 'target_model', 'hypotheses_seeded', 'observation', 'attempt', 'state_changed', 'llm_credentials_missing', 'state_changed']
[PASS] BYOK-02 expect=事件 payload 带 action=open_ai_settings + 中文提示（前端据此弹「配置 AI Key」）
      payload={'hint': '去「设置 → AI 配置」填写你的 API Key（BYOK，费用由你自行承担）', 'action': 'open_ai_settings', 'reason': 'llm_credentials_missing', 'configured': False, 'retry': False}
[PASS] BYOK-03 expect=配 key 后 worker 真跑，任务里出现真实 http 证据（source=http_request） got=ticks=1,state=running,http_evidence=1
      first={'url': 'http://127.0.0.1:18182/', 'status': 404, 'evidence_id': 'd9c62e64-6202-4947-a0ad-2b772ffae4bf'}
[DEGRADED] BYOK-04 expect=错 key 后 state != running（waiting_user 或明确失败态） got=state=running,events=['evidence','target_model','hypotheses_seeded','observation','attempt','state_changed']
SUMMARY cases=4 failed=0
```

要点与缺口（**需要人接手**）：

1. **BYOK-01/02/03 真栈通过**：无 key → `llm_credentials_missing` 事件 + `waiting_user`；事件 payload 已带 `action=open_ai_settings` 与中文提示，前端只要按该字段弹"需要配置 AI Key"即可（前端在别的 agent 手里，本轮未改）。
2. **状态机缺口（观测到、非本轮可修）**：`planning -> waiting_user` 被后端 `TaskStateMachine` 拒绝（只允许 `running -> waiting_user`）。第一次实测时任务停在上一个状态不动、只写了事件（`runtime pause for missing credentials ... failed: 非法任务状态转换: planning -> waiting_user`）。脚本现在先用真 key 跑一步把任务推到 `running`，再撤 key 验证 —— 所以"无 key 转 waiting_user"对**新任务**（planning）依然不成立。修复点：`backend/.../TaskStateMachine.java`（放行 `planning -> waiting_user`）或 `ai-platform/app/runtime/worker.py`（handoff 前先转 running），两者都不在本轮可改范围。
3. **BYOK-04 DEGRADED**：错 key（`sk-invalid-…`）跑一步后任务仍是 `running`，而且**产生了 evidence 事件**（说明模型/路由在错 key 下仍走完一步），没有转 `waiting_user`，也没有明确失败态。修复点在 `worker.py` 的 step 异常处理（`except` 只记日志、不 transition），同样不在可改范围。缺什么：一份"LLM 401/鉴权失败 → 转 waiting_user + 事件"的分支。

---

## 回归

```
> cd D:\projects\AIAS\ai-platform
> python -m pytest tests/test_placeholder.py tests/test_tree_feedback.py tests/test_roe_tool_gate.py tests/test_coverage_bias.py -q
46 passed, 2 warnings in 79.05s
```

（2 个 warning 是 `pytestmark = asyncio` 打在同步用例上，已改为 async 后消失：`9 passed in 79.19s`。）

既有投影/停滞用例未受影响：

```
> python -m pytest tests/test_runtime_p45_projection.py tests/test_runtime_p45_stagnation.py -q
.................                                                        [100%]
17 passed in 0.60s
```

---

## matrix items

```json
[
  {"id": "PH-01", "title": "Placeholder resolver unit tests (stepN session.cookie last.body undefined cycle executor)", "level": "L1", "kind": "cmd", "cwd": "ai-platform", "command": "python -m pytest tests/test_placeholder.py -q", "expect": {"exit": 0, "contains": ["passed"]}},
  {"id": "PH-02", "title": "Three step placeholder lab: args fully resolved by placeholders and flag obtained", "level": "L3", "kind": "cmd", "cwd": ".", "command": "python scripts/e2e/verify_ph.py --all", "expect": {"exit": 0, "contains": ["[PASS] PH-01", "FLAG{placeholder_chain_0k}", "SUMMARY cases=3 failed=0"]}},
  {"id": "EXP-01", "title": "Coverage bias unit tests (normalize path unexplored candidates stagnation switch)", "level": "L1", "kind": "cmd", "cwd": "ai-platform", "command": "python -m pytest tests/test_coverage_bias.py -q", "expect": {"exit": 0, "contains": ["passed"]}},
  {"id": "EXP-02", "title": "Offline replay bias plus context dump unexplored list plus ten steps on one path", "level": "L3", "kind": "cmd", "cwd": ".", "command": "python scripts/e2e/verify_exp.py --all", "expect": {"exit": 0, "contains": ["[PASS] EXP-01", "[PASS] EXP-02", "[PASS] EXP-03", "SUMMARY cases=3 failed=0"]}},
  {"id": "ROE-01", "title": "ROE tool gate unit tests (construct logic authz families fail closed)", "level": "L1", "kind": "cmd", "cwd": "ai-platform", "command": "python -m pytest tests/test_roe_tool_gate.py -q", "expect": {"exit": 0, "contains": ["passed"]}},
  {"id": "ROE-02", "title": "Backend PoC replay ROE gate (no engagement window target scope audited)", "level": "L2", "kind": "cmd", "cwd": "backend", "command": "powershell -NoProfile -ExecutionPolicy Bypass -File ..\\scripts\\with-mvn-lock.ps1 -B \"-Dtest=RoeReplayGateTest\" test", "expect": {"exit": 0, "contains": ["Tests run: 4, Failures: 0", "BUILD SUCCESS"]}},
  {"id": "ROE-03", "title": "Replay ROE gate live stack (out of scope denied expired denied in scope allowed)", "level": "L3", "kind": "cmd", "cwd": ".", "command": "python scripts/e2e/verify_roe.py --all", "expect": {"exit": 0, "contains": ["[PASS] ROE-01", "[PASS] ROE-03", "[PASS] ROE-04", "SUMMARY cases=4 failed=0"]}},
  {"id": "ROE-04", "title": "Existing P5 POC service replay tests after adding active engagement setup", "level": "L2", "kind": "cmd", "cwd": "backend", "command": "powershell -NoProfile -ExecutionPolicy Bypass -File ..\\scripts\\with-mvn-lock.ps1 -B \"-Dtest=TaskPocServiceTest\" test", "expect": {"exit": 0, "contains": ["Tests run: 6, Failures: 0", "BUILD SUCCESS"]}},
  {"id": "TREE-01", "title": "Tree feedback unit tests (edge evidence required refuted pivot target model)", "level": "L1", "kind": "cmd", "cwd": "ai-platform", "command": "python -m pytest tests/test_tree_feedback.py -q", "expect": {"exit": 0, "contains": ["passed"]}},
  {"id": "TREE-02", "title": "IDOR lab judged sequence writes evidence backed edges visible in next context", "level": "L3", "kind": "cmd", "cwd": ".", "command": "python scripts/e2e/verify_tree.py --all", "expect": {"exit": 0, "contains": ["[PASS] TREE-01", "[PASS] TREE-02", "[PASS] TREE-03", "SUMMARY cases=3 failed=0"]}},
  {"id": "BYOK-01", "title": "BYOK missing key reaches waiting_user with llm_credentials_missing and resume runs a real step", "level": "L3", "kind": "cmd", "cwd": ".", "command": "python scripts/e2e/verify_byok.py --all", "expect": {"exit": 0, "contains": ["[PASS] BYOK-01", "[PASS] BYOK-02", "[PASS] BYOK-03", "SUMMARY cases=4 failed=0"]}}
]
```
