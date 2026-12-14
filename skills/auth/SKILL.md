---
name: auth
description: AIAS 四角色之一。认证与会话角色：定位身份入口、判定会话载体与生命周期、检查 token 信任边界，并为越权类结论准备合法的身份对（甲/乙）。只处理「谁是你」和「你的会话还能用多久」，不判注入。
role: auth
family: auth
authz_family: authz
gate: S5-03
---

# auth · 认证 / 会话角色 Playbook

认证角色回答三个问题：**身份从哪个入口进来**（登录面）、**服务端凭什么相信这是你**（会话载体与校验）、
**这个信任多久失效一次**（生命周期）。越权（`family=authz`）也归本角色收口，因为越权结论的合法性
完全取决于身份对（`identity_pair`）是否干净——身份对脏了，A/403 与 B/200 的对比就一文不值。

占位符：`TARGET`、`LOGIN_ENDPOINT`、`PROTECTED_ENDPOINT`、`ROLE_A`、`ROLE_B`、`TOKEN`、`COOKIE`、
`SESSION_REF`、`RESULT_DIR`。`RESULT_DIR` 固定 `artifacts/auth/<task_id>/`。

## 角色边界

### 能做什么

- 登录面测绘：表单登录、JSON 登录、SSO/SAML/OIDC 回调、刷新端点、找回/注册、API Key 入口、Basic Auth 墙。
- 会话载体判定：`Set-Cookie` 属性（`HttpOnly/Secure/SameSite/Domain/Path/Max-Age`）、Bearer、opaque token、
  自签 header、双提交 CSRF token；区分「会话 cookie」与「偏好 cookie」。
- 生命周期验证：过期、滑动续期、刷新轮换、登出、并发设备、改密后旧会话是否失效。
- token 静态与半动态分析：JWT 结构、`alg`、`kid`、`exp/iat/nbf/aud/iss/scope`、签名可爆破性；不伪造无效签名去撞生产。
- OAuth 参数面：`redirect_uri` 白名单松紧、`state` 是否校验、`PKCE` 是否强制、`code` 是否一次性。
- 身份对准备：合法取得 `ROLE_A` / `ROLE_B` 两个**不同主体**的会话，产可被 `IdentityPair` 校验的引用。
- 越权对拍：甲访问自己的对象、乙访问甲的对象；只做读操作，除非 scope 明确允许写且可回滚。

### 不能做什么

- 不做口令爆破、不做撞库、不做短信轰炸；凭据只来自任务上下文提供的合法账号或授权测试账号。
- 不猜他人口令、不复用真实用户邮箱构造登录尝试、不对生产账号做锁定测试。
- 不在报告里把「能 base64 解码」写成「可伪造」；`unknown` 只写 `unknown`。
- 不用同一账号的两个浏览器会话冒充两个身份（`session_ref` 相同会被 schema 直接拒）。
- 不绕过 MFA 去做「跳过登录」；MFA 面只做**流程一致性**观测，不做绕过实现下放。
- 不接管业务账号、不改他人密码、不读他人消息正文；越权证据取「分支差异」，不取「数据内容」。

## 工作流

### 步骤 1 · 登录面测绘

```bash
ffuf -u "https://TARGET/FUZZ" -w WORDLIST -mc 200,301,302,401,403 \
  -fs "$SOFT404_SIZE" -o "$RESULT_DIR/login_surface.json"
curl -sS -i "https://TARGET/LOGIN_ENDPOINT" -o "$RESULT_DIR/login_form.http"
grep -iE 'set-cookie|www-authenticate|x-csrf|csrf-token' "$RESULT_DIR/login_form.http"
```

先分清「页面型登录」（`Content-Type: text/html` + 表单）与「接口型登录」（`application/json` + 字段）。
接口型优先：字段名、错误码、限流标头都能直接从响应读，不必猜 HTML。

### 步骤 2 · 会话载体识别

```bash
curl -sS -i -c "$RESULT_DIR/jar.txt" \
  -H 'Content-Type: application/json' \
  -d '{"username":"ROLE_A","password":"PASS_A"}' \
  "https://TARGET/LOGIN_ENDPOINT" -o "$RESULT_DIR/login_ok.http"
curl -sS -i -b "$RESULT_DIR/jar.txt" "https://TARGET/PROTECTED_ENDPOINT" \
  -o "$RESULT_DIR/protected_a.http"
```

