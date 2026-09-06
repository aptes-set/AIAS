---
title: 供应链安全（依赖与构建）
category: web-security
tags: [supply-chain, npm, dependency]
cve_id:
updated: 2026-09-06
---

# 供应链攻击原理

供应链攻击通过污染开发依赖链路实施：恶意 npm 包（typosquatting）、被入侵的维护者投毒（如 event-stream 事件）、构建脚本 postinstall 执行恶意代码、镜像源劫持。前端构建产物分发至全部用户，影响被放大。

## 漏洞特征

- package.json 引入拼写相近的小众包、未锁定版本的通配依赖。
- 安装脚本（preinstall/postinstall）执行网络下载或代码生成。
- CDN 引用第三方 JS 未加 SRI（Subresource Integrity）。

## 检测思路

1. 审计依赖树：`npm ls`/`mvn dependency:tree` 比对已知恶意包数据库。
2. 核查 lockfile 与 package.json 的一致性，识别未锁定版本。
3. 检查 CI 中是否有动态安装依赖的行为。

## 修复建议

1. 锁定版本（lockfile 提交），使用私有镜像源与依赖白名单。
2. 引入 SCA 与签名校验；关键依赖锁定哈希（integrity）。
3. CDN 引用加 SRI 与 CSP 兜底；限制安装脚本的执行（`--ignore-scripts`）。
4. 构建环境最小权限，凭据与构建机隔离。
