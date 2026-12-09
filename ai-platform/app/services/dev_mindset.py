"""开发者思维库分析服务（模块一）。

从开发者视角理解漏洞产生的根源：根据代码特征、API 模式与框架线索，
在开发者思维知识库（knowledge/dev_mindset/，Qdrant 集合 dev_mindset）
中匹配对应的"开发者思维模式"，输出匹配模式、预判漏洞类型、风险模块与解释。

流程：缓存命中 → 混合检索知识子域 → LLM 结构化推理（可选）→
校验/归一化 → 规则兜底（模式→漏洞类型先验映射）→ 写缓存。
"""
from __future__ import annotations

import asyncio
import hashlib
import re
import time

from app.cache import cache
from app.config import settings
from app.concurrency import insight_semaphore
from app.kb.loader import load_corpus
from app.kb.retriever import HybridRetriever
from app.kb.vector_store import get_vector_store
from app.llm import llm
from app.metrics import dev_mindset_match

# 预判漏洞类型固定枚举（与规则兜底/测试对齐）
VULN_TYPES = {
    "idor",
    "privilege_escalation",
    "unauthorized_access",
    "logic_bypass",
    "injection",
    "info_disclosure",
    "insecure_config",
    "data_exposure",
    "dos",
    "other",
}

# 模式类别/标签 → 漏洞类型先验映射（LLM 不可用时的规则兜底）
TAG_VULN_MAP = {
    "authorization": "idor",
    "idor": "idor",
    "越权": "idor",
    "access-control": "idor",
    "privilege-escalation": "privilege_escalation",
    "mass-assignment": "privilege_escalation",
    "auth-bypass": "unauthorized_access",
    "unmaintained": "injection",
    "bypass": "logic_bypass",
    "client-side": "logic_bypass",
    "state-management": "logic_bypass",
    "input-validation": "injection",
    "injection": "injection",
    "sql-injection": "injection",
    "info-disclosure": "info_disclosure",
    "error-handling": "info_disclosure",
    "documentation": "unauthorized_access",
    "secret": "data_exposure",
    "hardcode": "data_exposure",
    "cleartext": "data_exposure",
    "encryption": "data_exposure",
    "pii": "data_exposure",
    "config": "insecure_config",
    "misconfiguration": "insecure_config",
    "hardening": "insecure_config",
    "rate-limit": "dos",
    "dos": "dos",
}

_API_PATH_RE = re.compile(r"/[\w\-]+(?:/[\w\-.:{}*]+)+")
# 检索召回的文档数：覆盖度高且避免噪声淹没
_TOP_K = 6
# 混合检索得分 → 匹配置信度的放大系数（BM25/向量混合分普遍偏低）
_CONFIDENCE_SCALE = 1.45
_CONFIDENCE_MAX = 0.95

SYSTEM_PROMPT = """你是资深安全研究员，正在基于"开发者思维模式知识库"从开发者视角预判目标系统可能的漏洞类型。给定输入线索（代码特征、API 模式、框架线索）与知识库匹配到的思维模式文档，推理输出一个 JSON 对象：
{
  "predicted_vuln_types": ["从枚举中选择的1-4个漏洞类型"],
  "risk_modules": ["风险最高的模块/接口路径模式，如 /api/order/**"],
  "explanation": "中文说明：为何这些开发者思维模式会导致这些漏洞，重点描述漏洞产生的根源链路"
}
predicted_vuln_types 仅允许取值：idor, privilege_escalation, unauthorized_access, logic_bypass, injection, info_disclosure, insecure_config, data_exposure, dos, other。
risk_modules 从输入的 API 模式中归纳；输入未提供路径时输出代码中可见的模块特征描述。只输出 JSON，不要输出任何其他内容。"""

# 思维子域检索器（懒初始化，进程级单例）：独立集合 + 独立语料目录
_mindset_retriever: HybridRetriever | None = None
_retriever_lock = asyncio.Lock()


async def _get_retriever() -> HybridRetriever:
    """懒初始化开发者思维库检索器：语料来自 dev_mindset 目录，向量写入独立集合。"""
    global _mindset_retriever
    if _mindset_retriever is not None:
        return _mindset_retriever
    async with _retriever_lock:
        if _mindset_retriever is None:
            corpus = load_corpus(settings.dev_mindset_dir)
            _mindset_retriever = HybridRetriever(
                store=get_vector_store(settings.dev_mindset_collection),
                corpus=corpus,
            )
    return _mindset_retriever


def invalidate_mindset_index() -> None:
    """知识库重新导入后调用，强制重建思维库索引与缓存。"""
    global _mindset_retriever
    _mindset_retriever = None


async def match_patterns(query: str, top_k: int = 3) -> list[dict]:
    """公开接口：供专家信号转化（模块二）等场景复用思维库匹配能力。"""
    query = (query or "").strip()
    if not query:
        return []
    return await _match_patterns(query[:4000], top_k=top_k)


def _cache_key(code_features: list[str], api_patterns: list[str], framework_hints: list[str]) -> str:
    raw = f"{settings.llm_model}::{sorted(code_features)}::{sorted(api_patterns)}::{sorted(framework_hints)}"
    return f"dev-mindset:{hashlib.sha256(raw.encode('utf-8')).hexdigest()}"


def _match_confidence(score: float) -> float:
    """混合检索得分映射为匹配置信度 [0,0.95]。"""
    return round(min(max(score * _CONFIDENCE_SCALE, 0.05), _CONFIDENCE_MAX), 4)