记录四件事：`Set-Cookie` 完整原文（含属性）、响应体里的 token 字段、跳转目标、以及
「同一会话访问受保护端点的码」。缺任何一项，后面的生命周期判据都跑不了。

### 步骤 3 · 生命周期四问

```bash
# 1) 过期：看 exp 与 Max-Age，再用同一 cookie 隔一段时间复访
# 2) 刷新：连续两次调用刷新端点，比对 token 是否轮换、旧刷新令牌是否仍可用
curl -sS -i -b "$RESULT_DIR/jar.txt" -X POST "https://TARGET/REFRESH_ENDPOINT"
# 3) 登出：登出后立刻复用旧 cookie
curl -sS -i -b "$RESULT_DIR/jar.txt" "https://TARGET/LOGOUT_ENDPOINT" -o "$RESULT_DIR/logout.http"
curl -sS -i -b "$RESULT_DIR/jar.txt" "https://TARGET/PROTECTED_ENDPOINT" -o "$RESULT_DIR/after_logout.http"
# 4) 改密后旧会话
```

「登出后 200」是本角色最容易被误判的一条：必须确认响应体不是登录页（比对 `content_length` 与标题），
否则你抓到的是 200 的跳转壳页，不是有效会话。

### 步骤 4 · JWT 静态分析

```bash
python -c "import base64,json,sys; t='TOKEN'.split('.');
print(json.dumps(json.loads(base64.urlsafe_b64decode(t[0]+'='*(-len(t[0])%4))),ensure_ascii=False));
print(json.dumps(json.loads(base64.urlsafe_b64decode(t[1]+'='*(-len(t[1])%4))),ensure_ascii=False))"
```

产出三元结论：`alg_none`（签名段为空/`alg=none`）、`kid_traversal`（`kid` 含 `../` 或绝对路径）、
`weak_hmac`（HS256 + 可离线爆破）。三者都只是**候选**，只有服务端真的接受未签名/错误签名 token
——也就是受保护端点返回 200 而不是 401——才升 `confirmed`。

### 步骤 5 · OAuth / OIDC 回流面

```bash
curl -sS -i "https://TARGET/oauth/authorize?response_type=code&client_id=CLIENT_ID&redirect_uri=https://evil.example/cb&scope=openid" \
  -o "$RESULT_DIR/oauth_variants/redirect_external.http"
```

变体按序打：外部域、子域后缀（`https://TARGET.evil.example`）、路径穿越（`/cb/../../evil`）、
`@` 混淆（`https://TARGET@evil.example`）、大小写与端口、`state` 缺失、`response_type=token`。
每个变体存一份 `.http` 原文，判据看 `Location` 头里的 `code`/`token` 是否真的发给外部主机。

### 步骤 6 · 身份对构建（越权前置）

```bash
cp "$RESULT_DIR/jar.txt" "$RESULT_DIR/jar_a.txt"
curl -sS -c "$RESULT_DIR/jar_b.txt" -H 'Content-Type: application/json' \
  -d '{"username":"ROLE_B","password":"PASS_B"}' "https://TARGET/LOGIN_ENDPOINT"
```

`jar_a` 与 `jar_b` 必须来自**两个不同主体**（不同 `user_id`）。建好后立刻做一次「自证」：
甲访问 `/me` 拿到甲 id，乙访问 `/me` 拿到乙 id，两个 id 不同才算身份对成立，才允许进越权对拍。

### 步骤 7 · 自动化扫描（有节流）

```bash
nuclei -u https://TARGET -t http/misconfiguration/ -t http/exposures/ \
  -H 'User-Agent: BASELINE_UA' -rl RATE -o "$RESULT_DIR/nuclei.txt"
```

模板类工具只用来**发现候选**，每条候选都要人工对拍一次；模板命中不进 `EvidenceGroup`。

### 步骤 8 · 封装交接

`auth_items.jsonl` 一行一条 `AuthItem`（`type/username/password/token/description/expires_at/scope_hint`），
外加 `identity_pairs.jsonl`（`primary`/`secondary` 各带 `identity_id`、`session_ref`、`role`）。
凭据字段在报告与日志里脱敏，只在本地 `RESULT_DIR` 保留可复现原文，且 `RESULT_DIR` 不进公开产物。

