"""
Sentinel-X AI Platform V4

统一配置中心。

所有配置来自环境变量。

禁止:
- 密钥硬编码
- 地址硬编码
- 生产配置写死
"""


import os

from functools import lru_cache

from typing import List


from pydantic_settings import (
    BaseSettings,
    SettingsConfigDict
)



class Settings(
    BaseSettings
):


    """
    Sentinel-X AI Platform Settings
    """



    #
    # Application
    #

    app_name: str = (
        "Sentinel-X AI Platform"
    )


    app_version: str = (
        "4.0.0"
    )


    environment: str = (
        "development"
    )



    #
    # LLM
    #

    openai_api_key: str | None = None


    openai_base_url: str = (
        "https://api.openai.com/v1"
    )


    openai_model: str = (
        "gpt-4o-mini"
    )


    llm_model: str = (
        "gpt-4o-mini"
    )


    llm_timeout: int = 60


    llm_retry: int = 3

    llm_rpm: int = 60

    # P0-1: DeepSeek 凭据（独立字段避免与 OPENAI 混用）
    deepseek_api_key: str | None = None
    deepseek_base_url: str = "https://api.deepseek.com/v1"
    deepseek_model: str = "deepseek-chat"


    llm_burst: int = 10



    #
    # Vector Database
    #

    qdrant_url: str | None = None


    qdrant_api_key: str | None = None


    qdrant_collection: str = (
        "sentinel_x_knowledge"
    )


    # 业务向量集合维度（sentinel_vulnerability 等四集合；与 kb 本地 hash
    # embedding 默认维度一致，切换外部 embedding 模型时同步调整）
    vector_dim: int = (
        384
    )



    #
    # Knowledge Base
    #

    dev_mindset_dir: str = (
        "knowledge/dev_mindset"
    )


    dev_mindset_collection: str = (
        "dev_mindset"
    )


    psychology_dir: str = (
        "knowledge/psychology"
    )


    contributions_collection: str = (
        "contributions"
    )


    contribution_max_chars: int = 4000


    embedding_model: str = (
        "local-hash"
    )



    #
    # Redis
    #

    redis_url: str | None = None



    #
    # Cache
    #

    cache_default_ttl: int = 3600



    #
    # Concurrency
    #

    analyze_concurrency: int = 10


    chat_concurrency: int = 5


    batch_concurrency: int = 3


    fusion_concurrency: int = 10

    # ── AI Mission Control budgets（性能/深度可调） ──
    ai_max_exploits_ctf: int = 12
    ai_max_exploits_research: int = 8
    ai_max_exploits_pentest: int = 6
    ai_max_branches_ctf: int = 12
    ai_max_branches_default: int = 6
    ai_engine_timeout: int = 25
    ai_flag_max_probes: int = 120



    #
    # Server
    #

    host: str = (
        "127.0.0.1"
    )


    port: int = 8100



    #
    # CORS
    #

    cors_origins: List[str] = [

        "http://localhost:5173",

        "http://127.0.0.1:5173"

    ]



    #
    # Security
    #

    api_key_enabled: bool = False



    #
    # Knowledge
    #

    knowledge_path: str = (
        "knowledge"
    )


    #
    # Agent 任务
    #

    agent_data_dir: str = (
        "/app/data/agent_tasks"
    )

    #
    # M2 可编程请求引擎
    #

    http_engine_max_connections: int = 20

    browser_max_instances: int = 1

    browser_timeout_seconds: int = 60

    captcha_pause_timeout: int = 300

    evidence_body_max_bytes: int = 1048576


    @property
    def knowledge_dir(self):
        return self.knowledge_path


    #
    # Pydantic
    #

    model_config = SettingsConfigDict(

        env_file=".env",

        env_file_encoding="utf-8",

        extra="ignore"

    )





@lru_cache()
def get_settings():

    return Settings()



settings = get_settings()