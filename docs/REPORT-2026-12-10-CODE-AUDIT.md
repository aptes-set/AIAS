# 代码审计报告 · 2026-12-10（阶段 0）

- 仓库：`D:\projects\AIAS` 分支 `v8-clean`，HEAD `1722ade`（= 基线 `7ea95ad` + 一个 docs 提交）
- 部署仓：`D:\projects\AIAS-docker` 分支 `main`，HEAD `87c5ee5`
- 审计时间：2026-12-10 00:00–00:2x（Asia/Shanghai）
- 审计范围：任务书 §2.1 全部目录 + `scripts/acceptance.ps1` + `docs/acceptance/matrix.json`
- 审计口径：**每条结论都来自命令输出**；拿不到运行态证据的写「未验证」，不写「应该」
- 证据目录：`docs/evidence/audit-20261210/`（原始输出，逐条可复跑）
- 本轮**不改产品代码**（只审不改）；审计期间自建的一条 `auth_session` 测试行已删除

---

## 0. 摘要

| 项 | 结论 |
|---|---|
| 13 条已知修复 | **10 条确认修复**、**2 条部分修复**、**1 条引入新问题** |
| 已知未修 A–E | **5 条全部仍然存在**（A 还多一层：同族工具有两个名字并存） |
| 新发现缺陷 | **12 条**（阻断 1 / 高 3 / 中 4 / 低 3 / 信息 1），含 2 条「验收假绿」与 1 条「容器内测试红」 |
| 批 1 的根因判断 | **需要修正**：不是「模型给空 args」，而是「运行时根本没有把模型输出接到 args 的通道」——`DecisionFrame` 无参数字段，`service.step` 只调 `_default_args` |
| 批 1 是否被阻断 | **被阻断**，阻断项是 NEW-01（参数通道缺失）+ NEW-02（证据无 URL）+ NEW-03（`__pause__` 被吞成假证据） |
| 基线数字 | 与 `00-CURRENT-STATE.md` **不符**：宿主 AI 1473 passed/36 skipped/0 failed（文档写 1777/36/0）；前端 59/65（6 红，文档写全绿）；主库 `task=0`（文档写 24），但 `task_evidence=144` 孤儿 |
| GLOBAL 8/8 | 现在**跑不出来**（前端 6 红）；且 `G-05` 存在**假绿路径**，即使红也会 PASS |

一句话：**上一轮的 13 个修复里 10 个真的落地了，但「推理层 → 工具参数」这条主链根本没有通道**；`invalid_args` 只是表象，`args` 从来就没被模型影响过。批 1 要做的是「新建通道」，不是「兜底修补」。

---

## 1. 方法与基线

### 1.1 运行态基线（实测）

```text
docker ps                          → 16 个容器在跑（aias-* 15 + sx-lab-control-plane 1）
aias-ai 挂载                        → /app/app ← AIAS\ai-platform\app（bind，rw），所以容器内跑的就是仓库代码
工具数                             → registered_names() = 123
主库 aias 行数                     → task=0  scan_task=1  auth_session=5  task_event=0
                                     task_evidence=144  task_attempt=1  task_finding=0
```

命令：

```powershell
docker inspect aias-ai --format '{{json .Mounts}}'
docker exec -i -w /app -e PYTHONPATH=/app aias-ai python -c "from app.kernel.registry import registered_names as r; print(len(list(r())))"
```

> 与任务书差异：任务书写「task 表 24 行，必须先清」；实测已是 0。**但 144 行 evidence / 1 行 attempt 是孤儿**（task 已被删），`G-06` 只查 `task` 行数，看不到它们（→ NEW-12）。

### 1.2 测试基线（两个口径，都实测了）

| 口径 | 命令 | 结果 |
|---|---|---|
| 宿主（= `G-04` 实际执行的地方） | `cd ai-platform; python -m pytest -q --no-header` | **1473 passed / 36 skipped / 0 failed**，与 `known-red.json` 基线完全一致 |
| 容器（= 文档推荐的跑法） | `docker exec -w /app -e PYTHONPATH=/app aias-ai python -m pytest -q` | **1479 passed / 8 failed / 21 errors / 1 skipped** |
| 前端 | `cd frontend; npx vitest run` | **59 passed / 6 failed（65）** |
| 前端构建 | `npm run build` | exit 0（仅 chunk 体积告警） |

容器那 29 项红/错里：**24 项是路径/挂载假设问题、4 项是"假设没有 LLM key"、1 项是白名单口径冲突**，逐类已定位（→ NEW-06）。

---

## 2. 13 条已知修复逐条复核

> 每条格式：声称 → 复核方法 → 命令/输出 → 结论（+ 严重度、是否影响批 1）

### #1 `app/captcha/detect.py`：SPA 登录页判定，`data.url=None` 回落 target

**声称**：URL 为 null 时回落 `target`，SPA 登录页必须命中。

**方法**：构造真实 observation 形态（`data.url=None`），6 个用例。

```powershell
Get-Content docs\evidence\audit-20261210\a1-detect.txt
```

