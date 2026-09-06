---
title: 隐藏 API 接口与未授权访问发现
category: business-logic
tags: [hidden-api, unauthorized-access, reconnaissance]
cve_id:
updated: 2026-09-03
---

# 隐藏 API 发现原理

大量业务系统的管理端点、内部调试接口只在前端路由或 JS 包中"隐藏"，并未做服务端鉴权。通过分析前端 JS 中的接口路径、参数结构与权限判断逻辑，可以在黑盒测试前快速建立接口清单，发现未授权访问（如 `/api/admin/users` 未校验角色、`/debug/env` 泄露环境变量）。

## 漏洞代码特征

- JS 中硬编码的接口路径：`axios.get('/api/internal/export')`、`fetch('/admin/list')`。
- 注释掉但保留完整参数结构的调试接口。
- 前端代码根据 `user.role === 'admin'` 控制菜单显隐，但接口侧无对应校验。

## 检测思路

1. 对 JS 分析证据提取 `/api/`、`/v1/`、`/admin` 等路径模式并去重。
2. 对提取到的路径逐一用低权限会话探测（GET/OPTIONS），记录 200/403 差异。
3. 结合 OAuth/JWT 中间件覆盖范围判断哪些路径游离在鉴权之外。

## 修复建议

1. 所有管理/内部接口纳入统一鉴权中间件，默认拒绝（deny by default）。
2. 移除生产包中的调试接口与死代码路径，CI 检查敏感路径字符串。
3. 网关层限制 `/admin`、`/internal` 前缀仅内网可达。
