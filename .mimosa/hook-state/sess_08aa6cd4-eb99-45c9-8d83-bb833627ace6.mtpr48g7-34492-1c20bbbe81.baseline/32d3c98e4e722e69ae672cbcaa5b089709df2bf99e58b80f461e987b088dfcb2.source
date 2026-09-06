"""AI 辅助研判服务（模块十一）。

- assess_authz：对比授权态与匿名态响应，规则预判（状态码/响应体相似度）+ LLM 复核，
  判定越权风险类型（idor / privilege_escalation / unauthorized_access / none）；
- fuse_evidence：多源证据加权融合 + LLM 辅助推理，输出综合置信度评分。

两个接口均为授权渗透测试场景下的研判辅助，输入为测试方已合法获得的响应数据。
"""
from __future__ import annotations

import difflib
import re
import time

from app.concurrency import chat_semaphore
from app.llm import llm

AUTHZ_SYSTEM_PROMPT = """你是授权渗透测试的越权研判专家。给定同一请求在"授权会话"与"匿名会话"下的响应对比，判断是否存在越权风险，只输出 JSON：
{
  "risk_type": "idor|privilege_escalation|unauthorized_access|none",
  "confidence": 0.0到1.0,
  "explanation": "中文说明：结合状态码与响应内容差异给出判定依据"
}
判定基准：匿名请求返回与授权请求相同/相似的业务数据 → unauthorized_access（未授权访问）；
匿名请求能访问但响应指向他人资源特征（他人 ID/数据隔离失效）→ idor；
匿名请求触达管理能力 → privilege_escalation；匿名被 401/403 正确拒绝 → none。
只输出 JSON。"""

RISK_TYPES = ("idor", "privilege_escalation", "unauthorized_access", "none")

_FUSE_SYSTEM_PROMPT = """你是安全证据研判专家。给定多条来源不同、置信度各异的证据，输出 JSON：
{
  "score": 0.0到1.0 之间的综合漏洞置信度评分,
  "reasoning": "中文推理说明：哪些证据相互印证、哪些存在冲突、综合判断依据"
}
只输出 JSON。"""

# 各证据类型的权重（模块十一）：响应类与专项比对类证据可信度更高
_EVIDENCE_WEIGHTS = {
    "request": 0.5,
    "response": 0.7,
    "payload": 0.6,
    "param": 0.4,
    "url": 0.4,
    "detail": 0.4,
    "log": 0.5,
    "js_analysis": 0.7,
    "crypto_audit": 0.8,
    "authz_compare": 0.9,
    "ai_analysis": 0.5,
}


def _capture_text(resp) -> tuple[int | None, str]:
    """归一化响应捕获：兼容 {status_code, body} 结构或纯字符串。"""
    if resp is None:
        return None, ""
    if isinstance(resp, str):
        return None, resp
    if isinstance(resp, dict):
        status = resp.get("status_code") or resp.get("status")
        try:
            status = int(status) if status is not None else None
        except (TypeError, ValueError):
            status = None
        return status, str(resp.get("body") or "")
    return None, str(resp)


def _normalize_body(body: str) -> str:
    """压缩空白后截断，降低动态内容对相似度计算的干扰。"""
    return re.sub(r"\s+", " ", body or "").strip()[:2000]


def _rule_verdict(authz_status, authz_body: str, anon_status, anon_body: str) -> dict:
    """规则层预判：状态码 + 响应体相似度（确定性，不依赖 LLM）。"""
    if authz_status is not None and not (200 <= authz_status < 300):
        return {
            "risk_type": "none",
            "confidence": 0.2,
            "explanation": f"【规则预判】授权请求本身返回 {authz_status}，比较基线无效，需先确认测试请求合法性。",
        }
    if anon_status is None:
        return {
            "risk_type": "none",
            "confidence": 0.3,
            "explanation": "【规则预判】缺少匿名响应状态码，无法进行可靠对比，请补充完整响应捕获。",
        }
    if 400 <= anon_status < 500:
        return {
            "risk_type": "none",
            "confidence": 0.85,
            "explanation": f"【规则预判】匿名请求被正确拒绝（HTTP {anon_status}），未发现未授权访问迹象。",
        }
    if 200 <= anon_status < 300:
        ratio = difflib.SequenceMatcher(
            None, _normalize_body(authz_body), _normalize_body(anon_body)
        ).ratio() if (authz_body or anon_body) else 0.0
        if ratio > 0.85:
            conf = 0.9
        elif ratio > 0.5:
            conf = 0.75
        else:
            conf = 0.6
        return {
            "risk_type": "unauthorized_access",
            "confidence": conf,
            "explanation": f"【规则预判】匿名请求返回 HTTP {anon_status}（响应相似度 {ratio:.2f}），"
                           f"未授权即可获取 {'与授权态高度一致' if ratio > 0.85 else '部分'} 业务内容，存在未授权访问风险。",
        }
    # 匿名 5xx / 3xx：信息不足
    return {
        "risk_type": "none",
        "confidence": 0.3,
        "explanation": f"【规则预判】匿名请求返回 HTTP {anon_status}，结果不具直接判定性，建议结合响应体人工复核。",
    }


