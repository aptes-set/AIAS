"""AI 辅助研判类接口（模块九/十/十一）：
- /api/v1/generate-rule   检测规则辅助编写
- /api/v1/summarize-scan  批量扫描结果归纳
- /api/v1/assess-authz    授权 vs 匿名响应越权研判
- /api/v1/fuse-evidence   多源证据融合置信度评分
"""
from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.services.assessment import assess_authz, fuse_evidence
from app.services.batch import summarize_scan
from app.services.rule_gen import generate_rule

router = APIRouter()


class GenerateRuleRequest(BaseModel):
    vuln_description: str = Field(..., min_length=2, max_length=2000, description="漏洞描述")
    target_type: str = Field(default="", max_length=64, description="规则作用目标（body/header/url/js/config）")


class GenerateRuleResponse(BaseModel):
    rule_name: str
    rule_type: str
    rule_content: str
    explanation: str
    target_type: str = ""
    regex_valid: bool | None = None   # regex 类型编译校验结果；其他类型为 None
    model: str
    fallback: bool = False
    elapsed_ms: int = 0


@router.post("/api/v1/generate-rule", response_model=GenerateRuleResponse)
async def generate_rule_endpoint(req: GenerateRuleRequest) -> GenerateRuleResponse:
    result = await generate_rule(vuln_description=req.vuln_description, target_type=req.target_type)
    return GenerateRuleResponse(**result)


# ---------------- 模块十：扫描任务归纳 ----------------

class ScanVulnItem(BaseModel):
    vuln_name: str = Field(..., min_length=1, max_length=256, description="漏洞名称")
    level: str | None = Field(default=None, max_length=16, description="风险等级（严重/高危/中危/低危/信息）")
    status: str | None = Field(default=None, max_length=16, description="处理状态")
    description: str | None = Field(default=None, max_length=2000, description="漏洞描述")


class SummarizeScanRequest(BaseModel):
    scan_task_id: str = Field(..., min_length=1, max_length=64, description="扫描任务 ID")
    vulnerabilities: list[ScanVulnItem] = Field(..., min_length=1, description="漏洞条目列表")


class SummarizeScanResponse(BaseModel):
    scan_task_id: str
    summary: str
    risk_distribution: dict[str, int]
    key_findings: list[str] = []
    recommendations: list[str] = []
    total: int
    batch_count: int
    model: str
    fallback: bool = False
    cached: bool = False
    elapsed_ms: int = 0


@router.post("/api/v1/summarize-scan", response_model=SummarizeScanResponse)
async def summarize_scan_endpoint(req: SummarizeScanRequest) -> SummarizeScanResponse:
    """批量扫描结果归纳（模块十）：每批不超过 20 条，结果按 scan_task_id 缓存 1 小时。"""
    result = await summarize_scan(req.scan_task_id, [item.model_dump() for item in req.vulnerabilities])
    return SummarizeScanResponse(**result)


# ---------------- 模块十一：越权研判与证据融合 ----------------

class AuthzResponseCapture(BaseModel):
    """响应捕获：status_code + body；也接受纯字符串（仅 body）。"""
    status_code: int | None = None
    body: str = ""


class AssessAuthzRequest(BaseModel):
    url: str = Field(default="", max_length=2048, description="被测请求 URL")
    method: str = Field(default="GET", max_length=16, description="HTTP 方法")
    # 兼容 dict 或纯字符串两种响应形态
    authz_response: dict | str | None = Field(default=None, description="授权会话响应捕获")
    anon_response: dict | str | None = Field(default=None, description="匿名会话响应捕获")


class AssessAuthzResponse(BaseModel):
    url: str
    method: str
    risk_type: str               # idor | privilege_escalation | unauthorized_access | none
    confidence: float
    explanation: str
    rule_verdict: dict           # 规则层预判（透明化，便于复核）
    model: str
    fallback: bool = False
    elapsed_ms: int = 0


@router.post("/api/v1/assess-authz", response_model=AssessAuthzResponse)
async def assess_authz_endpoint(req: AssessAuthzRequest) -> AssessAuthzResponse:
    result = await assess_authz(
        url=req.url,
        method=req.method,
        authz_response=req.authz_response,
        anon_response=req.anon_response,
    )
    return AssessAuthzResponse(**result)


class EvidenceItem(BaseModel):
    type: str = Field(..., min_length=1, max_length=32, description="证据类型（request/response/js_analysis/authz_compare 等）")
    data: str = Field(default="", max_length=4000, description="证据内容摘要")
    confidence: float = Field(default=0.5, ge=0.0, le=1.0, description="该证据的独立置信度")


class FuseEvidenceRequest(BaseModel):
    evidence_list: list[EvidenceItem] = Field(..., min_length=1, description="证据列表")


class FuseEvidenceResponse(BaseModel):
    fused_score: float
    risk_level: str              # high | medium | low | info
    reasoning: str
    rule_score: float
    llm_score: float | None = None
    contributions: list[dict] = []
    evidence_count: int
    model: str
    fallback: bool = False
    elapsed_ms: int = 0


@router.post("/api/v1/fuse-evidence", response_model=FuseEvidenceResponse)
async def fuse_evidence_endpoint(req: FuseEvidenceRequest) -> FuseEvidenceResponse:
    result = await fuse_evidence([item.model_dump() for item in req.evidence_list])
    return FuseEvidenceResponse(**result)
