"""POST /api/v1/search —— 知识库混合检索（向量 + BM25 加权合并）。"""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.kb.governance import TenantRequired, require_actor
from app.kb.retriever import retriever

router = APIRouter()


class SearchRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=1000, description="检索问题/关键词")
    top_k: int = Field(default=5, ge=1, le=20, description="返回条数")


class SearchHitOut(BaseModel):
    text: str
    score: float
    vector_score: float
    bm25_score: float
    metadata: dict


class SearchResponse(BaseModel):
    total: int
    results: list[SearchHitOut]
    # 知识库为空时的提示（例如尚未执行导入脚本）
    note: str | None = None


@router.post("/api/v1/search", response_model=SearchResponse)
async def search(req: SearchRequest) -> SearchResponse:
    # P14：无租户身份 → 401 tenant_required（fail-closed，不按 public 检索）
    try:
        require_actor(purpose="search")
    except TenantRequired as exc:
        raise HTTPException(status_code=401, detail={
            "ok": False, "error": exc.error, "reason": exc.reason,
        }) from exc
    hits = await retriever.search(req.query, top_k=req.top_k)
    return SearchResponse(
        total=len(hits),
        results=[
            SearchHitOut(
                text=h.text,
                score=h.score,
                vector_score=h.vector_score,
                bm25_score=h.bm25_score,
                metadata=h.metadata,
            )
            for h in hits
        ],
        note=None if hits else "知识库为空：请先运行 scripts/import_knowledge.py 导入知识文档",
    )
