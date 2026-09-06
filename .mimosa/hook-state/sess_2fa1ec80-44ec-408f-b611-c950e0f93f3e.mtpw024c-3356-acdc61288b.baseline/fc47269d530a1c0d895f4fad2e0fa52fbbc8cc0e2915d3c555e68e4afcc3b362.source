"""AI 中台辅助研判模块（授权渗透 AI 增强）。

对接 AI 服务（FastAPI）的两个研判接口：
- /api/v1/assess-authz   ：授权态 vs 匿名态响应对比，AI 辅助判定越权风险；
- /api/v1/fuse-evidence  ：多源证据加权融合，输出综合置信度与推理说明。

设计约束：
- AI_SERVICE_URL（环境变量）为空时功能关闭，调用直接返回 None（零开销）；
- 全部调用 fail-open：连接失败/超时/非 200/解析失败一律返回 None，
  保证 AI 服务不可用时扫描主流程完全不受影响；
- 调用超时 10 秒，且仅对"候选发现"调用（次数有限），不放大扫描时长。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

import aiohttp

from config import Config

# config.py 中 Config 为实例化使用的类；引擎其他模块均从 config import Config 后自行实例化，
# 这里保持同样模式但使用模块级单例，避免每个请求重复读取环境变量。
_config = Config()

_AI_TIMEOUT = aiohttp.ClientTimeout(total=10)


def ai_enabled() -> bool:
    """AI 辅助研判是否启用（配置了 AI_SERVICE_URL）。"""
    return bool(_config.ai_service_url)


async def assess_authz(url: str, method: str,
                       authz_capture: Dict[str, Any],
                       anon_capture: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """调用 AI 越权研判：authz_capture/anon_capture 形如 {"status_code": int, "body": str}。
    返回 {"risk_type", "confidence", "explanation", ...}，失败返回 None。"""
    if not ai_enabled():
        return None
    payload = {
        "url": url or "",
        "method": method or "GET",
        "authz_response": {
            "status_code": authz_capture.get("status"),
            "body": (authz_capture.get("body") or "")[:2000],
        },
        "anon_response": {
            "status_code": anon_capture.get("status"),
            "body": (anon_capture.get("body") or "")[:2000],
        },
    }
    return await _post("/api/v1/assess-authz", payload)


async def fuse_evidence(evidence_list: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """调用 AI 多源证据融合：evidence_list 形如 [{"type","data","confidence"}]。
    返回 {"fused_score", "risk_level", "reasoning", ...}，失败返回 None。"""
    if not ai_enabled() or not evidence_list:
        return None
    payload = {"evidence_list": evidence_list[:20]}
    return await _post("/api/v1/fuse-evidence", payload)


async def _post(path: str, payload: Dict[str, Any],
                timeout_seconds: Optional[float] = None) -> Optional[Dict[str, Any]]:
    try:
        base = _config.ai_service_url.rstrip("/")
        timeout = aiohttp.ClientTimeout(total=timeout_seconds) if timeout_seconds else _AI_TIMEOUT
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(f"{base}{path}", json=payload) as resp:
                if resp.status != 200:
                    return None
                data = await resp.json(content_type=None)
                return data if isinstance(data, dict) else None
    except Exception:
        # fail-open：AI 服务异常不影响扫描主流程
        return None


# ------------------------------------------------------------------
# 五维一体研判体系新增接口（模块一/三/四，fail-open 约定与上文一致）
# ------------------------------------------------------------------

async def extract_keywords(page_html: str = "", js_snippets: Optional[List[str]] = None,
                           requests: Optional[List[Dict[str, Any]]] = None) -> Optional[Dict[str, Any]]:
    """调用 AI 业务关键词提取与语义标注（模块三 3.2）。
    返回 {"keywords": [{name, type, risk_level, evidence}], ...}，失败返回 None。"""
    if not ai_enabled():
        return None
    payload = {
        "page_html": (page_html or "")[:200000],
        "js_snippets": [s[:4000] for s in (js_snippets or [])][:30],
        "requests": list(requests or [])[:300],
    }
    return await _post("/api/v1/extract-keywords", payload)


async def analyze_dataflow(graph: Dict[str, Any],
                           keywords: Optional[List[Dict[str, Any]]] = None) -> Optional[Dict[str, Any]]:
    """调用 AI 数据流推理（模块三 3.4）：graph 为 DataflowGraph.to_ai_payload() 输出。
    返回 {"risk_findings": [{param, endpoint, risk_type, confidence, reasoning, test_suggestion}], ...}。"""
    if not ai_enabled() or not graph.get("requests"):
        return None
    payload = {
        "nodes": list(graph.get("nodes") or [])[:500],
        "requests": list(graph.get("requests") or [])[:300],
        "keywords": list(keywords or [])[:300],
    }
    return await _post("/api/v1/analyze-dataflow", payload, timeout_seconds=30)


async def analyze_dev_mindset(code_features: Optional[List[str]] = None,
                              api_patterns: Optional[List[str]] = None,
                              framework_hints: Optional[List[str]] = None) -> Optional[Dict[str, Any]]:
    """调用 AI 开发者思维匹配（模块一 1.2）。
    返回 {"matched_patterns", "predicted_vuln_types", "risk_modules", "explanation", ...}。"""
    if not ai_enabled():
        return None
    payload = {
        "code_features": list(code_features or [])[:50],
        "api_patterns": list(api_patterns or [])[:50],
        "framework_hints": list(framework_hints or [])[:30],
    }
    return await _post("/api/v1/analyze-dev-mindset", payload, timeout_seconds=30)


async def analyze_developer_psychology(code_snippets: Optional[List[str]] = None,
                                       repo_metadata: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """调用 AI 心理学画像推测（模块四 4.3）。
    返回 {"developer_profile", "predicted_vuln_priorities", "test_recommendations", ...}。"""
    if not ai_enabled():
        return None
    payload = {
        "code_snippets": [s[:6000] for s in (code_snippets or [])][:20],
        "repo_metadata": repo_metadata or {},
    }
    return await _post("/api/v1/analyze-developer-psychology", payload, timeout_seconds=30)
