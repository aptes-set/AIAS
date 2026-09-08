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
import re
from typing import Any


import httpx


from app.config import settings


logger = logging.getLogger(__name__)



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


        async with httpx.AsyncClient(
            timeout=5
        ) as client:


            response = await client.get(

                self.base_url.rstrip("/")
                + "/models"

            )


            response.raise_for_status()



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


        if not self.api_key:

            raise RuntimeError(
                "OPENAI_API_KEY missing"
            )



        payload = {

            "model":
                self.model,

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

            "temperature":
                0.1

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

                        self.base_url.rstrip("/")
                        +
                        "/chat/completions",

                        headers={

                            "Authorization":

                                f"Bearer {self.api_key}",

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


        if not self.api_key:

            raise RuntimeError(
                "OPENAI_API_KEY missing"
            )



        payload = {

            "model":
                self.model,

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

            "temperature":
                0.1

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

                        self.base_url.rstrip("/")
                        +
                        "/chat/completions",

                        headers={

                            "Authorization":

                                f"Bearer {self.api_key}",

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