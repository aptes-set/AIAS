---
title: Cookie 安全缺陷
category: web-security
tags: [cookie, httponly, samesite]
cve_id:
updated: 2026-09-06
---

# Cookie 安全缺陷原理

Cookie 属性配置缺失会放大 XSS/CSRF/中间人攻击效果：无 HttpOnly 则脚本可窃取会话、无 Secure 则可经 HTTP 泄露、无 SameSite 则放宽 CSRF 条件、作用域过宽（Domain=.example.com）扩大暴露面。

## 漏洞特征

- 会话 Cookie 缺少 HttpOnly/Secure（Set-Cookie 响应头可查）。
- SameSite 未设置（现代浏览器默认 Lax，但旧环境为 None）。
- 长有效期（Expires 一年以上）的业务 Cookie。

## 检测思路

1. 审查全部 Set-Cookie 响应头的属性完整性。
2. 用 XSS Payload 验证 document.cookie 是否可读会话 Cookie。
3. 跨站请求验证 Cookie 是否自动携带（CSRF PoC）。

## 修复建议

1. 会话 Cookie 统一设置 HttpOnly + Secure + SameSite=Lax（跨站场景严格评估）。
2. 缩短会话 Cookie 生命周期，业务态数据放服务端。
3. Domain/Path 精确匹配，避免顶层域通配。
4. 敏感操作不依赖 Cookie 隐式认证，叠加 CSRF Token 或二次确认。