## 失败模式

### FM-A1 把「可解码」当「可伪造」

- 现象：结论写「JWT 存在漏洞，payload 可解出 `role:admin`」。
- 根因：把 base64url 可解码当成签名可绕过；没有服务端接受未签名 token 的观测。
- 止损动作：结论降为 `unknown`/`candidate`；只有「签名段修改后受保护端点仍 200」才升 `confirmed`，
  并把该次 200 的请求/响应对存为 `payload_ref`。

### FM-A2 身份对非法：同账号两个会话

- 现象：A/403 与 B/200 对比「成立」，但两个会话其实是同一 `user_id`。
- 根因：用同一账号开了两个浏览器 profile，误当两个主体；`session_ref` 不同掩盖了主体相同。
- 止损动作：`IdentityPair` 会因 `identity_id` 相同或 `session_ref` 共用直接抛错——先在步骤 6 自证
  两个 `/me` 返回不同 id；不满足就整条越权结论作废，回 `candidate`。

### FM-A3 Cookie 域作用域误判

- 现象：写了「子域可种 cookie 劫持主站会话」，但没有跨子域写入的实际观测。
- 根因：只看 `Domain=.example.com` 属性，没验证子域能否真的覆盖同名 cookie 且被主站接受。
- 止损动作：需三步实证（子域 `Set-Cookie` 覆盖 → 主站请求带上被覆盖值 → 主站按该值授权），
  缺一步就只能写「属性宽松」，不能写「会话劫持」。

### FM-A4 会话固定只测了「cookie 没变」

- 现象：登录前后 `PHPSESSID` 相同，直接判「会话固定成立」。
- 根因：cookie 名相同不等于值相同；也可能值变了但服务端仍认旧值。
- 止损动作：三件套——登录前记 `COOKIE_0`；登录后记 `COOKIE_1`；用**未登录时的** `COOKIE_0` 访问
  受保护端点。只有 `COOKIE_0` 在登录后仍能拿到 200，才算固定成立。

### FM-A5 OAuth 回调「302 到外部」被当成接管

- 现象：`Location: https://evil.example/cb?code=xxxx` 就报「账号接管」。
- 根因：白名单松只证明 code 会外泄；code 是否可兑换、是否绑定了 `client_id` 没验。
- 止损动作：必须再补一步——用外泄的 code 在 `token` 端点兑换。兑换成功才是 `confirmed`；
  兑换 400/401 记为「重定向校验缺失」这一独立结论，严重度按泄露面单独评。

### FM-A6 MFA 面只打一次就下结论

- 现象：「OTP 可重放」或「OTP 可爆破」，依据是一次成功/一次失败。
- 根因：OTP 有窗口期、限速、失败计数；单样本无法区分「校验缺失」与「恰好命中窗口」。
- 止损动作：同一 OTP 连续用 3 次（跨窗口再 1 次），记录每次状态码与错误码；失败计数到阈值就停，
  避免把测试账号锁死。样本不足写 `insufficient`，不写「可爆破」。

### FM-A7 刷新令牌轮换的竞态误读

- 现象：旧 refresh token 还能用 → 判「轮换缺失」。
- 根因：并发请求下服务端可能给了宽限期；或你抓的是同一个 token 的两次正常使用。
- 止损动作：串行两次刷新，比对返回的新 token 是否不同；再单独重放**已使用过的**旧 token。
  只有「旧 token 在新 token 已签发后仍能换出新会话」才算轮换缺失。

### FM-A8 登出只清了前端

- 现象：点登出后跳登录页，就认为会话已失效。
- 根因：前端清 localStorage 但服务端 session 未吊销；跳转是 302 到登录页，不是 401。
- 止损动作：登出后**直接**用旧 cookie 打受保护 API（不走页面），比对响应体是否为数据；
  页面型判据要用 JSON 接口复核，别用 HTML 跳转判。

### FM-A9 硬编码凭据全是失效演示值

- 现象：JS 里翻出 `apiKey: "demo-1234"`，报「密钥泄露」。
- 根因：演示/占位/已吊销密钥未做可用性验证。
- 止损动作：每个泄露凭据做一次最小可用性验证（只读、限 1 次）；不可用 → `refuted`（负结论也有价值），
  并在报告里写「泄露面存在但样本已失效」。

