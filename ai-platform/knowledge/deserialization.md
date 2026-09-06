---
title: 反序列化漏洞原理与修复
category: web-security
tags: [deserialization, rce, owasp-a08]
cve_id:
updated: 2026-09-06
---

# 反序列化漏洞原理

反序列化漏洞（OWASP A08 相关，CWE-502）指应用对不可信数据进行反序列化时，恶意构造的对象图在还原过程中执行代码（Pop 链/Gadget Chain）。Java（ObjectInputStream）、Python（pickle）、PHP（unserialize）、.NET（BinaryFormatter）均受影响；Fastjson/Jackson 的多态反序列化也可被利用。

## 漏洞代码特征

- 接收 Base64/二进制序列化对象作为参数（Cookie、参数、消息队列载荷）。
- 反序列化库开启多态类型自动推断（Fastjson AutoType、Jackson enableDefaultTyping）。
- classpath 中存在已知 Gadget 链（Commons-Collections、AspectJ 等）。

## 检测思路

1. 识别反序列化入口（魔术字节 aced0005、Base64 对象流）。
2. SCA 检测 Gadget 依赖组合。
3. 使用 ysoserial 等 Payload 在授权测试中验证 RCE。

## 修复建议

1. 禁止反序列化不可信数据；改用 JSON 等纯数据格式并显式绑定类型。
2. 关闭多态类型自动推断，使用白名单反序列化过滤器（JEP 290/ObjectInputFilter）。
3. 移除 classpath 中的危险 Gadget 依赖。
4. 消息队列/缓存中的对象载荷增加签名校验。
