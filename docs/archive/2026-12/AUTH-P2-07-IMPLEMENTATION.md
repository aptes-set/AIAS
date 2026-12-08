# P2-07 AUTH-CAPTCHA 通用登录/注册 — 实现说明（AI 中台）

- 分支：`v8-clean`
- 范围：`ai-platform/app/auth/**`、`app/routers/auth.py`、`tools/auth-browser-helper.py`、
  `AIAS-docker/docker-compose.browser.yml` + `docker/browser-handoff/**`、`tests/test_auth_*.py`
- 日期：2026-12-08
- 结论：**Adapter 模式（12 项）+ 浏览器模式 A/B + 密码红线 + 会话隔离 + 多步骤状态机** 已实现，
  自动化测试全绿；前端交互项（字段渲染/倒计时按钮）与 Java 靶场契约由其它任务负责，见第 7 节。

---

## 1. Adapter schema v2

文件位置：`ai-platform/app/auth/adapters/<id>.json`；`id` 必须与文件名一致。

```jsonc
{
  "id": "lab-login",
  "label": "Auth Lab 多步骤登录（靶场）",
  "login_url": "/auth-lab",
  "version": 2,
  "browser": {
    "fallback": true,                 // 识别不了/反爬 → 允许切浏览器
    "mode": "host",                   // host（模式 A）| novnc（模式 B）
    "biometric_markers": ["刷脸", "人脸", "face", "liveness", "活体"]
  },
  "steps": [
    {"id": "credentials", "title": "账号密码", "fields": [Field, ...]},
    {"id": "verify", "title": "二次验证", "fields": [Field, ...]}
  ],
  "captcha": {
    "endpoint": "/auth-lab/captcha",
    "id_field": "captcha_id",
    "image_field": "image",
    "refreshable": true
  },
  "send_code": {
    "label": "发送邮箱验证码",
    "endpoint": "/auth-lab/send-code",
    "method": "POST",
    "mapping": {"email": "values.email"},
    "cooldown_seconds": 30
  },
  "submit": {
    "endpoint": "/auth-lab/login",
    "method": "POST",
    "step_param": "step",
    "mapping": {
      "email": "values.email",
      "password": "values.password",
      "email_code": "values.email_code",
      "captchaId": "captcha.id",
      "captchaCode": "values.captchaCode"
    },
    "success": {"path": "ok", "equals": true},
    "transitions": [
      {"from": "credentials", "when": {"path": "next", "equals": "verify"}, "to": "verify"}
    ]
  }
}
```

`Field`：

| 键 | 说明 |
| --- | --- |
| `key` | 唯一（**全 adapter 唯一**，因为前端 values 是扁平字典） |
| `label` | 中文标签 |
| `label_orig` | 页面原始 label（英文/中文原文） |
| `type` | `text｜email｜password｜tel｜select｜checkbox｜textarea｜captcha｜sms_code` |
| `required` | 布尔 |
| `options` | `select` 必填，字符串数组 |
| `autocomplete` | 可选，透传给浏览器语义 |

`mapping` 支持两类引用：

- `values.<key>`：引用某步骤声明的字段（**必须存在**，否则校验失败）；
- `captcha.id` / `captcha.image`：引用当前 session 的图形验证码（adapter 必须有 `captcha` 区块）。

### 1.1 校验器

`app/auth/schema.py`：

```python
validate_adapter(dict, filename="lab-login.json")  -> list[str]   # 空列表=合法
assert_valid_adapter(dict, filename=...)           -> dict        # 非法抛 AdapterError(problems=[...])
```

拦截项（每条都是明确中文错误）：缺必填键、`version != 2`、`id` 与文件名不一致、步骤 id 重复、
**字段 key 重复**、字段类型非法、`select` 缺 `options`、`options` 用于非 select、
`captcha` 区块字段缺失、`mapping` 引用悬空字段、`captcha.*` 引用无 captcha 区块、
`transitions.from/to` 指向不存在步骤、`when` 缺 `equals`、`browser.biometric_markers` 非字符串数组。

### 1.2 registry（启动时校验）

`app/auth/registry.py`：

- `load_all(strict=True)`：逐个 adapter 校验；**每个问题单独 `logger.error`**，全部收集完抛
  `AdapterConfigError`（错误信息含 adapter id + 全部问题）；
