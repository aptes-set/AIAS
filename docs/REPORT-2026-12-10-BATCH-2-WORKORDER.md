# 批 2 施工单 · 多步登录 / 越权多会话 / 登录态复用 / 3 个新靶场

- 状态：**待批准，未开工**
- 前置：1B 全部收口（`5226ea3`）+ 追问数据（`docs/REPORT-2026-12-10-1B-FOLLOWUP.md`）
- 本单只定"怎么做 + 判据数字"，不含代码；D1–D4 需要你先拍板

---

## 0. 范围与红线

```text
做：
  ① auth-lab 2 步登录闭环（第 1 步 → refresh → 第 2 步字段+验证码）
  ② 越权多会话（label 化 session，最多 4 个，独立 context + 独立 storage_state）
  ③ 登录态自动复用（画面登录后不切会话直接请求受保护页 200；重启后仍 200）
  ④ 3 个新靶场：IDOR / 多步占位符 / 限流（源码审计 / phar / 命令注入 归批 3，不在本批）

不做（本批红线，违反即返工）：
  ✗ 不碰批 1 的产物：DecisionFrame.args_hint / compile_args / arg_hints /
    service 的编译与熔断分支 / tool_router.exclude / ResponseSpec.url / runtime/pause.py /
    worker 的 captcha 等待 / 证据字段结构
  ✗ 不改 tool_router 的评分公式（熔断的 exclude 参数除外，已存在）
  ✗ 不新增工具（新能力只能通过已有工具的参数化实现；确需新工具先走变更申请）
  ✗ 不做任意 TCP 隧道 / SOCKS（N-25 边界不变）
```

**"不许碰"的验证方式**：批 2 结束时给出

```powershell
git diff --stat 5226ea3..HEAD -- ai-platform/app/runtime/models.py `
    ai-platform/app/runtime/compile_args.py ai-platform/app/runtime/arg_hints.py `
    ai-platform/app/runtime/tool_router.py ai-platform/app/collector/spec.py
# 期望：空（0 行改动）
```

---

## 1. 四个决策（建议值 + 理由，等你拍板）

### D1 会话标识规则

| 子问题 | 建议值 | 理由 |
|---|---|---|
| sessionId 形态 | `screen-login-<label>` | 与现有 `screen-login` 兼容（`<label>=primary` 时退化成旧 id 的语义）；`auth_session` 的主键派生规则不用改 |
| label 由谁定 | **用户输入为主，系统给默认**：默认 `primary`；点"添加对比账号"自动生成 `secondary`（可改名） | 用户想表达 `admin` / `user` 时能表达；零输入也能跑通，不阻塞自动化 |
| label 约束 | `^[a-z0-9][a-z0-9-]{0,15}$`（小写字母数字与连字符，≤16） | 直接进 uuid5 派生与 storage_state 文件名，必须无空格/中文/路径分隔符 |
| 会话数上限 | **4** | 常见越权验证只需要 2 个身份；4 留出"三种角色"的余量，又不至于失控 |
| 超限行为 | **拒绝并列出当前 4 个 label + 建议关闭哪个**（错误码 `session_limit_reached`，提示带"先 `session_close <label>`"） | 静默丢最旧会话会让正在跑的验证链失效 |
| 重复 label | **拒绝**（`session_exists`），不覆盖、不加后缀 | 覆盖会静默替换登录态 → 越权判定失真（最危险的一类静默错误） |

### D2 越权判定的输出形态

| 子问题 | 建议值 | 理由 |
|---|---|---|
| 谁落 finding | **判定器**（确定性比较）落 `task_finding`；模型只能"提议"，不能自己写 confirmed | 判据可复核；模型自述是误报的主要来源（P4 已有 critic 门禁，这里沿用同一原则） |
| 判定器入口 | 新函数 `runtime/authz_compare.py::judge(...)`（**不是新工具**，由 `mutate_compare`/`http_request` 的结果驱动） | 不新增工具；判定逻辑可单测 |
| 证据结构 | 每条 finding 挂 4 条 evidence：A 请求、A 响应、B 请求、B 响应；finding 里存对照表 `[{actor, status, len, body_hash, key_fields}]` | 满足"含 status/len/关键字段"；body_hash 便于去重与复核 |
| 成立条件 | **双向**：A→B 与 B→A 都拿到对方数据才算 `confirmed`；只有单侧 → `candidate` + reason | 单侧 200 可能是"该资源本来就公共"，双向能排除这类误报 |
| 安全版判定 | A→B 与 B→A 均为 403/404 → `refuted`（附"两侧状态一致"） | 与漏洞版形成对照；同一接口靠开关切换 |
| 数字判据 | 3 组样本（安全版 / 水平越权 / 垂直越权）**判对 3/3**；误报 ≤1 | 与批 3 的能力验收对齐 |

