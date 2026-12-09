---
title: 租户 A 私钥轮换手册
trust_level: 70
conflict_group: p8-tenant-demo
version: 1
tenant: acme
acl_roles: [acme-analyst]
---

# 租户 A 私钥轮换手册

TLS 证书私钥轮换流程（仅租户 acme 的分析师可见）：

1. 在 acme 的 KMS 里新建 2048 位密钥；
2. 生成 CSR 并走 acme 内部 CA 签发；
3. 灰度替换后校验证书链，观察 24 小时再吊销旧证书。
