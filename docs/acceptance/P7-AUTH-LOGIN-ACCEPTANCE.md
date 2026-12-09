# P7 登录能力验收（验证码 / 发现 / 会话）— 2026-12-09

- 归属：**P7 认证态**（不新增阶段；这是 P7 / P2-07 已有能力的补做）
- 目标站点：`https://id.dlmu.edu.cn/login`（授权测试；金智 authserver CAS）
- 范围：**只做登录**。登录成功后如何去爬接口、如何打业务接口——不在本文范围。
- 判定口径：[docs/acceptance/README.md](../acceptance/README.md) L0–L6 + H1/H2/H3

---

## 1. 实测到的目标形态（这决定方案，不是假设）

```text
GET https://id.dlmu.edu.cn/login → 200，27646 B，直连可达（无需代理）
<form method="post"> 内部：
    <div id="login-type"></div>
    <div id="login-username"></div>          ← 字段容器是空的，由 JS 渲染
隐藏状态节点（全部 <p id=…>）：
    login-croypto = "1mcPSH/ZqOj0jk2wqciiwg=="   ← 密码前端加密所需
    recaptchaVendor = "system"                    ← 站点自带图形验证码
    captchaId / captcha-url = 空                  ← 触发时才下发
    lt = CAS login ticket                         ← 提交必须带
    login-back-uri / redirect-uri / targetSystem = sso
    riskSystemSwitch / riskMessage / trustDevice  ← 风控相关
同页还有「外部身份提供者」（第三方登录入口）
```

由此得出三条硬结论：

```text
1. 静态 HTML 解析拿不到 username/password —— 必须用真浏览器渲染后取 DOM
2. 密码不能明文提交 —— 必须让站点自己的 JS 做加密（croypto 每次会话不同）
3. 成功形态不是 JSON 200 —— CAS 是 302 跳转 + ticket，成功判据必须可配
```

## 2. 三级能力模型（"能搞定就自动、搞不定转画面"的落地）

| 级别 | 适用形态 | 机器做什么 | 人做什么 |
|---|---|---|---|
| **L1 HTTP 直连** | 静态 HTML 表单、验证码是 `<img src>` 或 base64 JSON | 抓页面 → 解析字段/hidden/csrf → 取验证码图 → 提交 → 抓 cookie | 只填账号密码 + 验证码 |
| **L2 浏览器辅助**（dlmu 走这条） | JS 渲染表单、密码前端加密、动态 CSRF | 后台 headless 浏览器打开 → 等渲染 → 提取字段 → **把验证码图片截出来给人** → 由浏览器内 JS 提交（密码加密天然正确）→ 抓 cookie | 只填账号密码 + 验证码（不接触整个浏览器） |
| **L3 画面接管** | 滑块/点选/行为验证/reCAPTCHA/风控页/短信 | 自动切 noVNC 真人浏览器，把画面给人 | 在画面里完成全部操作 |

**分级判定规则（自动，不许人工指定）：**

```text
渲染后出现 password 输入框且页面有 croypto/encrypt 类脚本  → L2
渲染后出现 iframe/recaptcha/geetest/turnstile/滑块元素      → L3
静态 HTML 就有完整 <form><input> 且无 JS 加密               → L1
三者都不成立（非登录页）                                     → none（拒绝，不瞎填）
```

## 3. 验收项（补进 P7，编号续 P7-08）

> 全部走产品路径（API / 前端 / 真浏览器），禁 curl 手工伪装；每条都带负向。

### P7-08 L4 登录面发现（含分级判定）
```text
命令: python scripts/e2e/verify_p7_login.py --only P7-08
断言:
  a) https://id.dlmu.edu.cn/login → tier=browser_rendered，
     字段里必须有 username/password（渲染后 DOM 取自真浏览器），
     且识别出 croypto 存在、captchaVendor=system、lt 存在
  b) 我们自己的 /auth-lab/login → tier=http_form，2 步，字段 email/password/email_code/captchaCode
  c) 输出 JSON 可直接人工复核（form action/method/field list/hidden/captcha 类型/tier/理由）
负向:
  d) 给 https://id.dlmu.edu.cn/（首页，非登录页）→ tier=none + reason=no_login_form，且不生成任何表单
  e) 给一个 404 URL → 明确失败，不许返回空清单当成功
证据: docs/evidence/P7/login-discovery-<ts>.json
```