```text
PASS A1-1 data.url=None + target=/login (SPA)
     {"reason": "SPA 登录页（HTML 无密码框，由前端渲染）", "url": "https://id.dlmu.edu.cn/login?service=...", ...}
PASS A1-2 url=None 且 target 为空（不命中，证明回落生效）
PASS A1-3 普通首页   PASS A1-4 已登录 dashboard（排除）
PASS A1-5 401 老规则 PASS A1-6 login_handoff 自跳过
```

**结论：确认修复**。附两条边界（不是新 bug，但要写进限制）：

1. `_is_spa_login_page` 要求 **URL 带 `/login|/sso|/cas|...`**。若登录墙在子路径而 `task.target` 是裸域（`https://x.test` → `/admin` 才跳登录），回落拿不到路径 → **仍然漏检**。这正是 NEW-02 的连带影响。
2. `_SPA_MARKERS` 含短子串 `"cas"`/`"sso"`，Element Plus 的 `el-cascader` 类名含 `cas`，理论上可误判（触发条件要求 URL 含 /login 且标题含"登录"，实际概率低）。

### #2 `app/runtime/worker.py`：`_maybe_login_handoff` 在 http 步骤后自动移交

**方法**：真 worker 实例 + stub `login_handoff`（避免动真任务）。

```text
PASS #2 _maybe_login_handoff 返回 True  calls=[({'url': 'https://id.dlmu.edu.cn/login', ...}, 't-audit')]
PASS #2 写 login_wall_detected 事件        ['login_wall_detected']
PASS #2 普通页面不误判
```

**结论：确认修复**。但同一函数在 `tick()` 里的调用点有一个副作用：命中后 `return`（不是 `continue`），本 tick 其余任务全部跳过（→ NEW-08，低）。

### #3 helper `_fill_fields`：`fill` 改逐字符 `type`

**方法**：读代码 + 用 helper 真跑 auth-lab 第一步。

```python
page.click(selector); page.fill(selector, ""); page.type(selector, text, delay=35)
```

**结论：确认修复（代码层），但任务书给的验收判据不判别**。

- auth-lab 登录页的 JS 是 `document.getElementById('password').value` 直读，**没有任何前端加密**（`AuthLabController` 的内联脚本实测无 encrypt/crypto/fetch 前置处理）。
- 也就是说：`fill` 在 auth-lab 上同样能登进去。**「站点回密码错而不是请完善信息」不能证明这个修复**。
- 真正能证明它的是金智（dlmu）那类 `croypto` 站点，或新造一个带前端加密的靶场。建议批 2 顺手加一个 `auth-lab-enc` 变体（页面用 JS 把密码哈希后再提交，服务端只认哈希）。

严重度：中（判据失效，不是功能失效）。影响批 2：需要补靶场，否则这条永远是「无法证伪」。

### #4 helper `_answer`：有验证码时禁止空 value（422 `captcha_required`）

```text
probe: 200 kind= image
A answer-without-captcha: 422 {"ok": false, "error": "captcha_required: 该站点有验证码（image），提交前必须填；空验证码提交会消耗一次尝试"}
```

**结论：确认修复**。同时确认了「无验证码站点只填 fields 不被拦」的分支（`if kind != "none" and not value and not has_inline_captcha`）。

### #5 helper `_grab`：data-url / img-fetch / api-json 三形态，不可见元素不截图

**方法**：auth-lab（api-json 形态）+ 自建最小 PNG 服务器（img-fetch 形态）。

```text
# api-json（auth-lab）：正常
grab: 200 {"source": "api-json", "bytes": 3295, "sha256": "99f656d7...", "src": ".../auth-lab/captcha?ts=0"}

# img-fetch（真实 image/png 端点）：500
probe: 200 {"session_id": "...", "tier": "http_form"}
grab : 500 {"ok": false, "error": "name 'b64' is not defined"}
```

**结论：部分修复 —— img-fetch 形态引入新问题（NEW-04，高）**。

```python
# tools/auth-browser-helper.py:679-684
img = "data:image/png;base64," + str(raw["b64"])
return {..., "bytes": int(len(str(b64)) * 0.75),   # ← b64 未定义（应为 raw["b64"] 或 img）
        ...}
```

- 静态证据：`python -m pyflakes /tmp/helper.py` → `681:74: undefined name 'b64'`（`a2-pyflakes-helper.txt`）
- 动态证据：`docs/evidence/audit-20261210/a3-grab-imgfetch.txt`（上面的 500）
- **auth-lab 恰好返回 JSON，走的是 api-json 分支，把这个 bug 藏住了** —— 这正是「修一个带出另一个」的典型。
- `data-url` / `element-shot` 两个分支代码看着正确，但**未单独实测**（本报告不宣称它们通过）。

严重度：**高**。任何把验证码当 `image/*` 直接返回的站点（最常见形态）取图必 500，HTTP 层会被 `helper_client` 包成 503，用户看到「AI 服务暂不可用」。直接影响批 2 多步登录。

### #6 helper `/screen/show` `/screen/cookies`：单线程 `ThreadPoolExecutor`

```text
screen/show #1: HTTP 200 ok=True
screen/show #2: HTTP 200 ok=True
screen/show #3: HTTP 200 ok=True
```

