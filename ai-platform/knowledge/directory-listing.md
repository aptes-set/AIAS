---
title: 目录列举与索引泄露
category: information-leakage
tags: [directory-listing, index-of]
cve_id:
updated: 2026-09-06
---

# 目录列举原理

Nginx/Apache/IIS 开启 autoindex 或默认配置未禁列举时，访问目录返回文件清单，攻击者直接浏览备份、配置、数据文件，常与信息泄露组合成完整攻击链。

## 漏洞特征

- 目录响应包含 "Index of /" 标题的文件列表。
- /static/、/uploads/、/backup/ 等路径可直接浏览。

## 检测思路

1. 对常见目录路径探测是否存在 Index of 页面。
2. 对已发现的目录逐级下钻定位敏感文件。

## 修复建议

1. Web 服务器关闭 autoindex（autoindex off / Options -Indexes）。
2. 静态目录下发默认 index 页或返回 403。
3. 备份文件移出 Web 根目录并纳入扫描监控。
