"""人工研判信号化接口（模块二）：
- /api/v1/convert-expert-signal  人工研判记录 → AI 可学习的结构化训练信号
"""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.services.expert_signal import convert_expert_signal

router = APIRouter()


class AttackChainStep(BaseModel):
    step: int = Field(..., ge=1, description="步骤序号（从 1 开始）")
    action: str = Field(..., min_length=1, max_length=500, description="该步骤执行的动作")
    result: str = Field(default="", max_length=500, description="该步骤的观察结果")


class KeyParam(BaseModel):
    name: str = Field(..., min_length=1, max_length=100, description="参数名")
    type: str = Field(default="other", max_length=50, description="参数类型（resource_id/session_credential/business_ref 等）")
    risk: str = Field(default="", max_length=50, description="风险标注（如 idor）")


class KeyEvidence(BaseModel):
    type: str = Field(..., min_length=1, max_length=50, description="证据类型（response_diff/status_code_diff 等）")
    description: str = Field(default="", max_length=1000, description="证据描述")


class ConvertExpertSignalRequest(BaseModel):
    """人工研判记录（与后端 expert_analysis 表结构对齐的完整 JSON）。"""
    expert_analysis_id: str = Field(default="", max_length=64, description="研判记录 ID（后端生成时回填）")
    target_url: str = Field(default="", max_length=500, description="脱敏后的目标路径")
    vuln_type: str = Field(..., min_length=2, max_length=100, description="漏洞类型（idor/privilege_escalation/logic_bypass...）")
    attack_chain: list[AttackChainStep] = Field(..., min_length=1, description="攻击链路（步骤化）")
    key_params: list[KeyParam] = Field(default_factory=list, description="关键参数标注")
    key_evidence: list[KeyEvidence] = Field(default_factory=list, description="关键证据")
    conclusion: str = Field(..., min_length=2, max_length=50, description="结论（confirmed/suspected/false_positive）")
    expert_notes: str = Field(default="", max_length=2000, description="人工补充说明")
    timestamp: str = Field(default="", max_length=40, description="研判时间（ISO8601）")


class ConvertExpertSignalResponse(BaseModel):
    signal_type: str = Field(..., description="信号类型（如 idor_attack_pattern）")
    vuln_type: str = Field(..., description="来源漏洞类型")
    abstract_pattern: str = Field(..., description="抽象攻击模式描述")
    key_indicators: list[str] = Field(default_factory=list, description="关键指标")
    test_template: str = Field(..., description="可复用测试模板")
    knowledge_refs: list[str] = Field(default_factory=list, description="知识库引用（CWE/开发者思维模式）")
    quality_score: float = Field(..., ge=0.0, le=1.0, description="信号质量评分")
    model: str
    fallback: bool = False
    elapsed_ms: int = 0


@router.post("/api/v1/convert-expert-signal", response_model=ConvertExpertSignalResponse)
async def convert_expert_signal_endpoint(req: ConvertExpertSignalRequest) -> ConvertExpertSignalResponse:
    try:
        result = await convert_expert_signal(req.model_dump())
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    return ConvertExpertSignalResponse(**result)
