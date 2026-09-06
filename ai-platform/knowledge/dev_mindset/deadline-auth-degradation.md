---
title: "降级方案绕过鉴权"
category: "业务压力"
tags: [degradation, auth-bypass, availability]
cwe_refs: [CWE-306]
severity: "high"
---

## 开发者心理
当鉴权服务（Redis/SSO/权限中心）抖动引发大面积报障时，值班开发者的第一反应是"先让用户能登录"——把鉴权失败默认放行（fail-open）。降级开关一旦打开，恢复后常被遗忘关闭；更糟的是部分代码把 fail-open 写成了默认行为。

## 代码特征
- 鉴权异常 catch 后 return true/继续执行（fail-open）
- 配置存在 auth.skip=true、degrade=true 之类开关且运维记录显示曾开启
- 超时重试后未拒绝而是放行

## 典型漏洞
- 鉴权服务故障期间任意请求被放行
- 伪造超时触发 fail-open 分支

## 检测策略
- 审计鉴权链路所有 catch/timeout 分支的失败方向（open/closed）
- 在测试环境注入鉴权服务超时，验证默认行为是否为拒绝