**结论：确认修复**（`_SCREEN_EXECUTOR = ThreadPoolExecutor(max_workers=1)`，所有 screen 操作 `_screen_call` 投递）。

### #7 helper：`storage_state` 持久化，容器重启不丢 cookie

```powershell
docker restart aias-browser-browser-handoff-1
```

```text
after restart cookies: 200 count= 24 err= None names=['load_time','INGRESSCOOKIE','SESSION','LAB_CAPTCHA_ID',...]
after restart screen/show: 200
```

**结论：确认修复**（`/tmp/aias_screen_state.json`；`docker restart` 保留容器可写层）。

> 边界：`docker compose up -d --force-recreate` / 换容器会丢 `/tmp`。要「重启不丢」还得是 `docker restart`；批 4 若做 compose 重建，需要把 `SCREEN_STATE` 挂到 volume 上。

### #8 helper：cookie 按目标域过滤

```text
cookies(all):                count=24  names=[... 'gitee-session-n', 'AG_CAS_REQUEST_URI', 'AG_session', ...]
cookies(filtered auth-lab):  count=1   names=['LAB_CAPTCHA_ID']
```

**结论：确认修复**（`_screen_cookies_sync` 里 `host == domain or host.endswith("."+domain) or domain.endswith(host)`）。

### #9 `/login-handoff/finish`：抓 cookie → 落 auth_session → 回 running

**方法**：真 helper（真抓 cookie）+ 假 `TaskRuntimeClient`（不污染真任务）。

```text
result: {"ok": true, "cookie_count": 1, "stored": true, "resumed": true,
         "note": "登录态已落库，任务已回到 running 继续扫描"}
events: ['login_finished']
transitions: [('audit-finish-1', 'running', 'human completed login in real screen')]
PASS #9 finish: 抓 cookie -> 落库 -> 回 running
```

**结论：确认修复**。状态机也允许：`TaskStateMachine` 里 `WAITING_LOGIN → RUNNING` 合法。

> 未验证：真 backend 侧的 transition 走的是 internal endpoint（本用例用假 client 替代）。批 2 用真任务补一次。
> 附带：这个用例往 `auth_session` 写了一条 `task_id='audit-finish-1'` 的行，审计结束已删除（`auth_session` 6 → 5）。

### #10 helper 的 400/422 不再包成 503

**结论：部分修复**。只有 `/answer` 做了映射：

```python
# app/routers/runtime.py:494-500
if "HTTP 400" in text or "HTTP 422" in text:
    raise HTTPException(status_code=422, detail=text)
raise HTTPException(status_code=503, ...)
```

`/login-handoff`（probe）、`/captcha`、`/refresh`、`/screen/*` 仍一律 503。

**当前无用户可见影响**（helper 只在 `_answer` 返回 422；probe 只返回 400），但一旦 helper 在 probe 上加校验，就会重新变成「AI 服务暂不可用」。→ NEW-10（低）。

### #11 `http_request` 无 current 时自动恢复 `screen-login`

```text
PASS #11 current 为空时自动调 session_switch  [({'sessionId': 'screen-login'}, 't-audit-11')]
PASS #11 恢复后请求带上 session cookie        {'JSESSIONID': 'abc'}
```

**结论：确认修复**（单元级：stub `_dispatch_session_switch` + 真 `_dispatch_http_request`）。

> 限制：label 写死 `screen-login`，只恢复「唯一那条」。批 2 的多会话必须改成按 label / 按角色恢复（→ E）。

### #12 `collector/session.py` `adopt()`：从 auth_session 解密装回内存

```text
PASS #12 adopt 后内存可取到会话
PASS #12 adopt 后 switch 成功   {"current": "screen-login", "label": "screen-login", "roleTag": "anonymous"}
```

**结论：确认修复（单元级）**；端到端（真 backend 404/200 两条分支、worker 重启后 switch）**未验证**——批 2「登录态复用」用例时一并验。

> 代码瑕疵：`adopt()` 里 136-137 行是重复赋值死代码（→ NEW-09，低）。

### #13 前端 `AuthPanel.vue`：表单已删、自由 URL 模式 2 个按钮、成功回显 cookie 数

**方法**：读模板 + 跑前端测试。

- 模板 `v-else` 分支只剩进度条 + 一句提示，**没有任何 `input`/`el-input` 账号密码字段**（129-133 行注释写明「不再渲染字段表单」）。自由 URL 模式确实只有 2 个按钮（`open-real-screen` / `capture-cookies`），成功回显 `cookie_count`。
- **但**：`npx vitest run` → `Tests 6 failed | 59 passed (65)`，6 条全在 `tests/auth-panel.test.js`，原因都是还在找 `[data-test="auth-form"]`（已随表单一起删掉）。

```text
× renders adapter fields, login url, bilingual labels and step progress
× refreshes the captcha image without submitting
× sends only on click and disables the button during cooldown
× advances to next_step with updated fields
× keeps the form retryable and clears the password after a failed submit
× surfaces needs_browser without submitting on its own
```

**结论：功能确认修复，但引入新问题（NEW-05，中）**——删表单时没同步删/改测试，前端基线从「65 全绿」变成「6 红」。

