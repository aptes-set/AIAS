# 知识库文档规范

本目录存放 Sentinel-X AI 中台知识库的 Markdown 文档，由
`scripts/import_knowledge.py` 导入 Qdrant（或本地索引），供混合检索与 RAG 问答使用。

## 文档格式

Markdown + YAML front matter（必须放在文件首部，`---` 包围）：

```markdown
---
title: 文档标题（必填）
category: 分类，如 web-security / business-logic / information-leakage
tags: [标签1, 标签2]
cve_id: CVE 编号，可留空
updated: 2026-09-01
---

# 正文标题

正文内容，建议使用 `##` 二级标题组织段落，分块器会优先按二级标题切分。
```

## 编写建议

1. 单篇 500~2000 字为宜；超长段落会自动按空行切分为 600 字窗口（80 字重叠）。
2. 每个二级标题聚焦一个主题（原理 / 代码特征 / 修复建议），提高检索单元语义纯度。
3. 覆盖业务逻辑漏洞时，务必包含"漏洞代码特征"与"修复建议"两节，供 analyze-js 的兜底规则与 RAG 回答引用。
4. `tags` 使用小写英文短横线命名，检索时与查询词共同参与 BM25 打分。

## 新增文档后

```bash
python scripts/import_knowledge.py --show-sample
```

导入完成后重启 AI 服务，或直接调用 `/api/v1/search` 验证新文档可被检索。