### P7-09 L4 验证码取图（三形态 + 刷新）
```text
命令: python scripts/e2e/verify_p7_login.py --only P7-09
断言:
  a) 形态1 base64 JSON（auth-lab /auth-lab/captcha）→ 取到 >0 字节，可渲染为 data URL
  b) 形态2 页面 <img src> 二进制 PNG（带会话 cookie + Referer 取回）→ >0 字节
  c) 形态3 接口直接返回 image/png → >0 字节
  d) 刷新：同一会话再取一次 → 图内容不同（hash 对比），captchaId 更新
负向:
  e) 页面无验证码 → 不发起取图请求（断言零请求）
  f) 验证码 URL 404/超时 → 返回明确错误码，禁止把空图/空白图当成功
证据: 每次取图的字节数 + sha256 + 来源形态（不落图片本身）
```

### P7-10 L4 人工填写与提交（密码加密 + CSRF + 错码重试）
```text
命令: python scripts/e2e/verify_p7_login.py --only P7-10
断言（dlmu 真站）:
  a) 人在界面填账号密码 + 验证码 → 提交 → 成功（判据见 §5，可配）
  b) 提交前必须带上 croypto 加密后的密码与 lt/execution，缺一个就本地拒绝提交
  c) 错验证码 → 停在当前步、保留已填账号、验证码自动刷新、给出可读错误
负向:
  d) 连续 3 次错码 → 仍不得判定成功；不得把风控页当成登录成功
  e) 缺失必填字段 → 拒绝提交并说明缺哪一项
证据: 提交状态码/跳转链/ticket 存在性/错误码（不落明文密码）
```

### P7-11 L4 会话落库与复用
```text
命令: python scripts/e2e/verify_p7_login.py --only P7-11
断言:
  a) 登录成功 → 自动抓 Set-Cookie（CASTGC 等）+ 关键 header → 写 auth_session（AES-GCM）
  b) 用该会话访问一个「未登录 401/302、登录后 200」的页面 → 200
  c) DB 内无明文 cookie（like 'CASTGC=' 命中 0）
负向:
  d) 跨任务读该 session → 404
  e) session 过期 → 内部端点 404
```

### P7-12 L4 降级到画面（自动化搞不定时）
```text
命令: python scripts/e2e/verify_p7_login.py --only P7-12
断言:
  a) 触发 L3 条件（滑块/reCAPTCHA/风控页）→ 自动开 handoff，返回 noVNC 地址与会话 id
  b) 人在画面完成登录 → 结束后自动抓 cookie → 写 auth_session（与 L1/L2 同一张表）
负向:
  c) handoff 跨任务访问 → 403
  d) 未完成登录就结束 → 不写 auth_session（不许出现"空会话"）
```

### P7-13 L5 全链路一次（端到端 + 可复跑）
```text
命令: python scripts/e2e/verify_p7_login.py --only P7-13
断言: 一条命令跑完 发现(tier) → 取图 → 人填 → 提交 → 落库 → 复用验证，输出单份证据 JSON；
      同一命令在干净环境可复跑（verifier 复核表），失败点必须定位到具体步骤
证据: docs/evidence/P7/login-e2e-<ts>.json（含每步耗时/字节/状态码/cookie 名）
```

## 4. 任务流程（6 步，每步独立可回滚）

