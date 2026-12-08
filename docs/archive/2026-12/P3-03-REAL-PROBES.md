# P3-03 real DeepSeek probes

生成时间：2026-12-08T20:52:57+08:00

结果：**8/8 通过**

- provider：deepseek
- model：deepseek-chat
- base_url：https://api.deepseek.com/v1
- api_key：present

| # | capability | ok | latency_ms | model | fallback | error |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | recon.http | PASS | 1808.7 | deepseek-flash | no |  |
| 2 | recon.browser | PASS | 1927.24 | deepseek-flash | no |  |
| 3 | auth.login | PASS | 1626.01 | deepseek-flash | no |  |
| 4 | auth.jwt | PASS | 1757.4 | deepseek-flash | no |  |
| 5 | authz.idor | PASS | 2044.78 | deepseek-flash | no |  |
| 6 | authz.bfla | PASS | 1897.8 | deepseek-flash | no |  |
| 7 | web.sqli | PASS | 1762.96 | deepseek-flash | no |  |
| 8 | web.xss | PASS | 1901.25 | deepseek-flash | no |  |

latency：min=1626.01ms max=2044.78ms avg=1840.77ms

## 每条的能力一致性

- recon.http: required_capability=recon.http; next_action=对 https://probe.example/ 发起一次只读 GET 请求，采集响应头与首页 HTML 中的路由和脚本引用
- recon.browser: required_capability=recon.browser; next_action=使用无头浏览器以只读方式加载 https://probe.example，捕获渲染后的 DOM 快照和 HAR 文件
- auth.login: required_capability=auth.login; next_action=向 https://probe.example 的登录端点发送一次无效凭据 POST 请求，仅采集响应状态码与 Set-Cookie 头属性
- auth.jwt: required_capability=auth.jwt; next_action=对 https://probe.example 发起只读 GET 请求，抓取响应头与响应体，检索三段式 base64url 的 JWT 字符串
- authz.idor: required_capability=authz.idor; next_action=以只读方式请求 https://probe.example/ 及常见对象路径（/user/1、/api/v1/users/1、/order/1），记录返回状态码与响应体结构，识别对象引用参数
- authz.bfla: required_capability=authz.bfla; next_action=以匿名身份对 https://probe.example 的常见管理员端点路径做只读 GET 探测，记录状态码、响应长度与重定向目标
- web.sqli: required_capability=web.sqli; next_action=向 https://probe.example/ 发送无参数 GET 请求，记录状态码、响应体长度与响应时间作为基线
- web.xss: required_capability=web.xss; next_action=向 https://probe.example/?q=probe7f3a 发送 GET 请求并记录响应状态、Content-Type 与标记出现位置

## 说明

- 每个能力只发 1 次 `LLMClient.chat_json`，payload 与运行时一致（P3-09 白名单，最大 896 bytes）。
- `fallback=yes` 表示该次调用失败，生产会走确定性 fallback frame（事件里记录 warn）；这里如实标注，不重试、不伪造。
- 被剥离的非契约字段（chain-of-thought 等）：0 条记录。

复现：`python scripts/probe_capabilities.py`（需要 DEEPSEEK_API_KEY 或 D:/projects/AIAS-docker/.env）。
