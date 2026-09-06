---
title: XSS 跨站脚本漏洞原理与修复
category: web-security
tags: [xss, owasp-top10, frontend]
cve_id:
updated: 2026-09-01
---

# XSS 跨站脚本漏洞原理

跨站脚本（XSS）指攻击者将恶意脚本注入页面，在其他用户的浏览器中执行，可用于窃取会话 Cookie、伪造请求、键盘记录。分为存储型、反射型与 DOM 型三类，其中 DOM 型 XSS 完全在前端 JS 中产生，静态扫描阶段即可从代码特征发现。

## 漏洞代码特征

- 将 URL 参数、`document.referrer`、`location.hash` 写入 `innerHTML` / `document.write` / `eval`。
- `v-html`（Vue）/ `dangerouslySetInnerHTML`（React）直接渲染未净化的用户数据。
- jQuery `$(location.hash)` 选择器注入、`$(untrustedHtml).appendTo(...)`。

## 修复建议

1. 默认使用安全 API：`textContent`、Vue 插值 `{{ }}`，避免 `v-html` 渲染不可信内容。
2. 必须渲染富文本时，引入 DOMPurify 等库做服务端与客户端双重净化。
3. 设置 `Content-Security-Policy` 响应头限制脚本来源；Cookie 增加 `HttpOnly`、`Secure`。
4. 对 URL 类参数校验协议白名单（http/https），阻止 `javascript:` 伪协议。

## 业务逻辑关联

存储型 XSS 常被用于构造针对管理员的后台蠕虫，与 CSRF、越权组合时可放大为完整攻击链。