### FM-A10 401 与 403 语义混用

- 现象：把 403 写成「未认证」，或把 401 写成「越权」。
- 根因：没有区分「你是谁不清楚」（401，认证）与「知道你是谁但不许」（403，授权）。
- 止损动作：401 归 `family=auth`，403 归 `family=authz`；矩阵单元按此分派，混用会导致下游
  用错身份对（拿匿名去对拍授权）。

### FM-A11 弱 HMAC 未爆破就报 confirmed

- 现象：`HS256` + 字典可猜 → 「可伪造任意身份」。
- 根因：把「算法可爆破」当成「密钥已爆破」；没有实际跑离线爆破并拿密钥签一个 token 验证。
- 止损动作：离线爆破（`hashcat -m 16500`）出密钥后，用密钥签一个改动 claim 的 token，
  受保护端点 200 才 `confirmed`；爆破超预算 → `blocked` 并写已尝试的字典与耗时。

### FM-A12 把 SSO 的「首次登录自动建号」当越权

- 现象：`email` 域可控即可注册进企业租户 → 报「任意账号接入」。
- 根因：JIT provisioning 是设计行为；关键是 IdP 是否校验域名归属与邮箱验证状态。
- 止损动作：核 `hd`/`domain` 限制与 `email_verified` 断言；只有「IdP 声明未验证邮箱仍发码」
  或「`hd` 参数被忽略」才是结论，其余归 `refuted` 并写清限制条件。

## 判据

`打成` = `confirmed`（有请求对）；`打不成` = `refuted`（判据真跑过且失败）；`insufficient` = 只能给
`candidate`（缺一边观测或样本不足），且置信度上限 `0.49`。

| # | 判据 | 终态 | 可观测信号 |
|---|---|---|---|
| A-01 | 认证面存在 | 打成 | 无凭据访问受保护端点得 `401`，且带 `WWW-Authenticate` 或业务码（如 `code:-1,msg:未登录`） |
| A-02 | 有效会话建立 | 打成 | 登录返回 `200/302` + `Set-Cookie`（或 JSON `access_token`），用它访问 `PROTECTED_ENDPOINT` 得 `200` 且响应体为数据而非登录页 |
| A-03 | 会话固定成立 | 打成 | 登录前 `COOKIE_0` 在登录成功后仍可用于访问受保护端点（`200`），且登录响应未下发新会话值 |
| A-04 | 会话固定不成立 | 打不成 | 登录后 `COOKIE_0` 访问受保护端点得 `401`；或登录响应 `Set-Cookie` 值已变且旧值失效 |
| A-05 | 登出未吊销服务端会话 | 打成 | 登出后旧 cookie 打 JSON 受保护接口仍 `200`，正文含用户数据字段；重复两次一致 |
| A-06 | JWT 未签名被接受 | 打成 | `alg=none`（签名段空）的 token 访问受保护端点 `200`；原始签名的同 claim token 也 `200` |
| A-07 | `kid` 可注入路径 | 打成 | 端点错误信息泄露 `kid` 解析路径（`/etc/passwd`、`../../`），或换 `kid` 后签名校验行为改变 |
| A-08 | 弱 HMAC 可离线破解 | 打成 | 爆破出密钥并用其签发的改动 claim token 得 `200`；密钥与字典项可复现 |
| A-09 | JWKS 拒绝伪造 | 打不成 | 改动 claim 后签名失效 → `401`；`alg=none` → `401`；`kid` 注入 → `500` 但无路径泄露 |
| A-10 | `exp` 未被校验 | 打成 | 手工把 `exp` 置为过去时间、签名仍有效（或签名不被校验）时端点 `200` |
| A-11 | OAuth 接受外部 `redirect_uri` | 打成 | `Location` 指向外部主机且携带 `code`/`token`；外部 code 在 `token` 端点兑换成功 |
| A-12 | OAuth 仅白名单宽松 | insufficient | `Location` 指向外部但 code 兑换失败；只能写「重定向校验缺失」，不能写接管 |
| A-13 | `state` 未校验 | 打成 | 回调缺少 `state` 或 `state` 被替换后仍完成授权（拿到会话/code 可兑换） |
| A-14 | MFA 可跳过 | 打成 | 登录第一步（口令）后直接访问受保护端点 `200`，未提交 OTP；且重复一次仍 `200` |
| A-15 | 越权成立（甲对象被乙读取） | 打成（authz） | 甲 `GET /obj/1` 得 `200`；乙用自身会话 `GET /obj/1` 得 `200` 且正文含甲的数据标识（非错误页） |
| A-16 | 越权不成立 | 打不成（authz） | 乙访问甲对象得 `403`（或 `404` 统一掩盖），且乙访问自身对象 `200`——证明是对象级拒绝而非全局拒绝 |
| A-17 | 凭据泄露可用 | 打成 | 泄露凭据完成一次只读调用得 `200`；调用日志与时间戳可复现 |
| A-18 | 凭据泄露已失效 | 打不成 | 泄露凭据返回 `401/invalid_api_key`；负结论记录键名与来源位置（不记录明文） |

