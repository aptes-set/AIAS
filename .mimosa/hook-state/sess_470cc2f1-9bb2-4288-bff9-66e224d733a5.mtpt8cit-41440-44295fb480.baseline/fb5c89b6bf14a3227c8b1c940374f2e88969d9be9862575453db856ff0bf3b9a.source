"""POST /api/v1/chat —— RAG 知识库问答（模块六真实实现，替代模块一占位）。"""
from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.services.chat import answer

router = APIRouter()


class ChatRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=4000, description="用户问题")
    # 可选历史对话 [{"role": "user"|"assistant", "content": "..."}]，最多保留最近 10 轮
    history: list[dict] | None = Field(default=None, description="历史对话")


class ChatSource(BaseModel):
    title: str = ""
    source: str = ""
    category: str = ""
    score: float = 0.0


class ChatResponse(BaseModel):
    answer: str
    sources: list[ChatSource] = []
    model: str
    fallback: bool = False


@router.post("/api/v1/chat", response_model=ChatResponse)
async def chat(req: ChatRequest) -> ChatResponse:
    result = await answer(req.question, history=req.history)
    return ChatResponse(**result)