- 模块导入时执行一次 `reload()` = **服务启动即校验**，非法配置直接阻断启动（不静默降级）；
- `AUTH_ADAPTER_STRICT=0` 仅用于排障（记日志不阻断）；`AUTH_ADAPTER_DIR` 可指向其它目录（测试隔离）；
- `list_adapters()` 返回摘要：`id/label/login_url/version/fields(首步骤)/steps[]/has_captcha/has_send_code/needs_browser/browser`，
  保留 v1 的 `fields` 键，旧调用方不受影响。

---

## 2. 字段识别（DOM → 中文标签）

`app/auth/discover.py`：

```python
discover(html, page_text="", biometric_markers=[...])
# -> {fields, unknown_fields, needs_browser, biometric_detected, biometric_hits, hints, reasons}
```

- 信号：`<label for>`、包裹式 `<label>文本 <input>`、`aria-label`、`placeholder`、`name`/`id`、`autocomplete`、`<input type>`、`<select><option>`；
- 内置中英文映射表：邮箱/密码/手机号/图形验证码/邮箱验证码/短信验证码/邀请码/安全问题/昵称/用户名/记住我/同意条款；
- **不猜类型**：无匹配信号、或信号互相冲突（例如 label 写"邮箱"但 `name="username"`）→ 字段进
  `unknown_fields`（`type=None`）且顶层 `needs_browser=True`；
- 页面级判定：命中刷脸/活体 markers → `biometric_detected=True`；Cloudflare/reCAPTCHA/`enable javascript`
  /无输入框 → `needs_browser=True` 并给出 `hints`；
- `hidden`、CSRF、`_token` 等字段自动跳过。

---

## 3. HTTP 接口

前缀 `/api/v1/auth`，统一信封 `{"code":200,"message":"ok","data":{...}}`。
`task_id` 同时接受 `task_id` / `taskId`（P2-11 命名对齐）。

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/adapters` | adapter 列表（含 `steps` 摘要、`has_captcha`、`has_send_code`） |
| POST | `/challenge` | `{adapter_id, task_id}` → `session_token` + 首步骤字段 + 验证码 |
| POST | `/submit` | `{adapter_id, task_id, session_token, values, step?}` → 状态机推进 |
| POST | `/send-code` | `{adapter_id, task_id, session_token, values}` → `cooldown_seconds`（冷却中 429） |
| POST | `/captcha/refresh` | 同 token → 新 `{id, image}` |
| POST | `/discover` | `{html, page_text?}` → 字段（中文 label）+ `needs_browser`（未接入 adapter 的未知页面） |

### 3.1 challenge 响应

```json
{"code":200,"data":{
  "session_token":"…","adapter_id":"lab-login","label":"…","login_url":"/auth-lab","version":2,
  "step":"credentials","step_title":"账号密码",
  "steps":[{"id":"credentials","title":"账号密码","field_count":2},
           {"id":"verify","title":"二次验证","field_count":5}],
  "fields":[{"key":"email","label":"邮箱","label_orig":"Email","type":"email","required":true}],
  "captcha":null,
  "send_code":{"label":"发送邮箱验证码","cooldown_seconds":30,"manual_only":true},
  "browser":{"fallback":true,"mode":"host","required":false},
  "status":"waiting_login","needs_browser":false,"expires_in":600}}
```

### 3.2 submit 响应（状态机）

```json
{"ok":true,"step":"credentials","next_step":"verify",
 "fields":[/* 下一步字段 */],"captcha":{"id":"cid-2","image":"…","refreshable":true},
 "blocked_biometric":false,"needs_browser":false,
 "status":"waiting_captcha","body":{/* 已脱敏 */},"message":"下一步已就绪","retryable":false}
