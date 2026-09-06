"""心理学研判模型接口（模块四）：
- /api/v1/detect-ai-code                AI 生成代码检测
- /api/v1/analyze-developer-psychology  开发者心理学画像与缺陷预判
"""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.services.psychology import analyze_developer_psychology, detect_ai_code

router = APIRouter()


class DetectAiCodeRequest(BaseModel):
    code_snippet: str = Field(..., min_length=10, max_length=50000, description="代码片段（JS/Python/Java）")
    language: str = Field(default="auto", max_length=20, description="语言（auto/js/python/java）")


class AiEvidenceItem(BaseModel):
    signal: str = Field(..., description="特征信号名")
    score: float = Field(..., ge=0.0, le=1.0, description="AI 特征得分（1 为最像 AI）")


class DetectAiCodeResponse(BaseModel):
    is_ai_generated: bool
    confidence: float = Field(..., ge=0.0, le=1.0, description="AI 生成综合置信度")
    evidence: list[AiEvidenceItem] = Field(default_factory=list, description="特征证据明细")
    threshold: float = Field(..., description="判定阈值")
    elapsed_ms: int = 0


@router.post("/api/v1/detect-ai-code", response_model=DetectAiCodeResponse)
async def detect_ai_code_endpoint(req: DetectAiCodeRequest) -> DetectAiCodeResponse:
    try:
        result = detect_ai_code(req.code_snippet)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    return DetectAiCodeResponse(**result)


class AnalyzePsychologyRequest(BaseModel):
    code_snippets: list[str] = Field(..., min_length=1, max_length=50, description="人工代码片段集合（每段 ≤50000 字符）")
    repo_metadata: dict = Field(default_factory=dict, description="代码仓库元数据（commit_frequency/test_ratio/hotfix_ratio/commit_stability 等）")


class ProfileDimension(BaseModel):
    """画像维度：各维度取值为 0~1 的概率分布（0.5 为中性基线）。"""
    pass


class VulnPriority(BaseModel):
    type: str = Field(..., description="预判漏洞类型")
    probability: float = Field(..., ge=0.0, le=1.0, description="发生概率")
    reason: str = Field(..., description="理论依据（维度值 → 缺陷关联）")


class AnalyzePsychologyResponse(BaseModel):
    ai_code_ratio: float = Field(..., ge=0.0, le=1.0, description="AI 生成代码占比")
    analyzed_snippets: int
    human_snippets: int
    developer_profile: dict = Field(..., description="开发者画像（big_five/cognitive_style/achievement_motivation/time_pressure/self_efficacy）")
    profile_confidence: float = Field(..., ge=0.0, le=1.0, description="画像置信度")
    predicted_vuln_priorities: list[VulnPriority] = Field(default_factory=list, description="缺陷预判优先级（按概率排序）")
    test_recommendations: list[str] = Field(default_factory=list, description="测试建议")
    model: str
    fallback: bool = False
    elapsed_ms: int = 0


@router.post("/api/v1/analyze-developer-psychology", response_model=AnalyzePsychologyResponse)
async def analyze_developer_psychology_endpoint(req: AnalyzePsychologyRequest) -> AnalyzePsychologyResponse:
    try:
        result = analyze_developer_psychology(
            [s[:50000] for s in req.code_snippets],
            req.repo_metadata,
        )
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    return AnalyzePsychologyResponse(**result)
