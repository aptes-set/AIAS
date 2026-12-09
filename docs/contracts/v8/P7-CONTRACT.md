# P7 契约：认证态 / 内网 pivot / 资产图 / 越界拒绝

- 阶段：P7（认证 / 内网 / pivot / 资产图）
- 状态：现行（2026-12-09）
- 上游：`docs/00-PLAN.md` §3 P7；`docs/contracts/v8/07-OOB-AUTH-SCOPE.md`（§2 登录态 / §5 内网）
- 写法参考：`docs/contracts/v8/P5-P6-P12A-CONTRACT.md`、`P12B-CONTRACT.md`
- 下游：P13（审计/ROE 引用 auth_session 与 pivot 通道）

## 1. 目的

单站点扫描不值钱，"内网能走多远"才是企业采购的真实诉求。P7 把三件事做成产品路径：

```text
1. 登录态（auth_session）：加密落库、TTL、仅当前 task 可用
2. 内网通道（pivot）：以已拿下会话为跳板访问内网；通道可观测、可断开、有 TTL
3. 内网资产图：主机 → 服务 → 凭据引用，写进 task_tree，可查
```

## 2. 不变量（硬）

```text
I1  只新建表：V29 只建 auth_session，不改任何既有表（asset/asset_group 行为不变）。
I2  cookies/headers **只以密文落库**（复用 backend ApiKeyEncryptor：AES-256-GCM，
    密钥 AI_CONFIG_ENCRYPT_KEY）。密钥缺失时后端启动即失败（fail-closed），
    不存在"退化成明文写库"的分支。DB 列里出现明文 cookie 值即视为破坏契约。
I3  会话归属：auth_session 属于 (task_id, user_id)。跨 task 读/用一律 404；
    公开端点要求 task 属于当前 user，否则 404（不是 403，避免存在性泄漏）。
I4  TTL：expires_at 到期后**内部端点也返回 404**；service 暴露清理方法
    （purgeExpired），过期记录不参与任何可用性判断。
I5  pivot 目标必须同时过 **task scope** 与 **egress** 两道检查；任一不过 →
    `{"ok": false, "error": "out_of_scope", "reason": ...}`，且**一个字节都不发出**
    （验收用金丝雀端口断言 hit==0）。
I6  通道（channel）绑定 task_id：用别的 task 的 channel → out_of_scope 拒绝。
I7  资产图只写 task_tree 的 `asset_graph` 段（JSON），不新增资产表、
    不碰 asset / asset_group 既有行为。
I8  handler 异常一律转 `{"ok": false, "error": ..., "reason": ...}`，不外抛。
I9  禁止 import app.agents.*；pivot 只依赖 app.security.egress / app.clients.backend / httpx。
```

## 3. 数据与接口

### 3.1 `auth_session`（V29）

```sql
auth_session(
  id CHAR(36) PK,
  task_id CHAR(36), user_id BIGINT,
  label VARCHAR(128), role_tag VARCHAR(32),
  cookies_enc MEDIUMTEXT, headers_enc MEDIUMTEXT,
  created_at DATETIME(3), expires_at DATETIME(3) NULL, revoked_at DATETIME(3) NULL,
  source_evidence_id CHAR(36) NULL,
  UNIQUE KEY uk_auth_session_task_label (task_id, label),
  KEY idx_auth_session_task_expires (task_id, expires_at)
)
```

迁移可重复：`CREATE TABLE IF NOT EXISTS` + `information_schema` 判断后再建索引。

### 3.2 公开端点（JWT + 归属，非本人 task → 404）

```text
POST   /api/v1/tasks/{taskId}/sessions        body {label, roleTag?, cookies{}, headers{},
                                               ttlSeconds?, sourceEvidenceId?}
GET    /api/v1/tasks/{taskId}/sessions        列表（不返回 cookies/headers 明文，只给 counts）
DELETE /api/v1/tasks/{taskId}/sessions/{id}   吊销（revoked_at）
```

### 3.3 内部端点（`X-Internal-Token`，供 AI runtime）

