"""AI 漏洞深度分析服务（模块五）：输入漏洞信息 + 资产上下文 + 证据摘要，
输出结构化解读：原理、风险等级、攻击路径推演、影响范围、分步修复方案、
代码级修复建议与 CWE 关联。

流程：知识库检索（RAG 上下文）→ LLM 结构化生成 → 字段校验 → 缓存。
缓存键：漏洞类型+描述哈希（附加名称避免同类型不同漏洞缓存碰撞），TTL 1 小时。
LLM 不可用时降级为"知识库摘录 + CWE/关键词模板"，接口契约稳定。
"""
from __future__ import annotations

import hashlib
import re
import time

from app.cache import cache
from app.config import settings
from app.concurrency import analyze_semaphore
from app.kb.retriever import SearchHit, retriever
from app.llm import llm

ANALYZE_SYSTEM_PROMPT = """你是资深 Web 安全专家。基于【知识库上下文】与漏洞信息输出 JSON 深度分析，字段如下：
{
  "principle": "漏洞产生原理与成因（中文，2~4 句）",
  "trigger_condition": "触发条件（中文：漏洞在什么前提下可被触发，如需要的权限/输入点/配置）",
  "risk_level": "严重|高危|中危|低危|信息 之一",
  "risk_score": 1到10 的整数动态风险评分（结合资产上下文、证据强度、攻击路径；与 risk_level 对应：严重9-10、高危7-8、中危4-6、低危2-3、信息1）,
  "attack_path": "攻击路径推演（中文，按 步骤1→步骤2→… 描述从入口到危害的完整可执行链路）",
  "impact_scope": "影响范围分析（中文：结合资产上下文说明受影响资产/数据/用户面）",
  "fix_plan": "标准化修复方案（中文，按 1. 2. 3. 分步骤，可执行；适配对应技术栈）",
  "code_fix_suggestion": "代码级修复建议（中文，给出 Java/Python/JS 等对应技术栈的具体编码实践或配置修改要点）",
  "cwe_ref": "最相关 CWE 编号，如 CWE-89；不确定时填空字符串"
}
只输出 JSON。风险评分需结合资产上下文与证据强度动态调整；知识库不足以确定时给出保守判断。"""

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


def _infer_meta(name: str, vuln_type: str, description: str, hits: list[SearchHit]) -> tuple[str, str]:
    """按关键词推断 (cwe_ref, risk_level)。
    优先匹配用户显式提供的字段（名称/类型/描述），无命中时才参考检索命中文本，
    避免知识库片段中的其他漏洞关键词干扰判定。"""
    explicit = f"{name} {vuln_type} {description}"
    for text in (explicit, explicit + " " + " ".join(h.text[:200] for h in hits)):
        for pattern, cwe, level in _KEYWORD_CWE:
            if re.search(pattern, text, re.IGNORECASE):
                return cwe, level
    return "", "中危"


def _extract_sections(hits: list[SearchHit], keyword: str) -> str:
    """提取"标题-正文"配对内容（正文与包含关键词的标题配对），避免摘录把标题行当结论。"""
    for h in hits:
        paragraphs = re.split(r"\n\s*\n", h.text)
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


def _cache_key(vuln_name: str, vuln_type: str, description: str, evidence_summary: str) -> str:
    # 按漏洞类型+描述哈希（规范要求）；附加名称与证据摘要避免不同漏洞命中同一缓存
    material = f"{vuln_type}|{description}|{vuln_name}|{evidence_summary}"
    digest = hashlib.sha256(f"analyze-vuln::{material}".encode("utf-8")).hexdigest()
    return f"analyze-vuln:{digest}"


# 等级 → 基准动态评分（降级模式），证据强度再加成
_LEVEL_BASE_SCORE = {"严重": 9, "高危": 8, "中危": 5, "低危": 3, "信息": 1}


def _dynamic_risk_score(risk_level: str, evidence_summary: str, asset_context: str) -> int:
    """动态风险评分（1-10）：等级基准 + 证据强度/资产上下文加成，封顶 10。"""
    score = _LEVEL_BASE_SCORE.get(risk_level, 5)
    if evidence_summary:
        score += 1  # 存在实质性证据
    if asset_context and any(k in asset_context for k in ("核心", "生产", "公网", "互联网", "支付", "用户")):
        score += 1  # 资产上下文表明高价值暴露面
    return min(score, 10)