async def _match_patterns(query: str, top_k: int = _TOP_K) -> list[dict]:
    """在开发者思维库中检索匹配的思维模式，归一化为 matched_patterns 结构。"""
    retriever = await _get_retriever()
    from app.tenant import default_actor_scope

    with default_actor_scope("dev_mindset.match_patterns"):
        hits = await retriever.search(query, top_k=top_k)
    matched: list[dict] = []
    for hit in hits:
        meta = hit.metadata or {}
        confidence = _match_confidence(hit.score)
        if confidence < 0.15:
            continue
        matched.append({
            "pattern_name": str(meta.get("title") or "未命名模式"),
            "category": str(meta.get("category") or ""),
            "confidence": confidence,
            "severity": str(meta.get("severity") or ""),
            "cwe_refs": list(meta.get("cwe_refs") or []),
            "tags": [str(t) for t in (meta.get("tags") or [])],
            "evidence": (hit.text or "")[:200],
        })
    return matched


def _predicted_from_rules(matched: list[dict]) -> list[str]:
    """规则兜底：按匹配模式的 tags/title 先验映射推导预判漏洞类型。"""
    predicted: list[str] = []
    for m in matched:
        tokens = {str(t).lower() for t in (m.get("tags") or [])}
        title = str(m.get("pattern_name", "")).lower()
        for tag, vuln_type in TAG_VULN_MAP.items():
            if tag.lower() in title or tag.lower() in tokens:
                if vuln_type not in predicted:
                    predicted.append(vuln_type)
    # 无任何映射命中时默认 idor（本体系主场景）；无匹配模式返回 other
    return predicted or (["idor"] if matched else ["other"])


def _extract_risk_modules(api_patterns: list[str], matched: list[dict]) -> list[str]:
    """从输入 API 模式提取风险模块路径；无输入时降级返回匹配模式的类别特征。"""
    modules: list[str] = []
    for p in api_patterns or []:
        for path in _API_PATH_RE.findall(str(p)):
            normalized = path.rstrip("/")
            if normalized and normalized not in modules:
                modules.append(normalized)
    if modules:
        return modules[:8]
    categories = [m.get("category") for m in matched if m.get("category")]
    return [f"{c} 类模式集中区域" for c in dict.fromkeys(categories)][:4]


def _normalize_llm_result(raw: dict, matched: list[dict]) -> dict | None:
    """校验 LLM 输出，字段非法返回 None（走规则兜底）。"""
    types_raw = raw.get("predicted_vuln_types")
    if not isinstance(types_raw, list) or not types_raw:
        return None
    predicted = [t for t in types_raw if isinstance(t, str) and t in VULN_TYPES]
    if not predicted:
        return None
    modules_raw = raw.get("risk_modules")
    modules = [str(m)[:120] for m in modules_raw if isinstance(m, str) and m.strip()] if isinstance(modules_raw, list) else []
    explanation = str(raw.get("explanation") or "").strip()
    if not explanation:
        return None
    return {
        "predicted_vuln_types": predicted[:4],
        "risk_modules": modules or _extract_risk_modules([], matched),
        "explanation": explanation[:2000],
    }


async def analyze_dev_mindset(
    code_features: list[str],
    api_patterns: list[str],
    framework_hints: list[str],
) -> dict:
    """开发者思维匹配主流程：检索知识子域 → LLM 推理（可选）→ 规则兜底。"""
    started = time.monotonic()
    code_features = [str(f)[:500] for f in (code_features or []) if str(f).strip()]
    api_patterns = [str(p)[:500] for p in (api_patterns or []) if str(p).strip()]
    framework_hints = [str(h)[:200] for h in (framework_hints or []) if str(h).strip()]
    key = _cache_key(code_features, api_patterns, framework_hints)

    cached = await cache.get(key)
    if cached is not None:
        return {**cached, "cached": True, "elapsed_ms": int((time.monotonic() - started) * 1000)}

    query = "\n".join(code_features + api_patterns + framework_hints)[:4000]
    matched = await _match_patterns(query)

    result: dict | None = None
    fallback = False
    if llm.available and matched:
        docs_text = "\n".join(
            f"- [{m['pattern_name']}|{m['category']}|严重度:{m['severity']}] {m['evidence']}"
            for m in matched
        )
        user_prompt = (
            f"【代码特征】\n{chr(10).join(code_features) or '无'}\n"
            f"【API 模式】\n{chr(10).join(api_patterns) or '无'}\n"
            f"【框架线索】\n{chr(10).join(framework_hints) or '无'}\n"
            f"【知识库匹配的开发者思维模式】\n{docs_text}"
        )
        async with insight_semaphore:
            raw = await llm.chat_json(SYSTEM_PROMPT, user_prompt)
        if raw is not None:
            result = _normalize_llm_result(raw, matched)
        if result is None:
            fallback = True
    else:
        fallback = True

    if result is None:
        result = {
            "predicted_vuln_types": _predicted_from_rules(matched),
            "risk_modules": _extract_risk_modules(api_patterns, matched),
            "explanation": (
                f"基于开发者思维库匹配到 {len(matched)} 个思维模式："
                + "、".join(m["pattern_name"] for m in matched[:4])
                + "。该类模式历史上高发 "
                + "、".join(_predicted_from_rules(matched))
                + " 类漏洞，建议优先对风险模块执行越权与校验绕过测试。"
                if matched
                else "未在开发者思维库中匹配到显著模式，暂无法从开发者视角给出倾向性预判。"
            )[:2000],
        }
        fallback = True

    dev_mindset_match()
    payload = {
        "matched_patterns": matched,
        **result,
        "model": settings.llm_model if (llm.available and not fallback) else "rule-engine",
        "fallback": fallback,
        "cached": False,
        "elapsed_ms": int((time.monotonic() - started) * 1000),
    }
    await cache.set(key, {k: v for k, v in payload.items() if k not in ("cached", "elapsed_ms")})
    return payload
