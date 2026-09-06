---
title: JSONP 劫持与跨域数据泄露
category: web-security
tags: [jsonp, hijack, callback]
cve_id:
updated: 2026-09-06
---

# JSONP 劫持原理

JSONP 通过 `<script src>` 跨域加载并执行回调函数，若敏感接口支持 callback 参数且未校验 Referer/Origin/一次性 Token，第三方页面可直接读取已登录用户的数据（CWE-346）。

## 漏洞特征

- 接口支持 `?callback=fn` 并返回 `fn({...敏感数据...})`。
- callback 参数未过滤（可注入 JS 语句形成 XSS）。
- 敏感接口依赖 Cookie 隐式认证。

## 检测思路

1. 附加 callback 参数请求敏感接口，确认返回被函数包裹。
2. 构造跨站 `<script src>` PoC 用已登录会话读取数据。
3. callback 值注入 `alert(1);//` 验证 XSS。

## 修复建议

1. 敏感数据接口禁用 JSONP，改用 CORS 精确白名单。
2. 保留场景下校验 Referer/Origin + 临时一次性 token。
3. callback 白名单校验（仅字母数字下划线），防反射 XSS。
4. 响应加 `X-Content-Type-Options: nosniff`。