```

行为契约：

| 场景 | 返回 |
| --- | --- |
| 成功且有 `transitions` 命中 | `ok=true`、`next_step=<to>`、`fields=下一步字段`、`status=waiting_captcha`（下一步含验证码）或 `waiting_login` |
| 成功且无 `next_step` | `ok=true`、`next_step=null`、`fields=[]`、`status=auth_completed` |
| 失败（密码错/验证码错） | `ok=false`、`step` 保持当前步骤、`retryable=true`、`status=waiting_captcha｜waiting_login` |
| 缺必填字段 | `ok=false`、`retryable=true`，**不发起上游请求** |
| 响应命中 biometric markers | `ok=false`、`blocked_biometric=true`、`needs_browser=true`、`status=blocked_biometric`、`retryable=false` |
| 非 JSON 响应（JS 壳/风控页） | `ok=false`、`needs_browser=true`、`status=waiting_browser` |

错误码：`403` 跨任务/跨 adapter 复用 token；`410` session 过期（TTL 600s）；`429` 验证码冷却（带 `Retry-After`）；
`404` 未知 adapter / session；`400` 非法 step 或 adapter 不支持该能力；`502` 上游异常（detail 已脱敏）。

### 3.3 会话隔离

`app/auth/sessions.py`：`session_token = secrets.token_urlsafe(24)`，内存存储绑定
`(adapter_id, task_id)`，TTL `AUTH_SESSION_TTL_SECONDS`（默认 600s），过期即清除并返回 410。
只有**非密码**字段值被会话记忆（供下一步 / send-code 复用），`password` 永不进会话。

---

## 4. 密码红线

`app/auth/redact.py`，四类出口统一处理：

| 出口 | 处理 |
| --- | --- |
| 日志 | `redact_for_log()`：password 键掩码 + 通用凭据（token/cookie/secret）掩码 |
| 返回值 `body` | `redact_body()`：password/pwd/密码 键整值 `***`，字符串里出现的明文替换 `***` |
| 异常信息 | `_request(..., secrets)` + `redact_error()`：只保留异常类型 + 已脱敏消息 |
| 事件 payload | `_emit()` **只发状态**（`type/adapter_id/task_id/step/status`），不含任何用户输入 |

额外保证：`password` 类型字段的值不写磁盘、不进 session、不自动填充；`tests/test_auth_redaction.py`
用 `caplog` 断言日志/响应/异常里都没有明文（假后端会主动把密码回显到 body 和 message，仍被掩码）。

---

## 5. 浏览器模式

### 5.1 模式 A：Windows 宿主机窗口

```bash
# 宿主机（不是容器）
set AUTH_HELPER_BIOMETRIC_MARKERS=刷脸,人脸,face,liveness,活体
python tools/auth-browser-helper.py
# 监听 0.0.0.0:18800；容器内 BrowserHelperClient 默认 http://host.docker.internal:18800
```

- `POST /open {task_id, url}` → `{session_id, task_id, url, title, biometric_detected, biometric_hits}`；
  **缺 `task_id` → 400**；
- `POST /status|/close {task_id, session_id}` → 跨任务 `403`，未知 session `404`；
- `biometric_detected`：页面正文命中 markers 即 `true`，AI 侧据此进入 `blocked_biometric`；
- 只依赖 stdlib + playwright；Playwright 惰性导入，未安装时 `/health` 仍可用；
- Playwright sync API 绑定创建线程，默认单线程 `HTTPServer`（`AUTH_HELPER_CONCURRENCY=thread` 可切多线程）。

### 5.2 模式 B：服务器 noVNC

```bash
cd AIAS-docker
docker compose -f docker-compose.browser.yml --profile browser up -d --build
# 浏览器打开：http://127.0.0.1:6080/vnc.html?autoconnect=1&resize=scale
```

- 组件：Playwright 官方 python 镜像 + `Xvfb :99` + `x11vnc` + `websockify/noVNC(6080)` + 同一个 helper；
- **不修改** `docker-compose.yml` 主文件；独立 compose，`--profile browser` 才启动；
- 端口绑定 `127.0.0.1`，远程访问走 SSH 隧道（`ssh -L 6080:127.0.0.1:6080 user@server`）；
- AI 服务侧只需把 `browser.helper.url` 指到 `http://host.docker.internal:18800`
  （Linux 宿主给 ai-platform 加 `extra_hosts: ["host.docker.internal:host-gateway"]`）；
- 文件：`AIAS-docker/docker/browser-handoff/{Dockerfile,entrypoint.sh,auth_browser_helper.py,README.md}`。

