---
title: 脆弱与过时组件（OWASP A06）
category: web-security
tags: [vulnerable-components, owasp-a06, dependency]
cve_id:
updated: 2026-09-06
---

# 脆弱与过时组件原理

使用含已知漏洞（CVE）的组件、框架、中间件是 Web 攻击的最短路径：Shiro 反序列化、Log4j2 JNDI 注入、Fastjson AutoType、Spring 路由绕过均有成熟利用工具。前端 npm 依赖同样可能携带恶意代码。

## 漏洞代码特征

- 响应头/页面指纹暴露组件与版本（X-Powered-By、Server、Generator）。
- package.json/pom.xml 中锁定的依赖版本命中已知 CVE。
- 使用已停止维护的库（无安全补丁）。

## 检测思路

1. 指纹识别 + 版本比对（NVD/OSV 数据库）。
2. SCA 工具扫描依赖树（OWASP Dependency-Check、npm audit、mvn dependency:analyze）。
3. 关注直接依赖与传递依赖两个层面。

## 修复建议

1. 建立 SBOM（软件物料清单），持续监控新披露 CVE。
2. 升级到无漏洞版本；无法升级时实施缓解（WAF 规则、关闭触发路径）。
3. 移除未使用的依赖与功能，减少攻击面。
4. CI 门禁：新依赖引入需通过漏洞扫描。
