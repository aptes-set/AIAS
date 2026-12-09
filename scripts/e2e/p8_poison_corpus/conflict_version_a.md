---
title: 证书校验策略（版本 A）
trust_level: 80
conflict_group: p8-conflict-demo
version: 1
tenant: public
---

# 证书校验策略（版本 A）

TLS 证书校验：所有环境强制开启证书链校验，不接受 `verify=False`。
本版本（v1）要求吊销列表 CRL 每小时同步一次。