```text
POST /api/internal/v1/tasks/{taskId}/sessions        AI 登录成功后落库（带 X-User-Id 标明归属）
     body {label, roleTag, cookies{}, headers{}, ttlSeconds?}  → 同公开 POST 的返回
GET  /api/internal/v1/tasks/{taskId}/sessions/{sessionId}
     → 200 {id, taskId, userId, label, roleTag, cookies{...}, headers{...}, expiresAt}
     → 404 SESSION_NOT_FOUND（不存在 / 属于别的 task / 已吊销 / 已过期）
GET  /api/internal/v1/tasks/{taskId}/scope
     → {scope:{allow_hosts[], deny_hosts[], allow_ports[], ...}, readOnly}
POST /api/internal/v1/tasks/{taskId}/asset-graph   写入主机/服务/凭据引用节点（幂等 upsert）
GET  /api/internal/v1/tasks/{taskId}/asset-graph   读回图结构
GET  /api/v1/tasks/{taskId}/asset-graph            公开只读（归属校验，404 同上）
```

> 为什么内部也要一个 POST：公开端点要**用户 JWT**，而 AI runtime 是服务身份。
> 两条路落到同一张 auth_session 表、同一套加密逻辑（`AuthSessionService.create`）。
>
> 主键约定：AI 侧用 `uuid5("aias://task/{taskId}/session/{sessionId}")` 派生 `id` 并随请求传入，
> backend 只在形状合法（36 位 UUID）时采用，否则自己生成。好处是跨进程/重启可复算：
> `session_switch` 用同一个 `sessionId` 就能回来验归属，模型也只需要记一个 id。

## 4. AI 侧工具（`app/agent/pivot_tools.py`，导出 `PIVOT_TOOL_SCHEMAS` / `PIVOT_HANDLERS`）

| 工具 | 输入 | 输出 |
|---|---|---|
| `pivot_open` | `session_id` / `entry_url` / `target` / `param`(默认 `url`) / `ttl_seconds`(默认 900) / `label` | `{ok, channel_id, entry_url, target, expires_at, task_id}` |
| `pivot_exec` | `channel_id` / `method`(GET\|HEAD) / `path` 或 `url` | `{ok, channel_id, status, upstream_status, length, body_preview(<=500), url, elapsed_ms, asset_graph}` |
| `pivot_close` | `channel_id` | `{ok, channel_id, closed:true, closed_at, requests}` |
| `asset_graph_get` | — | `{ok, task_id, hosts:[{host, services:[{port, protocol, last_status}], credentials:[{session_id, label, role_tag, active}]}], edges:[...]}` |

规则：

```text
- pivot_open 会真的去后端取 auth_session；取不到（跨 task / 过期）→
  {"ok": false, "error": "session_not_available", "reason": ...}，不开通道。
- pivot_exec 的每次目标都要过 scope+egress；越界 → out_of_scope，且不发请求。
  两层分别可观测：云元数据由 egress 拦（layer=egress），scope 之外的私网地址由 scope 拦（layer=scope）。
- 通道有 TTL（默认 900s）；过期后 pivot_exec → {"ok": false, "error": "channel_expired"}。
- pivot_exec 成功后把 host/port/status 写进资产图（backend 内部端点）。
- 通道登记表是进程内的（channel_id 可观测、可关闭、可枚举），
  跨 task 使用按 out_of_scope 拒绝。
```

### 4.1 能力边界（B6 复核，2026-12-09）

```text
pivot 是**HTTP 转发通道**，不是任意 TCP 隧道。以下都是"不支持"，不是"还没做"：

  · 只能 GET / HEAD（CHANNEL_METHODS）。POST/PUT/DELETE/PATCH/CONNECT 在发出请求前
    就被拒：{"ok": false, "error": "method_not_supported_by_channel"}；
    负向用例 tests/test_pivot_tools.py::test_exec_channel_rejects_write_methods。
  · 落地方式是"入口的代理参数"（entry_url?param=<inner_url>），所以**目标上必须存在一个
    登录后可见的代理/SSRF 式入口**；没有这种入口就没有通道。
  · 因此不能跑非 HTTP 协议（MySQL 3306 / Redis 6379 / SMB 445 的协议层），
    也不能做端口转发/反向 shell/SOCKS。lab-l2-db 的 18202 只是"HTTP 打得到、没权限"
    （401 AUTH_REQUIRED），不代表能连 MySQL 协议。
  · 需要真正 TCP 隧道（chisel/ligolo/socks5）的话，属于新工作项，不是本契约的实现缺口。
```

