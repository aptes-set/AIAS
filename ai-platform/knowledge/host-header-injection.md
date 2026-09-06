---
title: Host 头注入与密码重置投毒
category: web-security
tags: [host-header, password-reset, cache]
cve_id:
updated: 2026-09-06
---

# Host 头注入原理

应用在生成绝对链接（找回密码链接、跳转地址）时信任 Host/X-Forwarded-Host 头，攻击者篡改后使邮件/缓存中的链接指向恶意域，实施密码重置投毒（截获他人重置 token）与缓存投毒。

## 漏洞特征

- 密码重置邮件链接拼接 `request.getHeader("Host")`。
- 中间件/应用信任 X-Forwarded-Host 且未配置可信代理。

## 检测思路

1. 请求找回密码接口时替换 Host 为外部 DNSLog 域，观察是否收到带该域的邮件链接。
2. 对可缓存页面注入恶意 Host 验证缓存投毒。

## 修复建议

1. 服务端以配置文件固定基础 URL（BASE_URL），不信任请求 Host 头。
2. 反向代理白名单校验 Host（Nginx server_name 严格匹配 + 默认拒绝）。
3. 仅在可信代理层解析 X-Forwarded-* 头。
