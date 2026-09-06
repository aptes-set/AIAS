# 人工研判信号化使用指南（模块二）

## 概述

人工研判信号化（Human Expert Signal Extraction）把安全研究员的人工研判过程转化为
**AI 可学习的结构化信号**，作为规则引擎的保底机制与训练数据源：每一条人工研判
（尤其是误报纠正）都会沉淀为可复用的知识。

## 数据模型

一条研判记录的核心结构（`expert_analysis` 表，JSON 文本列）：

```json
{
  "vuln_type": "idor",
  "target_url": "脱敏后的目标路径",
  "attack_chain": [
    {"step": 1, "action": "登录普通用户 A", "result": "获取 session"},
    {"step": 2, "action": "替换 id=123 为 id=124", "result": "返回 B 的订单，越权确认"}
  ],
  "key_params": [{"name": "order_id", "type": "resource_id", "risk": "idor"}],
  "key_evidence": [{"type": "response_diff", "description": "响应包含其他用户手机号"}],
  "conclusion": "confirmed | suspected | false_positive",
  "expert_notes": "人工补充说明"
}
```

## 后端接口（Spring Boot，JWT 鉴权 + 归属校验 + 限流）

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/api/expert-analysis` | 保存研判记录（校验 vuln_type / attack_chain 非空 / conclusion 枚举） |
| GET | `/api/expert-analysis` | 分页查询，支持 `vulnType` / `conclusion` / `beginTime` / `endTime` / `vulnId`；普通用户仅见自己的 |
| GET | `/api/expert-analysis/{id}` | 详情（归属校验） |
| PUT | `/api/expert-analysis/{id}` | 修改（仅创建者，修改后重新生成训练信号） |
| DELETE | `/api/expert-analysis/{id}` | 删除（创建者或管理员；管理员判定 = `system:user:manage` 权限码） |

性能与安全：分页查询结果写入 Redis 缓存（60s TTL，写后失效）；限流复用
`AiRateLimitInterceptor`；每次保存/更新记录 Prometheus 指标 `expert_signal_count`。

## 信号转化

保存成功后，后端**异步**调用 AI 中台 `POST /api/v1/convert-expert-signal`，把研判记录
转化为训练信号并回写 `ai_signal` 列（fail-open，失败不影响保存）：

```json
{
  "signal_type": "idor_attack_pattern",
  "abstract_pattern": "用户 A 访问自己的资源接口，替换资源 ID 后获取到用户 B 的数据",
  "key_indicators": ["resource_id_in_url", "no_ownership_check", "response_contains_other_user_data"],
  "test_template": "登录低权限用户 → 访问资源接口 → 替换资源 ID → 观察响应是否包含他人数据",
  "knowledge_refs": ["CWE-639", "dev_mindset/权限校验后置"]
}
```

## 前端入口

漏洞详情页 →「人工研判」标签页：

- 研判记录列表（按漏洞过滤，支持编辑 / 删除）；
- 步骤化攻击链编辑、关键参数标记（资源 ID / 会话凭证 / 业务引用）、结论三态；
- 保存后提示"AI 训练信号正在后台生成"。

## 数据库

见 `migration/V4__expert_analysis_and_knowledge_contribution.sql`
（新环境由 `init.sql` 自动建表；存量环境手工执行 V4 脚本）。
