---
title: 安全响应头配置缺陷
category: web-security
tags: [security-headers, csp, clickjacking]
cve_id:
updated: 2026-09-06
---

# 安全响应头缺陷原理

缺失安全响应头会显著降低攻击成本：无 CSP 放大 XSS、无 X-Frame-Options 允许点击劫持、无 HSTS 允许 SSL 剥离、无 nosniff 引发 MIME 嗅探攻击。

## 漏洞特征

- 响应缺少 Content-Security-Policy、X-Frame-Options/X-Frame-Options 缺失。
- HSTS 未配置或 max-age 过短。
- Referrer-Policy 缺失导致referrer 泄露 token（URL 中带的）。

## 检测思路

1. 对关键页面响应头做清单核查（CSP/HSTS/XFO/XCTO/RP/Permissions-Policy）。
2. 构造 iframe 嵌套 PoC 验证点击劫持可行性。
3. 混合资源（http:// 子资源）检查。

## 修复建议

1. 基线配置：CSP（default-src 'self'，按需放行）、HSTS、X-Content-Type-Options:nosniff、Referrer-Policy:strict-origin-when-cross-origin。
2. 防 Clickjacking：X-Frame-Options: DENY 或 CSP frame-ancestors。
3. CSP 使用 report-only 模式灰度上线，逐步收紧。
4. 静态资源与 API 统一在网关注入安全头。
