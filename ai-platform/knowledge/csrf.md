---
title: CSRF 跨站请求伪造
category: web-security
tags: [csrf, cross-site]
cve_id:
updated: 2026-09-06
---

# CSRF 原理

跨站请求伪造（CWE-352）利用浏览器自动携带 Cookie 的机制，诱导已登录用户在第三方页面发起伪造请求（转账、改绑邮箱、授权）。Cookie 未设 SameSite、接口无 CSRF Token/自定义头校验时即可利用。

## 漏洞特征

- 状态变更接口（POST/PUT/DELETE）仅凭 Cookie 认证，无 Token 或 Origin 校验。
- Cookie SameSite=None 且无防伪措施。
- GET 请求执行状态变更（幂等性设计错误）。

## 检测思路

1. 构造跨站自动提交表单 PoC，用已登录会话访问观察是否生效。
2. 移除自定义认证头重放请求，验证服务端是否接受。

## 修复建议

1. CSRF Token（同步器模式或 Double Submit）覆盖全部状态变更接口。
2. Cookie 设置 SameSite=Lax/Strict 作为纵深防御。
3. 校验 Origin/Referer 白名单。
4. 关键操作（改密、支付）要求二次认证，Token 不解决的操作用验证码补强。
