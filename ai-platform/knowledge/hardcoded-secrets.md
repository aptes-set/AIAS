---
title: 前端硬编码密钥与敏感信息泄露
category: information-leakage
tags: [hardcoded-secrets, api-key, sensitive-data]
cve_id:
updated: 2026-09-02
---

# 硬编码密钥泄露原理

前端 JS 代码随浏览器分发给所有用户，任何写入源码、打包产物或本地存储的密钥都等同于公开。常见泄露物：云厂商 AccessKey、第三方服务 API Key、JWT 签名密钥、内部接口地址与测试账号密码。攻击者获取后可直接冒用身份调用付费服务或横向渗透内网。

## 漏洞代码特征

- 源码中出现 `apiKey: 'AKIA...'`、`secret = 'sk-...'`、`password: 'xxx'` 等字面量。
- 打包配置（`.env.production` 中的 `VITE_` 前缀变量）将密钥内联进 bundle。
- localStorage / sessionStorage 存放 token 之外的高权限凭据。
- 注释、sourcemap 中残留内部域名、真实用户数据。

## 检测思路

1. 对 JS 分析证据按正则匹配密钥模式：`AKIA[0-9A-Z]{16}`、`sk-[A-Za-z0-9]{20,}`、`-----BEGIN (RSA )?PRIVATE KEY-----`。
2. 关注 `Authorization`、`Bearer`、`api_key`、`secret` 等上下文关键词的赋值语句。
3. 结合调用链判断密钥用途与影响面（支付网关、对象存储、短信服务等）。

## 修复建议

1. 密钥只保存在服务端环境变量或密钥管理服务，前端通过自有后端代理访问第三方。
2. 立即轮换已泄露密钥，缩短密钥有效期并绑定来源 IP / 域名白名单。
3. 构建产物关闭 sourcemap 上传公网；CI 增加密钥扫描门禁（如 gitleaks）。
4. 为前端可用的公开凭据启用域名 Referer/Origin 校验与用量限额。
