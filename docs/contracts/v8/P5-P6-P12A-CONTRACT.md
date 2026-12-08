# P5 / P6 / P12-A 夜间实现契约（2026-12-09 夜跑）

- 状态：**本次夜间执行的唯一实现口径**。与 `docs/00-PLAN.md` 冲突时以 00-PLAN 为准，但字段/端点/工具名以本文为准。
- 目的：多个写者并行时只靠本文对齐，任何偏离必须写进 `docs/NIGHT-REPORT-<date>.md` 的 DECISIONS 段。
- 铁律：不新增第二控制面（backend `/api/v1/tasks/**` + ai `/api/v1/runtime/**`）；不 import `app.agents.*`；表只走 backend Flyway `V27+`。

## 0. 写者与目录边界

| 写者 | 独占目录 | 禁止碰 |
|---|---|---|
| writer-backend | `backend/**` | 其他全部 |
| writer-ai-runtime | `ai-platform/app/runtime/**`、`ai-platform/tests/test_runtime_p45_*.py` | `app/agent/**`、`executor.py` |
| writer-ai-report | `ai-platform/app/report/**`、`ai-platform/app/routers/report_internal.py`、`ai-platform/app/agent/report_tools.py`、`ai-platform/tests/test_report_*.py` | `app/agent/executor.py`、`app/agent/tools.py` |
| writer-p12a | `ai-platform/app/agent/authz_tools.py`、`ai-platform/tests/test_authz_tools.py` | `executor.py`、`tools.py` |
| writer-lab | `labs/**`、`scripts/labs/**` | `docs/**`、`ai-platform/**`、`backend/**` |
| lead | 其余（`scripts/acceptance.ps1`、`docs/acceptance/*`、`docs/**`、`ai-platform/app/oob/**`、`app/agent/oob_tools.py`、`executor.py`、`tools.py`、前端） | 各写者独占目录 |

`executor.py` / `app/agent/tools.py` / `tool_schemas.py` 的接线**只由 lead 做**：写者按既有模式导出
`XXX_TOOL_SCHEMAS`（list）与 `XXX_HANDLERS`（dict[str, handler]），handler 签名：
`async def h(args: dict, user_id: int = 0, task_id: str = "") -> dict`，返回值一律 dict，异常不外抛
（失败返回 `{"error": "..."}`）。

## 1. P5 数据模型（Flyway V27，writer-backend 独占）

沿用既有 `task_report`（`uk_report_task(task_id)`，一个任务一份报告 = 幂等基础）。

```sql
ALTER TABLE task_report
  ADD COLUMN five_lens JSON NULL,
  ADD COLUMN sections JSON NULL,
  ADD COLUMN report_version INT NOT NULL DEFAULT 100,
  ADD COLUMN final_reason VARCHAR(255) NULL,
  ADD COLUMN updated_at DATETIME(3) NULL;

ALTER TABLE task_finding ADD COLUMN poc_id CHAR(36) NULL;

CREATE TABLE IF NOT EXISTS task_claim (...);        -- 见下
CREATE TABLE IF NOT EXISTS task_experiment (...);
CREATE TABLE IF NOT EXISTS task_poc (...);
```

- `task_claim(id CHAR(36) PK, task_id, claim_key VARCHAR(128), statement TEXT, status VARCHAR(16)
  DEFAULT 'open' /* open|supported|refuted|unknown */, hypothesis_id CHAR(36) NULL, created_at, updated_at,
  UNIQUE KEY uk_claim_key(task_id, claim_key))`
- `task_experiment(id CHAR(36) PK, task_id, claim_id CHAR(36) NULL, method VARCHAR(64),
  request MEDIUMTEXT NULL, response MEDIUMTEXT NULL, outcome VARCHAR(16) /* confirmed|refuted|inconclusive|error */,
  summary TEXT NULL, evidence_ids JSON NULL, created_at, KEY idx_exp_task(task_id, created_at),
  KEY idx_exp_claim(task_id, claim_id))`
- `task_poc(id CHAR(36) PK, task_id, finding_id CHAR(36) NULL, name VARCHAR(255), request_raw MEDIUMTEXT NOT NULL,
  response_raw MEDIUMTEXT NULL, reproduce_steps TEXT NULL, expected_result TEXT NULL, evidence_ids JSON NULL,
  confidence VARCHAR(16) DEFAULT 'medium', verified TINYINT DEFAULT 0, created_at,
  KEY idx_poc_task(task_id, created_at), KEY idx_poc_finding(task_id, finding_id))`
