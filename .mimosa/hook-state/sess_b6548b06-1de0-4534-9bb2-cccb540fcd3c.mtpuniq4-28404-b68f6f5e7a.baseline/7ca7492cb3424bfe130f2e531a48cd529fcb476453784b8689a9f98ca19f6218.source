"""AI 黑盒数据流追踪与测试执行（模块三 3.5 / 模块四 4.4）。

从 AuthorizedPentestEngine 拆分的独立模块，职责：

1. 数据流完整链路编排：捕获（Playwright 或注入请求）→ AI 关键词提取 →
   数据流图构建 → AI 推理（analyze-dataflow）→ 测试建议；
2. 心理学画像驱动优先级（模块四 4.4）：画像缺陷概率与建议置信度加权重排；
3. 黑盒测试执行：逐条把 AI 测试建议落地为"替换资源 ID"的 HTTP 请求，
   复用引擎的授权/匿名双会话与四段对照（含 AI assess-authz 复核）。

全部环节 fail-open：AI 中台不可用时对应结果字段为空列表，不影响常规渗透探测。
"""
from __future__ import annotations

import asyncio
import re
import uuid as uuid_lib
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse, parse_qs, urlencode, urlunparse, urljoin

from core import ai_assist
from core.dataflow_capture import DataflowCapture
from core.dataflow_graph import DataflowGraph
from utils.logger import get_logger

logger = get_logger(__name__)

# 路径尾部资源 ID（数字）检测：测试 URL 构造用
_PATH_ID_RE = re.compile(r"/(\d{1,10})(?=/?(?:[?#]|$))")
_UUID_RE = re.compile(
    r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})")


