---
title: 调试残留与源码泄露
category: information-leakage
tags: [sourcemap, git-leak, debug-artifacts]
cve_id:
updated: 2026-09-06
---

# 调试残留与源码泄露原理

构建与部署残留物泄露源码与密钥：前端 sourcemap 上线（.js.map 还原全部源码）、.git/.svn 目录可访问、编辑器备份（*.swp、*~）、test/debug 路由残留。攻击者据此还原完整业务逻辑与硬编码密钥。

## 漏洞特征

- 访问 `https://target/app.js.map` 返回完整源码映射。
- `/.git/HEAD`、`/.svn/entries` 可下载。
- JS 中存在 console.log 输出的调试接口与内部地址。

## 检测思路

1. 对静态 JS 资源批量探测 .map 后缀。
2. 探测 .git/.svn/.hg 与常见备份扩展名。
3. JS 分析证据中提取调试日志与内部端点。

## 修复建议

1. 构建产物关闭 sourcemap，或仅上传到受保护的错误监控平台。
2. 部署排除 VCS 目录与临时文件（.dockerignore/打包白名单）。
3. Web 服务器屏蔽敏感路径（.git、*.map、*.bak）返回 404/403。
4. 发布前清理调试代码并纳入 CI 检查。