### D3 UI 触发条件

建议：**A（只由 AI 判定触发）+ 手动兜底 + 可关闭**

| 项 | 建议 |
|---|---|
| 自动提示条件 | `required_capability == authz.idor`，或 `decision_frame.claim` 命中越权关键词（idor/越权/水平/垂直/BOLA）→ 写 `authz_need_detected` 事件 |
| 提示形态 | 面板内一条 banner（不弹窗、不阻塞），文案："检测到越权验证意图，需要第二个登录身份" + 按钮【添加对比账号】 |
| 手动兜底 | 面板始终提供【添加对比账号】（受 D1 的 4 个上限约束），不依赖 AI 判定 |
| 可关闭 | banner 上有"不再提示"；写 `localStorage`（key `aias.authz.hint.dismissed`），**跨会话记住** |
| 为什么不用 B/C | B 的结构信号（参数里出现 `user_id`/`id`）误报率高（大量正常业务也有）；C 常驻开关会让面板长期两列，干扰单身份任务 |

### D4 靶场漏洞版/安全版切换

建议：**同一份代码 + `LAB_MODE=vuln|safe` + 同 compose 两个端口同时起（18081 safe / 18082 vuln）**

| 项 | 建议 |
|---|---|
| 实现 | 一个 `labs/IDOR/app.py`，读 `LAB_MODE`；行为差异只在"归属校验"一处 if |
| 编排 | `labs/IDOR/docker-compose.idor.yml` 起两个 service（同 image、不同 `LAB_MODE` 与端口） |
| 理由 | ① 对照实验要**同时在线**，否则每轮切换要重启并清状态；② 代码分叉会让"两版差异"不可控；③ 端口不同便于两条验收命令并行 |
| 健康检查 | 两侧都要 `/health` 且返回 `{"mode": "safe"|"vuln"}`，验收先断言模式 |

---

## 2. 多会话改造（四层 + 隔离验证）

### 2.1 helper（`tools/auth-browser-helper.py`）

| 现状 | 改成 |
|---|---|
| 单个 `_screen_context` / `_screen_page` / `SCREEN_STATE` | `_screen_contexts: dict[label, context]`、`_screen_pages[label]`、`STATE_TMPL = /tmp/aias_screen_{label}.json` |
| `/screen/show {url}` | `/screen/show {url, label}`（label 缺省 `primary`） |
| `/screen/cookies {url}` | `/screen/cookies {url, label}`，只读该 label 的 context |
| `_screen_call` 单线程池 | 仍单线程（Playwright 对象不能跨线程），但按 label 顺序串行 |

**隔离验证（helper 侧）**：两个 label 各登录一次 → 各自 `/screen/cookies` 的 cookie 集合不相交；
`/screen/cookies?label=primary` 里不出现 `secondary` 的 session cookie；重启容器后两侧都能恢复。

### 2.2 AI（`ai-platform/app/**`）

| 文件 | 改动 |
|---|---|
| `agent/executor.py::_dispatch_http_request` | 自动恢复从写死 `screen-login` 改为"按 label"：优先 `args["sessionId"]`，否则用任务当前 label 列表逐个尝试恢复 |
| `routers/runtime.py::login_handoff_finish` | `label` 透传（`sessionId = screen-login-<label>`）；`/screen/cookies` 带 label |
| `collector/session.py` | `adopt()` 增加 label 维度（`session_id` 已含 label，主要是列表/查询要按前缀过滤） |
| `runtime/service.py` 的 `build_available` | `sessions[]` 里带 label，供模型区分 A/B（**只读**，不改编译逻辑） |

