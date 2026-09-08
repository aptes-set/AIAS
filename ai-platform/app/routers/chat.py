"""POST /api/v1/chat —— RAG 知识库问答（模块六真实实现，替代模块一占位）。

商业化模型选择：请求可选 provider/model（多模型平台）；响应含真实
token 用量（usage 字段），供后端计费链路计量扣费。
"""
from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.services.chat import answer

router = APIRouter()


class ChatRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=4000, description="用户问题")
    # 可选历史对话 [{"role": "user"|"assistant", "content": "..."}]，最多保留最近 10 轮
    history: list[dict] | None = Field(default=None, description="历史对话")
    # 商业化模型选择（可选）：provider ∈ openai/deepseek/qwen/claude/local
    provider: str | None = Field(default=None, description="AI 提供方（缺省为平台默认模型）")
    model: str | None = Field(default=None, description="模型标识（缺省为该提供方默认模型）")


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


@router.post("/api/v1/chat", response_model=ChatResponse)
async def chat(req: ChatRequest) -> ChatResponse:
    result = await answer(
        req.question,
        history=req.history,
        provider=req.provider,
        model=req.model,
    )
    return ChatResponse(**result)
