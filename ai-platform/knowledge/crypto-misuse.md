---
title: 加密误用总览（OWASP A02 加密失败）
category: web-security
tags: [crypto-failure, owasp-a02, encryption]
cve_id:
updated: 2026-09-06
---

# 加密失败与误用原理

加密失败（OWASP A02）指系统应使用加密保护的数据未加密、或加密实现存在缺陷：弱算法、硬编码密钥、固定 IV、缺少完整性校验、随机数不安全等。前端 JS 中的加密尤其危险——密钥随代码分发，"前端加密"只能防嗅探，不能防逆向。

## 漏洞代码特征

- 使用 ECB 模式、DES/3DES/RC4、MD5/SHA1 做加密或签名。
- 密钥/IV/盐值以字符串字面量硬编码于源码或配置。
- `Math.random()`/时间戳生成密钥、nonce、token。
- 敏感数据（密码、身份证、银行卡）明文存储或明文日志输出。

## 检测思路

1. JS 分析证据中定位 CryptoJS/WebCrypto/JSEncrypt 调用并提取参数。
2. 核查密钥来源（字面量 vs 服务端下发）与 IV/盐值确定性。
3. 服务端核查传输层（TLS 配置）与存储层加密策略。

## 修复建议

1. 传输强制 TLS 1.2+，敏感字段额外做应用层加密。
2. 统一采用 AES-256-GCM 等认证加密，IV/Nonce 一次一密随机生成。
3. 密钥仅存服务端 KMS/环境变量，前端通过自有后端代理完成加解密。
4. CI 引入硬编码密钥扫描（gitleaks 等）与加密 API 使用规范检查。
