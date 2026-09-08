"""本地 LLM Provider（Ollama / vLLM 等 OpenAI 兼容端点）。

端点由运维经 LOCAL_LLM_BASE_URL 配置（如 http://127.0.0.1:11434/v1），
属运营者可信内网配置；本地模型零 API 成本，商业化为零积分。
"""
import os

from app.providers.openai import OpenAICompatibleProvider


class LocalLLMProvider(OpenAICompatibleProvider):
    name = "local"
    display_name = "本地模型"
    default_model = "local-llm"
    default_base_url = os.getenv("LOCAL_LLM_BASE_URL", "")
    api_key_env = "LOCAL_LLM_API_KEY"
    supports_embedding = True

    def __init__(self) -> None:
        super().__init__()
        # 本地端点可免密钥（Ollama 默认无鉴权）：有 base_url 即视为可用
        self.available = bool(self.base_url)
