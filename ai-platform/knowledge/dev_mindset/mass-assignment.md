---
title: "盲目绑定请求体（批量赋值）"
category: "工程妥协"
tags: [mass-assignment, orm, privilege-escalation]
cwe_refs: [CWE-915]
severity: "high"
---

## 开发者心理
ORM 的自动绑定让"一个实体类接所有字段"成为惯性：开发者把请求体直接反序列化为含 role、status、balance、userId 等敏感字段的完整实体后直接保存。省去逐字段映射的便利，使客户端得以篡改本不应由它控制的属性。

## 代码特征
- Controller 直接以实体类接收 @RequestBody 并 updateById/save
- 实体中包含 role/balance/status/creatorId 等敏感字段且未标注只读/忽略绑定
- 前端表单与实体字段一一对应（说明绑定面完全敞开）

## 典型漏洞
- 普通用户提交 role=admin 实现垂直越权
- 篡改 userId/balance 字段导致数据错乱与资金风险

## 检测策略
- 在写接口请求体中追加敏感字段（role/isAdmin/userId），观察是否被采信
- 静态检查实体直接入参 + 直接落库的链路是否有字段白名单
