---
title: "全局状态滥用"
category: "屎山代码"
tags: [global-state, concurrency, shared-state]
cwe_refs: [CWE-710]
severity: "medium"
---

## 开发者心理
静态变量/单例 Map 是最省事的跨模块通信方式：不用改方法签名、不用传上下文。开发者忽视了一个事实——Web 服务是多线程/多请求并发的，全局状态会把 A 请求的数据泄漏给 B 请求，或被并发写入撕出竞态。

## 代码特征
- static 可变集合/字段在请求处理路径中被读写
- 单例 Service 持有可变成员变量保存"当前用户"等请求态
- ThreadLocal 未在请求结束时清理（线程池复用线程）

## 典型漏洞
- 并发请求串号：A 用户读到 B 用户的上下文（水平越权的隐形来源）
- ThreadLocal 残留导致权限判断用了上一次请求的身份

## 检测策略
- 并发压测同一接口（不同身份），检查响应是否出现串号
- 静态搜索请求路径上的 static 可变状态与 ThreadLocal 生命周期
