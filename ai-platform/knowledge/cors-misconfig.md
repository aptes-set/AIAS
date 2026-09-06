---
title: CORS 配置错误
category: web-security
tags: [cors, access-control]
cve_id:
updated: 2026-09-06
---

# CORS 配置错误原理

跨源资源共享（CORS）配置过宽时，任意第三方站点可读取受保护接口响应：`Access-Control-Allow-Origin` 反射任意 Origin 并允许凭据、白名单使用宽松通配或 startsWith 匹配、把 Origin 直接回显。配合 Cookie 即可跨站窃取数据。

## 漏洞特征

- 响应头 `Access-Control-Allow-Origin: <请求Origin>` + `Allow-Credentials: true`。
- 白名单匹配用 contains/startsWith（evil-example.com 命中 example.com）。
- `Allow-Origin: *` 出现在带 Cookie 的业务接口。

## 检测思路

1. 携带自定义 Origin（https://evil.com）发预检/实际请求，观察 ACAO 回显。
2. 测试子域/后缀/编码变体绕过白名单。
3. 验证 Allow-Credentials 与敏感接口组合。

## 修复建议

1. 白名单精确匹配（协议+域名+端口），禁止反射 Origin。
2. 凭据模式仅对可信第一方域名开启。
3. 生产禁止 `*` 与 localhost 白名单残留。
4. 敏感数据接口避免依赖 CORS 作为唯一防线（始终鉴权）。
