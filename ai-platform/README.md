# Sentinel-X AI 中台（ai-platform）

Sentinel-X V3.0 AI 智能分析中台：基于 FastAPI 的独立 Python 服务，为平台提供
知识库混合检索、JS 证据业务逻辑漏洞分析、RAG 安全问答、漏洞解读与批量结果归纳能力。

## 功能与接口

| 路径 | 方法 | 说明 | 模块 |
| --- | --- | --- | --- |
| `/health` | GET | 健康检查（不依赖外部组件） | 一 |
| `/api/v1/search` | POST | 知识库混合检索（向量 + BM25 加权合并） | 二 |
| `/api/v1/analyze-js` | POST | JS 片段业务逻辑漏洞分析（LLM + 规则兜底 + Redis 缓存） | 三 |
| `/api/v1/analyze-crypto` | POST | JS 密码学审计：识别 CryptoJS/WebCrypto 调用、硬编码密钥/固定 IV（提取层脱敏） | 四 |
| `/api/v1/analyze-vuln` | POST | 漏洞深度分析：原理/风险等级/攻击路径/影响范围/分步修复/代码建议/CWE（类型+描述哈希缓存） | 五 |
| `/api/v1/chat` | POST | RAG 知识库问答（支持多轮历史，回答附引用来源） | 六/八 |
| `/api/v1/generate-rule` | POST | 检测规则草案生成（regex 类型自动编译校验） | 九 |
| `/api/v1/summarize-scan` | POST | 扫描任务归纳：每批 ≤20 条，输出风险分布/重点发现/建议（按 task_id 缓存） | 十 |
| `/api/v1/assess-authz` | POST | 越权研判：授权态 vs 匿名态响应对比（规则预判 + LLM 复核） | 十一 |
| `/api/v1/fuse-evidence` | POST | 多源证据融合：类型加权评分 + LLM 推理，输出综合置信度 | 十一 |
| `/api/v1/summarize-batch` | POST | 通用批量归纳（6000 字符/批防 Token 超限） | 七 |
| `/health` 之外的接口均为 POST；并发受 ANALYZE_CONCURRENCY / CHAT_CONCURRENCY 信号量保护 | | | 十二 |

## 五维一体 AI 安全研判体系（V3.1 新增）

| 路径 | 方法 | 说明 | 模块 |
| --- | --- | --- | --- |
| `/api/v1/analyze-dev-mindset` | POST | 开发者思维模式匹配：代码特征/API 模式/框架线索 → 匹配 `knowledge/dev_mindset/`（35 篇）→ 预判漏洞类型与风险模块 | 一 |
| `/api/v1/convert-expert-signal` | POST | 人工研判记录 → 结构化训练信号（signal_type/abstract_pattern/key_indicators/test_template） | 二 |
| `/api/v1/extract-keywords` | POST | 页面 HTML/JS/捕获请求 → 业务关键词语义标注（resource_id/session_credential/…） | 三 |
| `/api/v1/analyze-dataflow` | POST | 数据流图（节点/边/请求）+ 关键词 → 越权风险发现与测试建议 | 三 |
| `/api/v1/detect-ai-code` | POST | AI 生成代码检测（风格一致性/注释模板化/变量名通用性/错误处理/结构规律性五特征加权） | 四 |
| `/api/v1/analyze-developer-psychology` | POST | 开发者心理学画像（大五人格/认知风格/成就动机/时间压力/自我效能）→ 缺陷预判与测试建议；先剔除 AI 代码，结果脱敏聚合 | 四 |
| `/api/v1/ingest-contribution` | POST | 脱敏后的用户贡献案例 → 知识文档分块向量化 → 入库 Qdrant | 五 |
| `/api/v1/knowledge-stats` | GET | 知识库统计：文档数/chunk 数/覆盖漏洞类型分布 | 五 |

配套知识库：`knowledge/dev_mindset/`（35 篇开发者思维模式文档，含工程妥协/业务压力/
屎山代码/技术债务/框架误用/数据流缺陷/API 反模式七类）与 `knowledge/psychology/`
（5 篇心理学理论映射文档）。导入：`python scripts/import_knowledge.py`（支持
`dev_mindset` / `psychology` 独立集合）。