**隔离验证（AI 侧）**：`_dispatch_http_request` 带 `sessionId=screen-login-secondary` 时，
发出的请求只带 secondary 的 cookie（用 lab-l2 的受保护页 + 两侧各一个 flag 验证）。

### 2.3 Java（`backend/src/main/java/**`）

| 文件 | 改动 |
|---|---|
| `controller/LoginHandoffController` | `/login-handoff`、`/finish`、`/screen*` 增加可选 `label`，原样透传给 AI |
| `task/TaskRuntimeService*`（如涉及） | 仅确认 `auth_session` 列表按 label 返回（内部端点已按派生 id 查，不需改表） |

**隔离验证（Java 侧）**：`GET /api/v1/tasks/{id}/auth-sessions`（若新增）只返回本任务的 label 列表；跨任务 404。

### 2.4 前端（`frontend/src/**`）

| 文件 | 改动 |
|---|---|
| `components/AuthPanel.vue` | label chips（最多 4）、【添加对比账号】、【关闭该会话】；`authz_need_detected` banner + "不再提示" |
| `views/TaskDetailView.vue` | 把 `auth_step` 事件里的 `label` 传进面板 |
| `api/tasks.js` | 新增/透传 `label` 参数 |

**隔离验证（前端）**：`auth-panel.test.js` 新增 3 条：① 4 个 label 后按钮禁用并提示；
② 关闭 primary 后 secondary 仍在；③ "不再提示"写入 localStorage 且刷新后不再出现。

---

## 3. 三个新靶场（漏洞点 / 预期命中 / 验收数字）

### 3.1 IDOR 靶场（`labs/IDOR/`）

| 项 | 内容 |
|---|---|
| 漏洞点 | `GET /api/orders/{id}`：`safe` 模式校验 `order.owner == current_user`；`vuln` 模式只校验登录 |
| 数据 | 用户 A（`alice`）持有 order 1001/1002；用户 B（`bob`）持有 2001/2002；响应体带 `owner` 与 `secret_marker` |
| 预期命中 | vuln：A 读 2001 → 200 且 `secret_marker` 属于 B；safe：A 读 2001 → 403 |
| 验收数字 | 双向验证：A→B 与 B→A 在 vuln 下都 200 且含对方 marker；safe 下都 403；判定器 `confirmed`/`refuted` 各 1 次，误报 0 |
| 健康检查 | `/health` → `{"mode": "safe"|"vuln", "users": ["alice","bob"]}` |

### 3.2 多步占位符靶场（`labs/PLACEHOLDER/`）

| 项 | 内容 |
|---|---|
| 漏洞点 | 不是漏洞，是**流程契约**：`POST /step1` 下发一次性 `token`（含 `step1.id`），`POST /step2` 必须原样带回 `token` 且引用 `step1.id`；缺失/篡改 → 400 且 `{"error":"token_mismatch","expected_ref":"{{step1.id}}"}` |
| 预期命中 | 占位符解析器 `{{token}}` / `{{session}}` / `{{step1.id}}` 正确替换；未定义引用显式报错 |
| 验收数字 | 正确流程 2 步全 200；未定义引用 1 次 → 显式 `undefined_placeholder`；错误 token 1 次 → 400；三步串行可复跑 3 次结果一致 |
| 健康检查 | `/health` → `{"mode": "ready"}` |

### 3.3 限流/风控靶场（`labs/RATELIMIT/`）

| 项 | 内容 |
|---|---|
| 漏洞点 | 不是漏洞，是**响应形态**：`/login` 在 N 次失败后返回三种形态之一（按 `MODE`）：`429`（带 `Retry-After`）/ 验证码升级（返回 `captcha_required`）/ 短时封禁（`403 locked` 60s） |
| 预期命中 | agent 能识别三种形态并切换策略（退避 / 转人工 / 停手），不把它当"登录失败" |
| 验收数字 | 三种形态各触发 1 次，识别率 3/3；触发后 60s 内不再打同一路径（事件里可见退避） |
| 健康检查 | `/health` → `{"mode": "429"|"captcha"|"lock", "attempts": N}` |

> 三个靶场都要求：`docker compose -f <lab>.yml up -d` 一键起、`/health` 有模式字段、README 写漏洞点与预期结果。

