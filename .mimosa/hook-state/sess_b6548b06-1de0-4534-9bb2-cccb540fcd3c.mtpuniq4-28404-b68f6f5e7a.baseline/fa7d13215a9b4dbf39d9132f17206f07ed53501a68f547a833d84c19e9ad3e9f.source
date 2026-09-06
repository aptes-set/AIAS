"""漏洞分析类接口：
- /api/v1/analyze-js（模块三：业务逻辑漏洞分析）
- /api/v1/analyze-crypto（模块四：JS 密码学审计）
- /api/v1/analyze-vuln（模块五：漏洞深度分析）
"""
from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.services.analyzer import analyze_js
from app.services.crypto_audit import analyze_crypto
from app.services.vuln_analysis import analyze_vuln

router = APIRouter()


class AnalyzeJsRequest(BaseModel):
    code_snippet: str = Field(..., min_length=1, max_length=20000, description="待分析的 JS 代码片段")
    file_path: str = Field(default="", max_length=512, description="来源文件路径")
    line_number: int | None = Field(default=None, ge=0, description="片段起始行号")
    context: str = Field(default="", max_length=8000, description="补充上下文（调用链/接口说明等）")


class AnalyzeJsResponse(BaseModel):
    risk_type: str
    confidence: float
    explanation: str
    fix_suggestion: str
    # 元数据：model=产生结果的模型（rule-engine 表示规则兜底）
    model: str
    fallback: bool = False   # True 表示 LLM 不可用/失败，结果来自规则引擎
    cached: bool = False     # True 表示命中缓存
    elapsed_ms: int = 0


@router.post("/api/v1/analyze-js", response_model=AnalyzeJsResponse)
async def analyze_js_endpoint(req: AnalyzeJsRequest) -> AnalyzeJsResponse:
    result = await analyze_js(
        code_snippet=req.code_snippet,
        file_path=req.file_path,
        line_number=req.line_number,
        context=req.context,
    )
    return AnalyzeJsResponse(**result)


class AnalyzeCryptoRequest(BaseModel):
    code_snippet: str = Field(..., min_length=1, max_length=20000, description="待审计的 JS 代码片段")
    file_path: str = Field(default="", max_length=512, description="来源文件路径")


class CryptoFinding(BaseModel):
    kind: str
    value: str


class AnalyzeCryptoResponse(BaseModel):
    algorithm: str
    key_found: bool
    key_hardcoded: bool
    iv_fixed: bool
    risk_level: str            # high | medium | low
    explanation: str
    fix_suggestion: str
    findings: list[CryptoFinding] = []
    file_path: str = ""
    model: str
    fallback: bool = False
    cached: bool = False
    elapsed_ms: int = 0


@router.post("/api/v1/analyze-crypto", response_model=AnalyzeCryptoResponse)
async def analyze_crypto_endpoint(req: AnalyzeCryptoRequest) -> AnalyzeCryptoResponse:
    result = await analyze_crypto(code_snippet=req.code_snippet, file_path=req.file_path)
    return AnalyzeCryptoResponse(**result)


class AnalyzeVulnRequest(BaseModel):
    vuln_name: str = Field(..., min_length=1, max_length=256, description="漏洞名称")
    vuln_type: str = Field(default="", max_length=64, description="漏洞类型（如 SQL注入/XSS/IDOR）")
    description: str = Field(default="", max_length=4000, description="漏洞描述")
    asset_context: str = Field(default="", max_length=2000, description="资产上下文（系统/组件/暴露面说明）")
    evidence_summary: str = Field(default="", max_length=4000, description="证据摘要（请求/响应/JS 分析结论等）")


class AnalyzeVulnResponse(BaseModel):
    vuln_name: str
    principle: str
    trigger_condition: str = ""
    risk_level: str
    risk_score: int = Field(default=5, ge=1, le=10, description="动态风险评分（1-10，结合资产/证据/攻击路径）")
    attack_path: str
    impact_scope: str
    fix_plan: str
    code_fix_suggestion: str = ""
    cwe_ref: str = ""
    knowledge_refs: list[str] = []
    model: str
    fallback: bool = False
    cached: bool = False
    elapsed_ms: int = 0


@router.post("/api/v1/analyze-vuln", response_model=AnalyzeVulnResponse)
async def analyze_vuln_endpoint(req: AnalyzeVulnRequest) -> AnalyzeVulnResponse:
    result = await analyze_vuln(
        vuln_name=req.vuln_name,
        vuln_type=req.vuln_type,
        description=req.description,
        asset_context=req.asset_context,
        evidence_summary=req.evidence_summary,
    )
    return AnalyzeVulnResponse(**result)