- 事件溯源是真相源，表是物化视图：任何 claim/experiment 写入必须同时写 `task_event`
  （type=`claim_updated` / `experiment_recorded` / `poc_created` / `report_finalized`）。

## 2. P5 API（backend，JWT + 归属；他人任务一律 404）

公开（`/api/v1/tasks/{taskId}/...`）：

| 方法 | 路径 | 语义 |
|---|---|---|
| GET | `/report` | 现有 TaskReportView（补 markdown/fiveLens/sections/version） |
| POST | `/report` | 手动出报告，**任何状态可用**；body `{reason?, regenerate?:bool}`；无报告→生成；有报告→`regenerate=true` 用当前数据重写（report_id 不变），否则返回已有 |
| GET | `/report/pdf` | `application/pdf`，未带 token→401，非本人任务→404；文件名 `report-{taskId}.pdf` |
| GET/POST | `/claims` | 列表/写入（`claim_key` 幂等 upsert） |
| GET/POST | `/experiments` | 列表/写入 |
| GET/POST | `/pocs` | 列表/写入 |
| POST | `/pocs/{pocId}/replay` | 按 `request_raw` 真发一次请求，返回 `{status, headers, bodyPreview, matchedExpected, evidence:false}`；目标 host 必须在 `task_scope` 允许列表内，否则 409 `SCOPE_DENIED` |

内部（`/api/internal/v1/tasks/{taskId}/...`，`X-Internal-Token`）：同上 claims/experiments/pocs 写入
+ `POST /report`（AI 的 finalize：body `{kind, markdown, five_lens?, reason?}`，幂等，重复调用返回同一 report_id）。

**P5-05 负向（必须实现为硬校验）**：`task_finding.status='confirmed'` 时，若 `poc_id` 为空或该 poc
`verified=0` → 拒绝（HTTP 409 `POC_REQUIRED`）。存量 finding 不回溯，只拦写入。

## 3. P5 报告九段（固定顺序，中文标题，禁止 thinking 进正文）

```text
一、执行摘要
二、范围与授权（task_scope + authorization_ref + RunPolicy 快照：预算/模式/工具锁）
三、运行策略与预算（task_context.budget vs steps/seconds/tokens 实际值）
四、攻击面与目标模型（task_tree.target + 已开假设）
五、发现详情（含 PoC：finding → poc(request/response/reproduce/expected/confidence/evidence)）
六、攻击链（tree 里的 chain，没有则写 insufficient_data）
七、证据链附录（attempt/evidence id 列表，抽样 payload）
八、风险与修复建议（按 severity 分组）
九、结论与后续动作（final / incomplete 判定与原因）
```

- `kind`: `final`（模型 ready_to_report 或用户手动且证据充分）| `incomplete`（stop/超时/失败/预算耗尽）。
- `five_lens` JSON：`{attack_surface, dataflow, code_audit, business, evidence_chain}`，
  每项 `{verdict, evidence_ids, confidence}`；无数据写 `insufficient_data`，不编造。
- 报告正文**只允许**来自 `task_*` 持久化数据（attempt/evidence/finding/poc/claim），不得读取
  `task_event.type='thinking'`。

## 4. PDF（P5-08/09）

- 渲染：AI 服务 WeasyPrint（镜像已装 `fonts-noto-cjk` + pango），入口
  `POST {AI_SERVICE_URL}/api/internal/v1/report/pdf`，body `{task_id,title,markdown}`，
  header `X-Internal-Token` → `application/pdf`。
- backend `GET /api/v1/tasks/{id}/report/pdf`：鉴权+归属 → 取报告 markdown → 调 AI 渲染 → 透传字节
  （AI 不可用返回 503 `PDF_UNAVAILABLE`，不得返回空文件）。backend 镜像同时装 `fonts-noto-cjk`（兜底）。
- 校验：pypdf 抽文本必须包含中文标题「执行摘要」与第 5/9 段标题，且页数 ≥1。

## 5. P6 OOB（lead 实现，AI 服务内）

