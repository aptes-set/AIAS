"""OpenAI 兼容 Provider：全平台 Provider 的公共实现。

所有具体 Provider（deepseek/qwen/claude/local）复用本类的
chat/completions 与 embeddings 协议实现，仅预设 base_url/凭据环境变量。
"""
from __future__ import annotations

import time
from typing import Any

import httpx

from app.metrics import (
    LLM_LATENCY,
    LLM_TOKENS,
    PROVIDER_CALLS,
)
from app.providers.base import AIProvider, ProviderError


class OpenAICompatibleProvider(AIProvider):
    """OpenAI /chat/completions + /embeddings 兼容实现。"""

    timeout: int = 60
    retry: int = 2

    async def chat(self, system_prompt: str, user_payload: Any, model: str | None = None) -> str:
        if not self.available:
            raise ProviderError(f"{self.name}: API Key 未配置（环境变量 {self.api_key_env}）")
        payload = {
            "model": model or self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": self._build_user_text(user_payload)},
            ],
            "temperature": 0.1,
        }
        last_error: Exception | None = None
        for attempt in range(self.retry):
            started = time.monotonic()
            try:
                async with httpx.AsyncClient(timeout=self.timeout) as client:
                    response = await client.post(
                        self.base_url + "/chat/completions",
                        headers={
                            "Authorization": f"Bearer {self.api_key}",
                            "Content-Type": "application/json",
                        },
                        json=payload,
                    )
                    response.raise_for_status()
                    data = response.json()
                    self.last_usage = self._extract_usage(data)
                    self.last_model = data.get("model") or payload["model"]
                    PROVIDER_CALLS.labels(provider=self.name, endpoint="chat").inc()
                    LLM_TOKENS.labels(provider=self.name, kind="input").inc(
                        self.last_usage.prompt_tokens
                    )
                    LLM_TOKENS.labels(provider=self.name, kind="output").inc(
                        self.last_usage.completion_tokens
                    )
                    LLM_LATENCY.labels(provider=self.name).observe(
                        time.monotonic() - started
                    )
                    return data["choices"][0]["message"]["content"]
            except Exception as e:  # noqa: BLE001 —— 统一转 ProviderError
                last_error = e
        raise ProviderError(f"{self.name}: chat 调用失败: {last_error}")

    async def embedding(self, texts: list[str], model: str | None = None) -> list[list[float]]:
        if not self.available:
            raise ProviderError(f"{self.name}: API Key 未配置（环境变量 {self.api_key_env}）")
        if not self.supports_embedding:
            raise ProviderError(f"provider {self.name} 不支持 embedding")
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                response = await client.post(
                    self.base_url + "/embeddings",
                    headers={
                        "Authorization": f"Bearer {self.api_key}",
                        "Content-Type": "application/json",
                    },
                    json={"model": model or "text-embedding-3-small", "input": texts},
                )
                response.raise_for_status()
                data = response.json()
                return [item["embedding"] for item in data["data"]]
        except ProviderError:
            raise
        except Exception as e:  # noqa: BLE001
            raise ProviderError(f"{self.name}: embedding 调用失败: {e}") from e
