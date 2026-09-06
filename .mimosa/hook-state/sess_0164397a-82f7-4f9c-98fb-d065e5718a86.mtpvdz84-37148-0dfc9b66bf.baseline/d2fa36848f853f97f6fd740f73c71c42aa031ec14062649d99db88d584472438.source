"""RAG 问答服务（模块六）：知识库检索增强 + LLM 生成。

流程：混合检索 top_k 知识片段 → 拼装上下文提示词 → LLM 生成回答。
降级链：LLM 不可用/失败时退回"知识库摘录模式"（直接引用检索片段）；
知识库也为空时返回引导性提示。sources 统一返回结构化来源列表供前端展示。
"""
from __future__ import annotations

import logging

from app.concurrency import chat_semaphore
from app.kb.retriever import SearchHit, retriever
from app.llm import llm

logger = logging.getLogger(__name__)

CHAT_SYSTEM_PROMPT = """你是 Sentinel-X 平台的 AI 安全助手，面向Web安全工程师与漏洞运营人员。
仅依据提供的【知识库上下文】回答用户的安全问题；上下文不足时如实说明并给出通用安全建议。
要求：使用简体中文，回答结构清晰（要点可用短段落或列表），控制在 500 字以内。不要编造知识库中不存在的事实。"""


def _format_context(hits: list[SearchHit]) -> str:
    blocks = []
    for i, h in enumerate(hits, 1):
        meta = h.metadata
        blocks.append(f"[{i}] 来源：{meta.get('title', '')}（{meta.get('source', '')}）\n{h.text}")
    return "\n\n".join(blocks)


def _sources_payload(hits: list[SearchHit]) -> list[dict]:
    return [
        {
            "title": h.metadata.get("title", ""),
            "source": h.metadata.get("source", ""),
            "category": h.metadata.get("category", ""),
            "score": h.score,
        }
        for h in hits
    ]


def _fallback_answer(question: str, hits: list[SearchHit]) -> str:
    """LLM 不可用时：摘录知识库片段作答（明确标注为摘录）。"""
    if not hits:
        return (
            "知识库中暂未检索到与该问题直接相关的内容，且 AI 生成服务暂不可用。"
            "建议先在知识库目录补充相关文档并运行导入脚本（scripts/import_knowledge.py），"
            "或稍后重试。"
        )
    lines = [f"【知识库摘录】关于“{question}”，检索到 {len(hits)} 条相关内容（AI 生成服务暂不可用，以下为知识库原文摘录）："]
    for i, h in enumerate(hits, 1):
        meta = h.metadata
        lines.append(f"\n{i}. {meta.get('title', '')}：{h.text[:400]}")
    return "\n".join(lines)


async def answer(question: str, history: list[dict] | None = None) -> dict:
    """RAG 问答主入口：返回 {answer, sources, model, fallback}。"""
    hits = await retriever.search(question, top_k=4)
    answer_text: str | None = None
    fallback = False

    if llm.available:
        user_prompt = (
            f"【知识库上下文】\n{_format_context(hits) if hits else '（未检索到相关内容）'}\n\n"
            f"【用户问题】{question}"
        )
        # 并发限制（模块七）：LLM 生成段受信号量保护
        async with chat_semaphore:
            answer_text = await llm.chat_text(CHAT_SYSTEM_PROMPT, user_prompt, history=history)
        if answer_text is None:
            fallback = True
    else:
        fallback = True

    if answer_text is None:
        answer_text = _fallback_answer(question, hits)

    return {
        "answer": answer_text,
        "sources": _sources_payload(hits),
        "model": llm.model_name if not fallback else "rule-engine",
        "fallback": fallback,
    }
