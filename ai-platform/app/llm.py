"""
Sentinel-X AI Platform V4

LLM Gateway

统一管理:

- OpenAI Compatible API
- Local LLM
- Mock Server
- Retry
- Timeout
- JSON Parsing
- Health Check

所有 AI 服务禁止直接调用模型。
"""


import asyncio
import json
import logging
import os
import re
from typing import Any


import httpx


from app.config import settings


logger = logging.getLogger(__name__)


def _looks_like_api_key(value: str | None) -> bool:
    """env 全局 key 的合法性校验。

    历史上 .env 的 DEEPSEEK_API_KEY 被写成一段 JSON 报文（len=119），
    平台内部调用会拿它去请求导致 401。这里做 fail-closed：
    只有 `sk-` 前缀、无空白、长度合理的值才当成 key，其余按"未配置"处理。
    """
    v = (value or "").strip()
    if not (20 <= len(v) <= 200):
        return False
    if any(ch.isspace() for ch in v):
        return False
    if v.startswith("{") or v.startswith("["):
        return False
    return v.startswith("sk-")



from app.services.rate_limiter import get_llm_bucket

def _fit_messages(messages: list[dict], max_chars: int = 180000) -> list[dict]:
    """Bound request size while preserving system + recent tool-call pairs."""
    out = []
    for m in messages or []:
        if not isinstance(m, dict):
            continue
        item = dict(m)
        content = item.get("content")
        if content is not None and not isinstance(content, str):
            item["content"] = json.dumps(content, ensure_ascii=False, default=str)
        if item.get("role") == "tool" and isinstance(item.get("content"), str):
            item["content"] = item["content"][:8000]
        elif item.get("role") == "assistant" and isinstance(item.get("content"), str):
            item["content"] = item["content"][:12000]
        out.append(item)
    system = [m for m in out if m.get("role") == "system"]
    rest = [m for m in out if m.get("role") != "system"]
    while len(rest) > 12 and len(json.dumps(system + rest, ensure_ascii=False,
                                             default=str)) > max_chars:
        drop = 1
        if rest[0].get("role") == "assistant" and rest[0].get("tool_calls"):
            while drop < len(rest) and rest[drop].get("role") == "tool":
                drop += 1
        rest = rest[drop:]
    while rest and rest[0].get("role") == "tool":
        rest.pop(0)
    return system + rest


def llm_temperature() -> float:
    """采样温度。

    默认 0.1（产品行为与改动前完全一致）。L6 ⑦ 稳定性验收时可以用 ``LLM_TEMPERATURE=0``
    把模型侧的随机性固定掉 —— 这样剩下的不稳定才归因到我们自己，而不是模型的采样噪声。
    生产默认值不变，只有显式设置该环境变量时才生效。
    """
    raw = (os.getenv("LLM_TEMPERATURE") or "").strip()
    if not raw:
        return 0.1
    try:
        value = float(raw)
    except ValueError:
        return 0.1
    return max(0.0, min(2.0, value))


