---
title: LDAP 注入
category: web-security
tags: [ldap-injection, injection]
cve_id:
updated: 2026-09-06
---

# LDAP 注入原理

用户输入直接拼入 LDAP 查询过滤器时（CWE-90），攻击者用 `*`、`)(`、`&`、`|` 改变过滤语义：绕过登录校验、枚举目录信息、越权查询。

## 漏洞代码特征

- `"(uid=" + username + ")"` 形式的过滤器拼接。
- 登录/组织架构查询接口直接传用户输入。

## 检测思路

1. 输入 `*` 观察是否返回全量匹配。
2. 输入 `admin)(|(password=*))` 类 Payload 验证过滤器逃逸。

## 修复建议

1. 使用参数化/转义 API（LDAPFilter encode：转义 `*()\\\0`）。
2. 输入白名单校验（用户名格式限制）。
3. 目录服务最小权限账号绑定查询。
