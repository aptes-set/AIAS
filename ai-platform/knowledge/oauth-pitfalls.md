---
title: OAuth/OIDC 接入缺陷
category: web-security
tags: [oauth, oidc, sso]
cve_id:
updated: 2026-09-06
---

# OAuth/OIDC 缺陷原理

单点登录接入常见缺陷：redirect_uri 校验宽松（可夹带授权码）、state 缺失（CSRF 绑定攻击）、隐式流程泄露 token、客户端密钥硬编码在前端、scope 过度授予、第三方账号解绑无防护。

## 漏洞特征

- redirect_uri 支持子路径通配或任意后缀。
- 授权请求缺 state 参数或服务端不校验。
- 前端 JS 内嵌 client_secret。

## 检测思路

1. 修改 redirect_uri 为外域/子域变体，观察授权码是否外带。
2. 去除 state 重放授权流程验证 CSRF。
3. 检查前端代码是否包含 client_secret。

## 修复建议

1. redirect_uri 精确白名单匹配，拒绝通配。
2. 强制 state（随机值会话绑定）+ PKCE（公共客户端必须）。
3. 使用授权码模式替代隐式流程，secret 只存服务端。
4. 最小 scope 授权，绑定/解绑操作要求已认证会话确认。
