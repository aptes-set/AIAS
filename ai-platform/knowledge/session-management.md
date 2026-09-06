---
title: 会话管理缺陷原理与修复
category: business-logic
tags: [session, cookie, auth]
cve_id:
updated: 2026-09-06
---

# 会话管理缺陷原理

会话管理缺陷指 Session/Token 的生成、传输、过期、注销环节失控：可预测的 SessionID、注销后未失效、过长有效期、无设备绑定、并发登录不互踢等，导致会话固定、会话劫持与凭证滞留风险。

## 漏洞特征

- SessionID 为自增或时间戳可预测。
- 登出仅清前端缓存，服务端 token 仍有效。
- 刷新 token 无轮换，长期有效且无法撤销。
- 修改密码后旧会话仍存活。

## 检测思路

1. 对比多次登录的 SessionID 熵值与可预测性。
2. 登出后用旧 token 调用业务接口验证是否仍有效。
3. 修改密码后检查旧 token 是否被强制下线。

## 修复建议

1. 会话标识使用密码学安全随机数，登录后重置（防固定）。
2. 服务端会话状态管理：注销/改密/降权时撤销全部相关 token（撤销版本号机制）。
3. Access Token 短有效期 + Refresh Token 轮换，Refresh 一次一用。
4. Cookie 属性：HttpOnly、Secure、SameSite；敏感操作绑定设备指纹。
