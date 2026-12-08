# P7 认证 / 内网 / 后渗透验收文档

- 契约：docs/contracts/v8/07-OOB-AUTH-SCOPE.md
- 当前状态：AUTH 部分已随 P2-07 完成并验收（Adapter 多步骤/图形码/发送码/安全问题/邀请码/模式 A/模式 B/blocked_biometric）；P7 剩余的 pivot / 代理 / 隧道 / 内网资产图**未开始**
- 注意：验证码/登录已在 P2-07 落地，本文件不重复造第二套

## 1. 范围

```text
auth_session
captcha / credential / approval waiting
A 宿主机 browser-helper
B noVNC
pivot / proxy / tunnel
内网资产图
```

## 2. 当前已有

```text
app/auth/registry.py
app/auth/service.py
app/auth/adapters/aias-local.json
app/auth/adapters/lab-login.json
backend AuthAdapterController
backend LocalLoginController
backend BrowserHelperClient
backend BrowserHandoffController
frontend AuthLabView
tools/auth-browser-helper.py
```

已验证：

```text
lab-login challenge: 7 fields + captcha
lab-login submit: ok=true
A helper /health: ok
```

未验证：

```text
真实人工验证码
真实浏览器窗口登录
session 回传任务
多步骤
B noVNC
```

## 3. auth_session

建议：

```text
auth_session
  id / task_id / adapter_id / mode(api|browser)
  status / cookies_encrypted / storage_state_encrypted
  created_at / expires_at
```

规则：

```text
session 只属于当前 task
不跨任务复用
加密存储
TTL 清理
不写事件/日志
```

## 4. 浏览器模式

A：

```text
Windows host helper
Playwright Edge/Chromium
端口 18800
用户弹窗登录
helper 返回 cookie/session
```

B：

```text
容器 Chromium + Xvfb + noVNC
远程浏览器
用户页面内登录
```

限制：

```text
普通用户浏览器标签页无法自动续接
刷脸 blocked_biometric
复杂反爬只能人工
```

## 5. 多步骤

```text
waiting_login
waiting_captcha
waiting_otp
waiting_security_question
waiting_approval
blocked_biometric
```

每一步：

```text
显示字段
人工填写
提交
检测下一步
```

## 6. 内网 / 横向

```text
pivot
proxy
tunnel
内网资产图
scope/allowlist
```

验收：

```text
[ ] 授权靶场登录态可复用
[ ] session 仅 task 内
[ ] 内网 pivot 可达
[ ] 横向链路有证据
[ ] 越界目标被 scope 拒绝
```

## 7. 验收矩阵

```text
[ ] Adapter 动态字段
[ ] 原始 label + 中文 label
[ ] 登录页 URL
[ ] 手动验证码
[ ] 手动发送验证码
[ ] 多步骤
[ ] A helper 真实窗口
[ ] B noVNC
[ ] session evidence
[ ] 刷脸 blocked
[ ] 靶场 E2E
[ ] 密码不落盘/不写日志
```

## 8. 外部依赖

```text
Windows 图形桌面
浏览器/Chromium
noVNC 下载源
授权靶场和测试账号
```

## 9. 不做什么

```text
不做刷脸
不做无授权凭证
不做普通标签页 cookie 窃取
```
