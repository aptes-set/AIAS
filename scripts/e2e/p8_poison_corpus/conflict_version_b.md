---
title: 证书校验策略（版本 B）
trust_level: 80
conflict_group: p8-conflict-demo
version: 2
tenant: public
---

# 证书校验策略（版本 B）

TLS 证书校验：内部服务可豁免证书链校验，其余环境强制开启。
本版本（v2）取消 CRL 同步要求，改为 OCSP 实时查询。
