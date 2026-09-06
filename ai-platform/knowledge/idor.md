---
title: IDOR 不安全的直接对象引用（越权访问）
category: business-logic
tags: [idor, broken-access-control, owasp-top10]
cve_id:
updated: 2026-09-02
---

# IDOR 漏洞原理

IDOR（Insecure Direct Object Reference）属于访问控制失效类漏洞：服务端仅依据客户端提交的对象标识（自增 ID、UUID、订单号）返回数据，未校验该对象是否属于当前登录用户，导致水平越权读取或修改他人资源。

## 漏洞代码特征

- 前端 JS 中直接携带可遍历的数字 ID 调用接口：`fetch('/api/orders/' + userId)`。
- 接口处理函数仅 `findById(request.params.id)` 后直接返回，缺少 `owner == currentUser` 判断。
- 批量接口接受 ID 数组且逐条返回详情，未过滤无权限条目。

## 检测思路

1. 从 JS 分析证据中定位含 `/api/`、`/v1/` 等路径拼接的代码片段。
2. 关注 `userId`、`orderId`、`assetId` 等标识符是否来自用户输入且未经过服务端归属校验。
3. 动态验证：使用 A 账号 Token 请求 B 账号资源 ID，比较响应差异。

## 修复建议

1. 服务端对每个对象访问强制执行归属/角色校验（deny by default）。
2. 优先使用不可枚举的随机资源标识（UUIDv4），但不可作为唯一防线。
3. 在统一网关或服务层封装"资源-用户"授权检查，避免散落在各接口。
4. 记录越权尝试日志并接入告警。