---

## 3. 已知未修 A–E 复核

| # | 声称的问题 | 复核结论 | 证据 |
|---|---|---|---|
| A | 工具空参数：`js_api_extract`/`pivot_exec`/`upload_bypass_probe` 被 `{}` 调用只回 schema 报错 | **仍在**，并且更糟：`js_api_extract` 的 schema **没有 required**，空参不被 schema 拦，直接进 handler 回 `url or content required`，而 `normalize()` 又把 `data` 填成一堆 `null` 字段，看起来像"跑过" | 生产库 29 条证据（见 §4.1 的 source 统计表）；`a12-known-bugs` |
| B | 路由不检查前置：`pivot_exec` 未建 channel 仍被排第一 | **仍在**（措辞要改：它是第 4 位，不是第一）。`pivot_exec` 的 `preconditions = {}`，路由引擎只认 `requires_session`/`requires_evidence_types` 这类声明 | `pivot_exec 在路由表内: True` / `pivot_exec 声明的 preconditions: {}` |
| C | 工具报错不引导 | **仍在**：`invalid_args` 返回体只有 `summary`+`validation_errors`，没有 `hint`、没有 `available` | `app/runtime/executor.py:76-88` |
| D | 多步登录只探当前页字段 | **仍在**：`PROBE_JS` 只能产出 `username/password/captcha` 三个角色；auth-lab 第二步的 `email_code / question(select) / invite / nickname` **一个都表达不出来** | `无法表达的角色: ['email_code','question','invite','nickname']` |
| E | 单会话，无法 A 打 B | **仍在**：`screen-login` 在 `routers/runtime.py` 写死 1 处、`executor.py` 写死 1 处；没有 label 化入口 | `runtime.py 里写死的 sessionId: ['screen-login']` |

补充（D 的前置）：auth-lab **第一步就带图形验证码**（probe `kind=image`），且 `CaptchaServiceImpl` 把答案放 Redis `captcha:<id>`（5 分钟）。批 2 要自动化走完两步，最省事的合法路径是**验收脚本从 Redis 读答案**（只用于本地靶场），而不是 OCR 或人工。

---

## 4. 新发现缺陷（12 条）

> 编号 `NEW-xx`；严重度：阻断 / 高 / 中 / 低。每条给复现命令。

| # | 缺陷 | 严重度 | 影响批 1 | 影响批 2 |
|---|---|---|---|---|
| NEW-01 | 推理层 → 工具参数没有通道（`_default_args` 覆盖 9.0%） | **阻断** | ✅ 就是批 1 | 间接 |
| NEW-02 | `ResponseSpec` 无 `url` → 证据不可复核 | 高 | ✅ | ✅ |
| NEW-03 | `__pause__` 被吞成「成功但空」的证据 | 高 | ✅ | ✅ |
| NEW-04 | helper `_grab` img-fetch `b64` 未定义 → 500 | 高 | — | ✅ |
| NEW-05 | 前端 6 测试红 + `G-05` 退出码掩码（假绿） | 中 | ✅ | — |
| NEW-06 | 容器内 AI 全量 29 项红；门禁只测宿主 | 中 | ✅ | — |
| NEW-07 | `js_api_extract` / `js_extract_apis` 并存（前者无 required） | 中 | ✅ 熔断依赖它 | — |
| NEW-08 | `tick()` 命中登录墙后 `return`（饿死同 tick 其它任务） | 低 | ✅ 顺手 | — |
| NEW-09 | `SessionStore.adopt` 死代码 | 低 | 顺手 | — |
| NEW-10 | helper 4xx→503 只覆盖 `/answer` | 低 | — | 潜在 |
| NEW-11 | 文档口径漂移（1777/65/24/122） | 信息 | 报告已对齐 | — |
| NEW-12 | 孤儿证据 144 行（`task=0` 但 `task_evidence!=0`） | 中 | ✅ 清库口径 | — |

### 4.1 NEW-01【阻断】推理层 → 工具参数：**根本没有通道**

**现象**：`DecisionFrame` 没有参数字段；`service.step` 的 args 只有一条来源。

```python
# app/runtime/service.py:446-450
chosen = tool_name or (routed[0].name if routed else None)
...
args = tool_args or self._default_args(chosen, task, len(tree.get("attempts") or []))
```

`_default_args` 只按**工具名**枚举了 13 个，其余一律 `{}`：

```python
# app/runtime/service.py:877-895
if tool in ("http_request","sandbox_http","browser_capture","crawl_website","fetch_js_content",
            "security_headers_check","sqlmap_scan"): return {"url": target, "method": "GET", "timeout": 10}
if tool == "dns_lookup": ...
if tool == "port_scan": ...
if tool in ("session_create","credential_use"): ...
if tool in ("mutate_compare","open_redirect_check"): ...
return {}          # ← 其余 110 个工具全走这里（123 - 13）
```

**量化**（`a6-args-coverage.txt`）：

```text
capabilities checked   : 34
top-1 args == {}       : 19
top-1 invalid_args     : 16/34
tools with required    : 111
_default_args 合法     : 10  ['browser_capture','crawl_website','dns_lookup','fetch_js_content',
                              'http_request','open_redirect_check','port_scan','sandbox_http',
                              'security_headers_check','sqlmap_scan']
覆盖率                 : 9.0%
```