监控指标（`/metrics`）：`dev_mindset_match_count`、`expert_signal_count`、
`dataflow_capture_count`、`psychology_analysis_count`、`knowledge_contribution_count`、
`ai_code_detection_count`。

测试：`pytest`（117 例，含 `test_dev_mindset` / `test_expert_signal` / `test_dataflow` /
`test_psychology` / `test_contribution` / `test_five_dim_integration` 全链路集成）。

## 目录结构

```
ai-platform/
├── app/
│   ├── main.py            # FastAPI 入口（lifespan 预热等待 Qdrant）
│   ├── config.py          # 配置：全部经环境变量注入，无凭据字面量
│   ├── cache.py           # TTL 缓存：Redis 后端 + 进程内降级
│   ├── llm.py             # OpenAI 兼容客户端：超时/重试/JSON 容错解析
│   ├── rules.py           # 规则兜底引擎（LLM 不可用时降级判断）
│   ├── concurrency.py     # asyncio.Semaphore 并发限制（模块十二）
│   ├── routers/           # health / search / analyze / chat / batch / intel
│   ├── services/          # analyzer / crypto_audit / vuln_analysis / chat / batch / rule_gen / assessment
│   └── kb/                # loader（front matter 解析分块）/ embeddings / vector_store / retriever
├── knowledge/             # Markdown + YAML front matter 知识文档（主库 58 篇 + dev_mindset 35 篇 +
│   │                         psychology 5 篇，共 398 分块，规范见 knowledge/README.md）
├── scripts/
│   ├── import_knowledge.py  # 知识库导入（Qdrant 或本地索引 data/local_index.json）
│   └── perf_test.py         # 并发压测（100 并发验证，asyncio + httpx）
├── tests/                 # pytest：117 个用例（离线可重复，LLM/Redis 均可模拟）
├── requirements.txt       # 运行依赖
├── Dockerfile             # python:3.11-slim，非 root 运行，内置 /health 自检
└── .env.example           # 环境变量模板
```

## 降级设计（无外部依赖也可运行）

| 依赖 | 缺失/不可用时行为 |
| --- | --- |
| OPENAI_API_KEY | analyze-js / analyze-crypto / chat / analyze-vuln / generate-rule / summarize-scan / assess-authz / fuse-evidence 降级为规则引擎或知识库摘录 |
| Qdrant | 进程内向量索引（暴力余弦检索），重启后需重新导入或依赖本地 knowledge 目录 |
| Redis | 进程内 TTL 缓存（仅本进程有效，重启清空） |

## 本地开发

```bash
pip install -r requirements-dev.txt
uvicorn app.main:app --host 127.0.0.1 --port 8100   # 启动服务
python scripts/import_knowledge.py --show-sample     # 导入知识库并示例检索
pytest                                               # 全量测试（离线可跑）
python scripts/perf_test.py --concurrency 100        # 100 并发压测

# LLM 链路联调（无外部 Key 时）：本地 OpenAI 兼容 Mock 验证完整调用链
python -m uvicorn scripts.mock_openai_server:app --port 8200
OPENAI_API_KEY=mock-key OPENAI_BASE_URL=http://127.0.0.1:8200/v1 uvicorn app.main:app --port 8100
```

## 检索质量基线（本地哈希嵌入 + 词法 Rerank）

98 篇知识文档 / 398 分块的离线基准（`tests/test_retrieval_quality.py`，58 个基准查询）：

| 指标 | 结果 | 验收阈值 |
| --- | --- | --- |
| top-1 命中率 | 92.98% | ≥ 85% |
| top-3 召回率 | 98.25% | ≥ 95% |

切换真实 OpenAI Embeddings 后需全量重新导入（导入脚本自动按 embedding 签名隔离向量空间）。


## 测试基线（真实运行结果）

`python -m pytest tests/ -q` 实际运行结果：**117 passed**（0 failed / 0 error）。

覆盖 `test_analyze_js` / `test_crypto` / `test_intel` / `test_chat_vuln` / `test_perf` /
`test_search` / `test_retrieval_quality` / `test_dev_mindset` / `test_expert_signal` /
`test_dataflow` / `test_psychology` / `test_contribution` / `test_five_dim_integration` /
`test_evidence_v4` / `test_fusion_chain` / `test_health`。全部离线可重复（LLM/Redis/Qdrant 均为模拟或进程内降级）。

