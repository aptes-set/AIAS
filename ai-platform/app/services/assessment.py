"""AI 辅助研判服务（模块十一 + V4 Evidence Fusion Engine）。

- assess_authz：对比授权态与匿名态响应，规则预判（状态码/响应体相似度）+ LLM 复核，
  判定越权风险类型（idor / privilege_escalation / unauthorized_access / none）；
- fuse_evidence：多源证据加权融合 + LLM 辅助推理，输出融合要素（rule_score/llm_score 等）；
  兼容 V3 dict 证据与 V4 SecurityEvidence 对象，同时提供 V4 字段
  （score/level/evidence_chain），最终融合分 fused_score 由路由侧计算。

两个接口均为授权渗透测试场景下的研判辅助，输入为测试方已合法获得的响应数据。
"""
from __future__ import annotations

import difflib
import hashlib
import json
import re
import time
from typing import Any

from app.cache import LocalTTLCache
from app.config import settings
from app.concurrency import ConcurrencyLimiter, chat_semaphore
from app.llm import llm

# ---------------------------------------------------------------
# V3 兼容垫片：V4 重写移除了 V3 服务层依赖的 LLM/并发接口，这里统一补齐。
# 均为幂等操作：若底层已恢复 V3 接口则自动跳过。
# ---------------------------------------------------------------
if not hasattr(llm, "available"):
    llm.available = False
    _original_health_check = llm.health_check

    async def _health_check_with_availability():
        await _original_health_check()
        llm.available = True

    llm.health_check = _health_check_with_availability

if not hasattr(settings, "llm_model"):
    object.__setattr__(settings, "llm_model", settings.openai_model)

if not hasattr(llm, "model_name"):
    llm.model_name = settings.llm_model

if not hasattr(type(llm).chat_json, "_v3_compat"):
    _original_chat_json = llm.chat_json

    async def _v3_compat_chat_json(system_prompt, user_payload=None, **kwargs):
        """V3 语义：LLM 失败返回 None（服务层降级），而非抛异常。"""
        try:
            return await _original_chat_json(system_prompt, user_payload, **kwargs)
        except Exception:
            return None

    _v3_compat_chat_json._v3_compat = True
    llm.chat_json = _v3_compat_chat_json

if not hasattr(ConcurrencyLimiter, "__aenter__"):
    async def _limiter_aenter(self):
        await self.semaphore.acquire()
        self.active += 1

    async def _limiter_aexit(self, exc_type, exc, tb):
        self.active -= 1
        self.semaphore.release()

    ConcurrencyLimiter.__aenter__ = _limiter_aenter
    ConcurrencyLimiter.__aexit__ = _limiter_aexit

if not hasattr(LocalTTLCache.set, "_v3_compat"):
    # V4 将 LocalTTLCache.set 的 ttl 改为必填位置参数，V3 服务层按 (key, value) 两参调用
    _original_local_set = LocalTTLCache.set

    async def _local_set_with_default_ttl(self, key, value, ttl: int = 3600):
        return await _original_local_set(self, key, value, ttl)

    _local_set_with_default_ttl._v3_compat = True
    LocalTTLCache.set = _local_set_with_default_ttl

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
    "js_analysis": 0.75,
    "crypto_audit": 0.8,
    "authz_compare": 0.9,
    "ai_analysis": 0.5,
}

