"""自进化知识库接口（模块五）：
- /api/v1/ingest-contribution  接收脱敏后的用户贡献案例并入库 Qdrant
- /api/v1/knowledge-stats      知识库统计（文档数/chunk 数/覆盖漏洞类型）
"""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.services.contribution import ingest_contribution, knowledge_stats

router = APIRouter()


class ContributionRecord(BaseModel):
    """用户贡献案例（后端已完成脱敏，本服务做防御性二次脱敏）。"""
    contribution_id: str = Field(default="", max_length=64, description="贡献 ID（后端生成）")
    user_id: str = Field(default="", max_length=64, description="脱敏后的用户标识")
    vuln_type: str = Field(..., min_length=2, max_length=100, description="漏洞类型")
    target_type: str = Field(default="Web 应用", max_length=100, description="目标系统类型（如 电商系统）")
    attack_chain: list[dict] = Field(..., min_length=1, description="攻击链路（已脱敏）")
    key_params: list[dict] = Field(default_factory=list, description="关键参数（参数名/类型/风险）")
    success_evidence: str = Field(default="", max_length=4000, description="成功证据（响应差异模式描述）")
    ai_analysis_result: str = Field(default="", max_length=4000, description="AI 分析结论摘要")
    expert_confirmation: bool = Field(default=True, description="专家是否确认")
    expert_notes: str = Field(default="", max_length=2000, description="专家备注")
    contribute_time: str = Field(default="", max_length=40, description="贡献时间（ISO8601）")


class IngestContributionResponse(BaseModel):
    ingested: bool
    contribution_id: str = ""
    chunks_written: int = 0
    collection: str = ""
    reason: str = ""
    model: str
    fallback: bool = False
    elapsed_ms: int = 0


@router.post("/api/v1/ingest-contribution", response_model=IngestContributionResponse)
async def ingest_contribution_endpoint(req: ContributionRecord) -> IngestContributionResponse:
    try:
        result = await ingest_contribution(req.model_dump(), req.contribution_id or None)
    except Exception as e:  # 向量库异常统一转 500 语义，不泄露内部细节
        raise HTTPException(status_code=500, detail=f"案例入库失败：{e}")
    if not result.get("ingested"):
        # 质量门拒绝：422 携带原因（脱敏残留/字段缺失），供后端回显
        raise HTTPException(status_code=422, detail=result.get("reason") or "案例未通过质量门")
    return IngestContributionResponse(**result)


class KnowledgeStatsResponse(BaseModel):
    collections: dict = Field(..., description="各知识域统计（knowledge/dev_mindset/contributions）")
    total_chunks: int
    covered_vuln_types: list[str] = Field(default_factory=list)
    embedding_provider: str
    model: str
    fallback: bool = False
    elapsed_ms: int = 0


@router.get("/api/v1/knowledge-stats", response_model=KnowledgeStatsResponse)
async def knowledge_stats_endpoint() -> KnowledgeStatsResponse:
    result = knowledge_stats()
    return KnowledgeStatsResponse(**result)
