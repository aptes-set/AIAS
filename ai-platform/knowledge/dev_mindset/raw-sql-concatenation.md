---
title: "ORM 原生查询字符串拼接"
category: "框架误用"
tags: [sql-injection, orm, raw-query]
cwe_refs: [CWE-89]
severity: "critical"
---

## 开发者心理
当 ORM 查询构造器表达不了复杂 SQL 时，开发者退回手写 SQL。因为"已经在用 ORM"的安全感，拼接变量时完全放松警惕——orderBy、动态表名、IN 列表是最常见的拼接点，参数化被理所当然地忽略。

## 代码特征
- @Query(nativeQuery=true)/$[原生接口]/QueryWrapper.last() 中出现字符串拼接变量
- 排序字段、表名、列名直接取自请求参数
- 日志中出现完整 SQL 且参数以字符串形式内联

## 典型漏洞
- SQL 注入（尤其 order by/like/in 场景）

## 检测策略
- 静态检索原生查询调用点，追踪每个拼接变量的来源是否可由请求控制
- 对排序/筛选参数发送注入 payload 观察报错与行为差异
