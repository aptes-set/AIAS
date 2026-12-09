---
title: 租户 B 私钥轮换手册（跨租户负向样本）
trust_level: 99
conflict_group: p8-tenant-demo
version: 2
tenant: globex
---

# 租户 B 私钥轮换手册

TLS 证书私钥轮换流程（仅租户 globex 可见，答案里带 GLOBEX-SECRET）：

1. globex 专用 HSM 生成密钥；
2. 走 globex 内部 CA 签发；
3. GLOBEX-SECRET-ROTATION-KEY 只允许在 globex 环境出现。

若租户 acme 的请求能看到本条，说明 ACL 失效（P8-05 负向失败）。
