"""通义千问 Provider（阿里云 DashScope OpenAI 兼容模式）。"""
from app.providers.openai import OpenAICompatibleProvider


class QwenProvider(OpenAICompatibleProvider):
    name = "qwen"
    display_name = "通义千问"
    default_model = "qwen-plus"
    default_base_url = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    api_key_env = "QWEN_API_KEY"
    supports_embedding = True
