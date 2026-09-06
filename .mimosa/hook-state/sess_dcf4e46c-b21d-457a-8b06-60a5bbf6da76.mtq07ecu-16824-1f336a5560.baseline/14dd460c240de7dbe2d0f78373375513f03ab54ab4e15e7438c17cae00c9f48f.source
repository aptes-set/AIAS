"""全局配置：统一从环境变量读取，源码中不写入任何可用凭据字面量。

所有字段均提供安全默认值：未配置 LLM / Qdrant / Redis 时，各功能模块自动降级
（规则引擎兜底 / 进程内向量索引 / 进程内 TTL 缓存），保证服务可独立启动与测试。
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field


def _env_str(name: str, default: str = "") -> str:
    value = os.getenv(name)
    return value.strip() if value else default


def _env_int(name: str, default: int) -> int:
    try:
        return int(_env_str(name, str(default)))
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(_env_str(name, str(default)))
    except ValueError:
        return default


def _env_bool(name: str, default: bool) -> bool:
    value = _env_str(name, "").lower()
    if value in ("1", "true", "yes", "on"):
        return True
    if value in ("0", "false", "no", "off"):
        return False
    return default


@dataclass
class Settings:
    # ---- LLM（OpenAI 兼容接口；未配置 API Key 时 LLM 功能自动降级为规则引擎） ----
    openai_api_key: str = field(default_factory=lambda: _env_str("OPENAI_API_KEY"))
    openai_base_url: str = field(default_factory=lambda: _env_str("OPENAI_BASE_URL", "https://api.openai.com/v1"))
    llm_model: str = field(default_factory=lambda: _env_str("LLM_MODEL", "gpt-4o-mini"))
    # 单次 LLM 调用超时（秒）与失败重试次数；超时/重试耗尽后走规则兜底
    llm_timeout_seconds: float = field(default_factory=lambda: _env_float("LLM_TIMEOUT_SECONDS", 30.0))
    llm_max_retries: int = field(default_factory=lambda: _env_int("LLM_MAX_RETRIES", 2))

    # ---- Qdrant 向量库（不可用时降级为进程内向量索引） ----
    qdrant_url: str = field(default_factory=lambda: _env_str("QDRANT_URL"))
    qdrant_api_key: str = field(default_factory=lambda: _env_str("QDRANT_API_KEY"))
    qdrant_collection: str = field(default_factory=lambda: _env_str("QDRANT_COLLECTION", "sentinel_knowledge"))

    # ---- Redis 缓存（不可用时降级为进程内 TTL 缓存） ----
    redis_url: str = field(default_factory=lambda: _env_str("REDIS_URL"))
    cache_ttl_seconds: int = field(default_factory=lambda: _env_int("CACHE_TTL_SECONDS", 3600))

    # ---- 知识库 ----
    knowledge_dir: str = field(default_factory=lambda: _env_str("KNOWLEDGE_DIR", "knowledge"))
    embedding_model: str = field(default_factory=lambda: _env_str("EMBEDDING_MODEL", "text-embedding-3-small"))
    # 混合检索权重：score = w_vector * 向量相似度 + w_bm25 * BM25 归一化分
    retrieval_vector_weight: float = field(default_factory=lambda: _env_float("RETRIEVAL_VECTOR_WEIGHT", 0.6))
    retrieval_bm25_weight: float = field(default_factory=lambda: _env_float("RETRIEVAL_BM25_WEIGHT", 0.4))
    # Rerank（生产化检索精排）：词法重排（短语/标题命中加成）默认开启；
    # LLM 精排需消耗 Token，生产按需开启（RERANK_LLM_ENABLED=true 且 LLM 可用时生效）
    rerank_enabled: bool = field(default_factory=lambda: _env_bool("RERANK_ENABLED", True))
    rerank_llm_enabled: bool = field(default_factory=lambda: _env_bool("RERANK_LLM_ENABLED", False))

    # ---- 知识子域（模块一/四/五）：开发者思维库、心理学理论库、用户贡献案例 ----
    dev_mindset_dir: str = field(default_factory=lambda: _env_str("DEV_MINDSET_DIR", "knowledge/dev_mindset"))
    dev_mindset_collection: str = field(default_factory=lambda: _env_str("DEV_MINDSET_COLLECTION", "dev_mindset"))
    psychology_dir: str = field(default_factory=lambda: _env_str("PSYCHOLOGY_DIR", "knowledge/psychology"))
    contributions_collection: str = field(default_factory=lambda: _env_str("CONTRIBUTIONS_COLLECTION", "contributions"))
    # 单个贡献案例入库体积上限（字符），防御超大载荷
    contribution_max_chars: int = field(default_factory=lambda: _env_int("CONTRIBUTION_MAX_CHARS", 20000))

    # ---- 数据流捕获（模块三）：单次捕获页面上限与并发限制 ----
    dataflow_max_requests: int = field(default_factory=lambda: _env_int("DATAFLOW_MAX_REQUESTS", 300))
    dataflow_analyze_concurrency: int = field(default_factory=lambda: _env_int("DATAFLOW_CONCURRENCY", 4))

    # ---- 并发限制（模块七）：LLM 类接口的信号量上限 ----
    analyze_concurrency: int = field(default_factory=lambda: _env_int("ANALYZE_CONCURRENCY", 4))
    chat_concurrency: int = field(default_factory=lambda: _env_int("CHAT_CONCURRENCY", 8))
    # 五维研判新接口的并发上限（与 analyze 共用风格，独立可调）
    insight_concurrency: int = field(default_factory=lambda: _env_int("INSIGHT_CONCURRENCY", 4))


settings = Settings()
