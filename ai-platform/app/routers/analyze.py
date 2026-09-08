"""漏洞分析类接口：
- /api/v1/analyze-js（模块三：业务逻辑漏洞分析）
- /api/v1/analyze-crypto（模块四：JS 密码学审计）
- /api/v1/analyze-vuln（模块五：漏洞深度分析）
- /api/v1/analyze-evidence（V4：统一证据研判入口）
"""
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.services.analyzer import analyze_js
from app.services.crypto_audit import analyze_crypto
from app.services.assessment import fuse_evidence
from app.services.evidence_adapter import adapt_batch
from app.services.vuln_analysis import analyze_vulnerability

router = APIRouter(
    prefix="/api/v1",
    tags=["AI Analyze"],
)


class JSAnalyzeRequest(BaseModel):
    code_snippet: str = Field(..., min_length=1, description="待分析的 JS 代码片段")
    file_path: str = Field(default="", description="来源文件路径")
    line_number: int | None = Field(default=None, description="片段起始行号")
    context: str | dict | None = Field(default=None, description="补充上下文（调用链/接口说明等）")


@router.post("/analyze-js")
async def analyze_js_endpoint(request: JSAnalyzeRequest):
    """JS 业务逻辑漏洞分析（模块三，V3 扁平契约）。"""
    result = await analyze_js(
        code_snippet=request.code_snippet,
        file_path=request.file_path,
        line_number=request.line_number,
        context=request.context,
    )
    return result


class CryptoAnalyzeRequest(BaseModel):
    code_snippet: str = Field(..., min_length=1, description="待审计的 JS 代码片段")
    file_path: str = Field(default="", description="来源文件路径")
    context: dict | None = Field(default=None, description="补充上下文")


@router.post("/analyze-crypto")
async def analyze_crypto_endpoint(request: CryptoAnalyzeRequest):
    """JS 密码学审计（模块四，V3 扁平契约）。"""
    result = await analyze_crypto(request.code_snippet, asset=request.file_path or None)
    return result


class VulnAnalyzeRequest(BaseModel):
    vuln_name: str = Field(..., min_length=1, description="漏洞名称")
    vuln_type: str = Field(default="", description="漏洞类型（如 SQL注入/XSS/IDOR）")
    description: str = Field(default="", description="漏洞描述")
    asset_context: str = Field(default="", description="资产上下文（系统/组件/暴露面说明）")
    evidence_summary: str = Field(default="", description="证据摘要（请求/响应/JS 分析结论等）")
    context: dict | None = Field(default=None, description="补充上下文")


@router.post("/analyze-vuln")
async def analyze_vuln_endpoint(request: VulnAnalyzeRequest):
    """漏洞深度分析（模块五，V3 扁平契约）。"""
    result = await analyze_vulnerability(
        vulnerability={
            "vuln_name": request.vuln_name,
            "vuln_type": request.vuln_type,
            "description": request.description,
            "asset_context": request.asset_context,
            "evidence_summary": request.evidence_summary,
        },
        evidences=[],
        fusion_result=None,
        context=request.context,
    )
    return result


# =====================================================
# V4 Unified Evidence Analysis
# =====================================================


class EvidenceAnalyzeRequest(BaseModel):
    evidences: list[Any] = Field(..., description="扫描引擎结果 / V3 证据列表")
    context: dict | None = Field(default=None, description="资产/攻击链上下文")


@router.post("/analyze-evidence")
async def analyze_evidence(request: EvidenceAnalyzeRequest):
    """V4 统一安全研判入口：

    Plugin Result → Evidence Adapter → Fusion Engine → Vulnerability AI Analysis
    """
    # 1. 扫描引擎结果转 SecurityEvidence
    evidences = adapt_batch(request.evidences)

    # 2. 多源证据融合
    fusion_result = await fuse_evidence(evidences, context=request.context)

    # 3. 漏洞深度分析
    vuln_result = await analyze_vulnerability(
        evidences=evidences,
        fusion_result=fusion_result,
        context=request.context,
    )

    return {
        "success": True,
        "fusion": fusion_result,
        "analysis": vuln_result,
    }