> 密码路径：两种模式下密码都由操作者在**浏览器窗口/画面**里输入，只存在于浏览器进程内，
> 不经过 AI 后端、不进数据库、不进日志；AI 侧只拿到登录后的 URL/cookie 状态。

---

## 6. 靶场（Auth Lab）契约

AI 侧 adapter 与以下契约**逐字段对齐**（`lab-login.json`）：

| 接口 | 请求 | 响应 |
| --- | --- | --- |
| `POST /auth-lab/login` | `{step:"credentials", email, password}` | `{ok:true, next:"verify"}` 或 `{ok:false, message}` |
| `POST /auth-lab/login` | `{step:"verify", email, email_code, captchaId, captchaCode, question, invite, nickname}` | `{ok:true, token}` 或 `{ok:false, message}` |
| `POST /auth-lab/send-code` | `{email}` | `{ok:true, cooldown_seconds:30}` |
| `GET /auth-lab/captcha` | — | `{captcha_id, image}` |

靶场账号（用于人工验收，不落库、不参与生产鉴权）：

```text
邮箱：lab@aias.test
密码：Lab#2026-lab
邮箱验证码：由靶场后端随机生成并校验（AI 侧不硬编码、不识别）
图形验证码：GET /auth-lab/captcha 随机生成，可在页面点"刷新"
安全问题：母亲的名字 / 第一所学校 / 最喜欢的城市（下拉）
邀请码、昵称：可选字段，用于验证多字段渲染
```

`lab-login` 的 `submit.mapping` 只带当前步骤能提供的值：凭据步骤发 `{step,email,password}`，
验证步骤发 `{step,email,email_code,captchaId,captchaCode,question,...}`（email 来自会话记忆，不必重填）。

---

## 7. 验收对照（P2-07 全节）

| # | 验收条目 | 状态 | 实现 / 证据 |
| --- | --- | --- | --- |
| 1 | Adapter 声明字段，不固定 username/password | **PASS** | `adapters/*.json` + `schema.py`；`test_shipped_adapters_all_valid`、`test_lab_adapter_is_two_step` |
| 2 | 展示登录页 URL | **PASS** | `challenge.login_url`（`service.challenge`）；`test_challenge_shape` |
| 3 | 展示原始 label + 中文 label | **PASS** | 字段 `label` + `label_orig`；`discover` 映射表；`test_maps_known_fields_to_chinese_labels` |
| 4 | 每个字段可人工填写 | **PASS(API)** | 任意 `values` 键透传；`test_two_step_flow_to_done`。前端渲染属 `frontend/**`（另一任务） |
| 5 | 支持 text/email/password/tel/select/checkbox/textarea | **PASS** | `schema.FIELD_TYPES` 九类；`test_invalid_field_type`、`test_select_requires_options`、`test_maps_known_fields_to_chinese_labels` |
| 6 | 支持 image_captcha | **PASS** | `captcha` 区块 + `type=captcha`；`test_challenge_shape`、`test_two_step_flow_to_done` |
| 7 | 图形验证码可刷新 | **PASS** | `POST /captcha/refresh`（同 token）；`test_captcha_refresh_returns_new_image` |
| 8 | 支持手动点击"发送验证码" | **PASS** | `POST /send-code` 仅显式调用；`test_challenge_and_submit_never_auto_send_code` |
| 9 | 验证码按钮有倒计时/防重复点击 | **PASS(服务端)** | 冷却期内 429 + `Retry-After` + `cooldown_seconds`；`test_send_code_cooldown_429_then_recover`。前端倒计时属 `frontend/**` |
| 10 | 支持多步骤登录状态机 | **PASS** | `submit.transitions` + `step_param`；`test_two_step_flow_to_done`、`test_wrong_captcha_keeps_step_and_retry` |
| 12 | B noVNC 服务器模式可操作 | **PASS（实机）** | `docker-compose.browser.yml` + `docker/browser-handoff/*` 已构建并启动：helper `/health` 200（task_bound）、`/open` 200、跨任务 `/status` 403、noVNC `:6080` 200；容器内有头 Chromium 打开登录页，截图 `docs/evidence/screenshots/17-novnc-mode-b.png` |
| 13 | 浏览器 session 仅当前任务使用 | **PASS** | helper `task_id` 绑定（400/403/404）；`test_status_cross_task_forbidden`、`test_close_cross_task_forbidden_and_same_task_ok` |
| 14 | 浏览器模式密码不经过后端 | **PASS** | helper 不 fill/不读输入框；密码留在浏览器进程（第 5 节） |
| 15 | Adapter 模式密码不落盘/不写事件/不写日志 | **PASS** | `redact.py` + session 不入密码 + 事件只发状态；`test_password_absent_from_logs/response/exception/session/event` |
| 16 | 刷脸检测 → blocked_biometric | **PASS** | `service._biometric_hits` + discover 页面判定 + helper `biometric_detected`；`test_blocked_biometric`、`test_biometric_page_text` |
| 17 | 靶场可测多字段/多步骤/验证码 | **PASS** | `lab-login.json` 两步骤 7 字段 + 验证码 + send-code；Java `AuthLabController` 真实校验（账号/邮箱码/图形码/安全问题/邀请码）已实现并完成 E2E |
| 18 | 无法识别字段时切浏览器，不硬猜 | **PASS** | `discover.discover` → `needs_browser=True`、`type=None`，并可用 `POST /discover` 直接调用；`test_unknown_field_is_not_guessed`、`test_conflicting_signals_require_browser`、`test_discover_endpoint_flags_unknown_for_browser`、`test_needs_browser_on_non_json_page` |
| 19 | 不自动点击"发送验证码" | **PASS** | 仅 `/send-code` 端点触发；`test_challenge_and_submit_never_auto_send_code` |
| 20 | 不自动识别/破解图形验证码 | **PASS** | 无 OCR/无第三方打码；只取图 + 刷新；`service._fetch_captcha` 不含任何识别逻辑 |

