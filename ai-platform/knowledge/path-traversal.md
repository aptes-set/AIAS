---
title: 路径穿越与任意文件读取原理与修复
category: web-security
tags: [path-traversal, lfi, cwe-22]
cve_id:
updated: 2026-09-06
---

# 路径穿越漏洞原理

路径穿越（CWE-22）指程序将用户输入拼入文件路径且未归一化校验，攻击者用 `../`、`..%2f`、绝对路径等读取/写入任意文件。典型后果：读取配置与密钥文件（`/etc/passwd`、`.env`）、覆盖 WebShell、结合上传getshell。

## 漏洞代码特征

- `fs.readFile(baseDir + req.params.name)`、`sendFile('/data/' + filename)` 拼接路径。
- 下载/预览接口以文件名参数定位文件：`download?file=report.pdf`。
- 仅在前端限制可选文件，服务端未校验最终路径。

## 检测思路

1. 从 JS 分析证据中定位下载/预览/导入类接口与文件路径参数。
2. 服务端侧检查是否使用 `path.resolve` 后校验前缀（baseDir containment）。
3. 动态验证：Payload `../../../etc/passwd`、URL 编码 `..%252f` 双重编码绕过。

## 修复建议

1. 以 `path.resolve(baseDir, userInput)` 后校验 `startsWith(baseDir + sep)`，拒绝越界路径。
2. 文件名白名单或使用数据库 ID 映射真实路径，不直接信任客户端文件名。
3. 归一化后再校验（防双重编码），上传文件重命名随机化存储。
4. 运行账号对敏感目录最小权限，敏感配置不落在应用可读路径。
