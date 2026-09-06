---
title: 点击劫持（Clickjacking）
category: web-security
tags: [clickjacking, ui-redress]
cve_id:
updated: 2026-09-06
---

# 点击劫持原理

攻击者将目标页面以透明 iframe 叠加在诱导页上，诱使用户"点错"按钮执行敏感操作（关注、转账、授权，CWE-1021）。页面未禁止被 iframe 嵌套时即可利用。

## 漏洞特征

- 响应缺少 X-Frame-Options 与 CSP frame-ancestors。
- 敏感操作为单击即生效（无确认步骤）。

## 检测思路

1. 构造 iframe 加载目标页面，检查是否可正常渲染。
2. 测试多种嵌套层级与透明度叠层 PoC。

## 修复建议

1. 响应头 `X-Frame-Options: DENY` 或 CSP `frame-ancestors 'none'`（后者更灵活）。
2. 敏感操作增加二次确认弹窗（操作语义在确认层）。
3. 关键页面 JS 检测顶层窗口自引用（self !== top 时告警/阻断）作为兜底。
