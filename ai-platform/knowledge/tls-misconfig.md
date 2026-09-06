---
title: TLS 配置缺陷
category: web-security
tags: [tls, https, transport]
cve_id:
updated: 2026-09-06
---

# TLS 配置缺陷原理

传输层配置不当使流量可被降级、解密或中间人劫持：启用 TLS 1.0/1.1、弱加密套件（CBC、RC4）、证书链不完整、私钥泄露、未强制 HTTPS（HTTP 可访问）。

## 漏洞特征

- 80 端口可直接访问且不跳转 HTTPS。
- 支持 TLS 1.0 与弱套件（SSLScan/SSLyze 可测）。
- 证书过期/域名不匹配/自签名用于生产。

## 检测思路

1. SSLyze/SSLScan 测协议与套件，检查 HSTS 头。
2. 核对证书有效期、SAN 域名、链完整性（Chain 验证）。
3. 访问 HTTP 版本验证是否 301 到 HTTPS。

## 修复建议

1. 仅启用 TLS 1.2/1.3 与 AEAD 套件（ECDHE+AESGCM/CHACHA20）。
2. 全站 301 强制 HTTPS + HSTS（max-age ≥ 15552000）。
3. 证书自动续期（ACME），私钥权限最小化并纳入监控。
4. 内部服务间调用同样启用 mTLS 或等价加密通道。
