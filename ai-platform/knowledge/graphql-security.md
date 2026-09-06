---
title: GraphQL 安全缺陷
category: web-security
tags: [graphql, introspection, batching]
cve_id:
updated: 2026-09-06
---

# GraphQL 安全缺陷

GraphQL 单端点模型引入特有风险：内省（Introspection）暴露全量 Schema、查询嵌套过深造成 DoS、批量查询放大（N+1 越权枚举）、字段级鉴权缺失导致 BOLA。

## 漏洞特征

- 生产环境开放 introspection 与 GraphiQL 调试界面。
- 无查询深度/复杂度限制（递归查询打挂服务）。
- Resolver 逐字段鉴权缺失，ID 可枚举。

## 检测思路

1. 发送 introspection 查询获取 Schema，枚举敏感字段。
2. 构造深度嵌套查询验证资源限制。
3. 变更对象 ID 观察是否越权读取（对象级授权）。

## 修复建议

1. 生产关闭 introspection 与调试界面。
2. 启用查询深度限制、复杂度分析与超时。
3. Resolver 层执行对象级授权（每个数据获取点校验归属）。
4. 分页与批量参数上限控制，禁用别名批量枚举滥用。
