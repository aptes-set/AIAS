"""Provider 注册中心：名称 → 实例（进程内缓存，凭据仅经环境变量注入）。"""
from __future__ import annotations

from app.providers.base import AIProvider, ProviderError, ProviderSpec
from app.providers.claude import ClaudeProvider
from app.providers.deepseek import DeepSeekProvider
from app.providers.local import LocalLLMProvider
from app.providers.openai import OpenAICompatibleProvider
from app.providers.qwen import QwenProvider

_PROVIDERS: dict[str, AIProvider] = {
    p.name: p for p in (
        OpenAICompatibleProvider(),
        DeepSeekProvider(),
        QwenProvider(),
        ClaudeProvider(),
        LocalLLMProvider(),
    )
}


def get_provider(name: str) -> AIProvider:
    provider = _PROVIDERS.get((name or "").lower())
    if provider is None:
        raise ProviderError(f"未知 AI Provider: {name}")
    return provider


def list_providers() -> list[AIProvider]:
    return list(_PROVIDERS.values())


def list_provider_specs() -> list[dict]:
    """/api/v1/models 列表：含可用状态（Key 是否配置），供前端模型选择器。"""
    return [
        {
            "provider": p.name,
            "display_name": p.display_name,
            "default_model": p.model,
            "base_url": p.base_url,
            "supports_embedding": p.supports_embedding,
            "available": p.available,
        }
        for p in _PROVIDERS.values()
    ]