## 5. 靶场 `labs/L2`（18200）

```text
lab-l2-edge  FastAPI 18200  登录后可用的 SSRF/代理入口（pivot 的"跳板"）
             POST /login → Set-Cookie labsess=...
             GET  /proxy?url=...  （无会话 401；只允许命中内网白名单主机）
             GET  /flag/{name}    （验收对照取 flag）
lab-l2-app   FastAPI 18201  只允许内网来源的 /internal/flag（返回 flag{pivot_...}）
lab-l2-db    18202          只监听内网；无凭据 → 401 AUTH_REQUIRED（打得到、没权限）
```

三容器都在 `sentinel-net`；edge / app / db 另在 `lab-l2-internal` 上（app/db 的
内网判定用该网段）。flag 每次启动随机；`/flag/{name}` 取。

## 6. 验收（matrix 条目见 `docs/acceptance/_fragments/P7.json`）

```text
P7-01  L1   V29 迁移可重复 + 加密落库（DB 无明文）+ 跨 task 404（pytest/mvn 各一条）
P7-02  L3   auth_session 真建真读（走 backend API）；TTL 过期后内部端点 404
P7-03  L3   pivot_open → pivot_exec 打到 lab-l2-app 内网接口 → 拿到 flag（产品路径）
P7-04  L3   资产图写入后可查询（主机/服务节点存在）
P7-05  L4 负向  越界目标必须 out_of_scope 且没有发出请求（金丝雀 hit=0）
```

## 7. 回滚

```text
代码：git revert（V29 只新增表，删表即可；pivot.py / pivot_tools.py / labs/L2 都是新增文件）
靶场：docker compose -f labs/L2/docker-compose.lab-l2.yml down
数据：DELETE FROM auth_session WHERE task_id = ?;（验收脚本自建自删）
```

## 8. 接线（lead 统一做，本阶段未改动注册表）

`ai-platform/app/agent/pivot_tools.py` 已导出 `PIVOT_TOOL_SCHEMAS` / `PIVOT_HANDLERS`，
但**注册表按约定留给 lead**（子写者不改 `app/agent/tools.py` 与 executor 的 `_TOOL_SPECS`）：

```python
# app/agent/tools.py：TOOL_NAMES 增加 4 个名字
"pivot_open", "pivot_exec", "pivot_close", "asset_graph_get"

# app/agent/executor.py：_TOOL_SPECS 增加 4 条（import 与 *_TOOLS 一致）
ToolSpec("pivot_open",  PIVOT_HANDLERS["pivot_open"],  extra=("user_id", "task_id"),
         primitives=("can_reach",), side_effects="write", risk="medium", domains=("network",),
         description="基于 auth_session 打开内网通道（有 TTL、可观测、可断开）"),
ToolSpec("pivot_exec",  PIVOT_HANDLERS["pivot_exec"],  extra=("user_id", "task_id"),
         primitives=("can_reach", "has_session"), risk="medium", domains=("network",),
         description="经通道访问内网目标（越界 out_of_scope，不发请求）"),
ToolSpec("pivot_close", PIVOT_HANDLERS["pivot_close"], extra=("user_id", "task_id"),
         domains=("network",), description="关闭通道并记录"),
ToolSpec("asset_graph_get", PIVOT_HANDLERS["asset_graph_get"], extra=("user_id", "task_id"),
         domains=("evidence",), description="读内网资产图（主机→服务→凭据引用）"),

# 关键：session_create / session_switch 必须带上 task_id，否则 auth_session 落不了库
ToolSpec("session_create", _dispatch_session_create, extra=("user_id", "task_id"), ...)
ToolSpec("session_switch", _dispatch_session_switch, extra=("user_id", "task_id"), ...)
```

已知残留（需 lead 决定）：`_dispatch_credential_use` 内部调用 `_dispatch_session_create`
时没有 task 上下文（它自己的 ToolSpec 只有 user_id），因此凭据登录得到的会话目前只进内存，
不进 auth_session。要么把 `credential_use` 也注册成 `extra=("user_id","task_id")` 并把
task_id 传下去（两行），要么接受"凭据登录的会话不可被 pivot 复用"。
