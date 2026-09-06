"""开发者思维库接口（模块一）：
- /api/v1/analyze-dev-mindset  开发者思维模式匹配与漏洞预判
"""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.services.dev_mindset import analyze_dev_mindset

router = APIRouter()


class DevMindsetItem(BaseModel):
    """单个特征线索：代码特征/API 模式/框架线索均为字符串列表项。"""
    value: str = Field(..., min_length=1, max_length=500, description="线索内容")


class AnalyzeDevMindsetRequest(BaseModel):
    code_features: list[str] = Field(default_factory=list, max_length=50, description="代码特征列表（如：Controller 无权限注解、前端隐藏按钮）")
    api_patterns: list[str] = Field(default_factory=list, max_length=50, description="API 模式列表（如：GET /api/order/detail?id=123）")
    framework_hints: list[str] = Field(default_factory=list, max_length=30, description="框架线索列表（如：Spring Boot / Vue3 SPA）")


class MatchedPattern(BaseModel):
    pattern_name: str = Field(..., description="匹配的开发者思维模式名称")
    category: str = Field(default="", description="模式类别（工程妥协/业务压力/屎山代码等）")
    confidence: float = Field(..., ge=0.0, le=1.0, description="匹配置信度")
    severity: str = Field(default="", description="模式严重度")
    cwe_refs: list[str] = Field(default_factory=list, description="关联 CWE 编号")
    tags: list[str] = Field(default_factory=list, description="模式标签")
    evidence: str = Field(default="", description="匹配证据（知识库片段摘录）")


class AnalyzeDevMindsetResponse(BaseModel):
    matched_patterns: list[MatchedPattern] = Field(default_factory=list, description="匹配的开发者思维模式")
    predicted_vuln_types: list[str] = Field(default_factory=list, description="预判漏洞类型（固定枚举）")
    risk_modules: list[str] = Field(default_factory=list, description="风险模块/接口路径")
    explanation: str = Field(..., description="推理说明")
    model: str
    fallback: bool = False   # True 表示 LLM 不可用/失败，结果来自规则引擎
    cached: bool = False
    elapsed_ms: int = 0


@router.post("/api/v1/analyze-dev-mindset", response_model=AnalyzeDevMindsetResponse)
async def analyze_dev_mindset_endpoint(req: AnalyzeDevMindsetRequest) -> AnalyzeDevMindsetResponse:
    if not req.code_features and not req.api_patterns and not req.framework_hints:
        raise HTTPException(status_code=422, detail="至少提供一项输入线索（code_features/api_patterns/framework_hints）")
    result = await analyze_dev_mindset(
        code_features=req.code_features,
        api_patterns=req.api_patterns,
        framework_hints=req.framework_hints,
    )
    return AnalyzeDevMindsetResponse(**result)
