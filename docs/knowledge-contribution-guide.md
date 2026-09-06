# 自进化知识库使用指南（模块五）

## 概述

自进化知识库（Self-evolving Knowledge Base）持续收集所有用户的**有用/成功案例**，
自动脱敏后入库，让整个平台的 AI 研判能力随使用不断增长：

```
用户提交案例 → 本地强制脱敏 → 质量评分（自动）→ 落库待审核
            → 管理员审核 → 异步上传 AI 中台 → 转知识文档 → 入库 Qdrant
```

## 数据结构

`knowledge_contribution` 表核心字段：

```json
{
  "vuln_type": "idor",
  "target_type": "电商系统",
  "attack_chain": [{"step": 1, "action": "登录低权限用户", "result": "获取会话"}],
  "key_params": [{"name": "order_id", "type": "resource_id", "risk": "idor"}],
  "success_evidence": "替换 ID 后响应包含他人手机号（已脱敏）",
  "ai_analysis_result": "AI 判定 IDOR 置信度 0.85",
  "expert_confirmation": true
}
```

## 脱敏模块

后端 `utils/Anonymizer`（提交时强制，客户端无法绕过）+ AI 中台
`app/services/data_anonymizer.py`（入库前复检）：

- 移除真实 URL 域名 → 占位符（`https://target.example`）；
- 掩码用户名 / 手机号 / 邮箱 / 身份证 / IP / 地理位置；
- **保留**漏洞类型、参数名、攻击模式、响应差异模式（知识价值所在）；
- 后端二次复查正则（手机号/身份证/邮箱残留）直接拒绝提交。

## 后端接口

| 方法 | 路径 | 权限 | 说明 |
| --- | --- | --- | --- |
| POST | `/api/knowledge-contributions` | 登录用户 | 提交案例（自动脱敏 + 质量预检） |
| GET | `/api/knowledge-contributions` | 登录用户 | 查看我的贡献（分页） |
| GET | `/api/knowledge-contributions/pending` | 管理员 | 待审核列表（分页） |
| PUT | `/api/knowledge-contributions/{id}/approve` | 管理员 | 审核通过（触发异步入库） |
| PUT | `/api/knowledge-contributions/{id}/reject` | 管理员 | 拒绝（body 可带 `{"reason": "..."}`） |

质量评分过低的案例（攻击链与证据过于简单）会被拒绝并提示补充；
指标 `knowledge_contribution_count` 记录提交量。

## AI 中台接口

- `POST /api/v1/ingest-contribution`：接收脱敏案例 → 转知识文档（分块 + 向量化）
  → 写入 Qdrant（贡献案例与主知识库同集合检索，带 `contribution` 元数据标记）；
- `GET /api/v1/knowledge-stats`：知识库统计（文档数 / chunk 数 / 覆盖漏洞类型分布），
  展示知识库随贡献的增长。

审核通过后入库为 fail-open 异步：失败保留 `approved` + 未入库标记，
管理员可重新点击审核触发重试。

## 使用流程

1. 漏洞详情页完成人工研判（模块二）确认漏洞后，可将研判过程整理为贡献案例提交；
2. 管理员在待审核列表审核；通过后自动入库知识库；
3. 后续所有 RAG 问答（AI 助手）与漏洞 AI 解读即可检索到该案例。

## 数据库

见 `migration/V4__expert_analysis_and_knowledge_contribution.sql`
（新环境由 `init.sql` 自动建表）。
