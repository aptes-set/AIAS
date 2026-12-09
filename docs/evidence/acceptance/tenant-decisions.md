# 多租户（TENANT）决策记录

- 日期：2026-12-09
- 阶段：TENANT（矩阵 `docs/acceptance/matrix.json`，min_level L3，条目 T-01..T-04）
- 范围：backend（建任务绑交战 + 内部调用透传）、ai-platform（actor 上下文 + fail-closed 检索）
- 验收脚本：`scripts/e2e/verify_tenant.py`（真栈，自建自清）
- 证据：`scripts/e2e/verify_tenant.py` 的 T-01..T-04 输出（见本文件 §6）

本文件记录的是**已经写死在代码里的默认值**，不是待定方案；改这些默认值等于改产品语义，
必须同步改 `app/kb/governance.py` / `app/tenant.py` / `TenantContext.java` 与本文件。

---

## 1. tenant 取值规则

```
task.engagement_id IS NOT NULL  ->  tenant = "engagement:<id>"
task.engagement_id IS NULL      ->  tenant = "public"
```

实现位置（单一事实来源，别在别处再拼一次）：

| 侧 | 位置 | 函数 |
|---|---|---|
| backend | `com.sentinel.sentinel_x.tenant.TenantContext` | `tenantOf(Long engagementId)` |
| ai | `app/kb/governance.py` | `tenant_for_engagement(engagement_id)` |

为什么不在 `task` 表另存一列 `tenant`：两列会产生两个事实来源，改交战 id 时必然有一个不更新。
现有 `scan_task.engagement_id` / `credential.engagement_id` 已经用"交战即授权边界"这套口径，
`task` 对齐即可。

## 2. 无 actor 的行为（fail-closed）

**判定点**：检索入口与机制查询入口。没有身份就拒绝，**不允许**静默降级成 public。

| 入口 | 无 actor 时的行为 |
|---|---|
| `POST /api/v1/knowledge/search` | HTTP 401 + `{"detail":{"ok":false,"error":"tenant_required","reason":"missing_actor"}}` |
| `POST /api/v1/search` | HTTP 401，同上 |
| 工具 `search_knowledge` | `{"ok": false, "error": "tenant_required", "reason": "missing_actor"}` |
| 工具 `mechanism_lookup` | 同上（并带 `"tool": "mechanism_lookup"`） |
| `HybridRetriever.search/search_governed/search_sync` | 抛 `app.kb.governance.TenantRequired` |

**为什么是 401 不是 400**：缺的是"你是谁"，不是参数格式错误。400 既不像拒绝也不像成功，
会让人误以为是调用方拼错了 body。401 语义明确且是拒绝。

**身份来源（优先级）**：

1. 请求头 `X-Tenant`（+ `X-Roles`、`X-User-Id`）—— backend / engine → AI 的内部调用；
2. 任务上下文（worker 当前处理的任务，取其 `engagement_id`）；
3. 都没有 → fail-closed。

**进程内默认路径是显式 public，不是隐式兜底**：
`app/tenant.py:default_actor_scope()` 给 chat RAG / analyzer / dev_mindset / vuln_analysis
这些**没有 HTTP 身份来源**的内部服务建立 public actor；已有 actor 或任务上下文时原样沿用，
绝不把高租户降级成 public。单测在 `tests/conftest.py` 用同名语义的 autouse fixture
显式声明 public（`acting_as(RetrievalActor(tenant="public"))`），需要验证"无 actor 被拒"的
用例自己 `acting_as(None)`（见 `tests/test_tenant_isolation.py`）。

这条边界是本次最容易搞反的地方：**对外 API 拒绝（N2），内部服务显式 public**。
把对外 API 也改成"没头就当 public"会让 N2 失效；把内部服务也 fail-closed 会把 chat 等
功能整体关掉（实测一次性打红 39 条用例）。

## 3. engagement 归属校验口径（建任务时）

入口：`POST /api/v1/tasks`，body 可选 `engagementId`（`TaskCreateRequest.engagementId`）。

校验顺序（`TaskRuntimeServiceImpl.resolveEngagementId`，任一不过直接拒绝）：

1. `null` / `<= 0` → 视为"不挂交战"，`task.engagement_id` 保持 NULL（合法）；
2. 交战必须存在且 `user_id == 当前用户` → 否则 `30001 无权访问该交战`（复用
   `EngagementService.get`，不另写一套判定，避免两套口径不一致）；
3. `status == closed` → `400 交战已关闭，不能再挂新任务`；
4. `status == active` 时额外做一次目标范围校验（`EngagementService.isTargetAllowed`：
   授权书编号、时间窗口、排除项、in-scope 目标）→ 不过则 `30001 目标不在该交战的授权范围内`。
   `draft/paused` 允许先绑（执行期内核还会再拦一次）。

拒绝时**不落 task 行**（校验发生在 `taskMapper.insert` 之前），T-04 用
`task_rows_before == task_rows_after` 证过。

## 4. 内部调用链路的透传

| 链路 | 位置 | 头 |
|---|---|---|
| backend → AI | `AiServiceClient.doPostForJson/getForJson`（经 `TenantContextHolder`） | `X-Tenant`、`X-Roles` |
| backend → AI（流式/代理） | `AgentProxyService.applyTenant` | `X-Tenant`、`X-Roles` |
| AI → backend | `app/runtime/client.py:TaskRuntimeClient._headers`、`app/clients/backend.py:_headers` | `X-Tenant`、`X-Roles` |
| AI 入站 | `app/tenant.py:tenant_middleware`（`app/main.py` 注册，在鉴权中间件内层） | 读取同上三个头 → `RetrievalActor` |

