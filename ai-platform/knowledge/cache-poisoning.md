---
title: Web 缓存投毒
category: web-security
tags: [cache-poisoning, cdn, web-cache]
cve_id:
updated: 2026-09-06
---

# Web 缓存投毒原理

当缓存键不包含某些可被攻击者操纵的头（X-Forwarded-Host、X-Original-URL）而响应内容受其影响时，攻击者可将含恶意内容的响应写入共享缓存（CDN/反向代理），投毒后续所有访问同一 URL 的用户（CWE-444）。

## 漏洞特征

- 页面输出包含请求头派生内容（Host、XFF、自定义头）且该头不在缓存键中。
- 缓存键与缓存决策不一致（unkeyed header 影响响应）。

## 检测思路

1. 参数/头注入探测（param miner 类思路）：添加 unkeyed 头观察响应变化。
2. 注入后无 Cookie 请求同一 URL，验证恶意内容是否命中缓存。

## 修复建议

1. 缓存键覆盖全部影响响应的输入（Vary 头正确设置）。
2. 不使用请求头拼接输出内容；规范化 Host。
3. CDN 开启缓存键审计，敏感路径禁用共享缓存。
