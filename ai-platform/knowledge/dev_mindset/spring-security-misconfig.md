---
title: "Spring Security 配置错误"
category: "框架误用"
tags: [spring-security, config, auth-bypass]
cwe_refs: [CWE-306, CWE-16]
severity: "high"
---

## 开发者心理
安全框架的"繁琐"促使开发者复制网上配置片段以求快速跑通。permitAll、csrf().disable()、放行 /** 通配符从调试配置演变为生产配置。开发者对过滤器链的顺序与匹配规则理解不足，一条 antMatchers 顺序错误就能让后面的保护全部失效。

## 代码特征
- SecurityConfig 中 antMatchers("/**").permitAll() 或过宽的放行段
- csrf().disable() 且无替代防护（存在跨站写操作面）
- 自定义 Filter 未注册进过滤器链或顺序错误
- @PreAuthorize 未开启 method security（注解形同虚设）

## 典型漏洞
- 关键接口匿名可访问
- 注解式权限不生效导致垂直越权

## 检测策略
- 匿名会话遍历全部路由统计 200 响应
- 核对放行清单逐条确认业务必要性；验证注解鉴权是否真的生效