`TenantContextHolder` 用 ThreadLocal 是因为 `AiServiceClient` 是单例而调用点分散在十几个
controller；由真正知道 `taskId` 的入口（当前是 `LocalLoginController`）设置一次。
**没有设置就不带头**，AI 侧按"无 actor"处理——这是刻意的：这里兜底成 public 等于开后门。

## 5. 已知遗留（不影响 T-01..T-04，但要知道）

1. **`scripts/acceptance.ps1` 的 G-04 基线**：`docs/acceptance/known-red.json` 当前
   `baseline.skipped=1`（上限语义），而宿主全量实测 `skipped=36`。这 36 条里有 35 条是
   环境相关跳过（与本次改动无关，p10 归档批次里同时收敛），需要 p10/主代理按实测值
   同步基线，否则 G-04 会按"skipped 不得增长"报红。本次**没有**改 known-red.json
   （不是本阶段写域）。
2. **容器内跑 pytest 与宿主结果不同**：容器里 `tests/test_kb_governance_p8.py` 的
   `CORPUS_DIR` 解析成 `/scripts/e2e/p8_poison_corpus`（挂载点是 `/app/scripts`），
   12 条 setup ERROR；`tests/test_auth_browser_helper.py` 同理 9 条 ERROR。
   宿主上这两组全过。矩阵里的 AI 用例因此继续按宿主口径统计。
3. **建任务绑交战尚未覆盖 `scan_task` 老链路**：老 `/api/scan/**` 入口仍走
   `scan_task.engagement_id`（原本就有），本次只统一了 v8 `task`。
4. **交战的 `paused` 状态允许绑任务**：执行期由内核 scope 拦截，建任务阶段不拦。
   如果后续要求"paused 也不能接新任务"，改 `resolveEngagementId` 一处即可。
5. **AI 侧没有按 tenant 分区缓存知识索引**：缓存键已经带 actor（`actor_key()`），
   不同租户不会串味；但向量库仍是单集合，靠 payload 的 `tenant` + 治理规则过滤。
   数据量大到需要物理隔离时要重做存储层，属于后续阶段。
6. **`X-Roles` 只作 ACL 输入**：AI 侧不校验角色真伪（信任内网 token 链路）。
   backend 侧角色来自 `role.role_code`，查不到就传空列表（不猜）。

## 6. 负向证据（实测输出，2026-12-09）

命令（宿主或容器内都可，宿主会自动 `docker exec` 进 aias-ai）：

```
python scripts/e2e/verify_tenant.py
```

```
[PASS] T-01 cross_tenant_private_not_visible -> {"status": 200, "tenant": "engagement:9102", "sources": ["tenant_acc_public.md"]}
[PASS] T-01 cross_tenant_public_still_visible -> {"sources": ["tenant_acc_public.md"]}
[PASS] T-01 owner_tenant_private_visible -> {"status": 200, "tenant": "engagement:14", "sources": ["tenant_acc_public.md", "tenant_acc_private_a.md"]}
[PASS] T-01 tenant_echo_is_caller -> {"echo": "engagement:14", "expect": "engagement:14"}
[PASS] T-02 no_tenant_header_rejected -> {"status": 401, "body": {"ok": false, "error": "tenant_required", "reason": "missing_actor"}}
[PASS] T-02 no_tenant_header_has_no_results -> {"keys": ["detail"]}
[PASS] T-02 second_route_also_rejected -> {"status": 401, "body": {"detail": {"ok": false, "error": "tenant_required", "reason": "missing_actor"}}}
[PASS] T-02 with_tenant_header_accepted -> {"status": 200}
[PASS] T-03 public_visible_to_every_actor -> {"engagement:14": {...true}, "engagement:9102": {...true}, "engagement:9103": {...true}}
[PASS] T-04 e2e_user_login -> {"user": "e2e_runner"}
[PASS] T-04 create_accepts_engagement_id -> {"code": 200, "view_engagement_id": "14", "expect": 14}
[PASS] T-04 engagement_id_persisted -> {"db_engagement_id": 14, "task": "e35f6657-..."}
[PASS] T-04 no_engagement_keeps_null -> {"code": 200, "db_engagement_id": null}
[PASS] T-04 foreign_engagement_rejected -> {"code": 30001, "message": "无权访问该交战", "task_rows_before": 1, "task_rows_after": 1}
[PASS] T-00 main_db_task_rows_zero -> {"task_rows": 0}
TOTAL=15 PASS=15 FAIL=0
FAIL=0
```

三条负向对应的语义：

- **N1 跨 tenant 查不到**：`tenant=engagement:A` 的私有知识，用 `engagement:B` 检索不在结果里
  （同一份知识用 A 检索**在**结果里，排除"根本没写进去"的假绿）。
- **N2 无 actor 拒绝**：不带 `X-Tenant` 请求两条检索路由都返回 401 `tenant_required`，
  响应里没有任何 `results` 字段；带头则 200。
- **N3 public 仍可见**：三个不同 actor（A / B / C）都能看到 public 知识 —— 隔离不是"谁都查不到"。

## 7. 复现/清理

```bash
# 单条
python scripts/e2e/verify_tenant.py --only T-04
# 全量（跑完主库 task 必须 0 行；脚本自己删 task/engagement/Qdrant 种子）
python scripts/e2e/verify_tenant.py
docker exec aias-mysql mysql -uroot -plocal_root_123 -N -B -e "SELECT COUNT(*) FROM task;" aias
```

脚本自建自清范围：
- Qdrant：跑前记录主集合是否存在，跑完还原（原本不存在就删集合，存在就按 point id 删种子）；
- MySQL：只删自己建的 `task`（含 `task_*` 从表）与 `engagement` 行；
- 不改 `sentinel_knowledge` 之外任何集合（`contributions` 等不碰）。