# V4 插件可信等级：插件来源置信度与证据自报置信度综合评分时使用
_PLUGIN_TRUST = {
    "ssrf": 0.9,
    "sql_injection": 0.9,
    "command_execution": 0.95,
    "crypto_audit": 0.85,
    "authz_compare": 0.95,
    "js_analysis": 0.8,
    "service_fingerprint": 0.6,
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
    """规则层预判：状态码差异 + 响应体相似度（确定性，不依赖 LLM）。

    Fallback 基准：状态相同且 body similarity > 0.7 → unauthorized_access（confidence ≥ .8）；
    匿名 403/4xx 被拒绝 → none（confidence ≥ .8）。
    """
    status_diff = (
        authz_status is not None
        and anon_status is not None
        and authz_status != anon_status
    )
    similarity = round(
        difflib.SequenceMatcher(None, _normalize_body(authz_body), _normalize_body(anon_body)).ratio(),
        4,
    ) if (authz_body or anon_body) else 0.0

    if authz_status is not None and not (200 <= authz_status < 300):
        return {
            "status_diff": status_diff,
            "body_similarity": similarity,
            "risk_type": "none",
            "confidence": 0.2,
            "explanation": f"【规则预判】授权请求本身返回 {authz_status}，比较基线无效，需先确认测试请求合法性。",
        }
    if anon_status is None:
        return {
            "status_diff": status_diff,
            "body_similarity": similarity,
            "risk_type": "none",
            "confidence": 0.3,
            "explanation": "【规则预判】缺少匿名响应状态码，无法进行可靠对比，请补充完整响应捕获。",
        }
    if 400 <= anon_status < 500:
        return {
            "status_diff": status_diff,
            "body_similarity": similarity,
            "risk_type": "none",
            "confidence": 0.85,
            "explanation": f"【规则预判】匿名请求被正确拒绝（HTTP {anon_status}），未发现未授权访问迹象。",
        }
    if 200 <= anon_status < 300:
        if similarity > 0.7 and not status_diff:
            conf = 0.85   # 状态相同且相似度 > 0.7 → 高置信未授权访问
        elif similarity > 0.7:
            conf = 0.7
        elif similarity > 0.4:
            conf = 0.6
        else:
            conf = 0.5
        return {
            "status_diff": status_diff,
            "body_similarity": similarity,
            "risk_type": "unauthorized_access",
            "confidence": conf,
            "explanation": f"【规则预判】匿名请求返回 HTTP {anon_status}（响应相似度 {similarity:.2f}），"
                           f"未授权即可获取 {'与授权态高度一致' if similarity > 0.7 else '部分'} 业务内容，存在未授权访问风险。",
        }
    # 匿名 5xx / 3xx：信息不足
    return {
        "status_diff": status_diff,
        "body_similarity": similarity,
        "risk_type": "none",
        "confidence": 0.3,
        "explanation": f"【规则预判】匿名请求返回 HTTP {anon_status}，结果不具直接判定性，建议结合响应体人工复核。",
    }


async def assess_authz(authorized_response, anonymous_response, context: dict | None = None) -> dict:
    """越权研判主入口（模块十一契约）。

    服务只返回研判字段（risk_type/confidence/explanation/rule_verdict/model/fallback/elapsed_ms），
    url/method 由路由回填；context 可透传 url/method 供 LLM 提示使用。
    """
    started = time.monotonic()
    context = context or {}
    url = str(context.get("url") or "")
    method = str(context.get("method") or "")
    authz_status, authz_body = _capture_text(authorized_response)
    anon_status, anon_body = _capture_text(anonymous_response)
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
        "risk_type": result["risk_type"],
        "confidence": result["confidence"],
        "explanation": result["explanation"],
        "rule_verdict": {
            "status_diff": rule["status_diff"],
            "body_similarity": rule["body_similarity"],
            "risk_type": rule["risk_type"],
            "confidence": rule["confidence"],
        },
        "model": settings.llm_model if not fallback else "rule-engine",
        "fallback": fallback,
        "elapsed_ms": int((time.monotonic() - started) * 1000),
    }


# =====================================================
# 证据归一化（V3 dict / V4 SecurityEvidence 统一视图）
# =====================================================


def _clamp(value: float) -> float:
    return min(max(value, 0.0), 1.0)