补充口径：

1. A-15/A-16 必须附 `identity_pair`；没有合法身份对的越权结论一律 `candidate`。
2. 同一端点若同时存在 `401`（无凭据）与 `403`（有凭据但无权限），两条判据分别落表，不要合并。
3. `A-09` 这类「打不成」是高价值结论：它把认证面从待办里摘掉，节省后续预算。
4. 判 `confirmed` 前必须重放一次（同 token、同端点），两次响应码与关键字段一致。

## 工具表

| 工具名 | 何时用 | 输入 | 输出/证据 | 禁止场景 |
|---|---|---|---|---|
| `curl -c/-b` | 登录、会话保持、登出复验 | 登录体 + `jar.txt` | 原始 `.http` 请求响应对、cookie jar | 把 jar 里的凭据提交进仓库/报告 |
| `jwt_inspect` | JWT 结构、`alg`、`kid`、claims 风险 | `TOKEN` | `verdict`（`confirmed/refuted/unknown`）+ 原因 | 把 `unknown` 当 `confirmed` 写进结论 |
| `jwt_forge` | 用已知密钥/`alg=none` 造 token 做接受度验证 | `TOKEN` + 改动 claim | 伪造 token + 接受度响应 | 对未授权目标批量投递伪造 token |
| `oauth_flow_map` | 授权端点参数面、回调变体 | `authorize` 参数 + 变体表 | 每变体的 `Location` 与状态码 | 越出 `client_id` 所属租户的测试 |
| `hashcat -m 16500` | HS256 离线字典爆破 | JWT + `WORDLIST` | 命中密钥或耗时/尝试数 | 对线上端点做在线爆破 |
| `ffuf` | 登录/注册/找回/刷新端点发现 | `WORDLIST` + 软 404 基线 | `login_surface.json` | 无速率限制地打登录接口（会锁号） |
| `nuclei` | 认证类配置候选发现 | 模板 + `-rl RATE` | `nuclei.txt` 候选 | 把模板命中直接当 `EvidenceGroup` |
| `httpx` | 端点存活与跳转链 | URL 列表 | `final_url` + 状态码 | 无基线标头的裸探测 |
| `playwright` | 页面型登录、cookie 属性观测 | 浏览器脚本 | `storage_state.json`（不外传）、截图 | 自动化提交真实用户口令 |
| `mitmproxy` | 客户端流量观测（App/小程序） | 设备代理配置 | 请求流 + `Set-Cookie` 原文 | 拦截非授权第三方流量 |
| `openssl` / `jq` | token/cookie 原文切片、断言 | 原始响应 | 解析后的 claims/属性表 | 用解析结果替代原始响应做证据 |
| `crontab`-级复验脚本 | 会话过期与轮换的时间窗观测 | 定时任务 + 同一 cookie | 时间序列（码 + token 指纹） | 高频轮询触发风控 |

工具选择原则：**先静态后动态，先只读后写入**。`jwt_inspect` 能定性的事不要用 `jwt_forge` 去撞；
`hashcat` 能离线解决的事不要在线试。

## 证据要求

认证角色的证据几乎总是成对出现，`EvidenceGroup` 四字段按下列口径填：

### baseline_ref

- 越权类：`ROLE_A` 访问**自己**对象的请求（证明对象可读、路径正确）。`kind=http_request`。
- 会话类：登录**前**的无凭据请求，或登录**后**未改动的正常请求。
- 形态示例：`req://GET https://TARGET/api/orders/1001 as-role-a`。
- 要求：与 `payload_ref` 同端点、同方法、同标头集合，只有身份（cookie/token）不同。

