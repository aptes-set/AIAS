---
title: 命令执行漏洞原理与修复
category: web-security
tags: [rce, command-injection, cwe-78]
cve_id:
updated: 2026-09-06
---

# 命令执行漏洞原理

命令执行（RCE，CWE-78）指应用程序将用户可控输入拼入操作系统命令并由 shell 解释执行，攻击者通过注入分隔符（`;`、`|`、`&&`、反引号、`$()`）附加任意命令，获取服务器控制权。Node 服务的 `child_process.exec`、Python `os.system`、Java `Runtime.exec` 均为高危汇点。

## 漏洞代码特征

- JS 中 `exec("ping " + host)`、`exec(\`nslookup ${domain}\`)` 使用 exec 而非 execFile。
- 用户输入未经白名单校验直接进入命令字符串拼接或模板字符串。
- 反序列化、模板引擎（SSTI）、表达式求值（eval/Function 构造器）间接导致代码执行。

## 检测思路

1. 从 JS 分析证据中定位 `child_process`、`exec`、`spawn`、`eval` 等调用并回溯参数来源。
2. 判断参数是否包含用户输入（req.query/body/params、URL 片段）。
3. 动态验证：注入 `;id`、`| whoami` 等 Payload 观察响应差异或时间延迟。

## 修复建议

1. 避免调用 shell：使用 `execFile`/`spawn` 数组参数形式，禁止字符串拼接命令。
2. 用户输入做严格白名单校验（如域名正则、ID 枚举），拒绝一切元字符。
3. 以最小权限运行应用进程，容器场景禁用 NET_RAW/ privileged。
4. 对必用的系统命令封装为固定模板，仅允许参数化替换且逐项校验。
