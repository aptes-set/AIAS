---
title: XXE XML 外部实体注入
category: web-security
tags: [xxe, xml, ssrf]
cve_id:
updated: 2026-09-06
---

# XXE 原理

XML 外部实体注入（CWE-611）指解析器允许外部实体定义，攻击者通过 DOCTYPE 读取本地文件（file:///etc/passwd）、发起内网请求（http://，可升级为 SSRF）、或 Billion Laughs 实现拒绝服务。

## 漏洞代码特征

- XML 解析器默认配置未禁 DTD（DocumentBuilderFactory、SAXReader、lxml 默认历史版本）。
- 接口接受 XML 上传/导入（Excel XML、SOAP、SVG）。
- 解析结果直接回显（可回显读文件）或作为盲注（OOB 外带）。

## 检测思路

1. 注入 `<!DOCTYPE r [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>` 观察回显。
2. 使用 DNS/HTTP 外带（OOB）验证盲 XXE。
3. 提交 Billion Laughs 载荷验证实体扩展限制。

## 修复建议

1. 解析器禁用 DTD 与外部实体（factory.setFeature disallow-doctype-decl 等）。
2. 尽量改用 JSON 数据格式。
3. 升级解析库至修复版本；限制解析超时与实体扩展次数。
4. SVG/Office XML 等文件上传场景同样按 XXE 处理。