生产库里的历史证据（`task_evidence` 144 行，按 source 统计）：

| source | n | ok=true | invalid_args |
|---|---|---|---|
| http_request | 75 | 75 | 0 |
| js_api_extract | 29 | 0 | 0（走 handler 的 `url or content required`） |
| browser_capture | 17 | 17 | 0 |
| **pivot_exec** | 10 | 0 | **10** |
| **oauth_flow_map** | 7 | 0 | **7** |
| **upload_bypass_probe** | 2 | 0 | **2** |
| jwt_forge | 2 | 2 | 0 |
| **js_extract_apis** | 2 | 0 | **2** |

**修正任务书 §3.1 的根因表述**：

> 任务书说「`decision_frame.next_action` 是对的，`tool_call.args` 是 `{}`」。
> 实测更准确的说法是：**`tool_call.args` 从来没被模型影响过**——模型只输出 `next_action` 自然语言，路由按 `required_capability` 挑工具，参数由 `_default_args` 用 `task.target` 硬填。
> 所以 §3.1 的 ①（args_hint）是**新增契约字段**，②（兜底编译）才是主工程量，③（compiled_args 事件）必须能区分「hint 直用 / 从 next_action 抽 / 从 observation 抽 / target 兜底」。

**判据副作用（批 1 必须一起解决）**：`_default_args` 给 `http_request` 的 URL 永远是 `task.target`（第 2 步起追加 `?aias_probe=N`）。于是 75 条 http 证据全是「同一个入口 URL ± 伪参数」——即使 `args` 非空率 90%、`invalid_args=0`，也还是**0 发现**。批 1 的验收必须加一条：**证据里出现 ≥2 个不同路径/参数**。

**复现**：

```powershell
docker cp docs\evidence\audit-20261210\args_coverage.py aias-ai:/tmp/args_coverage.py
docker exec -w /app -e PYTHONPATH=/app aias-ai python /tmp/args_coverage.py
```

---

### 4.2 NEW-02【高】`ResponseSpec` 没有 `url` 字段 → 所有 http 证据不知道自己打了哪个 URL

```python
# app/collector/spec.py:34-49
@dataclass
class ResponseSpec:
    exchange_id, status, headers, body, body_preview, body_hash, elapsed_ms,
    redirect_chain, tls_info, set_cookies, error      # ← 没有 url
```

`normalize()` 取 `doc.get("url") or doc.get("final_url")` → 永远 `None`；`_bounded_observation()` 写进证据的 `data.url` 也永远 `null`。

**实测**：75/75 条 `http_request` 证据 `data.url` 为 null。真实调用返回的 dict 键就是 dataclass 字段（`spec.py` 里没有 `url`）：

```text
ResponseSpec 字段: exchange_id status headers body body_preview body_hash
                   elapsed_ms redirect_chain tls_info set_cookies error
真机调用 a5 里 http_request 的返回: 只有 ['__pause__']（见 NEW-03）——
   即连 status/body_preview 都拿不到，比"url 为 null"更糟
```

**影响**：
1. 证据链不可复核（不知道打了哪条 URL，`redirect_chain` 又没进 observation）；
2. `detect_login_wall` 只能靠 `target` 兜底 → 登录墙在子路径时漏检（#1 的边界）；
3. 批 1 验收 ③「证据中出现真实 http_exchange（含 status/headers/body_preview）」虽然字面满足，但**没有 URL 的 exchange 不算可复现证据**。

**修法（批 1，1 行级）**：`ResponseSpec` 加 `url: Optional[str]`，`execute()` 里 `resp_spec.url = str(raw_resp.url)`；`normalize._data` 已经优先取 `url`，不用改。

---

### 4.3 NEW-03【高】`__pause__` 在新 runtime 里被吞成「成功但空」的证据

`_dispatch_http_request` 命中验证码时**提前 return，丢弃整个响应**：

```python
# app/agent/executor.py:340-347
try:
    from app.collector.captcha import detect_captcha
    pause = detect_captcha(resp)
    if pause:
        return {"__pause__": pause}      # ← 响应没了
except Exception:
    pass
```

`__pause__` 只有**旧** `app/agent/planner.py` 处理（768-769 行）；新 runtime 没有任何一处认它：

```text
grep "__pause__"  →  agent/executor.py:345,826,863
                     agent/planner.py:681,768,769
                     runtime/*:  0 处
```

实测 observation：

```text
observation.ok      : True
observation.error   : ''
observation.data    : {"status": null, "url": null, "headers": {}, "body_preview": "", "links": [], "forms": [], "title": null}
observation.summary : {"__pause__": {...}}
_attempt_status     : success   <-- 被记成成功证据
```

**影响**：
- 任何带验证码的页面，`http_request` 都返回「成功但空」→ 假证据、任务不进入 waiting_captcha、模型看不到那是验证码；
- 批 2 的多步登录第一步必然撞上（auth-lab 第一步就有图形码）；
- 与 NEW-02 叠加，等于「有 75 条 http 证据、没有一条说明打了谁、其中一部分连响应体都没有」。

