"""AI 漏洞深度分析服务（模块五 + V4 证据分析入口）。

V3 契约（/api/v1/analyze-vuln）：输入漏洞信息 + 资产上下文 + 证据摘要，
输出结构化解读：原理、风险等级、攻击路径推演、影响范围、分步修复方案、
代码级修复建议与 CWE 关联（扁平结构）。

V4 入口（analyze_vulnerability）：以 vulnerability dict + evidences +
fusion_result 的统一形态接入 Evidence Fusion 链路，内部归一到同一分析核心；
fusion_result 存在时在结果上附加 fusion_score / fusion_level。

流程：知识库检索（RAG 上下文）→ LLM 结构化生成 → 字段校验 → 模块级缓存。
LLM 不可用或输出非法时降级为"CWE/关键词规则模板"，接口契约稳定。

缓存：模块级结果缓存，键 = sha256(漏洞类型 + "::" + 描述)，命中保持首次结果。
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from typing import Any

from app.concurrency import analyze_semaphore
from app.kb.retriever import retriever
from app.llm import llm

_VULN_SYSTEM_PROMPT = """你是资深 Web 安全专家。基于【知识库上下文】与漏洞信息输出 JSON 深度分析，字段如下：
{
  "principle": "漏洞产生原理与成因（中文，2~4 句）",
  "risk_level": "严重|高危|中危|低危|信息 之一",
  "attack_path": "攻击路径推演（中文，按 步骤1→步骤2→… 描述从入口到危害的完整可执行链路）",
  "impact_scope": "影响范围分析（中文：结合资产上下文说明受影响资产/数据/用户面）",
  "fix_plan": "标准化修复方案（中文，按 1. 2. 3. 分步骤，可执行；适配对应技术栈）",
  "code_fix_suggestion": "代码级修复建议（中文，给出 Java/Python/JS 等对应技术栈的具体编码实践或配置修改要点）",
  "cwe_ref": "最相关 CWE 编号，如 CWE-89；不确定时填空字符串"
}
只输出 JSON。risk_level 必须为 严重|高危|中危|低危|信息 五档之一；知识库不足以确定时给出保守判断。"""

RISK_LEVELS = ("严重", "高危", "中危", "低危", "信息")

# CWE 关联映射（降级判定与 LLM 结果校验参考）
_KEYWORD_CWE: list[tuple[str, str, str]] = [
    (r"sql\s*注入|sqli", "CWE-89", "高危"),
    (r"远程代码执行|rce|命令执行|command.?injection", "CWE-78", "严重"),
    (r"反序列化", "CWE-502", "严重"),
    (r"ssrf|服务端请求伪造", "CWE-918", "高危"),
    (r"路径穿越|目录穿越|任意文件", "CWE-22", "高危"),
    (r"硬编码|密钥泄露|accesskey|api\s*key", "CWE-798", "高危"),
    (r"idor|不安全的直接对象", "CWE-639", "高危"),
    (r"越权|权限提升|privilege", "CWE-284", "高危"),
    (r"未授权|无鉴权|unauthorized", "CWE-306", "高危"),
    (r"xss|跨站脚本", "CWE-79", "中危"),
    (r"信息泄露|敏感信息|源码泄露", "CWE-200", "中危"),
    (r"弱口令|默认口令", "CWE-1392", "中危"),
    (r"前端校验|逻辑绕过|业务逻辑|支付", "CWE-840", "高危"),
]

# 模块级结果缓存：键 = sha256(漏洞类型::描述)，命中保持首次分析结果
_RESULT_CACHE: dict[str, dict] = {}


# ============================================================
# V4 证据归一化（SecurityEvidence 对象 / V3 dict 统一视图）
# ============================================================


def _evidence_view(evidence: Any) -> dict:
    """将证据统一为 {type, confidence, data, vuln_type} 视图，供提示词与降级分析使用。"""
    if isinstance(evidence, dict):
        etype = str(evidence.get("evidence_type") or evidence.get("type") or "unknown").lower()
        try:
            confidence = float(evidence.get("confidence", 0.0))
        except (TypeError, ValueError):
            confidence = 0.0
        data = evidence.get("data")
        if data is None:
            data = evidence.get("description") or evidence.get("payload") or evidence.get("response") or ""
        return {
            "type": etype,
            "confidence": min(max(confidence, 0.0), 1.0),
            "data": str(data)[:300],
            "vuln_type": evidence.get("vuln_type"),
        }

    etype = str(getattr(evidence, "evidence_type", "") or "unknown").lower()
    try:
        confidence = float(getattr(evidence, "confidence", 0.0))
    except (TypeError, ValueError):
        confidence = 0.0
    # 统一 schema：描述在 title，引擎原始输出在 raw_data / metadata.extra
    data = getattr(evidence, "title", None)
    if not data:
        raw = getattr(evidence, "raw_data", None)
        if isinstance(raw, dict):
            data = raw.get("legacy_data") or raw.get("data")
    if not data:
        meta = getattr(evidence, "metadata", None)
        extra = getattr(meta, "extra", None) if meta is not None else None
        if isinstance(extra, dict):
            data = extra.get("payload") or extra.get("verification") or ""
    if not data:
        data = ""
    request_obj = getattr(evidence, "request", None)
    response_obj = getattr(evidence, "response", None)
    return {
        "type": etype,
        "confidence": min(max(confidence, 0.0), 1.0),
        "data": str(data)[:300],
        "vuln_type": getattr(evidence, "vuln_type", None),
        "request": request_obj.model_dump() if hasattr(request_obj, "model_dump") else None,
        "response": response_obj.model_dump() if hasattr(response_obj, "model_dump") else None,
    }


def _hit_view(hit: Any) -> dict:
    """统一检索命中视图：兼容 V4 dict（{score, document}）与 V3 SearchHit 对象。"""
    if isinstance(hit, dict):
        doc = hit.get("document") or {}
        return {
            "text": str(doc.get("content") or doc.get("text") or ""),
            "title": str(doc.get("title") or ""),
        }
    metadata = getattr(hit, "metadata", None)
    title = ""
    if metadata is not None and hasattr(metadata, "get"):
        title = str(metadata.get("title", "") or "")
    return {"text": str(getattr(hit, "text", "") or ""), "title": title}


def _infer_meta(name: str, vuln_type: str, description: str, hits: list[dict]) -> tuple[str, str]:
    """按关键词推断 (cwe_ref, risk_level)。
    优先匹配用户显式提供的字段（名称/类型/描述），无命中时才参考检索命中文本，
    避免知识库片段中的其他漏洞关键词干扰判定。"""
    explicit = f"{name} {vuln_type} {description}"
    for text in (explicit, explicit + " " + " ".join(h["text"][:200] for h in hits)):
        for pattern, cwe, level in _KEYWORD_CWE:
            if re.search(pattern, text, re.IGNORECASE):
                return cwe, level
    return "", "中危"


def _extract_sections(hits: list[dict], keyword: str) -> str:
    """提取"标题-正文"配对内容（正文与包含关键词的标题配对），避免摘录把标题行当结论。"""
    for h in hits:
        paragraphs = re.split(r"\n\s*\n", h["text"])
        pending_heading = ""
        for para in paragraphs:
            stripped = para.strip()
            if stripped.startswith("#"):
                pending_heading = re.sub(r"^#+\s*", "", stripped.splitlines()[0]).strip()
                continue
            if not stripped:
                continue
            clean = re.sub(r"^#+\s*", "", stripped, flags=re.MULTILINE).strip()
            if (keyword in pending_heading or keyword in clean[:60]) and len(clean) >= 30:
                prefix = f"{pending_heading}：" if pending_heading else ""
                return f"{prefix}{clean}"[:600]
            pending_heading = ""
    return ""


def _cache_key(vuln_type: str, description: str) -> str:
    digest = hashlib.sha256(f"{vuln_type}::{description}".encode("utf-8")).hexdigest()
    return f"vuln-analysis:{digest}"


def _normalize_llm_result(raw: dict) -> dict | None:
    """校验 LLM 输出：risk_level 必须为五档之一，核心字段非空；仅保留白名单字段。"""
    risk = str(raw.get("risk_level") or "").strip()
    principle = str(raw.get("principle") or "").strip()
    fix_plan = str(raw.get("fix_plan") or "").strip()
    attack_path = str(raw.get("attack_path") or "").strip()
    if risk not in RISK_LEVELS or not principle or not fix_plan or not attack_path:
        return None
    return {
        "principle": principle,
        "risk_level": risk,
        "attack_path": attack_path,
        "impact_scope": str(raw.get("impact_scope") or "").strip(),
        "fix_plan": fix_plan,
        "code_fix_suggestion": str(raw.get("code_fix_suggestion") or "").strip(),
        "cwe_ref": str(raw.get("cwe_ref") or "").strip(),
    }


async def analyze_vulnerability(
    vulnerability: dict | None = None,
    evidences: list[Any] | None = None,
    fusion_result: dict | None = None,
    context: dict | None = None,
) -> dict:
    """漏洞深度分析主入口（模块五契约；V4 Evidence Fusion 链路复用同一核心）。

    vulnerability: 漏洞基础信息（vuln_name/vuln_type/description/asset_context/evidence_summary）
    evidences:     V4 SecurityEvidence 列表或 V3 dict 列表（自动归一为证据摘要）
    fusion_result: Evidence Fusion 输出（存在时附加 fusion_score / fusion_level）
    context:       资产上下文补充
    """
    started = time.monotonic()
    vulnerability = vulnerability or {}
    vuln_name = str(vulnerability.get("vuln_name") or "")
    vuln_type = str(vulnerability.get("vuln_type") or "")
    description = str(vulnerability.get("description") or "")
    asset_context = str(vulnerability.get("asset_context") or "")
    evidence_summary = str(vulnerability.get("evidence_summary") or "")

    # V4 证据链自动归纳为证据摘要（显式 evidence_summary 优先）；
    # 纯 V4 调用（未提供漏洞类型/描述）时由证据补齐，避免缓存键塌缩到同一条目
    views = [_evidence_view(item) for item in (evidences or [])]
    if views:
        if not evidence_summary:
            evidence_summary = "；".join(
                f"[{v['type']}|{v['confidence']:.2f}] {v['data']}" for v in views if v["data"]
            )[:2000]
        if not vuln_type:
            vuln_type = next((str(v["vuln_type"]) for v in views if v.get("vuln_type")), "")
        if not description:
            description = evidence_summary[:500]
    if context and not asset_context:
        asset_context = json.dumps(context, ensure_ascii=False)[:500] if isinstance(context, dict) else str(context)

    key = _cache_key(vuln_type, description)
    cached_payload = _RESULT_CACHE.get(key)
    if cached_payload is not None:
        # 命中保持首次结果；cached/elapsed_ms/fusion 字段按当次调用计算
        result = {**cached_payload, "cached": True, "elapsed_ms": int((time.monotonic() - started) * 1000)}
        if fusion_result:
            result["fusion_score"] = fusion_result.get("score")
            result["fusion_level"] = fusion_result.get("level")
        return result

    query = f"{vuln_name} {vuln_type} {description}".strip()
    from app.tenant import default_actor_scope

    with default_actor_scope("vuln_analysis.retrieve"):
        raw_hits = await retriever.search(query, top_k=3) or []
    hits = [_hit_view(h) for h in raw_hits if _hit_view(h)["text"]]
    cwe_fallback, risk_fallback = _infer_meta(vuln_name, vuln_type, description, hits)

    result: dict | None = None
    fallback = False
    if llm.available:
        kb_context = "\n\n".join(f"[{i}] {h['text']}" for i, h in enumerate(hits, 1)) if hits else "（未检索到相关内容）"
        user_payload = {
            "知识库上下文": kb_context,
            "漏洞名称": vuln_name or "未命名",
            "漏洞类型": vuln_type or "未标注",
            "漏洞描述": description or "无",
            "资产上下文": asset_context or "无",
            "证据摘要": evidence_summary or "无",
        }
        async with analyze_semaphore:
            raw = await llm.chat_json(_VULN_SYSTEM_PROMPT, user_payload)
        if raw is not None:
            result = _normalize_llm_result(raw)
        if result is None:
            fallback = True
    else:
        fallback = True

    if result is None:
        # 降级：CWE/关键词规则模板 + 知识库摘录，保证核心字段均为非空中文
        principle = _extract_sections(hits, "原理") or _extract_sections(hits, "漏洞")
        fix_plan = (_extract_sections(hits, "修复") or _extract_sections(hits, "防御")
                    or _extract_sections(hits, "建议"))
        attack_path = (_extract_sections(hits, "检测") or _extract_sections(hits, "场景")
                       or _extract_sections(hits, "攻击"))
        impact = _extract_sections(hits, "关联") or _extract_sections(hits, "影响")
        type_label = vuln_type or vuln_name or "未知漏洞"
        result = {
            "principle": principle or f"{type_label}的成因是目标应用未对用户可控输入做充分校验或转义，"
                                      "攻击者可借此改变应用预期行为；知识库中暂无更详细的原理说明，请人工复核。",
            "risk_level": risk_fallback,
            "attack_path": attack_path or f"攻击者定位 {type_label} 相关入口 → 构造恶意输入/请求 → 绕过预期限制 → "
                                          "获取未授权数据或能力（结合资产上下文推演）。请人工确认具体链路。",
            "impact_scope": impact or f"影响 {asset_context or '相关资产'} 上使用该功能的数据与用户；"
                                      "具体波及面需结合资产重要性人工评估。",
            "fix_plan": fix_plan or "1. 参考 CWE 官方修复指引；2. 结合框架安全基线整改；3. 修复后回归验证。",
            "code_fix_suggestion": "",
            "cwe_ref": cwe_fallback,
        }

    payload = {
        "vuln_name": vuln_name,
        **result,
        "knowledge_refs": [h["title"] for h in hits if h["title"]],
        "model": llm.model_name if not fallback else "rule-engine",
        "fallback": fallback,
        "cached": False,
        "elapsed_ms": int((time.monotonic() - started) * 1000),
    }
    # V4：融合结果置信度透出（不落入缓存，命中时按当次调用附加）
    if fusion_result:
        payload["fusion_score"] = fusion_result.get("score")
        payload["fusion_level"] = fusion_result.get("level")
    _RESULT_CACHE[key] = {
        k: v for k, v in payload.items() if k not in ("cached", "elapsed_ms", "fusion_score", "fusion_level")
    }
    return payload


async def analyze_batch(
    vulnerabilities: list[dict],
    context: dict | None = None,
) -> list[dict]:
    """批量漏洞深度分析（V4）：逐条复用 analyze_vulnerability 核心。"""
    results = []
    for vuln in vulnerabilities:
        results.append(await analyze_vulnerability(vulnerability=vuln, context=context))
    return results
