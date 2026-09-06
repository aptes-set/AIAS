---
title: 前端本地存储敏感数据风险
category: information-leakage
tags: [localstorage, sessionstorage, client-storage]
cve_id:
updated: 2026-09-06
---

# 前端本地存储风险原理

localStorage/sessionStorage 无 HttpOnly 保护，任何 XSS 都可读取其中的 token、用户信息、业务数据；IndexedDB 同理。存储高权限长期凭证会将一次 XSS 升级为持久账户接管。

## 漏洞特征

- localStorage 存放 access_token/refresh_token（XSS 可取）。
- 明文存储身份证、手机号等个人信息。
- 业务状态标记（已支付、VIP）存本地并用于权限判断。

## 检测思路

1. 浏览器控制台或 JS 分析证据检索 localStorage.setItem 存储内容分类。
2. 验证业务权限是否读取本地标记判断。

## 修复建议

1. Token 优先使用 HttpOnly Cookie + CSRF Token 方案；必须 JS 可读时用内存态 + 短有效期。
2. 敏感个人信息不落本地存储，必要脱敏。
3. 业务权限以服务端为准，本地标记仅作展示。
4. CSP 限制脚本来源，降低 XSS 读取存储的可能性。