**修法（批 1）**：`runtime/executor.py` 识别 `__pause__` → 返回 `{"ok": false, "error": "captcha_required", "hint": "...", "data": {"pause": ...}}`，并让 `worker` 走 `waiting_captcha`；或至少把原响应一起带回来。

---

### 4.4 NEW-04【高】helper `_grab` img-fetch 分支 `b64` 未定义（见 §2 #5）

```text
grab : 500 {"ok": false, "error": "name 'b64' is not defined"}
```

复现（两分钟）：

```powershell
python docs\evidence\audit-20261210\serve_png.py 18899          # 起一个只吐 image/png 的最小站
python docs\evidence\audit-20261210\repro_grab.py               # probe + grab
```

---

### 4.5 NEW-05【中】前端 6 条测试红 + `G-05` 假绿

- 6 条红：§2 #13。
- **假绿**：`matrix.json` 的 G-05 命令是 `npm test; npm run build`，`expect.exit=0`。PowerShell 里 `a; b` 的 `$LASTEXITCODE` 取**最后一条**：

```text
case1 (exit 1; exit 0) LASTEXITCODE=0
case2 (exit 0; exit 1) LASTEXITCODE=1
```

  实测 `npm run build` exit 0 → **G-05 现在就是 PASS，尽管前端测试 6 红**。上一轮记录的 `GLOBAL 8/8`（`GLOBAL-20261209_201204.json`，G-05 PASS）无法区分「测试全绿」和「测试全红」。

**修法（批 1，改 matrix 不改产品）**：`npm test` 与 `npm run build` 拆成两条 item（G-05a/G-05b），或写成 `npm test; if ($LASTEXITCODE -ne 0) { exit 1 }; npm run build`。

---

### 4.6 NEW-06【中】容器口径的 AI 全量是红的（29 项），门禁只测宿主

| 失败类 | 数量 | 根因 | 性质 |
|---|---|---|---|
| `test_auth_browser_helper.py` | 9 ERROR | `HELPER_PATH = parents[2] / "tools" / ...`：宿主=`AIAS\tools` ✓，容器=`/tools` ✗（`tools/` 没挂进容器） | 测试定位依赖目录布局 |
| `test_kb_governance_p8.py` | 12 ERROR | `CORPUS_DIR = Path("/scripts/e2e/p8_poison_corpus")` 硬编码绝对路径；容器里在 `/app/scripts` | 测试硬编码 |
| `test_runtime_p3_contract.py` | 3 FAILED | 找 `parents[1]/scripts/*.py` = 容器 `/app/scripts`，但容器把**仓库根** `scripts/` 挂到了 `/app/scripts`（`ai-platform/scripts/` 没挂） | **compose 挂载错目录** |
| `test_perf.py` / `test_intel.py` / `test_crypto.py` / `test_analyze_js.py` | 4 FAILED | 断言 `body["fallback"] is True  # 本环境无 LLM`；容器里有 `DEEPSEEK_API_KEY` → 走 LLM 路径，fallback=False | 测试假设无 LLM |
| `test_binary_tools.py::test_path_outside_roots_is_rejected` | 1 FAILED | 负样本选 `/etc/passwd`，而 `path_roots._BASE_ROOTS` **有意包含 `/etc`**（`path_roots.py:20-28`）→ 容器里合法；宿主上 `/etc/passwd` 解析不到 root 下才"通过" | 测试与实现口径冲突（见下） |

合计 8 failed + 21 errors = 29，与汇总行一致。

> `path_roots` 这条要单独记一笔：白名单里 `/etc`、`/root`、`/home` 是**产品有意允许**的（注释写明"容器里行为不变"）。也就是说 AI 容器内的文件类工具（`file_type`/`elf_info`/`pcap_summary`/`hash_file`…）可以读 `/etc/passwd`。这是既有的策略选择，不是本轮引入；但它与 `test_path_outside_roots_is_rejected` 的意图相反，而且 `G-07` 的代码自检也没覆盖这条。批 4 做「MCP 沙箱 + 审计」时应一并重新定白名单（建议容器内只留 `/app/data` + `/tmp`）。

**影响**：`G-04` 只跑宿主（`Run-Command` 用 `powershell -Command`），所以「AI 全绿」不代表容器里绿；`test_auth_browser_helper` 是 helper 唯一的单测，在容器里从来没跑过 —— 这直接解释了为什么 NEW-04 能活到上线。

**修法（批 1 顺手）**：compose 增加 `ai-platform/scripts → /app/ailocal-scripts` 或把测试改成 `Path(__file__).resolve().parents[1]`；`test_kb_governance_p8` 改相对路径；helper 测试改成按仓库根定位并接受环境变量覆盖。

---

### 4.7 NEW-07【中】两个 js 抽取工具并存，一个没 required

```text
js_api_extract   schema_required=[]           props=['url','content']      （authz_tools.py:1078）
js_extract_apis  schema_required=['js_text']  props=['js_text','source']
```

