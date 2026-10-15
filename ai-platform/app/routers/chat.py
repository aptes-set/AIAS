"""POST /api/v1/chat —— RAG 知识库问答。

BYOK：请求头 X-User-Provider / X-User-Api-Key / X-User-Model / X-User-Base-Url
由 backend 转发时注入；未提供时回落到服务端 env 全局凭据。
"""
from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from app.services.chat import answer
from app.providers.context import UserCredentials, use as use_user_creds

router = APIRouter()


class ChatRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=4000, description="用户问题")
    history: list[dict] | None = Field(default=None, description="历史对话")
    provider: str | None = Field(default=None, description="AI 提供方")
    model: str | None = Field(default=None, description="模型标识")


class ChatSource(BaseModel):
    title: str = ""
    source: str = ""
    category: str = ""
    score: float = 0.0


class ChatUsage(BaseModel):
    prompt_tokens: int = 0
    completion_tokens: int = 0


class ChatResponse(BaseModel):
    answer: str
    sources: list[ChatSource] = []
    model: str
    provider: str = "openai"
    usage: ChatUsage = ChatUsage()
    fallback: bool = False


def _extract_user_creds(request: Request) -> UserCredentials:
    """从 HTTP 头提取用户凭据（backend 转发时注入 X-User-*）"""
    return UserCredentials(
        provider=request.headers.get("X-User-Provider") or None,
        api_key=request.headers.get("X-User-Api-Key") or None,
        base_url=request.headers.get("X-User-Base-Url") or None,
        model=request.headers.get("X-User-Model") or None,
    )


@router.post("/api/v1/chat", response_model=ChatResponse)
async def chat(req: ChatRequest, request: Request) -> ChatResponse:
    creds = _extract_user_creds(request)
    with use_user_creds(creds):
        result = await answer(
            req.question,
            history=req.history,
            provider=req.provider or creds.provider,
            model=req.model or creds.model,
        )
    return ChatResponse(**result)
