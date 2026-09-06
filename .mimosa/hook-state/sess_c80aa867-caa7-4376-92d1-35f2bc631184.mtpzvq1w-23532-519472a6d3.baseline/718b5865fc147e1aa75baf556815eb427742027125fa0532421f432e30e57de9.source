"""AI 黑盒数据流追踪接口（模块三）：
- /api/v1/extract-keywords  业务关键词提取与语义标注
- /api/v1/analyze-dataflow  数据流图推理（越权风险发现与测试建议）
"""
from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.services.dataflow import analyze_dataflow, extract_keywords

router = APIRouter()


class ExtractKeywordsRequest(BaseModel):
    page_html: str = Field(default="", max_length=200000, description="页面 HTML")
    js_snippets: list[str] = Field(default_factory=list, max_length=30, description="JS 片段列表")
    requests: list[dict] = Field(default_factory=list, max_length=300, description="捕获的请求列表（url/method/params/response_body_sample）")


class KeywordItem(BaseModel):
    name: str = Field(..., description="参数/关键词名称")
    type: str = Field(..., description="参数类型（resource_id/session_credential/business_ref/state_field/pii/identity_field/other）")
    risk_level: str = Field(..., description="风险等级（none/low/medium/high）")
    evidence: str = Field(default="", description="判定依据")


class ExtractKeywordsResponse(BaseModel):
    keywords: list[KeywordItem]
    total: int
    model: str
    fallback: bool = False
    elapsed_ms: int = 0


@router.post("/api/v1/extract-keywords", response_model=ExtractKeywordsResponse)
async def extract_keywords_endpoint(req: ExtractKeywordsRequest) -> ExtractKeywordsResponse:
    if not req.page_html and not req.js_snippets and not req.requests:
        raise _unprocessable("至少提供 page_html、js_snippets、requests 之一")
    result = await extract_keywords(req.page_html, req.js_snippets, req.requests)
    return ExtractKeywordsResponse(**result)


class DataflowRequestItem(BaseModel):
    request_id: str = Field(default="", max_length=64, description="请求 ID")
    url: str = Field(..., min_length=1, max_length=2048, description="请求 URL")
    method: str = Field(default="GET", max_length=16, description="HTTP 方法")
    headers: dict = Field(default_factory=dict, description="请求头（脱敏后）")
    params: dict | list | None = Field(default=None, description="请求参数")
    response_status: int = Field(default=0, description="响应状态码")
    response_body_sample: str = Field(default="", max_length=8000, description="响应体样例")
    trigger_page: str = Field(default="", max_length=500, description="触发页面")
    source_node: str = Field(default="", max_length=200, description="来源页面节点 ID")
    target_node: str = Field(default="", max_length=200, description="目标接口节点 ID")


class AnalyzeDataflowRequest(BaseModel):
    """数据流图（节点/边/请求列表均可，至少包含 requests）+ 已提取的关键词。"""
    nodes: list[dict] = Field(default_factory=list, max_length=500, description="页面节点列表")
    requests: list[DataflowRequestItem] = Field(default_factory=list, max_length=300, description="请求边列表")
    keywords: list[dict] = Field(default_factory=list, max_length=300, description="extract-keywords 输出的关键词")


class RiskFinding(BaseModel):
    param: str
    endpoint: str
    risk_type: str = Field(..., description="风险类型（idor/privilege_escalation/unauthorized_access/logic_bypass/data_exposure）")
    confidence: float = Field(..., ge=0.0, le=1.0)
    reasoning: str = Field(..., description="推理说明")
    test_suggestion: str = Field(..., description="测试建议（可直接交给黑盒执行器）")


class AnalyzeDataflowResponse(BaseModel):
    risk_findings: list[RiskFinding]
    analyzed_requests: int
    model: str
    fallback: bool = False
    elapsed_ms: int = 0


def _unprocessable(detail: str):
    from fastapi import HTTPException

    return HTTPException(status_code=422, detail=detail)


@router.post("/api/v1/analyze-dataflow", response_model=AnalyzeDataflowResponse)
async def analyze_dataflow_endpoint(req: AnalyzeDataflowRequest) -> AnalyzeDataflowResponse:
    if not req.requests:
        raise _unprocessable("数据流图中必须包含 requests 请求列表")
    graph = {
        "nodes": req.nodes,
        "requests": [r.model_dump() for r in req.requests],
    }
    result = await analyze_dataflow(graph, req.keywords)
    return AnalyzeDataflowResponse(**result)
