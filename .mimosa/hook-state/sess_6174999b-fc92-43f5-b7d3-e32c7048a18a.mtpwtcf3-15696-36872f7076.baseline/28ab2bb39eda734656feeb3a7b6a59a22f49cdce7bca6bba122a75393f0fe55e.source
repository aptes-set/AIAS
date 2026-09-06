"""POST /api/v1/summarize-batch —— 批量扫描结果归纳（模块七）。"""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.services.batch import summarize_batch

router = APIRouter()


class BatchItem(BaseModel):
    vuln_name: str = Field(..., min_length=1, max_length=256, description="漏洞名称")
    level: str | None = Field(default=None, max_length=16, description="风险等级")
    description: str | None = Field(default=None, max_length=2000, description="漏洞描述")


class BatchGroup(BaseModel):
    name: str
    count: int


class SummarizeBatchResponse(BaseModel):
    summary: str
    groups: list[BatchGroup] = []
    total: int
    batch_count: int
    model: str
    fallback: bool = False


@router.post("/api/v1/summarize-batch", response_model=SummarizeBatchResponse)
async def summarize_batch_endpoint(items: list[BatchItem]) -> SummarizeBatchResponse:
    """入参为漏洞条目数组；服务端按 20 条 / 6000 字符双阈值自动分批，
    逐批归纳后合并，避免单次 LLM 调用 Token 超限。"""
    if not items:
        raise HTTPException(status_code=422, detail="漏洞条目列表不能为空")
    result = await summarize_batch([item.model_dump() for item in items])
    return SummarizeBatchResponse(**result)
