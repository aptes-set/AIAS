"""业务逻辑漏洞分析服务（模块三核心闭环，生产化增强）。

流程：缓存命中 → AST 特征提取 → LLM 结构化分析 → 校验/归一化 → 失败降级动态规则引擎 → 写缓存。
- AST 提取（esprima）：函数/网络调用/接口路径/危险汇点/资源 ID 注入提示词；
- 动态规则引擎：降级时按知识库相似度调权（见 rules._dynamic_confidence）；
- Redis 缓存 key 为 code_snippet（+模型名）的 SHA-256，TTL 默认 1 小时。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import time

from app.cache import cache
from app.config import settings
from app.concurrency import analyze_semaphore
from app.kb.retriever import retriever as kb_retriever
from app.kb.embeddings import tokenize
from app.llm import llm
from app.rules import RISK_TYPES, rule_analyze
from app.services.js_ast import extract_js_features, format_features_for_prompt

# analyze-js 结构化提示词：强制 JSON 输出与固定枚举
SYSTEM_PROMPT = """你是资深 Web 安全与业务逻辑漏洞分析专家。分析给定的前端 JavaScript 代码片段，判断其中是否存在业务逻辑安全风险，只输出一个 JSON 对象，字段如下：
{
  "risk_type": "idor|privilege_escalation|hidden_api|logic_bypass|insecure_crypto|other",
  "confidence": 0.0到1.0之间的数字,
  "explanation": "中文说明，指出风险点、攻击场景与依据",
  "fix_suggestion": "中文修复建议，具体可执行"
}
risk_type 枚举含义：
- idor：不安全的直接对象引用（越权访问他人资源，路径/参数中携带可枚举 ID）
- privilege_escalation：权限提升（前端角色判断、管理接口、可篡改的角色字段）
- hidden_api：隐藏 API / 未授权访问（内部、调试、管理端点暴露）
- logic_bypass：业务逻辑绕过（前端计算价格/折扣、前端状态标记、可跳过的流程校验）
- insecure_crypto：不安全加密或密钥泄露（硬编码密钥、弱哈希、弱随机数）
- other：其他或无明显风险
注意：仅依据代码片段与上下文判断，confidence 反映确定性；无风险时 risk_type 取 other 且 confidence 不超过 0.5。不要输出 JSON 以外的任何内容。"""


def _normalize_llm_result(raw: dict) -> dict | None:
    """校验并归一化 LLM 返回，字段非法时返回 None（走降级）。"""
    risk_type = raw.get("risk_type")
    if risk_type not in RISK_TYPES:
        return None
    try:
        confidence = float(raw.get("confidence", 0))
    except (TypeError, ValueError):
        return None
    explanation = str(raw.get("explanation") or "").strip()
    fix = str(raw.get("fix_suggestion") or "").strip()
    if not explanation or not fix:
        return None
    return {
        "risk_type": risk_type,
        "confidence": round(min(max(confidence, 0.0), 1.0), 4),
        "explanation": explanation,
        "fix_suggestion": fix,
    }


def _cache_key(code_snippet: str) -> str:
    # 相同代码片段（+模型名）复用结果；TTL 由 cache 层控制（默认 1 小时）
    digest = hashlib.sha256(f"{settings.llm_model}::{code_snippet}".encode("utf-8")).hexdigest()
    return f"analyze-js:{digest}"


async def analyze_js(
    code_snippet: str,
    file_path: str = "",
    line_number: int | None = None,
    context: str = "",
) -> dict:
    """分析单个 JS 片段，返回统一结构结果（含 model / cached / fallback / elapsed_ms 元数据）。"""
    started = time.monotonic()
    key = _cache_key(code_snippet)

    cached = await cache.get(key)
    if cached is not None:
        return {**cached, "cached": True, "elapsed_ms": int((time.monotonic() - started) * 1000)}

    result: dict | None = None
    fallback = False
    kb_similarity: float | None = None
    if llm.available:
        # AST 特征提取（生产化，模块十 #10）：结构化事实注入提示词，降低 LLM 幻觉
        features = await asyncio.to_thread(extract_js_features, code_snippet)
        user_prompt = (
            f"文件路径：{file_path or '未知'}\n"
            f"行号：{line_number if line_number is not None else '未知'}\n"
            f"上下文：{context or '无'}\n"
            f"{format_features_for_prompt(features)}\n"
            f"代码片段：\n{code_snippet}"
        )
        # 并发限制（模块七）：LLM 调用段受信号量保护，超限请求排队
        async with analyze_semaphore:
            raw = await llm.chat_json(SYSTEM_PROMPT, user_prompt)
        if raw is not None:
            result = _normalize_llm_result(raw)
        if result is None:
            # LLM 输出不合规同样降级，但保留标记便于排查提示词质量
            fallback = True
    else:
        fallback = True

    if result is None:
        # 动态规则引擎：以知识库 top1 相似度调权（生产化，降级置信度与语义证据对齐）
        kb_similarity = await _kb_similarity(code_snippet)
        result = rule_analyze(code_snippet, file_path, line_number, context, kb_similarity=kb_similarity)
        fallback = True

    payload = {
        **result,
        "model": result.get("model") or settings.llm_model,
        "fallback": fallback,
        "cached": False,
        "kb_similarity": round(kb_similarity, 4) if kb_similarity is not None else None,
        "elapsed_ms": int((time.monotonic() - started) * 1000),
    }
    # 缓存仅存核心字段，元数据每次请求时重新计算
    await cache.set(key, {k: v for k, v in payload.items() if k not in ("cached", "elapsed_ms")})
    return payload


async def _kb_similarity(code_snippet: str) -> float | None:
    """查询知识库与片段语义最相似文档的得分（0~1），用于规则引擎动态调权。
    知识库为空或检索异常时返回 None（置信度保持基准值）。"""
    try:
        query = " ".join(tokenize(code_snippet)[:40])
        if not query.strip():
            return None
        from app.tenant import default_actor_scope

        with default_actor_scope("analyzer.kb_similarity"):
            hits = await kb_retriever.search(query, top_k=1)
        return hits[0].score if hits else None
    except Exception:
        return None


def export_evidence_payload(result: dict) -> str:
    """序列化为后端 vuln_evidence.content 存储格式（AI_ANALYSIS 类型）。"""
    return json.dumps(result, ensure_ascii=False)