class LLMClient:


    def __init__(self):

        self.base_url = (
            settings.openai_base_url
        )

        self.api_key = (
            settings.openai_api_key
        )

        self.model = (
            settings.openai_model
            if hasattr(
                settings,
                "openai_model"
            )
            else "gpt-4o-mini"
        )


        self.timeout = (
            getattr(
                settings,
                "llm_timeout",
                60
            )
        )


        self.retry = (
            getattr(
                settings,
                "llm_retry",
                3
            )
        )


        # P3 real-provider path: DEEPSEEK_API_KEY is a first-class env provider.
        # The old code only looked at OPENAI_* here, so a correctly configured
        # DeepSeek deployment silently reported available=False and always fell
        # back to the deterministic Reasoner.
        _deepseek = (os.getenv("DEEPSEEK_API_KEY") or "").strip()
        if _looks_like_api_key(_deepseek):
            self.base_url = (os.getenv("DEEPSEEK_BASE_URL") or "https://api.deepseek.com/v1").rstrip("/")
            self.api_key = _deepseek
            self.model = os.getenv("DEEPSEEK_MODEL") or "deepseek-chat"

        # api_key + base_url 已配置即可用；
        # 实例属性，允许测试 monkeypatch，不阻塞测试。
        self.available = (
            bool(self.api_key)
            and bool(self.base_url)
        )


        # 最近一次调用的真实 token 用量与模型（计费/监控口径，
        # 由响应中间件注入 API 响应的 usage 字段）
        self.last_usage = {
            "prompt_tokens": 0,
            "completion_tokens": 0,
        }

        self.last_model = self.model



    async def health_check(self):

        """
        LLM健康检查。

        不要求一定可用。
        """

        if not self.base_url:

            raise RuntimeError(
                "LLM not configured"
            )


        headers = {}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        async with httpx.AsyncClient(
            timeout=5
        ) as client:


            response = await client.get(

                self.base_url.rstrip("/")
                + "/models",

                headers=headers,

            )


            response.raise_for_status()



    def _resolve_credentials(self) -> tuple:
        """
        解析本次调用的 API 凭据，返回 (api_key, base_url, model)。

        严格 BYOK（纵深防御）：
        - 有 contextvar 用户凭据（= 用户请求上下文）→ 必须用用户的 api_key
        - 用户的 api_key 为空 → 抛异常（禁止 fallback 到 env，避免越权）
        - 无 contextvar（= 平台内部调用，如 KB 索引 / health）→ 走 env
        """
        try:
            from app.providers.context import get_current
            creds = get_current()
        except Exception:
            creds = None

        # 用户请求上下文（无论 creds 内容是否为空）
        if creds is not None:
            if not creds.api_key:
                raise RuntimeError(
                    "未配置 API Key，请到「AI 设置」添加你的 Key（BYOK，费用由你自行承担）"
                )
            
            # 根据 provider 补齐 base_url
            resolved_base_url = creds.base_url
            if not resolved_base_url:
                if creds.provider == "deepseek":
                    resolved_base_url = "https://api.deepseek.com/v1"
                elif creds.provider == "qwen":
                    resolved_base_url = "https://dashscope.aliyuncs.com/compatible-mode/v1"
                elif creds.provider == "claude":
                    resolved_base_url = "https://api.anthropic.com/v1"
                elif creds.provider == "local":
                    resolved_base_url = "http://127.0.0.1:11434/v1"
                else:
                    resolved_base_url = self.base_url  # 默认 openai

            return (
                creds.api_key,
                resolved_base_url,
                creds.model or self.model,
            )

        # 平台内部调用：走 env（P0-1b DeepSeek 优先）
        import os as _os
        _ds = (_os.getenv("DEEPSEEK_API_KEY") or "").strip()
        if _ds and not _looks_like_api_key(_ds):
            logger.warning(
                "DEEPSEEK_API_KEY 非法（len=%d，非 sk- 前缀），按未配置处理；请改用用户 BYOK 或修正 .env",
                len(_ds),
            )
            _ds = ""
        if _ds:
            return (
                _ds,
                _os.getenv("DEEPSEEK_BASE_URL") or "https://api.deepseek.com/v1",
                _os.getenv("DEEPSEEK_MODEL") or "deepseek-chat",
            )
        if not self.api_key:
            raise RuntimeError("No LLM key: set DEEPSEEK_API_KEY or OPENAI_API_KEY")
        return (self.api_key, self.base_url, self.model)


    async def chat_json(
            self,
            system_prompt: str,
            user_payload: Any
    ) -> dict:


        result = await self.chat(

            system_prompt,

            user_payload

        )


        return self.parse_json(
            result
        )



    async def chat(
            self,
            system_prompt: str,
            user_payload: Any
    ) -> str:
        await get_llm_bucket().acquire(timeout=30.0)


        # 严格 BYOK：解析凭据（用户请求必须有用户的 key，内部调用走 env）
        api_key, base_url, model = self._resolve_credentials()

        payload = {

            "model":
                model,

            "messages":
                [

                    {
                        "role":
                            "system",

                        "content":
                            system_prompt

                    },

                    {
                        "role":
                            "user",

                        "content":
                            json.dumps(

                                user_payload,

                                ensure_ascii=False

                            )

                    }

                ],

            "temperature": llm_temperature()

        }



        last_error = None



        for attempt in range(
                self.retry
        ):


            try:


                async with httpx.AsyncClient(
                    timeout=self.timeout
                ) as client:


                    response = await client.post(

                        base_url.rstrip("/")
                        +
                        "/chat/completions",

                        headers={

                            "Authorization":

                                f"Bearer {api_key}",

                            "Content-Type":

                                "application/json"

                        },

                        json=payload

                    )



                    response.raise_for_status()



                    data = response.json()


                    usage = (data.get("usage") or {})

                    self.last_usage = {

                        "prompt_tokens": int(usage.get("prompt_tokens") or 0),

                        "completion_tokens": int(usage.get("completion_tokens") or 0),

                    }

                    self.last_model = data.get("model") or payload["model"]



                    return (

                        data

                        ["choices"]

                        [0]

                        ["message"]

                        ["content"]

                    )



            except Exception as e:


                last_error = e


                logger.warning(

                    "LLM request failed attempt=%s/%s error=%s",

                    attempt + 1,

                    self.retry,

                    e

                )


                await asyncio.sleep(

                    2 ** attempt

                )



        raise RuntimeError(
            f"LLM unavailable: {last_error}"
        )



    async def chat_text(
            self,
            system_prompt: str,
            user_text: str
    ) -> str:


        """
        纯文本对话：沿用 chat() 的请求/重试路径，
        但 user 内容按原始文本发送，不做 json.dumps。
        """


        # 严格 BYOK
        api_key, base_url, model = self._resolve_credentials()

        payload = {

            "model":
                model,

            "messages":
                [

                    {
                        "role":
                            "system",

                        "content":
                            system_prompt
                    },

                    {
                        "role":
                            "user",

                        "content":
                            user_text
                    }

                ],

            "temperature": llm_temperature()

        }



        last_error = None



        for attempt in range(
                self.retry
        ):


            try:


                async with httpx.AsyncClient(
                    timeout=self.timeout
                ) as client:


                    response = await client.post(

                        base_url.rstrip("/")
                        +
                        "/chat/completions",

                        headers={

                            "Authorization":

                                f"Bearer {api_key}",

                            "Content-Type":

                                "application/json"

                        },

                        json=payload
                    )



                    response.raise_for_status()



                    data = response.json()



                    usage = (data.get("usage") or {})

                    self.last_usage = {

                        "prompt_tokens": int(usage.get("prompt_tokens") or 0),

                        "completion_tokens": int(usage.get("completion_tokens") or 0),

                    }

                    self.last_model = data.get("model") or payload["model"]



                    return (
                        data
                        ["choices"]
                        [0]
                        ["message"]
                        ["content"]
                    )



            except Exception as e:


                last_error = e


                logger.warning(

                    "LLM request failed attempt=%s/%s error=%s",

                    attempt + 1,

                    self.retry,

                    e
                )


                await asyncio.sleep(
                    2 ** attempt
                )


        raise RuntimeError(
            f"LLM unavailable: {last_error}"
        )


    @staticmethod
    def parse_json(
            content: str
    ) -> dict:


        """
        LLM输出JSON解析。

        支持:

        1. 原始JSON
        2. ```json
        3. 混合文本
        """


        if not content:

            return {}



        content = content.strip()



        try:

            return json.loads(
                content
            )


        except Exception:

            pass



        match = re.search(

            r"```json\s*(.*?)```",

            content,

            re.S

        )


        if match:


            try:

                return json.loads(

                    match.group(1)

                )


            except Exception:

                pass



        match = re.search(

            r"\{.*\}",

            content,

            re.S

        )


        if match:


            try:

                return json.loads(

                    match.group()

                )


            except Exception:

                pass



        logger.warning(

            "LLM JSON parse failed: %s",

            content[:200]

        )


        return {

            "reasoning":

                content,

            "adjustment":

                0

        }




    async def chat_with_tools(
        self,
        messages: list[dict],
        tools: list[dict] | None = None,
        tool_choice: str = "auto",
    ) -> dict:
        """
        支持 Function Calling 的对话（Agent 主循环用）。

        BYOK：优先用请求级凭据（X-User-*，通过 contextvar 传递），没有才回落到 env。

        messages: 完整消息历史，含 system/user/assistant/tool 四种 role；
                  assistant 带 tool_calls 时需保留结构：
                  {"role": "assistant", "content": null, "tool_calls": [...]}
                  tool 结果回填：
                  {"role": "tool", "tool_call_id": "...", "content": "..."}
        tools: OpenAI 兼容的 tool schema 数组；None 时不启用 FC
        tool_choice: "auto" | "none" | {"type": "function", "function": {"name": "..."}}

        返回统一格式：
            {
                "content": str | None,             # LLM 文本回复（仅调工具时为 None）
                "tool_calls": [...] | None,        # OpenAI 格式的 tool_calls
                "finish_reason": "stop" | "tool_calls",
                "usage": {"prompt_tokens": int, "completion_tokens": int},
            }
        """
        # 严格 BYOK：解析凭据（用户请求必须有用户的 key，内部调用走 env）
        api_key, base_url, model = self._resolve_credentials()

        fitted_messages = _fit_messages(messages)
        if len(fitted_messages) < len(messages or []):
            logger.warning("LLM context trimmed messages=%s -> %s",
                           len(messages or []), len(fitted_messages))
        payload = {
            "model": model,
            "messages": fitted_messages,
            "temperature": llm_temperature(),
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = tool_choice

        last_error = None
        for attempt in range(self.retry):
            try:
                async with httpx.AsyncClient(timeout=self.timeout) as client:
                    response = await client.post(
                        base_url.rstrip("/") + "/chat/completions",
                        headers={
                            "Authorization": f"Bearer {api_key}",
                            "Content-Type": "application/json",
                        },
                        json=payload,
                    )
                    response.raise_for_status()
                    data = response.json()
                    usage = data.get("usage") or {}
                    self.last_usage = {
                        "prompt_tokens": int(usage.get("prompt_tokens") or 0),
                        "completion_tokens": int(usage.get("completion_tokens") or 0),
                    }
                    self.last_model = data.get("model") or model
                    choice = data["choices"][0]
                    msg = choice["message"]
                    return {
                        "content": msg.get("content"),
                        "tool_calls": msg.get("tool_calls"),
                        "finish_reason": choice.get("finish_reason", "stop"),
                        "usage": self.last_usage,
                    }
            except Exception as e:
                last_error = e
                detail = ""
                if isinstance(e, httpx.HTTPStatusError):
                    try:
                        detail = e.response.text[:1000]
                    except Exception:  # noqa: BLE001
                        detail = ""
                    logger.error("LLM HTTP %s body=%s payload_msgs=%s tools=%s",
                                 e.response.status_code, detail,
                                 len(payload.get("messages") or []),
                                 len(payload.get("tools") or []))
                    if e.response.status_code == 400 and attempt + 1 < self.retry:
                        payload["messages"] = _fit_messages(messages, max_chars=90000)
                        logger.warning("LLM 400: retry with aggressive trim msgs=%s",
                                       len(payload["messages"]))
                logger.warning(
                    "LLM chat_with_tools failed attempt=%s/%s error=%s detail=%s",
                    attempt + 1,
                    self.retry,
                    e,
                    detail[:500],
                )
                await asyncio.sleep(2 ** attempt)

        raise RuntimeError(f"LLM unavailable: {last_error}")


llm = LLMClient()



async def chat_json(
        system_prompt: str,
        user_payload: Any
):

    """
    兼容旧代码调用。
    """

    return await llm.chat_json(

        system_prompt,

        user_payload

    )



async def chat(
        system_prompt: str,
        user_payload: Any
):

    return await llm.chat(

        system_prompt,

        user_payload

    )