def _evidence_view(evidence: Any) -> dict:
    """将 V3 dict 或 V4 SecurityEvidence 统一为 {type, confidence, data, vuln_type} 视图。"""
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
            "confidence": _clamp(confidence),
            "data": str(data)[:300],
            "vuln_type": evidence.get("vuln_type"),
        }

    # V4 SecurityEvidence 对象（evidence_schema 统一基准，duck typing）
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
        response_obj = getattr(evidence, "response", None)
        data = response_obj.model_dump() if hasattr(response_obj, "model_dump") else ""
    request_obj = getattr(evidence, "request", None)
    response_obj = getattr(evidence, "response", None)
    return {
        "type": etype,
        "confidence": _clamp(confidence),
        "data": str(data)[:300],
        "vuln_type": getattr(evidence, "vuln_type", None),
        "request": request_obj.model_dump() if hasattr(request_obj, "model_dump") else None,
        "response": response_obj.model_dump() if hasattr(response_obj, "model_dump") else None,
    }


def _chain_entry(evidence: Any, view: dict) -> dict:
    """V4 evidence_chain 条目：保留插件来源与资产上下文，便于复核与攻击链分析。"""
    if isinstance(evidence, dict):
        try:
            digest = hashlib.sha256(
                json.dumps(evidence, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
            ).hexdigest()
        except Exception:
            digest = "anonymous"
        return {
            "id": f"ev_{digest[:32]}",
            "plugin": str(evidence.get("plugin") or evidence.get("source") or "legacy"),
            "type": view["type"],
            "vuln_type": view["vuln_type"],
            "confidence": view["confidence"],
            "asset": None,
        }
    source = getattr(evidence, "source", None)
    asset = getattr(evidence, "asset", None)
    return {
        "id": getattr(evidence, "evidence_id", None),
        "plugin": getattr(source, "name", "unknown") if source else "unknown",
        "type": view["type"],
        "vuln_type": view["vuln_type"],
        "confidence": view["confidence"],
        "asset": asset.model_dump() if asset is not None and hasattr(asset, "model_dump") else None,
    }


def _weighted_score(views: list[dict]) -> tuple[float, list[dict]]:
    """加权平均评分：score = Σ(w_i*c_i)/Σ(w_i)，证据数 ≥3 且均分较高时给予一致性加成。"""
    weighted: float = 0.0
    total_w: float = 0.0
    contributions: list[dict] = []
    used = 0
    for view in views:
        etype = view["type"]
        conf = view["confidence"]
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
    """统一等级映射：critical ≥.85 / high ≥.65 / medium ≥.4 / low ≥.2 / else info。"""
    if score >= 0.85:
        return "critical"
    if score >= 0.65:
        return "high"
    if score >= 0.4:
        return "medium"
    if score >= 0.2:
        return "low"
    return "info"


async def fuse_evidence(evidences: list[Any], context: dict | None = None) -> dict:
    """多源证据融合（模块十一 + V4）：加权规则评分 + LLM 辅助推理。

    输入兼容 V3 dict（{type, data, confidence}）与 V4 SecurityEvidence 对象。
    服务层只输出融合要素（rule_score/llm_score/reasoning/...），不计算最终融合分；
    V4 契约字段 score/level/evidence_chain 中，score/level 为规则层确定性评分与等级，
    最终 fused_score 由路由侧按 (rule_score + llm_score) / 2 融合计算。
    """
    started = time.monotonic()
    views = [_evidence_view(item) for item in evidences]
    rule_score, contributions = _weighted_score(views)
    evidence_chain = [_chain_entry(item, view) for item, view in zip(evidences, views)]

    reasoning: str | None = None
    llm_score: float | None = None
    fallback = False
    if llm.available:
        payload = {
            "evidence": views,
            "initial_score": rule_score,
            "context": context or {},
        }
        async with chat_semaphore:
            raw = await llm.chat_json(_FUSE_SYSTEM_PROMPT, payload)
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
        "rule_score": rule_score,
        "llm_score": llm_score,
        "reasoning": reasoning[:800],
        "contributions": contributions,
        "evidence_count": len(views),
        "model": llm.model_name if llm_score is not None else "rule-engine",
        "fallback": fallback,
        "elapsed_ms": int((time.monotonic() - started) * 1000),
        # V4 扩展字段：score/level 为规则层确定性评分，evidence_chain 保留插件来源与资产上下文
        "score": rule_score,
        "level": _score_to_level(rule_score),
        "evidence_chain": evidence_chain,
    }
