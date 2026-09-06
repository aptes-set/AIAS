---
title: NoSQL 注入
category: web-security
tags: [nosql-injection, mongodb]
cve_id:
updated: 2026-09-06
---

# NoSQL 注入原理

MongoDB 等文档数据库接受结构化查询对象时，攻击者提交 `{"username": {"$ne": ""}, "password": {"$ne": ""}}` 等操作符对象绕过认证或注入查询（CWE-943）。JSON API 与宽松的 body 解析（qs 库）是主要入口。

## 漏洞代码特征

- Node `collection.find({user: req.body.user})` 未校验类型。
- body 解析器开启扩展语法（qs extended）允许嵌套操作符。
- 拼接字符串查询（$where 内执行 JS）。

## 检测思路

1. 登录参数提交 `[$ne]`、`[$regex]` 操作符对象验证绕过。
2. `$where` 注入 JS Payload 验证代码执行。

## 修复建议

1. 输入类型白名单：用户名/密码强制 string 类型，拒绝对象。
2. body 解析关闭 extended 嵌套操作符或过滤 `$` 前缀键。
3. 禁用 `$where`/`mapReduce` 等可执行 JS 的能力。
4. ORM/ODM 参数化查询，最小权限数据库账号。