async def assess_authz(url: str, method: str, authz_response, anon_response) -> dict:
    """越权研判主入口（模块十一）。"""
    started = time.monotonic()
    authz_status, authz_body = _capture_text(authz_response)
    anon_status, anon_body = _capture_text(anon_response)
    rule = _rule_verdict(authz_status, authz_body, anon_status, anon_body)

    result: dict | None = None
    fallback = False
    if llm.available:
        user_prompt = (
            f"【请求】{method or 'GET'} {url or '未知 URL'}\n"
            f"【授权态响应】HTTP {authz_status if authz_status is not None else '未知'}\n{_normalize_body(authz_body)[:1500]}\n"
            f"【匿名态响应】HTTP {anon_status if anon_status is not None else '未知'}\n{_normalize_body(anon_body)[:1500]}"
        )
        async with chat_semaphore:
            raw = await llm.chat_json(AUTHZ_SYSTEM_PROMPT, user_prompt)
        if raw is not None:
            risk_type = str(raw.get("risk_type") or "").strip()
            try:
                confidence = float(raw.get("confidence", 0))
            except (TypeError, ValueError):
                confidence = -1
            explanation = str(raw.get("explanation") or "").strip()
            if risk_type in RISK_TYPES and 0 <= confidence <= 1 and explanation:
                result = {"risk_type": risk_type, "confidence": round(confidence, 4), "explanation": explanation}
        if result is None:
            fallback = True
    else:
        fallback = True

    if result is None:
        result = {"risk_type": rule["risk_type"], "confidence": rule["confidence"], "explanation": rule["explanation"]}
        fallback = True

    return {
        "url": url or "",
        "method": method or "GET",
        **result,
        "rule_verdict": {"risk_type": rule["risk_type"], "confidence": rule["confidence"]},
        "model": llm.model_name if not fallback else "rule-engine",
        "fallback": fallback,
        "elapsed_ms": int((time.monotonic() - started) * 1000),
    }


def _weighted_score(evidences: list[dict]) -> tuple[float, list[dict]]:
    """加权平均评分：score = Σ(w_i*c_i)/Σ(w_i)，证据数 ≥3 且均分较高时给予一致性加成。"""
    weighted: float = 0.0
    total_w: float = 0.0
    contributions: list[dict] = []
    used = 0
    for ev in evidences:
        etype = str(ev.get("type") or "unknown").lower()
        try:
            conf = float(ev.get("confidence", 0.5))
        except (TypeError, ValueError):
            conf = 0.5
        conf = min(max(conf, 0.0), 1.0)
        weight = _EVIDENCE_WEIGHTS.get(etype, 0.5)
        weighted += weight * conf
        total_w += weight
        contributions.append({"type": etype, "weight": weight, "confidence": conf, "weighted": round(weight * conf, 4)})
        used += 1
    if total_w <= 0:
        return 0.0, contributions
    score = weighted / total_w
    if used >= 3 and score > 0.5:
        # 多源一致加成：最多 +0.05，且封顶 0.95
        score = min(score + 0.05, 0.95)
    return round(score, 4), contributions


def _score_to_level(score: float) -> str:
    if score >= 0.8:
        return "high"
    if score >= 0.6:
        return "medium"
    if score >= 0.4:
        return "low"
    return "info"


async def fuse_evidence(evidence_list: list[dict]) -> dict:
    """多源证据融合（模块十一）：加权规则评分 + LLM 辅助推理。"""
    started = time.monotonic()
    rule_score, contributions = _weighted_score(evidence_list)
    summary_for_llm = [
        {"type": c["type"], "confidence": c["confidence"], "data": str(evidence_list[i].get("data") or "")[:300]}
        for i, c in enumerate(contributions)
    ]

    reasoning: str | None = None
    llm_score: float | None = None
    fallback = False
    if llm.available:
        lines = "\n".join(
            f"{i + 1}. [{e['type']}|置信度{e['confidence']}] {e['data']}" for i, e in enumerate(summary_for_llm)
        ) or "（无证据）"
        async with chat_semaphore:
            raw = await llm.chat_json(_FUSE_SYSTEM_PROMPT, f"【证据列表】\n{lines}")
        if raw is not None:
            try:
                s = float(raw.get("score"))
            except (TypeError, ValueError):
                s = -1
            if 0 <= s <= 1:
                llm_score = round(s, 4)
                reasoning = str(raw.get("reasoning") or "").strip() or None
        if llm_score is None:
            fallback = True
    else:
        fallback = True

    if llm_score is not None:
        fused_score = round((rule_score + llm_score) / 2, 4)
    else:
        fused_score = rule_score
    if not reasoning:
        top = sorted(contributions, key=lambda c: c["weighted"], reverse=True)[:3]
        if top:
            basis = "、".join("{}(加权贡献 {})".format(c["type"], c["weighted"]) for c in top)
        else:
            basis = "无有效证据"
        reasoning = (
            f"【规则融合】共融合 {len(contributions)} 条证据，主要依据：{basis}。"
            "评分按证据类型加权平均计算。"
        )

    return {
        "fused_score": fused_score,
        "risk_level": _score_to_level(fused_score),
        "reasoning": reasoning[:800],
        "rule_score": rule_score,
        "llm_score": llm_score,
        "contributions": contributions,
        "evidence_count": len(evidence_list),
        "model": llm.model_name if llm_score is not None else "rule-engine",
        "fallback": fallback,
        "elapsed_ms": int((time.monotonic() - started) * 1000),
    }