def shift_id_static(original: str) -> Optional[str]:
    """模块级 ID 相邻值替换：数字偶+1/奇-1；UUID 确定性派生（可复现）。"""
    if original and original.isdigit():
        value = int(original)
        return str(value + 1) if value % 2 == 0 else str(value - 1)
    if original and re.fullmatch(
            r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", original):
        namespace = uuid_lib.UUID("6ba7b810-9dad-11d1-80b4-00c04fd430c8")
        return str(uuid_lib.uuid5(namespace, original))
    return None


async def run_ai_blackbox_flow(engine, session, anon_session, session_info,
                               base_url: str, options: Dict[str, Any],
                               timeout: float) -> Dict[str, Any]:
    """AI 黑盒测试完整链路入口（由 AuthorizedPentestEngine.scan 委托调用）。

    options 开关：
      - enable_ai_dataflow：启用完整链路（捕获→关键词→图→AI 推理→黑盒执行）；
      - ai_test_suggestions：直接注入 AI 推理结果（跳过捕获与推理环节）；
      - captured_requests / page_html：离线注入已捕获数据（无浏览器环境）；
      - psychology_profile：已算好的心理学画像（模块四输出）；
      - code_snippets / repo_metadata：现算心理学画像所需材料；
      - ai_blackbox_max_tests：黑盒执行条数上限（默认 10）。

    返回结构（全环节 fail-open，AI 不可用时对应字段为空）：
      {
        "findings": [...],            # 黑盒测试确认的漏洞发现（与旧返回值一致）
        "dataflow_findings": [...],   # AI 数据流推理的 risk_findings
        "keywords": [...],            # AI 提取的关键词
        "suggestions_total": int,     # AI 建议总数
        "capture_enabled": bool,      # 本次是否成功捕获浏览器数据流
      }
    """
    suggestions: List[Dict[str, Any]] = list(options.get("ai_test_suggestions") or [])
    keywords: List[Dict[str, Any]] = []
    dataflow_findings: List[Dict[str, Any]] = []
    capture_enabled = False

    if options.get("enable_ai_dataflow") and not suggestions:
        capture = await DataflowCapture().capture(base_url, {
            "token": options.get("token"),
            "cookie": options.get("cookie"),
            "captured_requests": options.get("captured_requests"),
            "page_html": options.get("page_html", ""),
        })
        capture_enabled = bool(capture.get("enabled"))
        if not capture.get("requests"):
            logger.info(f"AI 数据流追踪：无可用请求数据（enabled={capture.get('enabled')}）")
            return {"findings": [], "dataflow_findings": [], "keywords": [],
                    "suggestions_total": 0, "capture_enabled": capture_enabled}
        graph = DataflowGraph(capture["requests"])
        kw_result = await ai_assist.extract_keywords(
            page_html=capture.get("page_html", ""),
            requests=capture["requests"])
        keywords = list((kw_result or {}).get("keywords") or [])
        ai_result = await ai_assist.analyze_dataflow(graph.to_ai_payload(keywords), keywords)
        dataflow_findings = list((ai_result or {}).get("risk_findings") or [])
        suggestions = list(dataflow_findings)
        if not suggestions:
            logger.info("AI 数据流推理未给出测试建议，跳过黑盒执行")

    # 心理学画像驱动的优先级排序（模块四 4.4）
    profile = options.get("psychology_profile")
    if not profile and (options.get("code_snippets") or options.get("repo_metadata")):
        profile = await ai_assist.analyze_developer_psychology(
            code_snippets=options.get("code_snippets"),
            repo_metadata=options.get("repo_metadata"))
    if profile:
        suggestions = prioritize_by_psychology(suggestions, profile)

    findings = await execute_blackbox_tests(engine, session, anon_session, session_info,
                                            base_url, suggestions, options, timeout)
    return {
        "findings": findings,
        "dataflow_findings": dataflow_findings,
        "keywords": keywords,
        "suggestions_total": len(suggestions),
        "capture_enabled": capture_enabled,
    }


def prioritize_by_psychology(suggestions: List[Dict[str, Any]],
                             profile: Dict[str, Any]) -> List[Dict[str, Any]]:
    """按心理学画像重排测试建议：建议置信度（0.6）与画像缺陷概率（0.4）加权。

    画像来自 AI 中台 analyze-developer-psychology，predicted_vuln_priorities
    形如 [{"type": "idor", "probability": 0.75, "reason": "..."}]。
    """
    if not profile:
        return suggestions
    priorities = profile.get("predicted_vuln_priorities") or []
    prob_map: Dict[str, float] = {}
    for item in priorities:
        try:
            prob_map[str(item.get("type") or "")] = float(item.get("probability") or 0.0)
        except (TypeError, ValueError):
            continue
    if not prob_map:
        return suggestions

    def score(s: Dict[str, Any]) -> float:
        try:
            base = float(s.get("confidence") or 0.5)
        except (TypeError, ValueError):
            base = 0.5
        return base * 0.6 + prob_map.get(str(s.get("risk_type") or ""), 0.5) * 0.4

    ordered = sorted(suggestions, key=score, reverse=True)
    logger.info(f"心理学画像已重排测试优先级："
                f"{[(s.get('risk_type'), round(score(s), 3)) for s in ordered[:5]]}")
    return ordered


async def execute_blackbox_tests(engine, session, anon_session, session_info,
                                 base_url: str, suggestions: List[Dict[str, Any]],
                                 options: Dict[str, Any], timeout: float) -> List[Dict[str, Any]]:
    """黑盒测试执行器：AI 建议落地为请求（模块三 3.5）。

    每条建议构造"替换资源 ID"的测试 URL，交由引擎的 _compare_access 执行
    四段对照（必然不存在基线 → 授权态替换 ID → 匿名态对照 → AI assess-authz
    复核），自动收集响应差异并输出统一漏洞发现。并发限制 2，避免放大目标压力。
    """
    findings: List[Dict[str, Any]] = []
    try:
        max_tests = int(options.get("ai_blackbox_max_tests", 10))
    except (TypeError, ValueError):
        max_tests = 10
    sem = asyncio.Semaphore(2)
    min_confidence = float(options.get("idor_min_confidence", 0.6))
    similarity_threshold = float(options.get("similarity_threshold", 0.92))

    async def execute_one(suggestion: Dict[str, Any]):
        async with sem:
            alt_url = build_test_url(base_url, suggestion)
            if not alt_url:
                return
            param = suggestion.get("param") or ""
            risk_type = suggestion.get("risk_type") or "idor"
            desc = f"AI 数据流推理建议（{risk_type}，param={param}）"
            finding = await engine._compare_access(
                session, anon_session, session_info, alt_url, timeout,
                desc, similarity_threshold, min_confidence)
            if finding and isinstance(finding.get("evidence"), dict):
                # 记录 AI 建议来源与推理链，供前端"数据流分析"标签页展示
                finding["evidence"]["ai_blackbox"] = {
                    "param": param,
                    "risk_type": risk_type,
                    "ai_confidence": suggestion.get("confidence"),
                    "reasoning": (suggestion.get("reasoning") or "")[:300],
                    "test_suggestion": (suggestion.get("test_suggestion") or "")[:300],
                }
                finding["evidence"]["type"] = "ai_blackbox_idor"
                findings.append(finding)

    await asyncio.gather(*[execute_one(s) for s in suggestions[:max_tests]],
                         return_exceptions=True)
    return findings


def build_test_url(base_url: str, suggestion: Dict[str, Any]) -> Optional[str]:
    """由测试建议构造测试 URL（纯 urllib 字符串重组，无任何数据库语义）。

    优先使用建议携带的原始请求 URL（request_url/url），对 param 查询参数或
    路径尾部数字/UUID 做"替换为相邻值"处理；否则按 endpoint 拼接参数构造。
    """
    endpoint = str(suggestion.get("endpoint") or "")
    param = str(suggestion.get("param") or "")
    if not endpoint and not suggestion.get("request_url") and not suggestion.get("url"):
        return None
    # endpoint 形如 "GET /api/order/detail" 或完整 URL
    path_or_url = endpoint.split(" ", 1)[-1].strip()
    if path_or_url.startswith("http"):
        target = path_or_url
    else:
        target = urljoin(base_url, path_or_url)
    original = str(suggestion.get("request_url") or suggestion.get("url") or target)
    parsed = urlparse(original)
    if not parsed.netloc:
        parsed = urlparse(urljoin(base_url, original))
    parts = list(parsed)

    # 1) 查询串中替换目标参数
    qs = parse_qs(parsed.query)
    if param and param in qs:
        shifted = shift_id_static(qs[param][0]) or "2"
        flat = {k: v[0] for k, v in qs.items()}
        flat[param] = shifted
        parts[4] = urlencode(flat)
        return urlunparse(tuple(parts))

    # 2) 路径尾部数字 / UUID 替换
    if _PATH_ID_RE.search(parsed.path) or "id" in param.lower():
        new_path = _PATH_ID_RE.sub(
            lambda m: "/" + (shift_id_static(m.group(1)) or m.group(1)),
            parsed.path)
        if new_path == parsed.path and _UUID_RE.search(parsed.path):
            new_path = _UUID_RE.sub(
                lambda m: shift_id_static(m.group(1)) or m.group(1),
                parsed.path, count=1)
        if new_path != parsed.path:
            parts[2] = new_path
            return urlunparse(tuple(parts))

    # 3) 无可替换位置：追加目标参数（值与原值必然不同，由服务端决定如何消费）
    if param:
        flat = {k: v[0] for k, v in qs.items()}
        flat[param] = "2"
        parts[4] = urlencode(flat)
        return urlunparse(tuple(parts))
    return original if original.startswith("http") else None