### payload_ref

- 越权类：`ROLE_B` 用自身会话访问甲对象的同一次请求。
- 会话类：登出后的旧 cookie 请求、`alg=none` token 请求、外部 `redirect_uri` 的授权请求。
- 形态示例：`req://GET https://TARGET/api/orders/1001 as-role-b`。
- 要求：身份引用必须能追到 `jar_b.txt` 的具体行；不写「另一个用户」这种不可复现描述。

### expected_delta

- 越权：`criteria=((status_code, changed), (authz.branch, present))`，
  `negatives=((body_token, absent /* "无权访问" */),)`。
- 会话固定：`criteria=((status_code, unchanged), (body_token, present))` —— 这里 `unchanged` 是
  **主张**（旧 cookie 仍可用），配合 `negatives` 排除登录页正文。
- JWT：`criteria=((status_code, equals 200),)` + `negatives=((body_token, absent /* "invalid signature" */),)`。
- OAuth：`criteria=((status_code, changed), (body_token, present /* "code=" */))`。
- 反例：`criteria` 里只写 `(body_length, unchanged)` 不构成差异主张，schema 语义上不成立。

### identity_pair

- 越权类**强制**：`primary=ROLE_A`、`secondary=ROLE_B`，两者 `identity_id` 必须不同，
  `session_ref` 不得共用（schema 会拒绝）。
- 会话固定类：`primary=ANONYMOUS`（登录前会话）、`secondary=ROLE_A`（登录后），
  `session_ref` 分别指向 `cookie_0` 与登录后会话。
- 认证面否定结论（A-09）也需要身份对：`ANONYMOUS` vs `ROLE_A`，用来证明拒绝不是全局拒绝。

## 与其它角色的交接

| 下游 | 交接物 | 必填字段 | 拒收条件 |
|---|---|---|---|
| `input` | `auth_items.jsonl`（可用凭据/会话） | `type`、`token`/`cookie` 引用、`expires_at`、`scope_hint` | 凭据未验证可用；或过期时间未知却要长任务使用 |
| `input` | `gated_paths` 的授权后视图 | 端点 + 所需角色 | 只给了 401 面没有可用会话 |
| `verify` | `identity_pairs.jsonl` | `identity_id`、`session_ref`、`role`、自证 `/me` 响应 | 两主体 id 相同；或 session_ref 共用 |
| `verify` | 认证类 `EvidenceGroup` 候选 | 四字段齐全 + 重放一致性 | 单边观测；`expected_delta` 为空或只有 `unchanged` |
| 矩阵 | `family=auth/authz` 单元状态 | `blocked` 原因（如锁定风险/预算） | 无负证据的 `abandoned` |

交接注意：

1. 交给 `input` 的会话要写清「能访问哪些前缀」，`scope_hint` 不是装饰：越权范围外的端点会被 WAF 拦，
   `input` 会把拦截误判成「注入不存在」。
2. 交给 `verify` 的身份对必须自证过（步骤 6），否则 `verify` 会拒收并退回。
3. 认证面结论不要写进攻面数量统计：一个「登录存在」不是漏洞条目，只有负结论（A-09）才进报告。

## 自检清单

- [ ] 登录面清单含接口型与页面型两类，软 404 已过滤。
- [ ] 每条会话都有 `Set-Cookie` 原文与属性解析。
- [ ] 生命周期四问（过期/刷新/登出/改密）至少跑了登出与刷新两项。
- [ ] JWT 三元结论（`alg_none`/`kid`/`weak_hmac`）各有 `confirmed|refuted|unknown`。
- [ ] OAuth 变体每个都存了 `.http` 原文与 `Location` 判定。
- [ ] 身份对自证：两个 `/me` 返回不同 id，截图/响应已存。
- [ ] 越权对拍只读，未读取他人敏感正文，只用分支码与字段存在性作证。
- [ ] 每条 `confirmed` 都重放过一次，两次一致。
- [ ] 凭据在日志与报告中脱敏，原文只在 `RESULT_DIR`。
- [ ] `refuted` 结论写了「判据怎样失败」，不是「证据不足所以没洞」。