模型 29 次调前者（空参 → handler 报 `url or content required`），2 次调后者（schema 直接拦）。两者返回结构还不同：前者 `ok=false` 但 `data` 被 `normalize()` 填成一堆 `null`（看起来像"执行过"），后者 `data={}`。

**影响**：A 的加倍版。批 1 的「连续 3 次 invalid_args 就熔断」对 `js_api_extract` **永远不触发**（它不是 invalid_args，是 handler 级失败）。

**修法**：合并成一个工具（保留 `js_extract_apis` 的 required），另一个标记 `implemented=false` 或做别名。

---

### 4.8 NEW-08【低】`tick()` 命中登录墙时 `return` 而不是 `continue`

```python
# app/runtime/worker.py:507-512
state["steps"] = int(state["steps"]) + 1
if await self._maybe_login_handoff(task_id, task, result):
    await self._save_state(task_id, state)
    self.steps[task_id] = int(state["steps"])
    return                      # ← 本 tick 剩下的任务全部跳过
```

一个任务撞墙，本轮其它任务饿死一个 tick（下一轮恢复，因为该任务已转 waiting）。lease 也没显式 `_release`（靠 30s TTL）。批 1 顺手改 `continue`。

### 4.9 NEW-09【低】`SessionStore.adopt` 死代码

```python
# app/collector/session.py:134-137
bucket[spec.session_id] = spec
if spec.session_id not in self._bucket(user_id):   # 恒为 False
    bucket[spec.session_id] = spec
```

### 4.10 NEW-10【低】helper 4xx → 503 映射只覆盖 `/answer`

见 §2 #10。当前无用户可见影响，但语义不完整。

### 4.11 NEW-11【信息】文档口径漂移

| 文档 | 文档写的 | 实测 |
|---|---|---|
| `00-CURRENT-STATE.md` | AI 1777 passed / 0 failed / 36 skipped | 宿主 1473/0/36；容器 1479/8+21/1 |
| 同上 | Frontend 65 tests + build | 65 收集，**6 红** |
| 同上 | 工具注册 122 | **123** |
| 任务书 §1 | task 表 24 行 | **0** |
| `00-DEFECTS.md` | 停在 2026-12-09 上午 | 不含 captcha/args 这一整批 |

### 4.12 NEW-12【中】孤儿证据：`task=0` 但 `task_evidence=144`

`G-06` 只断言 `task_rows=0`。删任务时没有级联清理 evidence/attempt/event，于是「干净」的库里有 144 条无主证据。批 1 清库时要么级联删，要么在 `G-06` 里显式要求 evidence=0（并保留 `scan_task` 演示数据）。

---

## 5. 验收体系本身的可靠性

结论：**结构上已经防了大部分假绿，但仍有两处真漏洞。**

已防住（`scripts/acceptance.ps1` 实测代码）：

```text
known-red 白名单 + failed 模块校验 + expected_failed_count 上限
passed >= baseline.passed（防"少跑"）
skipped <= 基线、xfailed <= 基线（防"用 skip/xfail 刷绿"）
^ERROR 行计数（防 collection 半路挂掉时 failed=0）
```

漏洞：

1. **G-05 退出码掩码**（NEW-05，已实证）。
2. **G-04 只代表宿主口径**（NEW-06）；容器里 29 项红不影响门禁。
3. 附带观察：`GLOBAL-20261209_201204.json` 里 `xfailed=-1 errors=-1`（未解析到），说明 `Get-PytestCounts` 对某些输出形态返回 -1；`errors` 用的是 `^ERROR ` 行数而不是 counts，暂时安全，但 `-1` 这种哨兵值建议显式判 FAIL。

---

## 6. 对批 1–4 的影响与建议顺序

| 批次 | 是否被阻断 | 必须先修的审计项 |
|---|---|---|
| 批 1 | **是** | NEW-01（参数通道）、NEW-02（证据 URL）、NEW-03（`__pause__`）、NEW-05/06（门禁口径，否则「GLOBAL 8/8」没有意义）、NEW-12（清库口径） |
| 批 2 | 是 | NEW-04（取图 500）、D（角色只能 3 个）、E（label 化）、#3 的判据靶场（前端加密变体） |
| 批 3 | 否（但 3/8 条能力依赖批 2 的会话能力） | IDOR 多会话（E） |
| 批 4 | 否 | NEW-06 的挂载问题（改名后要重验 GLOBAL） |

**建议批 1 的施工顺序**（每步都可单独验收）：

```text
1. NEW-02  ResponseSpec.url            （1 行级，先让证据可复核）
2. NEW-03  __pause__ 语义化             （先让"空证据"不再被记成 success）
3. NEW-01  ① DecisionFrame.args_hint  ② compile_args 四优先级 ③ compiled_args 事件
4. 空参数自愈 + 三振熔断（任务书 3.2）
5. NEW-07 合并 js 工具（否则熔断永远不触发）
6. NEW-05/06 修门禁 + 容器测试路径，再跑 GLOBAL 8/8
7. NEW-12 清库口径 + 两次结果一致
```

**批 1 验收判据建议补两条**（否则「90% 非空 + 0 invalid_args」能靠"全部打 target"刷过）：

