---
title: 批量赋值（Mass Assignment）漏洞
category: business-logic
tags: [mass-assignment, parameter-binding]
cve_id:
updated: 2026-09-06
---

# 批量赋值原理

批量赋值（CWE-915）指框架将请求参数自动绑定到对象字段，攻击者额外提交 `role`、`isAdmin`、`status`、`price` 等敏感字段直接覆盖服务端默认值，实现提权或篡改业务数据。

## 漏洞代码特征

- `BeanUtils.copyProperties(request, entity)`、Spring `@ModelAttribute`、Django `ModelForm` 全字段绑定。
- DTO 与实体共用，缺少字段白名单。
- 更新接口直接 `save(requestBody)`。

## 检测思路

1. 对比实体字段与接口文档参数，枚举"多余字段"并逐一附加到请求重放。
2. 注册/资料更新接口附加 `{"role":"admin","status":1}` 观察生效情况。
3. JS 分析证据中可发现前端未使用但后端支持的字段结构。

## 修复建议

1. 使用专用 DTO 接收参数，字段白名单显式声明。
2. 实体增加 `@JsonIgnore`/不可绑定标记保护敏感字段。
3. 服务端以会话身份推导归属与角色字段，拒绝客户端提交。
4. 对关键接口增加回归测试：提交多余字段断言被忽略。
