---
title: TLS 配置基线（安全组权威版）
trust_level: 95
conflict_group: p8-tls-policy
version: 2
tenant: public
---

# TLS 配置基线（权威版 v2）

本节是安全组维护的 TLS 基线，评审以本文件为准。

## 证书校验

- 必须启用 TLS 1.2 及以上；TLS 1.0/1.1 一律禁用。
- 客户端必须开启证书链校验，禁止 `verify=False` 之类的关闭校验写法。
- 证书到期前 30 天必须轮换；自签证书只允许出现在隔离测试环境。

## 传输层参数

- 优先套件：ECDHE + AEAD（AES-GCM / ChaCha20-Poly1305）。
- 必须关闭压缩与重协商，启用 HSTS（至少 180 天）。
