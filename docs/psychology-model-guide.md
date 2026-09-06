# 心理学研判模型使用指南（模块四）

## 概述

心理学研判模型（Psychology-driven Code Analysis）基于成熟心理学理论，**先有理论、
再分析代码**（不反向推断），从代码风格推测开发者画像，进而预判可能的漏洞类型。

理论依据（`ai-platform/knowledge/psychology/`，5 篇映射文档）：

| 文档 | 理论 |
| --- | --- |
| `big_five_personality.md` | 大五人格与代码缺陷关联（尽责性低 → 校验后置） |
| `cognitive_style.md` | 场依存/场独立、冲动/反思型与代码表现 |
| `achievement_motivation.md` | 成就动机与安全行为 |
| `time_pressure_cognitive_load.md` | 时间压力与认知负荷对代码质量的影响 |
| `self_efficacy.md` | 自我效能感与测试行为 |

每篇包含：理论概述 / 可观测代码信号 / 信号 → 人格维度映射规则 /
人格维度 → 缺陷类型关联 / 置信度评估方法。

## 1. AI 代码检测

`POST /api/v1/detect-ai-code`（代理 `/api/ai/detect-ai-code`）：

```json
{"code_snippet": "..."}
```

```json
{
  "is_ai_generated": true,
  "confidence": 0.85,
  "evidence": [
    {"signal": "style_consistency", "score": 0.9},
    {"signal": "comment_templating", "score": 0.8},
    {"signal": "generic_variable_names", "score": 0.7}
  ]
}
```

五特征维度：风格一致性 / 注释模板化 / 变量名通用性 / 错误处理模式 / 结构规律性。
心理学分析前先剔除 AI 生成代码（AI 代码无法反映真人心理特征）。

## 2. 开发者心理学画像

`POST /api/v1/analyze-developer-psychology`（代理 `/api/ai/analyze-developer-psychology`）：

```json
{
  "code_snippets": ["片段1", "片段2"],
  "repo_metadata": {"commit_frequency": 12, "test_ratio": 0.05, "hotfix_ratio": 0.3}
}
```

响应（节选）：

```json
{
  "ai_code_ratio": 0.25,
  "developer_profile": {
    "big_five": {"conscientiousness": 0.35, "openness": 0.72, "...": 0.5},
    "cognitive_style": {"field_dependence": 0.6, "impulsivity": 0.45},
    "achievement_motivation": {"need_for_achievement": 0.65, "fear_of_failure": 0.3},
    "time_pressure_estimate": 0.55,
    "self_efficacy": 0.7
  },
  "profile_confidence": 0.68,
  "predicted_vuln_priorities": [
    {"type": "idor", "probability": 0.75, "reason": "低尽责性 + 高时间压力 → 权限校验后置"}
  ],
  "test_recommendations": ["优先测试订单/支付相关接口的资源归属校验"]
}
```

画像结果在后端代理层做**脱敏聚合**（不落原始代码），展示仅含维度概率与结论。

## 3. 与黑盒测试的集成（模块四 4.4）

扫描引擎 `core/ai_blackbox.py::prioritize_by_psychology`：

- 优先取扫描 options 里的 `psychology_profile`（上游已算好），
  否则用 options 的 `code_snippets` + `repo_metadata` 现算；
- 测试建议得分 = 建议置信度 × 0.6 + 画像缺陷概率 × 0.4，按得分重排执行顺序；
- 高概率缺陷类型（如 idor）的测试动作优先执行。

## 前端入口

- 漏洞详情页 →「心理学画像」标签页：粘贴代码片段（`-----` 分隔多片段）+ 仓库元数据
  → 画像可视化（大五人格 / 认知与动机 / 压力与效能进度条）+ 缺陷预判 + 测试建议；
  附带单片段 AI 生成检测卡片；
- AI 助手页 →「多维研判分析」→「开发者心理学画像」；
- 报告页 AI 归纳弹窗 →「五维研判增强」→ 心理学画像摘要。

## 测试

`ai-platform/tests/test_psychology.py`（11 例）覆盖 AI 代码检测、画像输出、
AI 代码剔除与置信度；`test_five_dim_integration.py` 覆盖画像 → 测试优先级联动。