```text
⑤ 同一任务里 http 证据的 URL 去重数 >= 3（不是同一个 target ± 伪参数）
⑥ 证据里至少 1 条来自 next_action 里显式提到的路径（compiled_args 事件可追）
```

---

## 7. 未验证清单（不猜）

```text
1. #3 的"前端加密"修复：auth-lab 无 JS 加密，无法证伪；需新靶场或真实站点
2. #5 的 data-url / element-shot 两个分支：代码看着对，未单独实测
3. #9 真 backend 的 transition（本报告用假 client）；批 2 真任务补
4. #12 端到端（真 auth_session 404/200 分支 + worker 重启后 switch）
5. 后端 Java 全量 279 tests：本轮未跑（G-02 会跑）；只做了静态阅读
   （LoginHandoffController / TaskRuntimeServiceImpl / TaskStateMachine / CaptchaServiceImpl）
6. GLOBAL / P7 / P12B-D 的现场复跑：本轮未跑（属于批 1 动作）；只解析了 12-09 20:12 的旧证据
7. trivy 真实 CVE 扫描：engine-tools 里 trivy 0.77.0 在，但 find 找不到 trivy.db →
   与 N-20 一致（image 扫描必须 degraded）；批 4 才处理
```

---

## 8. 结论与请求确认

1. **13 条已知修复：10 确认 / 2 部分 / 1 引入新问题**（#5 img-fetch 500、#10 只覆盖 answer、#13 前端 6 红）。
2. **A–E 全部仍在**；A 还多一个同族工具并存问题。
3. **批 1 的根因需要重写**：不是「模型给空 args」，而是「args 通道不存在 + 证据不带 URL + `__pause__` 被吞」。按任务书原方案只做「兜底编译」，会出现「参数非空率 90%、invalid_args=0、仍然 0 发现」的假达标。
4. **GLOBAL 8/8 现在不可能真绿**（前端 6 红），且 G-05 会把它判成绿的 —— 门禁本身要先修。
5. 建议批 1 按下表施工（§6 的 7 步），并在验收里补 §6 的 ⑤⑥ 两条判据。

**请确认以下三点后我再进批 1：**

```text
① 认可「根因 = 参数通道缺失（NEW-01）」并把 §3.1 的验收补上 ⑤⑥ 两条判据
② 认可先修 NEW-02/NEW-03（证据 URL、__pause__）再动 args_hint —— 否则新增的
   compiled_args 事件会继续记在没有 URL 的证据上
③ 认可 G-05 拆条 + 容器测试路径修复属于批 1（属"验收体系"，不是产品功能）
```

---

## 附录 A · 证据文件索引（`docs/evidence/audit-20261210/`）

| 文件 | 内容 |
|---|---|
| `a0-required-tools.txt` | 111 个带 required 的工具清单（123 全量） |
| `a1-detect.txt` | #1 SPA 登录墙 6 用例 |
| `a2-pyflakes-helper.txt` | helper 静态检查（`undefined name 'b64'`） |
| `a3-grab-imgfetch.txt` | #5 img-fetch 500 复现 |
| `a4-answer-422.txt` | #4 captcha_required 422 |
| `a5-http-observation.txt` | 真 `http_request` 的 observation 无 url + `__pause__` |
| `a6-args-coverage.txt` | NEW-01 量化表（34 能力 / 111 工具 / 9.0%） |
| `a7-screen-3x.txt` | #6 连续 3 次 screen/show + #8 cookie 过滤 |
| `a8-restart-cookies.txt` | #7 重启后 cookie 仍在 |
| `a9-unit-checks.txt` | #2 / #11 / #12 单元复核 7/7 |
| `a10-finish.txt` | #9 finish → running |
| `a12-known-bugs.txt` | B / D / E / `__pause__` 的证据（a11 缺号：原计划的 SQL 统计已并入 §4.1 表格） |
| `serve_png.py` / `repro_grab.py` | img-fetch 复现工具（最小 PNG 站） |
| `args_coverage.py` / `unit_checks.py` / `check_finish.py` / `check_known_bugs.py` | 上述脚本源代码（可直接重跑） |
| `exitcode_semantics.ps1` | G-05 假绿的退出码证明 |

## 附录 B · 一键复跑

```powershell
cd D:\projects\AIAS
$E = "docs\evidence\audit-20261210"
docker cp $E\args_coverage.py  aias-ai:/tmp/x.py; docker exec -w /app -e PYTHONPATH=/app aias-ai python /tmp/x.py   # NEW-01
docker cp $E\unit_checks.py    aias-ai:/tmp/y.py; docker exec -w /app -e PYTHONPATH=/app aias-ai python /tmp/y.py   # #2 #11 #12
docker cp $E\check_known_bugs.py aias-ai:/tmp/z.py; docker exec -w /app -e PYTHONPATH=/app aias-ai python /tmp/z.py # B D E __pause__

# NEW-04：另开一个窗口起最小 PNG 站，再跑 repro
python $E\serve_png.py 18899
python $E\repro_grab.py

cd frontend; npx vitest run                                                                                          # NEW-05
docker exec -w /app -e PYTHONPATH=/app aias-ai python -m pytest -q --no-header 2>&1 | Select-Object -Last 3         # NEW-06
```
