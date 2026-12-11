# 07 · OOB、认证态、Scope 与内网契约

- 契约版本：8.0-p1-r1
- 目标：盲漏洞有回连证据；登录态可测试；人工接管；本地授权靶场内的内网/后渗透闭环

---

## 1. OOB

独立 `oob` 服务：

```text
DNS receiver
HTTP receiver
token/域名生成
callback 入库
TTL 清理
```

API：

```text
POST /internal/v1/oob/tokens
GET  /internal/v1/oob/callbacks/{token}
```

数据：

```text
oob_callback:
  token
  task_id
  protocol
  source_ip
  payload
  received_at
```

工具：

```text
oob_probe(protocol, target_param)
oob_poll(token)
```

规则：

```text
token 一次性/短 TTL
callback 绑定 task_id
报告引用 callback evidence
不记录无关真实数据
```

验收：

```text
盲 SSRF 触发 DNS/HTTP 回调
证据链出现 oob callback
```

---

## 2. 登录态

`auth_session`：

```text
cookies_enc
headers_enc
token_enc
role
task_id
```

能力：

```text
Cookie/JWT/Header 导入
登录态复用
多角色对照
IDOR/BOLA/越权验证
```

加密：

```text
AES-256-GCM
密钥与 backend/ai 一致
不在日志/事件中出现明文
```

会话不可用的统一语义（2026-12-11 对齐）：

```text
会话查不到 / 属于别的 task / 已吊销 / 已过期 → 404 SESSION_NOT_FOUND
不做 401/403 区分：不向调用方泄漏"存在但无权"还是"不存在"
（B4 验收 A4-2 旧表写的是 401，语义等价，以本条为准）
```

人工登录接管（login-handoff）关闭会话：

```text
POST /api/v1/tasks/{taskId}/login-handoff/screen/close[?revoke=true]
  body    {label}
  默认    释放浏览器 context + 删该 label 的 storage_state；DB 里 auth_session 保持有效（按 TTL 回收）
  revoke  额外把该 label 的 auth_session 置失效（revoked_at，无 DDL），
          并落一条 session_revoked 事件（payload 含 label 与 actor）
  容错    释放 context 失败不阻塞吊销（吊销是安全语义）；不带 revoke 时保持原行为抛错
  返回    {closed: bool, revoked: <条数>, ...}
```

---

## 3. 验证码 / 2FA / 凭证

```text
running → waiting_captcha
running → waiting_credential
```

暂停 payload：

```text
provider
challenge_url
session_id
tool
operation
resume_schema
```

人工 UI：

```text
输入验证码/cookie/2FA
提交 resume
```

恢复：

```text
waiting_captcha → running
继续原工具/原 DecisionFrame
不重新规划
```

失败：

```text
再次暂停，不无限重试
超时 → finalizing → stopped
```

---

## 4. Scope / Egress / Read-only

```text
task_scope:
  allow_hosts
  deny_hosts
  allow_ports
  read_only
  egress_policy
```

硬规则：

```text
只允许 scope 内目标
egress 默认拒绝内网/元数据，白名单例外
read_only 禁止 POST/PUT/PATCH/DELETE/raw_http
高风险动作按策略审批/阻断
```

审批：

```text
waiting_approval 可选
默认配置决定
审批结果绑定动作，不绑定“模型想法”
```

---

## 5. 内网 / 横向 / 后渗透

范围：**本地授权靶场**。

能力：

```text
内网资产图
pivot/proxy/tunnel
凭据保险箱
横向路径规划
后渗透动作审计
```

规则：

```text
每个动作绑定 task_id/hypothesis/evidence
每跳有 scope/egress 校验
不把真实内网数据写入报告
```

靶场：

```text
sx-lab-web
DVWA
sx-lab-ad / sx-lab-internal
```

验收：

```text
登录态访问受保护接口
多角色越权对照
captcha 人工接管后续跑
内网 pivot 在靶场可达
```

---

## 6. 测试

```text
OOB DNS/HTTP 回调
登录态复用
captcha resume
scope 拒绝越界
read_only 拒绝写方法
pivot 靶场链路
```

---

## 7. 不做什么

```text
不对真实内网执行
不自动绕过验证码
不把验证码/凭据写入日志
不允许 scope 外 egress
```
