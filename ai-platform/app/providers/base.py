"""Provider 抽象基类与公共错误。

统一契约（商业化模型选择的底层）：
- chat(system_prompt, user_payload, model=None) -> str
- embedding(texts) -> list[list[float]]（不支持时抛 ProviderError）
- analyze(system_prompt, user_payload, model=None) -> dict（JSON 结构化输出）
"""
from __future__ import annotations

import json
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any


class ProviderError(RuntimeError):
    """Provider 调用失败（配置缺失 / 网络错误 / 上游非 200）。"""


@dataclass
class ProviderSpec:
    """Provider 描述（/api/v1/models 列表用）。"""

    name: str
    display_name: str
    default_model: str
    supports_embedding: bool = False


@dataclass
class ProviderUsage:
    """单次调用的真实 token 用量（OpenAI 兼容 usage 字段）。"""

    prompt_tokens: int = 0
    completion_tokens: int = 0

    def as_dict(self) -> dict:
        return {
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
        }


class AIProvider(ABC):
    """所有模型 Provider 的统一接口。"""

    name: str = "base"
    display_name: str = "Base"
    default_model: str = ""
    default_base_url: str = ""
    api_key_env: str = ""
    supports_embedding: bool = False

    def __init__(self) -> None:
        import os

        self.base_url = os.getenv(f"{self.name.upper()}_BASE_URL", self.default_base_url).rstrip("/")
        self.api_key = os.getenv(self.api_key_env, "")
        self.model = os.getenv(f"{self.name.upper()}_MODEL", self.default_model)
        if self.base_url and not self.base_url.startswith(("http://", "https://")):
            raise ProviderError(f"{self.name}: base_url 仅允许 http/https")
        self.available = bool(self.api_key) and bool(self.base_url)

    @abstractmethod
    async def chat(self, system_prompt: str, user_payload: Any, model: str | None = None) -> str:
        """对话补全，返回文本内容。"""

    async def embedding(self, texts: list[str], model: str | None = None) -> list[list[float]]:
        raise ProviderError(f"provider {self.name} 不支持 embedding")

    async def analyze(self, system_prompt: str, user_payload: Any, model: str | None = None) -> dict:
        """结构化分析：chat 输出解析 JSON（与 llm.parse_json 同口径的宽松解析）。"""
        text = await self.chat(system_prompt, user_payload, model=model)
        return parse_loose_json(text)

    @staticmethod
    def _build_user_text(user_payload: Any) -> str:
        if isinstance(user_payload, str):
            return user_payload
        return json.dumps(user_payload, ensure_ascii=False)

    @staticmethod
    def _extract_usage(data: dict) -> ProviderUsage:
        usage = data.get("usage") or {}
        return ProviderUsage(
            prompt_tokens=int(usage.get("prompt_tokens") or 0),
            completion_tokens=int(usage.get("completion_tokens") or 0),
        )


def parse_loose_json(text: str) -> dict:
    """宽松 JSON 解析：剥离 ```json 围栏 / 首尾非 JSON 文本。"""
    raw = (text or "").strip()
    if raw.startswith("```"):
        raw = raw.split("```")[1]
        if raw.startswith("json"):
            raw = raw[4:]
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else {"result": data}
    except json.JSONDecodeError:
        start, end = raw.find("{"), raw.rfind("}")
        if 0 <= start < end:
            try:
                data = json.loads(raw[start:end + 1])
                return data if isinstance(data, dict) else {"result": data}
            except json.JSONDecodeError:
                pass
        return {"raw": text}
