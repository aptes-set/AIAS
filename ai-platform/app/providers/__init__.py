"""AI Provider 中心（多模型平台）。

统一接口：chat() / embedding() / analyze()。
全部 Provider 走 OpenAI 兼容协议（Claude 经 Anthropic 官方 OpenAI 兼容层），
差异仅在 base_url / api_key / 默认模型 —— 便于一致地注入计费与监控。

凭据来源：仅环境变量（DEEPSEEK_API_KEY 等），禁止写入源码。
"""
from app.providers.base import AIProvider, ProviderError
from app.providers.registry import (
    get_provider,
    list_provider_specs,
    list_providers,
)

__all__ = [
    "AIProvider",
    "ProviderError",
    "get_provider",
    "list_providers",
    "list_provider_specs",
]
