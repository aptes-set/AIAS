"""Prometheus 监控指标（生产化）。

暴露 /metrics 端点供 Prometheus 抓取（compose 中仅 sentinel-net 内网可达），
记录：请求量（按方法/路由/状态码）、延迟分布、错误数、LLM 调用成功/失败数。
路径标签使用路由模板（如 /api/v1/analyze-js），避免未匹配路径造成标签基数膨胀。
"""
from __future__ import annotations

import logging
import time

from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from starlette.requests import Request
from starlette.responses import Response

logger = logging.getLogger(__name__)

REQUEST_COUNT = Counter(
    "ai_platform_requests_total",
    "AI 服务 HTTP 请求总量",
    ["method", "path", "status"],
)
REQUEST_LATENCY = Histogram(
    "ai_platform_request_latency_seconds",
    "AI 服务请求延迟分布",
    ["method", "path"],
    buckets=(0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0),
)
ERROR_COUNT = Counter(
    "ai_platform_request_errors_total",
    "AI 服务请求错误数（5xx 与异常）",
    ["method", "path"],
)
LLM_CALLS = Counter(
    "ai_platform_llm_calls_total",
    "LLM 调用统计（success/failure/disabled）",
    ["outcome"],
)
CACHE_OPS = Counter(
    "ai_platform_cache_ops_total",
    "结果缓存操作统计（hit/miss），用于计算缓存命中率",
    ["outcome"],
)

# ---------------- 多模型 Provider 指标（商业化，按提供方细分） ----------------
PROVIDER_CALLS = Counter(
    "ai_platform_provider_calls_total",
    "多模型 Provider 调用次数（按 provider/endpoint 细分）",
    ["provider", "endpoint"],
)
LLM_TOKENS = Counter(
    "ai_platform_llm_tokens_total",
    "LLM token 消耗（按 provider 与 input/output 细分，真实计量）",
    ["provider", "kind"],
)
LLM_LATENCY = Histogram(
    "ai_platform_llm_latency_seconds",
    "LLM 调用耗时分布（按 provider 细分）",
    ["provider"],
)

# ---------------- 五维一体研判体系指标（模块七监控） ----------------
DEV_MINDSET_MATCH_COUNT = Counter(
    "dev_mindset_match_count",
    "开发者思维模式匹配次数（模块一）",
)
EXPERT_SIGNAL_COUNT = Counter(
    "expert_signal_count",
    "人工研判信号转化次数（模块二）",
)
DATAFLOW_CAPTURE_COUNT = Counter(
    "dataflow_capture_count",
    "数据流分析处理次数（含关键词提取与数据流推理，模块三）",
)
PSYCHOLOGY_ANALYSIS_COUNT = Counter(
    "psychology_analysis_count",
    "心理学画像分析次数（模块四）",
)
KNOWLEDGE_CONTRIBUTION_COUNT = Counter(
    "knowledge_contribution_count",
    "知识贡献入库次数（按 outcome 细分 ingested/rejected，模块五）",
    ["outcome"],
)
AI_CODE_DETECTION_COUNT = Counter(
    "ai_code_detection_count",
    "AI 代码检测次数（模块四）",
)


def dev_mindset_match() -> None:
    """记录一次开发者思维匹配。"""
    DEV_MINDSET_MATCH_COUNT.inc()


def expert_signal() -> None:
    """记录一次人工研判信号转化。"""
    EXPERT_SIGNAL_COUNT.inc()


def dataflow_capture() -> None:
    """记录一次数据流分析处理。"""
    DATAFLOW_CAPTURE_COUNT.inc()


def psychology_analysis() -> None:
    """记录一次心理学画像分析。"""
    PSYCHOLOGY_ANALYSIS_COUNT.inc()


def knowledge_contribution(outcome: str = "ingested") -> None:
    """记录一次知识贡献入库（outcome: ingested | rejected）。"""
    KNOWLEDGE_CONTRIBUTION_COUNT.labels(outcome).inc()


def ai_code_detection() -> None:
    """记录一次 AI 代码检测。"""
    AI_CODE_DETECTION_COUNT.inc()


def cache_op(outcome: str) -> None:
    """记录缓存命中/未命中（outcome: hit | miss）。"""
    CACHE_OPS.labels(outcome).inc()


def llm_call_outcome(outcome: str) -> None:
    """记录 LLM 调用结果（outcome: success | failure | disabled）。"""
    LLM_CALLS.labels(outcome).inc()


def _route_path(request: Request) -> str:
    """优先返回路由模板（如 /api/v1/analyze-js），未匹配时返回 raw path。"""
    route = request.scope.get("route")
    return getattr(route, "path", None) or request.url.path


async def metrics_middleware(request: Request, call_next):
    """请求级指标采集中间件：计数 + 延迟 + 错误。"""
    path = _route_path(request)
    if request.url.path == "/metrics":
        # 抓取端点自身不采集，避免自指开销
        return await call_next(request)
    started = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception:
        ERROR_COUNT.labels(request.method, path).inc()
        REQUEST_COUNT.labels(request.method, path, "500").inc()
        raise
    latency = time.perf_counter() - started
    status = str(response.status_code)
    REQUEST_COUNT.labels(request.method, path, status).inc()
    REQUEST_LATENCY.labels(request.method, path).observe(latency)
    if response.status_code >= 500:
        ERROR_COUNT.labels(request.method, path).inc()
    return response


async def metrics_endpoint() -> Response:
    """Prometheus 抓取端点。"""
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)