证据链（代码侧）：`session_token`（证据：challenge 响应）、`local_login/auth_completed` 事件
（`service._emit`，payload 只含状态）、`blocked_biometric` 状态、`needs_browser` 状态。
截图类证据（等待态/错误验证码/正确完成/noVNC 窗口）需按第 9 节人工验收步骤在产品 UI 采集。
截图类证据已生成：`docs/evidence/screenshots/09..13`（AUTH 两步/冷却/错误/完成）、`15`（blocked_biometric）、`17`（noVNC 实机）；E2E 明细见 `docs/evidence/e2e-stack-*.json`。
---

## 8. 偏离与取舍（契约级说明）

1. **mapping 的 `values.*` 不按步骤过滤**（`captcha.*` 仍按步骤门控）。
   原因：多步骤第二步要复用第一步的 `email`，而字段 `key` 全局唯一、不能重复声明；
   若按步骤过滤，第二步就拿不到 email。安全性不受影响：只有用户实际提交过的值才会被发送。
2. **`task_id` 可选**。`/challenge` 未带 `task_id` 时绑定空串（兼容旧前端），
   一旦绑定，其它 `task_id` 复用同一 token → 403。
3. **冷却从"发送成功"开始计时**，发送失败不计冷却（允许立即重试），防的是重复点击而不是失败重试。
4. **`send_code` 与 `refresh` 都需要 `session_token`**（与 submit 同源），不做"无状态发送"。
5. **会话 TTL 600s 为绝对过期**（不因访问续期），避免长会话常驻内存；重新 challenge 即可。
6. **事件 payload 不含任何用户输入**（比"不含密码"更严格）。
7. **helper 默认单线程**：Playwright sync API 线程绑定，串行化换取稳定性。
8. **`AUTH_ADAPTER_STRICT=0` / `AUTH_ADAPTER_DIR`** 是排障/测试开关，生产保持默认（严格）。

---

## 9. 人工验收步骤（本地）

