---
title: 安全配置错误（OWASP A05）
category: web-security
tags: [misconfiguration, owasp-a05, hardening]
cve_id:
updated: 2026-09-06
---

# 安全配置错误原理

安全配置错误（OWASP A05）指默认配置、临时配置未回收、组件带示例密钥上线、不必要功能未关闭等。云环境中最常见：对象存储公开读、管理端口暴露、调试模式开启、默认凭据未改。

## 漏洞代码特征

- Spring Boot `devtools`、Django DEBUG、Swagger/Knife4j 暴露在生产。
- 数据库/Redis/MQ 使用默认口令或空口令。
- 云存储 Bucket 公开可读、容器以 root 运行。
- 错误页输出堆栈、版本号、SQL 语句。

## 检测思路

1. 指纹识别框架与中间件，核对默认路径（/actuator、/druid、/swagger-ui）是否可匿名访问。
2. 核查响应头泄露的技术栈版本信息。
3. 探测常见备份文件（.git、.svn、.env、*.bak、*.sql）。

## 修复建议

1. 建立生产环境加固基线：关闭调试与管理端点，或限内网访问。
2. 全部组件修改默认凭据并纳入密钥管理。
3. 最小化暴露面：移除示例应用、文档、备份文件。
4. 定期执行配置核查扫描（CIS Benchmark）并接入 CI 门禁。