---

## 4. 验收判据（批 2 出口，逐条数字）

```text
M1 多步登录：auth-lab 第 1 步通过后自动 refresh → 第 2 步字段（email_code/question/invite）+ 验证码图出现
            错码分支：站点原文回显 + 面板不卸载（连续 2 次）
M2 越权：IDOR vuln A→B 200 且含 B marker、B→A 200；safe 两侧 403；判定器 confirmed×1 / refuted×1；误报 0
M3 登录态复用：画面登录后不切会话直连受保护页 200；docker restart handoff 后仍 200（两侧 label 各自保持）
M4 会话上限：第 5 个 label 被拒（session_limit_reached）且提示关闭哪个；重复 label 被拒（session_exists）
M5 隔离：primary 的 cookie 不出现在 secondary 的请求里（逐条证据核对）
M6 占位符：{{token}}/{{session}}/{{step1.id}} 各替换 1 次成功；未定义引用显式报错
M7 限流：429 / captcha / lock 三形态识别 3/3
M8 回归：GLOBAL 9/9；容器 AI 全绿；前端全绿
```

---

## 5. 预计改动文件清单（`git diff --stat` 预期范围）

```text
tools/auth-browser-helper.py                     +180 / -40   （多 screen context + label）
ai-platform/app/agent/executor.py                 +30 / -10   （按 label 恢复会话）
ai-platform/app/routers/runtime.py                +25 / -5    （label 透传）
ai-platform/app/collector/session.py              +20 / -5    （adopt 按 label）
ai-platform/app/runtime/service.py                +5  / -0    （build_available 带 label，只读）
backend/.../controller/LoginHandoffController.java +30 / -5    （label 参数）
frontend/src/components/AuthPanel.vue             +160 / -30  （chips/添加上限/可关闭提示）
frontend/src/views/TaskDetailView.vue             +15 / -5
frontend/src/api/tasks.js                          +10 / -0
frontend/tests/auth-panel.test.js                 +120 / -0  （3 条新用例）
ai-platform/tests/test_runtime_authz_compare.py   +200 / -0   （判定器单测，新增）
ai-platform/tests/test_session_labels.py          +150 / -0   （label 上限/重复/adopt，新增）
labs/IDOR/**                                      +400 / -0   （新增）
labs/PLACEHOLDER/**                               +250 / -0   （新增）
labs/RATELIMIT/**                                 +250 / -0   （新增）
docs/acceptance/matrix.json                       +40 / -0    （M1–M7 登记）
```

**预期不允许出现**的行（出现即越界）：

```text
ai-platform/app/runtime/models.py
ai-platform/app/runtime/compile_args.py
ai-platform/app/runtime/arg_hints.py
ai-platform/app/runtime/tool_router.py
ai-platform/app/collector/spec.py
```

---

## 6. 建议施工顺序（每步单独验收，不攒一起）

```text
S1 helper 多 screen context + label（先让 /screen/show 与 /screen/cookies 支持 label，单测覆盖）
S2 AI 侧按 label 恢复 + finish 透传 label（用两个 label 各打一次受保护页验证隔离）
S3 Java 透传 label（backend 测试 + 真栈 curl）
S4 前端 chips / 上限 / 可关闭提示（vitest 3 条）
S5 IDOR 靶场（safe+vuln 双端口）+ 判定器 authz_compare（单测 + 真栈双向）
S6 占位符靶场 + 跨步骤替换（单测 + 真栈）
S7 限流靶场 + 三形态识别（真栈）
S8 matrix 登记 M1–M7 → 跑 GLOBAL + 批 2 验收脚本
```

---

## 7. 待你拍板的点（回我一句即可）

```text
D1  label：用户输入为主 + 系统默认 primary/secondary？上限 4？重复创建拒绝（不覆盖）？
D2  finding 由判定器落库（模型只能提议）；成立必须双向；安全版判 refuted —— 认可？
D3  UI 走 A（AI 判定触发）+ 手动兜底 + 可关闭（localStorage 记住）—— 认可？
D4  靶场同代码 + LAB_MODE + 双端口（18081 safe / 18082 vuln）—— 认可？
```
