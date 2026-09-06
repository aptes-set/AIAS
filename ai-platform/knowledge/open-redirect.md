---
title: 开放重定向漏洞
category: web-security
tags: [open-redirect, redirect, phishing]
cve_id:
updated: 2026-09-06
---

# 开放重定向原理

开放重定向（CWE-601）指重定向目标来自用户输入且未白名单校验（`redirect(next)`），攻击者构造可信域名下的跳转链接实施钓鱼（`https://good.com?next=https://evil.com`），并可配合 OAuth 授权码截留。

## 漏洞代码特征

- 登录后跳转参数直接传入 redirect/sendRedirect。
- 校验仅 `url.contains("example.com")`（可用 `https://evil.com/example.com` 绕过）。
- 前端 `location.href = getQueryParam('next')`。

## 检测思路

1. 对跳转参数注入绝对外域 URL、协议相对 `//evil.com`、`/\evil.com` 变体。
2. 编码绕过（%2F、双重编码）与 `javascript:` 伪协议测试。

## 修复建议

1. 重定向目标白名单（精确路径或域后缀匹配 `/^\/(?!\/)/`）。
2. 避免整链 URL 参数，使用映射码（sid→真实地址）。
3. 跳转前展示目标确认页用于高风险场景。
4. OAuth redirect_uri 严格白名单并精确匹配。
