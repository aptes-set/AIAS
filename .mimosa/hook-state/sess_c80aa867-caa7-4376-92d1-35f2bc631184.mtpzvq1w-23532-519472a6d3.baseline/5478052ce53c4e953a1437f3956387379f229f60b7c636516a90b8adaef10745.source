"""LLM 调用封装（OpenAI 兼容接口）。

- 自管超时与重试（SDK 内建重试关闭，便于统一控制与统计）；
- 强制 JSON 输出：提示词约束 + 容错解析（剥离代码围栏、截取首尾大括号）；
- 未配置 API Key 或调用失败时返回 None，由调用方降级为规则引擎。
"""
from __future__ import annotations

import asyncio
import json
import logging
import re

from app.config import settings
from app.metrics import llm_call_outcome

logger = logging.getLogger(__name__)

_CODE_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)


class LLMClient:
    def __init__(self) -> None:
        self._client = None
        # available 用普通属性存储，便于测试注入模拟实现
        self.available = False
        if settings.openai_api_key:
            try:
                from openai import AsyncOpenAI

                self._client = AsyncOpenAI(
                    api_key=settings.openai_api_key,
                    base_url=settings.openai_base_url,
                    timeout=settings.llm_timeout_seconds,
                    max_retries=0,  # 重试由本类统一控制
                )
                self.available = True
                logger.info("LLM 已启用：model=%s", settings.llm_model)
            except Exception as exc:
                logger.warning("OpenAI SDK 初始化失败，LLM 不可用：%s", exc)
        else:
            logger.info("未配置 OPENAI_API_KEY，LLM 功能降级为规则引擎")

    @property
    def model_name(self) -> str:
        return settings.llm_model if self.available else "rule-engine"

    @staticmethod
    def _extract_json(content: str) -> dict | None:
        """容错解析模型输出：优先取代码围栏，否则截取最外层大括号 JSON。"""
        if not content:
            return None
        candidates: list[str] = []
        fence = _CODE_FENCE_RE.search(content)
        if fence:
            candidates.append(fence.group(1))
        first, last = content.find("{"), content.rfind("}")
        if first != -1 and last > first:
            candidates.append(content[first:last + 1])
        for cand in candidates:
            try:
                parsed = json.loads(cand)
                if isinstance(parsed, dict):
                    return parsed
            except json.JSONDecodeError:
                continue
        return None

    async def chat_text(
        self,
        system_prompt: str,
        user_prompt: str,
        history: list[dict] | None = None,
        temperature: float = 0.4,
    ) -> str | None:
        """调用 LLM 返回自然语言文本（RAG 问答用）；失败/超时返回 None。"""
        if not self.available:
            llm_call_outcome("disabled")
            return None
        messages = [{"role": "system", "content": system_prompt}]
        if history:
            messages.extend({"role": m.get("role", "user"), "content": str(m.get("content", ""))} for m in history[-10:])
        messages.append({"role": "user", "content": user_prompt})

        last_error: Exception | None = None
        for attempt in range(settings.llm_max_retries + 1):
            try:
                resp = await self._client.chat.completions.create(
                    model=settings.llm_model,
                    messages=messages,
                    temperature=temperature,
                )
                content = (resp.choices[0].message.content or "").strip()
                if content:
                    llm_call_outcome("success")
                    return content
                last_error = ValueError("模型返回空内容")
            except Exception as exc:
                last_error = exc
            if attempt < settings.llm_max_retries:
                await asyncio.sleep(2 ** attempt)
        llm_call_outcome("failure")
        logger.warning("LLM 文本对话失败（重试 %d 次）：%s", settings.llm_max_retries, last_error)
        return None

    async def chat_json(
        self,
        system_prompt: str,
        user_prompt: str,
        history: list[dict] | None = None,
        temperature: float = 0.2,
    ) -> dict | None:
        """调用 LLM 并解析 JSON 对象；失败/超时/重试耗尽返回 None。"""
        if not self.available:
            llm_call_outcome("disabled")
            return None
        messages = [{"role": "system", "content": system_prompt}]
        if history:
            # 仅保留 role/content，防止调用方注入非法字段
            messages.extend({"role": m.get("role", "user"), "content": str(m.get("content", ""))} for m in history[-10:])
        messages.append({"role": "user", "content": user_prompt})

        last_error: Exception | None = None
        for attempt in range(settings.llm_max_retries + 1):
            try:
                resp = await self._client.chat.completions.create(
                    model=settings.llm_model,
                    messages=messages,
                    temperature=temperature,
                    response_format={"type": "json_object"},
                )
                parsed = self._extract_json(resp.choices[0].message.content or "")
                if parsed is not None:
                    llm_call_outcome("success")
                    return parsed
                last_error = ValueError("模型输出无法解析为 JSON")
            except Exception as exc:  # 网络/超时/限流等一律计入重试
                last_error = exc
            if attempt < settings.llm_max_retries:
                # 指数退避：1s, 2s, ...
                await asyncio.sleep(2 ** attempt)
        llm_call_outcome("failure")
        logger.warning("LLM 调用失败（重试 %d 次）：%s", settings.llm_max_retries, last_error)
        return None


# 进程级 LLM 客户端单例
llm = LLMClient()
