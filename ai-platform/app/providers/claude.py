"""Claude Provider（Anthropic 官方 OpenAI 兼容层）。

base_url 默认 https://api.anthropic.com/v1（OpenAI SDK 兼容端点，
凭据同样使用 ANTHROPIC_API_KEY 环境变量经 Bearer 头注入）。
"""
from app.providers.openai import OpenAICompatibleProvider


class ClaudeProvider(OpenAICompatibleProvider):
    name = "claude"
    display_name = "Claude"
    default_model = "claude-3-5-sonnet-latest"
    default_base_url = "https://api.anthropic.com/v1"
    api_key_env = "ANTHROPIC_API_KEY"
    supports_embedding = False
