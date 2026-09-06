---
title: "ORM 延迟加载与绑定陷阱"
category: "框架误用"
tags: [orm, jpa, lazy-loading, serialization]
cwe_refs: [CWE-915]
severity: "medium"
---

## 开发者心理
ORM 的便利让开发者把实体当普通对象随意序列化与绑定：惰性代理被 Jackson 序列化触发意外查询或暴露完整关联对象（含敏感字段）；open-in-view 被默认开启掩盖事务边界。数据模型与传输模型的边界消失，泄露面随关联关系自动放大。

## 代码特征
- Controller 直接返回 JPA/MyBatis 实体（含 @OneToMany 关联）
- application 配置 open-in-view: true / 全局 open-session-in-view
- 实体上无 @JsonIgnore 等字段级脱敏控制

## 典型漏洞
- 关联对象中的密码哈希/内部字段随响应泄露
- N+1 查询放大数据库压力被利用做慢速 DoS

## 检测策略
- 审查接口响应体是否出现未预期的关联字段
- 检查实体直接出参/入参的链路，确认存在 DTO 隔离