```text
S1 侦察基线（已完成一次，只读）
   → docs/evidence/P7/dlmu-probe-<ts>.json（form 结构/croypto/captchaVendor/lt）
   产出: 形态结论（tier 预期 = browser_rendered）

S2 发现器（改 app/auth/discover.py + routers/auth.py 的 /discover）
   新增 URL 模式：GET → 静态解析 → 若无字段则用 Playwright 渲染再解析
   产出: 清单 JSON + tier + 理由；单测覆盖 3 种 tier + 2 条负向
   验收: P7-08

S3 取图器（改 app/auth/service.py:_fetch_captcha）
   三形态：base64 JSON / <img> 二进制（带 cookie+referer）/ 直接 image/*
   + 刷新 + 错误码；单测覆盖 6 种（3 正 3 负）
   验收: P7-09

S4 提交与会话（service.submit + 新增 session 抓取）
   L1: HTTP POST；L2: 浏览器内提交（密码加密交给站点 JS）
   成功后抓 Set-Cookie/header → AuthSessionService.create（已有加密）
   验收: P7-10 / P7-11

S5 降级与画面（handoff 接线）
   tier=L3 → openBrowserHandoff；结束后 callback 抓 cookie → 同一张 auth_session
   验收: P7-12

S6 收口
   matrix 补 P7-08..P7-13；跑 -Stage P7 + -Stage GLOBAL；
   更新 00-PLAN §2.1 / LIMITS（N-25 旁补登录能力边界）/ 报告
   验收: P7-13 + GLOBAL 8/8
```

## 5. 成功判据（可配，不许写死）

```text
候选（按站点选，配置在 adapter/tier 里）：
  a) HTTP 302/303 且 Location 含 targetSystem 或 ticket
  b) 响应 Set-Cookie 里出现票据 cookie（dlmu: CASTGC）
  c) 页面出现「登录成功/跳转中」或 DOM 元素变化
  d) JSON 返回 ok/code=200（仅自建站点，如 auth-lab）
判定必须"至少满足一条"，且不得把风控页/验证码错误页算成功。
```

## 6. 容易漏掉的边界（这一节是"无疏漏"的清单）

```text
1. 首次登录可能**没有验证码**（失败后才触发）→ 必须支持"无码直接提交"
2. 验证码可能每次刷新变长/变形 → 不能假设固定尺寸
3. croypto 每次会话不同 → 每次提交前重新读，不许缓存跨会话复用
4. lt/execution 一次性 → 重试必须重新取页面
5. 有「外部身份提供者」入口 → 必须能区分"本站账号登录"与"第三方跳转"，不许混
6. 学号/手机号/邮箱多种登录方式 → 字段名可能不同（username/account/mobile）
7. 错码与错密码的错误码可能相同 → 必须靠"页面文案/DOM 变化"区分，不能只看 status
8. 风控（riskSystemSwitch/riskMessage）可能直接返回验证页 → 必须识别并降级，不许报成功
9. 会话 cookie 可能分多次 Set-Cookie → 必须合并抓取，不能只取第一个
10. 登录成功后可能立即 302 到业务系统 → 抓 cookie 必须在跳转前/后都能拿到
11. 多标签/多次登录 → auth_session 的 uk(task,label) 要能覆盖重登
12. 验证码图可能是 SVG/CSS 渲染而非 <img> → 走"截图"而不是"取 src"
```

## 7. 明确不做（本批）

```text
· 登录后的业务接口爬取（那是下一件事，用户已明确）
· 绕过验证码（OCR/打码平台）——按用户要求："机器难绕过就交给人"
· 修改目标站点任何状态（只做登录，不写数据）
· 把账号密码明文落库（只保存加密后的会话）
```

## 8. 待你确认（确认后我再开工）

```text
① 成功判据：dlmu 建议用「Set-Cookie 出现 CASTGC」+「302 到 targetSystem」双条件，你同意吗？
② L2 的形态：后台 headless 浏览器渲染 + 只把验证码图/表单给你填（不是让你操作整个浏览器）——这样可接受吗？
③ 测试账号：由你手动在界面输入（不落库、不进日志、不进证据），确认？
```