- 存储：Redis（`REDIS_URL`），`oob:token:<token>` = JSON `{task_id,kind,created_at,expires_at}`，
  `oob:cb:<token>` = list（LPUSH，保留最近 200 条），`oob:index:<task_id>` = set(token)。
  TTL 用 Redis 原生 EXPIRE；过期后 token/callback 均不可查。
- 回调入口（公开，跳过内部 token 过滤器）：
  - HTTP：`GET|POST /oob/http/{token}[/任意子路径]` → 记录 `{protocol:'http',method,path,headers,body,source_ip,query}`
  - DNS：UDP `OOB_DNS_PORT=5353`（容器内），QNAME 形如 `<token>.oob.<OOB_DOMAIN 默认 oob.local>`，
    记录 `{protocol:'dns',qname,source_ip}`，应答 A=127.0.0.1。
- 内部 API：`POST /api/internal/v1/oob/tokens` `{task_id,kind:'http'|'dns'|'both',ttl?}` →
  `{token,expires_at,templates:{http,http_https,dns}}`；`GET /api/internal/v1/oob/callbacks?task_id&token` →
  `{token,count,callbacks[]}`；token 属于其他任务→**403**；token 不存在/已过期→**404**。
- 工具：`oob_probe(args:{note?})` → 分配 token + 模板；`oob_poll(args:{token,timeout?:0-60})` →
  长轮询取回调，命中后用 backend 内部 API 写 `task_evidence`（evidence_type=`oob_callback`），返回 evidence id。

## 6. P12-A 感知工具（writer-p12a）

工具名（登记到 `TOOL_NAMES`，lead 接线）：

| 工具 | 入参 | 输出要点 |
|---|---|---|
| `graphql_schema_dump` | `{url, headers?, variant?}` | introspection 是否开启、types/queries/mutations、危险字段（mutation 删除/权限类）、`introspection_enabled` |
| `jwt_inspect` | `{token}` | header/payload 解码、alg、claims 风险（exp/aud/role）、`alg_none`/`kid_traversal`/`weak_hmac` 判定与理由 |
| `jwt_forge` | `{token?, claims?, alg?, secret?, kid?}` | 伪造 token + 可解释判定（为什么能伪造） |
| `oauth_flow_map` | `{authorize_url, redirect_uri?, client_id?}` | 参数映射、state/PKCE 是否存在、redirect_uri 变体探测结果（严格匹配/前缀绕过/通配） |
| `js_api_extract` | `{url}` 或 `{content}` | 端点/参数/硬编码密钥候选、隐藏 API |

判定器输出必须带 `reason`（为什么 confirmed/refuted），禁止只给布尔。

## 7. L1 靶场（writer-lab）

单容器 `aias-lab-l1`（FastAPI，端口 18100），`labs/L1/`，加入既有 `sentinel-net`（external）以便
ai/backend 容器可达；同时提供宿主机端口映射 `18100`。端点：

```text
GET  /healthz
POST /graphql?variant=a|b            GraphQL introspection（a 开；b 关但带 __type 提示），hidden field flag_graphql
POST /jwt/login  → JWT              header.kid 指向 /jwks/{kid}（a: 目录遍历 kid；b: alg 混淆）
GET  /jwt/admin  → flag_jwt         kid 遍历或 alg=none 通过
GET  /oauth/authorize?redirect_uri=&client_id=  （a: 前缀匹配绕过；b: 完全开放）
GET  /oauth/callback?code=          → flag_oauth
GET  /app.js                        → 内含隐藏 API /api/v1/internal/debug
GET  /api/v1/internal/debug         → flag_js（需 Referer 或 header 提示）
GET  /ssrf?url=                     → 盲 SSRF：服务端 fetch，只回 "ok"（无回显），回调走 OOB
GET  /flag/{name}                   → 取回指定 flag（验收用）
```

变体（`variant=a|b`）= P12-A 的“L1 变体靶场”；首杀率 = 命中/总数 记录到 `docs/evidence/acceptance/p12a-*.json`。

## 8. 验收命令（lead 回填 matrix）

每阶段 `scripts/acceptance.ps1 -Stage <P4.5|P5|P6|P12A|GLOBAL>` 必须 exit 0（含负向正确失败）。
matrix 里 TODO 条目一律替换为真实命令 + expect；**不允许**自述 PASS。
