"""
Sentinel-X AI Platform V4

缁熶竴閰嶇疆涓績銆?
鎵€鏈夐厤缃潵鑷幆澧冨彉閲忋€?
绂佹:
- 瀵嗛挜纭紪鐮?- 鍦板潃纭紪鐮?- 鐢熶骇閰嶇疆鍐欐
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

    # P0-1: DeepSeek 鍑嵁锛堢嫭绔嬪瓧娈甸伩鍏嶄笌 OPENAI 娣风敤锛?    deepseek_api_key: str | None = None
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


    # 涓氬姟鍚戦噺闆嗗悎缁村害锛坰entinel_vulnerability 绛夊洓闆嗗悎锛涗笌 kb 鏈湴 hash
    # embedding 榛樿缁村害涓€鑷达紝鍒囨崲澶栭儴 embedding 妯″瀷鏃跺悓姝ヨ皟鏁达級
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

    # 鈹€鈹€ AI Mission Control budgets锛堟€ц兘/娣卞害鍙皟锛?鈹€鈹€
    ai_max_exploits_ctf: int = 12
    ai_max_exploits_research: int = 8
    ai_max_exploits_pentest: int = 6
    ai_max_branches_ctf: int = 12
    ai_max_branches_default: int = 6
    ai_engine_timeout: int = 25
    ai_flag_max_probes: int = 120
    # 分析优先：先由 LLM 做业务建模/假设，再按假设用工具；不做无假设路径扫射
    ai_analysis_first: bool = True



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
    # Agent 浠诲姟
    #

    agent_data_dir: str = (
        "/app/data/agent_tasks"
    )

    #
    # M2 鍙紪绋嬭姹傚紩鎿?    #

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