## V3 / V4 接口契约

V3 保留接口（模块一至十二）：

`analyze-js`、`analyze-crypto`、`analyze-vuln`、`generate-rule`、`summarize-scan`、
`assess-authz`、`fuse-evidence`、`summarize-batch`、`search`、`chat`。

V4 新增能力：

`/v2/analyze-evidence`、`/analyze-evidence`、`/analyze-vuln`（V4 深度分析契约）、
`extract-keywords`、`analyze-dataflow`、`convert-expert-signal`、`detect-ai-code`、
`analyze-developer-psychology`、`ingest-contribution`、`knowledge-stats`、`summarize-increment`。

说明：`app/services/evidence_schema.py` 是统一 `SecurityEvidence` 基准
（字段：evidence_id / source / evidence_type / vuln_type / title / asset / request /
response / raw_data / confidence / fusion_score / metadata / created_at），
`evidence_adapter` 与各引擎证据构造均以该 schema 为准。

## 环境变量（.env）

| 键 | 默认值 | 用途 |
| --- | --- | --- |
| `OPENAI_API_KEY` | 空 | LLM 调用凭据；未配置时所有 AI 链路降级为规则引擎/知识库摘录 |
| `OPENAI_BASE_URL` | `https://api.openai.com/v1` | OpenAI 兼容网关地址（DeepSeek/通义等） |
| `LLM_MODEL` | `gpt-4o-mini` | 对话/分析模型名 |
| `LLM_TIMEOUT_SECONDS` | `30` | 单次 LLM 调用超时（秒） |
| `LLM_MAX_RETRIES` | `2` | LLM 失败重试次数 |
| `QDRANT_URL` | 空 | Qdrant 地址；留空使用进程内向量索引 |
| `QDRANT_API_KEY` | 空 | Qdrant 鉴权密钥 |
| `QDRANT_COLLECTION` | `sentinel_knowledge` | 主知识库集合名 |
| `REDIS_URL` | 空 | Redis 地址；留空使用进程内 TTL 缓存 |
| `CACHE_TTL_SECONDS` | `3600` | 分析结果缓存 TTL（秒） |
| `KNOWLEDGE_DIR` | `knowledge` | 主知识库 Markdown 目录 |
| `DEV_MINDSET_DIR` | `knowledge/dev_mindset` | 开发者思维库目录 |
| `DEV_MINDSET_COLLECTION` | `dev_mindset` | 开发者思维库向量集合名 |
| `PSYCHOLOGY_DIR` | `knowledge/psychology` | 心理学知识目录 |
| `CONTRIBUTIONS_COLLECTION` | `contributions` | 用户贡献库向量集合名 |
| `CONTRIBUTION_MAX_CHARS` | `4000` | 单条贡献文本最大字符数 |
| `EMBEDDING_MODEL` | `local-hash` | 嵌入模型；`local-hash` 为本地哈希嵌入（离线可用） |
| `RETRIEVAL_VECTOR_WEIGHT` / `RETRIEVAL_BM25_WEIGHT` | `0.6` / `0.4` | 混合检索权重参考 |
| `ANALYZE_CONCURRENCY` | `4` | analyze 类接口最大并发 LLM 调用数 |
| `CHAT_CONCURRENCY` | `8` | chat 类接口最大并发 LLM 调用数 |

所有凭据仅从环境变量读取，源码与测试不写入可用凭据字面量。

## 与主栈集成

- 后端经 `AiProxyController`（`/api/ai/**`）代理本服务，地址由
  `AI_SERVICE_URL`（`application.yml ai.service.url`）注入；后端连接/读取超时
  独立配置（默认 3s / 60s），AI 服务故障不影响主栈其他功能。
- 前端入口：漏洞详情「业务逻辑分析」标签的 **AI 深度分析/重新分析** 按钮、
  「AI 漏洞解读」标签、AI 助手页问答。
- 分析结果由后端落库为 `vuln_evidence`（`evidence_type='AI_ANALYSIS'`），
  content 含 `source_evidence_id` 溯源字段，重新分析时按其替换旧记录。
