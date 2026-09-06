---
title: CRLF 注入与 HTTP 响应拆分
category: web-security
tags: [crlf, header-injection]
cve_id:
updated: 2026-09-06
---

# CRLF 注入原理

将用户输入写入 HTTP 响应头（Location、Set-Cookie）且未过滤回车换行时，注入 `%0d%0a` 可拆分响应：注入任意头（Set-Cookie 会话固定）、XSS（注入响应体）、缓存投毒（CWE-113）。

## 漏洞特征

- `response.setHeader("Location", userInput)` 直接拼接。
- 重定向/下载文件名参数来自请求。

## 检测思路

1. 在头注入点提交 `%0d%0aX-Injected: 1` 观察响应头。
2. 注入 `%0d%0a%0d%0a<script>alert(1)</script>` 验证响应体注入。

## 修复建议

1. 禁止用户输入直接进入响应头；必须使用时过滤 \r\n 与 %0d/%0a。
2. 使用框架提供的安全重定向 API（会校验 CR/LF）。
3. 升级中间件（现代容器多数已内置防护，但自封装头操作仍危险）。
