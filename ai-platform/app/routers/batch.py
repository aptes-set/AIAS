"""POST /api/v1/summarize-batch —— 批量扫描结果归纳（模块七）。

入参为 V3 裸数组（漏洞条目 dict 列表，至少 1 条），直接透传 summarize_batch。
"""
from typing import Annotated

from fastapi import APIRouter
from pydantic import Field

from app.services.batch import summarize_batch

router = APIRouter()


@router.post("/api/v1/summarize-batch")
async def summarize_batch_endpoint(items: Annotated[list[dict], Field(min_length=1)]) -> dict:
    """入参为漏洞条目裸数组；服务端按 20 条 / 6000 字符双阈值自动分批，
    逐批归纳后合并，避免单次 LLM 调用 Token 超限。"""
    result = await summarize_batch(items)
    return result