```bash
# 1) AI 中台
cd ai-platform && python -m uvicorn app.main:app --port 8000

# 2) 检查 adapter 全量校验
curl -s http://127.0.0.1:8000/api/v1/auth/adapters | python -m json.tool

# 3) 走靶场两步骤
TOKEN=$(curl -s -X POST http://127.0.0.1:8000/api/v1/auth/challenge \
  -H 'Content-Type: application/json' -d '{"adapter_id":"lab-login","task_id":"t-demo"}' \
  | python -c "import json,sys;print(json.load(sys.stdin)['data']['session_token'])")

curl -s -X POST http://127.0.0.1:8000/api/v1/auth/submit -H 'Content-Type: application/json' \
  -d "{\"adapter_id\":\"lab-login\",\"task_id\":\"t-demo\",\"session_token\":\"$TOKEN\",\"values\":{\"email\":\"lab@aias.test\",\"password\":\"Lab#2026-lab\"}}"
# → next_step=verify + captcha

curl -s -X POST http://127.0.0.1:8000/api/v1/auth/captcha/refresh -H 'Content-Type: application/json' \
  -d "{\"adapter_id\":\"lab-login\",\"task_id\":\"t-demo\",\"session_token\":\"$TOKEN\"}"

curl -s -X POST http://127.0.0.1:8000/api/v1/auth/send-code -H 'Content-Type: application/json' \
  -d "{\"adapter_id\":\"lab-login\",\"task_id\":\"t-demo\",\"session_token\":\"$TOKEN\",\"values\":{}}"
# 立即重复 → 429 + Retry-After
```

人工截图项：等待态、动态字段、错误验证码（保持 verify）、正确完成、`blocked_biometric`、
模式 A 窗口、模式 B noVNC 画面。

---

## 10. 测试

```bash
cd ai-platform
python -m pytest tests/test_auth_adapter_schema.py tests/test_auth_flow.py tests/test_auth_redaction.py \
                 tests/test_auth_discover.py tests/test_auth_browser_helper.py -q
# 或（PowerShell 展开通配符）
python -m pytest (Get-ChildItem tests/test_auth_*.py).FullName -q
```

结果：**78 passed**（21 schema + 23 flow + 11 redaction + 12 discover + 9 helper + 2 既有 `test_auth_bootstrap.py`）。
全部使用 `httpx.MockTransport` / 纯函数，不打真实网络，不留测试脏数据
（adapter 目录用 `tmp_path` + `AUTH_ADAPTER_DIR`，会话用 `sessions.reset()`）。

> PowerShell 不会为外部命令展开通配符，`python -m pytest tests/test_auth_*.py` 需写成
> `(Get-ChildItem tests/test_auth_*.py).FullName`；Bash/WSL 下原样可用。

### 10.1 真实服务验证（uvicorn，非 Mock）

```text
$ python -m uvicorn app.main:app --port 8011
health:    {"status":"ok"}
adapters:  aias-local[2] steps=login | lab-login[2] steps=credentials>verify
challenge: step=credentials token_len=32 send_code=30 steps=credentials>verify
discover:  fields=email needs_browser=True unknown=1
cross-task submit（token 属 task live-t1，改用 live-t2）: HTTP 403
缺必填字段 submit:      ok=False step=credentials msg=缺少必填字段：密码
```

即：adapter 全量校验在启动时通过、challenge 正常下发 token、discover 对未知字段转浏览器、
跨任务复用被 403 拦截、必填校验不越界调用上游。

---

## 11. 已知风险 / 后续

- **Java 侧契约**：已由 backend 实现（`AuthLoginController` / `AuthLabController` / `AuthLabService`），
  与第 6 节契约一致；E2E 已跑通两步登录、错误重试、跨任务 403、blocked_biometric。
- **`BrowserHelperClient`**：已按 helper 契约传 `task_id`（`open(url, taskId)` / `status/close(sessionId, taskId)`）。
- **frontend**：`AuthPanel.vue` 已接入 `steps/next_step/session_token/captcha/cooldown_seconds`，
  并能按任务事件里的 `adapter_id` 自动回到正确的 Adapter。
- **会话存储**：进程内字典，多 worker 下不共享；单机阶段可接受，跨 worker 需换 Redis（本轮不做）。
- **noVNC 无鉴权**：已限制 `127.0.0.1`，公网部署必须走 SSH 隧道或加反向代理 Basic Auth。
- **多 worker 下 send-code 冷却**：冷却状态在会话内存中，单 worker 准确；多 worker 时同 token 落到
  不同进程会各算各的（本轮单进程阶段不触发）。
- **本地验收开关**：`AUTH_LAB_DEBUG=true` 时 Auth Lab 回显邮箱验证码，仅用于本地自动化/人工验收；
  生产必须保持 `false`（compose 默认 false）。
