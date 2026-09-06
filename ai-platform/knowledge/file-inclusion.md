---
title: 文件包含（LFI/RFI）漏洞
category: web-security
tags: [file-inclusion, lfi, rfi]
cve_id:
updated: 2026-09-06
---

# 文件包含原理

动态包含文件路径可被用户控制时（CWE-98），本地包含（LFI）读取任意文件或含日志/会话文件实现代码执行，远程包含（RFI，需 allow_url_include）直接加载远端恶意代码。PHP 场景最典型，Java/模板 include 类缺陷同理。

## 漏洞代码特征

- `include($_GET['page'])`、动态模板路径 `include("pages/".$page.".php")`。
- 截断与伪协议（php://filter/read=convert.base64-encode/resource=）可利用面。

## 检测思路

1. 参数注入 `../../../../etc/passwd` 与 `php://filter` 伪协议验证读取。
2. 日志包含/会话包含链路验证代码执行（授权测试）。

## 修复建议

1. 白名单映射页面标识到固定文件，禁止路径拼接。
2. realpath 归一化 + 基于 baseDir 的包含校验。
3. 关闭 allow_url_include/allow_url_fopen；生产不暴露动态 include 入口。
