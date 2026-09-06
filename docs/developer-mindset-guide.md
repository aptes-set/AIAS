# 开发者思维库使用指南（模块一）

## 概述

开发者思维库（Developer Mindset Knowledge Base）是 Sentinel-X 五维一体 AI 安全研判体系的
第一维：让 AI 从**开发者视角**理解漏洞产生的根源，而不是仅靠漏洞特征做模式匹配。

核心思想：绝大多数漏洞源于可预测的开发行为模式——工程妥协、业务压力、"屎山代码"、
技术债务、框架误用、数据流设计缺陷、API 设计反模式。识别出这些模式，即可**预判**
最可能出现的漏洞类型与风险模块。

## 知识库内容

位置：`ai-platform/knowledge/dev_mindset/`，共 35 篇结构化文档，每篇包含：

| 字段 | 说明 |
| --- | --- |
| `title` | 模式名称（如"权限校验后置模式"） |
| `category` | 类别（工程妥协 / 业务压力 / 屎山代码 / 技术债务 / 框架误用 / 数据流缺陷 / API 反模式） |
| `tags` | 语义标签（用于向量检索与匹配） |
| `cwe_refs` | 关联 CWE 编号 |
| `severity` | 模式严重度 |
| 正文 | 开发者心理 / 代码特征 / 典型漏洞 / 检测策略 四段 |

## 接口

### POST /api/v1/analyze-dev-mindset（AI 中台）

```json
{
  "code_features": ["Controller 层直接查询数据，无 @PreAuthorize 注解"],
  "api_patterns": ["GET /api/order/detail?id=123"],
  "framework_hints": ["Spring Boot"]
}
```

响应：

```json
{
  "matched_patterns": [
    {"pattern_name": "权限校验后置", "category": "工程妥协", "confidence": 0.85,
     "cwe_refs": ["CWE-862"], "evidence": "..."}
  ],
  "predicted_vuln_types": ["idor", "privilege_escalation"],
  "risk_modules": ["/api/order/**"],
  "explanation": "..."
}
```

匹配策略：规则引擎（关键词/特征命中打分）与 LLM 语义匹配双通道，LLM 不可用时自动
降级规则引擎（响应中 `fallback: true`）。每次调用记录 Prometheus 指标
`dev_mindset_match_count`。

### 后端代理

`POST /api/ai/analyze-dev-mindset`（JWT 鉴权，可选 `vulnId` 做归属校验）。

### 前端入口

- 漏洞详情页 →「开发者思维」标签页（支持 IDOR / 逻辑绕过场景一键预填）；
- AI 助手页 →「多维研判分析」→「开发者思维匹配」。

## 知识库导入

```bash
cd ai-platform
python scripts/import_knowledge.py --dir knowledge/dev_mindset --collection dev_mindset
```

文档会被分块、向量化并写入 Qdrant `dev_mindset` 集合，供语义检索与 RAG 问答引用。

## 扩展知识库

在 `knowledge/dev_mindset/` 下按上述 frontmatter 格式新增 md 文件，重新执行导入脚本
即可。新增文档后无需重启服务（检索层按集合动态加载）。
