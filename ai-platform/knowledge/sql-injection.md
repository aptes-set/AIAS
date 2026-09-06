---
title: SQL 注入漏洞原理与修复
category: web-security
tags: [sqli, owasp-top10, injection]
cve_id:
updated: 2026-09-01
---

# SQL 注入漏洞原理

SQL 注入（SQLi）是指应用程序将用户可控输入直接拼接到 SQL 语句中执行，攻击者通过构造特殊输入改变语句语义，实现数据窃取、篡改甚至命令执行。典型场景包括登录绕过（`' OR '1'='1`）、UNION 查询拖库、报错注入与时间盲注。

## 漏洞代码特征

以下模式高度提示存在 SQL 注入：

- 字符串拼接 SQL：`"SELECT * FROM users WHERE id = " + req.query.id`
- 格式化构造：`cursor.execute("SELECT ... WHERE name = '%s'" % name)`
- ORM 中使用原生片段拼接用户输入：`$where`、`rawQuery`、`knex.raw`。

## 修复建议

1. 全部外部输入使用参数绑定（Prepared Statement / ORM 参数化），禁止拼接、format 或 f-string 组装 SQL。
2. 使用白名单校验排序字段、表名等无法参数化的动态部分。
3. 数据库账号最小权限，禁止业务账号使用 root。
4. 对错误信息脱敏，避免报错注入泄露 SQL 结构。

## 业务逻辑关联

注入点若出现在订单查询、权限校验 SQL 中，往往直接导致越权读取他人数据，应结合业务逻辑漏洞（IDOR）一起评估。
