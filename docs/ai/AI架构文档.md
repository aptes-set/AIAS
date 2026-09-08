# Sentinel-X AI 架构文档

## 1. 总体架构

```
后端(Spring Boot)──/api/ai/** 代理──▶ AI 中台(FastAPI :8100)
                                        │
                        ┌───────────────┼────────────────┐
                        ▼               ▼                ▼
                 LLM Provider 中心   Qdrant 向量库     Redis 缓存
                 (多模型，计费)      (知识库+业务集合)   (结果缓存)
                        │
                        ▼
              OpenAI / DeepSeek / Qwen / Claude / Local(Ollama)
```

## 2. AI 中台（ai-platform）

- **框架**：FastAPI + uvicorn；并发经信号量限流（`ANALYZE_CONCURRENCY`/`CHAT_CONCURRENCY`）。
- **五维一体研判**：开发者思维（dev_mindset）、人工研判信号化（expert_signal）、
  黑盒数据流追踪（dataflow + js_intelligence）、心理学研判（psychology）、
  自进化知识库（contribution + kb）。
- **降级链路**：Qdrant 不可用 → 进程内向量索引；Redis 不可用 → 进程内缓存；
  LLM 未配置 → 规则引擎/知识库摘录。三级降级保障核心功能可用。

## 3. 多模型 Provider 中心（`app/providers/`）

| 模块 | 职责 |
| --- | --- |
| `base.py` | `AIProvider` 抽象：`chat()` / `embedding()` / `analyze()`；`ProviderError`；宽松 JSON 解析 |
| `openai.py` | OpenAI 兼容协议公共实现（/chat/completions + /embeddings，真实 usage 采集，Prometheus 埋点） |
| `deepseek.py` / `qwen.py` / `claude.py` / `local.py` | 预设 base_url 与凭据环境变量的薄封装 |
| `registry.py` | 进程内注册中心：`get_provider(name)` / `list_provider_specs()` |

- 全部 Provider 走 OpenAI 兼容协议（Claude 经 Anthropic 官方兼容层），差异仅在
  base_url / api_key / 默认模型；
- 凭据**仅从环境变量读取**（`DEEPSEEK_API_KEY` / `QWEN_API_KEY` / `ANTHROPIC_API_KEY` /
  `LOCAL_LLM_BASE_URL` 等），禁止写入源码与镜像；
- `/api/v1/models` 返回各 Provider 可用状态（是否已配置凭据），供前端模型选择器。

## 4. 计费与用量链路

```
前端(选模型) → 后端 AiProxyController → AiServiceClient.postForJson
                                        ├─ 调用前：AiBillingService.preCheck（余额>0）
                                        ├─ AI 中台执行（真实 token usage 注入响应）
                                        └─ 调用后：recordUsage（按 ai_models 单价扣积分，
                                             写 token_usage + wallet_transaction，
                                             响应附加 billing 摘要返回前端）
```

## 5. 监控指标（Prometheus）

| 指标 | 说明 |
| --- | --- |
| `ai_platform_provider_calls_total{provider,endpoint}` | 各 Provider 调用次数 |
| `ai_platform_llm_tokens_total{provider,kind}` | token 消耗（input/output，真实计量） |
| `ai_platform_llm_latency_seconds{provider}` | LLM 调用耗时分布 |
| `ai_platform_llm_calls_total{outcome}` | 平台默认模型调用统计（成功/失败/降级） |
| `token_usage` 表 | 事后对账口径：user/model/tokens/cost/duration |

## 6. 设计约束

1. 模型调用必须经 Provider 中心，禁止在业务代码内直连 LLM API；
2. 新增 Provider = 新增一个 `OpenAICompatibleProvider` 子类 + 注册表登记（约 10 行）；
3. LLM 凭据轮换只改环境变量，重启 `ai-platform` 容器生效；
4. 商业化计费的"单价/模型目录"单一事实来源在后端 `ai_models` 表（管理端可调）。