def _normalize_llm_result(raw: dict) -> dict | None:
    """校验 LLM 输出：risk_level 枚举、必填字段非空；cwe_ref/risk_score 容错。"""
    risk = str(raw.get("risk_level") or "").strip()
    principle = str(raw.get("principle") or "").strip()
    fix_plan = str(raw.get("fix_plan") or "").strip()
    attack_path = str(raw.get("attack_path") or "").strip()
    if risk not in RISK_LEVELS or not principle or not fix_plan or not attack_path:
        return None
    try:
        risk_score = int(float(raw.get("risk_score")))
    except (TypeError, ValueError):
        risk_score = _LEVEL_BASE_SCORE.get(risk, 5)
    trigger = str(raw.get("trigger_condition") or "").strip()
    return {
        "principle": principle,
        "trigger_condition": trigger,
        "risk_level": risk,
        "risk_score": min(max(risk_score, 1), 10),
        "attack_path": attack_path,
        "impact_scope": str(raw.get("impact_scope") or "").strip(),
        "fix_plan": fix_plan,
        "code_fix_suggestion": str(raw.get("code_fix_suggestion") or "").strip(),
        "cwe_ref": str(raw.get("cwe_ref") or "").strip(),
    }


async def analyze_vuln(
    vuln_name: str,
    vuln_type: str = "",
    description: str = "",
    asset_context: str = "",
    evidence_summary: str = "",
) -> dict:
    """漏洞深度分析主入口（模块五契约）。"""
    started = time.monotonic()
    key = _cache_key(vuln_name, vuln_type, description, evidence_summary)

    cached = await cache.get(key)
    if cached is not None:
        return {**cached, "cached": True, "elapsed_ms": int((time.monotonic() - started) * 1000)}

    query = f"{vuln_name} {vuln_type} {description}".strip()
    hits = await retriever.search(query, top_k=3)
    cwe_fallback, risk_fallback = _infer_meta(vuln_name, vuln_type, description, hits)

    result: dict | None = None
    fallback = False
    if llm.available:
        context = "\n\n".join(f"[{i}] {h.text}" for i, h in enumerate(hits, 1)) if hits else "（未检索到相关内容）"
        user_prompt = (
            f"【知识库上下文】\n{context}\n\n"
            f"【漏洞名称】{vuln_name}\n"
            f"【漏洞类型】{vuln_type or '未标注'}\n"
            f"【漏洞描述】{description or '无'}\n"
            f"【资产上下文】{asset_context or '无'}\n"
            f"【证据摘要】{evidence_summary or '无'}"
        )
        async with analyze_semaphore:
            raw = await llm.chat_json(ANALYZE_SYSTEM_PROMPT, user_prompt)
        if raw is not None:
            result = _normalize_llm_result(raw)
        if result is None:
            fallback = True
    else:
        fallback = True

    if result is None:
        # 降级：知识库摘录 + CWE/关键词模板 + 动态评分
        principle = _extract_sections(hits, "原理") or _extract_sections(hits, "漏洞")
        fix_plan = (_extract_sections(hits, "修复") or _extract_sections(hits, "防御")
                    or _extract_sections(hits, "建议"))
        attack_path = (_extract_sections(hits, "检测") or _extract_sections(hits, "场景")
                       or _extract_sections(hits, "攻击"))
        impact = _extract_sections(hits, "关联") or _extract_sections(hits, "影响")
        type_label = vuln_type or vuln_name
        risk_level = risk_fallback
        result = {
            "principle": principle or "知识库中暂无该漏洞的原理说明，请人工复核。",
            "trigger_condition": f"目标存在 {type_label} 相关功能入口，且攻击者可控制相应输入或请求参数；"
                                 f"{('资产上下文：' + asset_context) if asset_context else '具体触发前提需结合资产配置人工确认'}。",
            "risk_level": risk_level,
            "risk_score": _dynamic_risk_score(risk_level, evidence_summary, asset_context),
            "attack_path": attack_path or f"攻击者定位 {type_label} 相关入口 → 构造恶意输入/请求 → 绕过预期限制 → 获取未授权数据或能力（结合资产上下文推演）。请人工确认具体链路。",
            "impact_scope": impact or f"影响 {asset_context or '相关资产'} 上使用该功能的数据与用户；具体波及面需结合资产重要性人工评估。",
            "fix_plan": fix_plan or "1. 参考 CWE 官方修复指引；2. 结合框架安全基线整改；3. 修复后回归验证。",
            "code_fix_suggestion": "",
            "cwe_ref": cwe_fallback,
        }

    payload = {
        "vuln_name": vuln_name,
        **result,
        "knowledge_refs": [h.metadata.get("title", "") for h in hits if h.metadata.get("title")],
        "model": llm.model_name if not fallback else "rule-engine",
        "fallback": fallback,
        "cached": False,
        "elapsed_ms": int((time.monotonic() - started) * 1000),
    }
    # 缓存仅存分析正文（类型+描述哈希键），元数据每次计算
    await cache.set(key, {k: v for k, v in payload.items() if k not in ("cached", "elapsed_ms")})
    return payload
