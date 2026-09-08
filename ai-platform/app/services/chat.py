import hashlib

from typing import Any

import time


from app.config import settings

from app.llm import llm


try:

    from app.kb.retriever import (
        hybrid_search
    )

except Exception:

    hybrid_search = None



try:

    from app.cache import (
        cache_get,
        cache_set
    )

except Exception:


    cache_get = None

    cache_set = None



# =====================================================
# Config
# =====================================================


MAX_CONTEXT_LENGTH = 6000


CHAT_CACHE_TTL = 1800



# =====================================================
# Prompt
# =====================================================

CHAT_SYSTEM_PROMPT = """

你是一名网络安全专家助手。


回答要求：

1. 基于提供的知识库内容回答

2. 不确定的信息明确说明

3. 涉及漏洞时说明：

- 漏洞原理
- 利用条件
- 风险影响
- 修复建议


4. 回答必须引用知识来源。


输出JSON：

{
 "answer":"",
 "citations":[]
}

"""




# =====================================================
# Context
# =====================================================


def _trim_history(
        history:list[dict]
):

    """
    控制多轮上下文长度
    """


    if not history:

        return []


    result=[]

    length=0



    for item in reversed(history):


        text=str(item)


        length+=len(text)


        if length > MAX_CONTEXT_LENGTH:
            break


        result.insert(
            0,
            item
        )


    return result





# =====================================================
# Knowledge Retrieval
# =====================================================


async def _retrieve_context(
        question:str,
        top_k:int=5
):


    """
    RAG检索

    Hit -> dict(title, source, score, content, category)
    """


    if not hybrid_search:


        return []



    try:


        hits = await hybrid_search(
            query=question,
            top_k=top_k
        )


        docs=[]


        for hit in hits or []:


            meta=hit.metadata or {}


            docs.append(
                {
                    "title":
                        meta.get("title", ""),

                    "source":
                        meta.get("source", ""),

                    "score":
                        float(hit.score),

                    "content":
                        hit.text,

                    "category":
                        meta.get("category", "")
                }
            )


        return docs


    except Exception:


        return []





def _format_sources(
        docs:list[Any]
):


    """
    格式化引用来源：{title, source, score}
    """


    sources=[]


    for doc in docs:


        if isinstance(
            doc,
            dict
        ):


            sources.append(
                {
                    "title":
                        doc.get(
                            "title",
                            "unknown"
                        ),


                    "source":
                        doc.get(
                            "source",
                            ""
                        ),

                    "score":
                        float(doc.get("score", 0.0) or 0.0)
                }
            )


    return sources





# =====================================================
# Fallback
# =====================================================


def _fallback_answer(
        question:str,
        docs:list[Any]
):


    """
    LLM不可用降级

    返回知识库摘录
    """


    if not docs:


        return {


            "answer":
                "当前无法连接AI模型，暂无匹配安全知识。",


            "sources":
                [],


            "citations":
                [],

            "model":
                settings.llm_model,

            "fallback":
                True

        }



    contents=[]


    for item in docs[:3]:


        if isinstance(
            item,
            dict
        ):


            contents.append(
                item.get(
                    "content",
                    ""
                )
            )



    return {


        "answer":

            "知识库摘录：\n\n"
            +
            "\n\n".join(
                contents
            ),


        "sources":

            _format_sources(
                docs
            ),


        "citations":

            _format_sources(
                docs
            ),

        "model":
            settings.llm_model,

        "fallback":
            True,

        "mode":
            "fallback"

    }





# =====================================================
# Main Chat
# =====================================================


def _build_user_text(
        question:str,
        history:list[dict],
        docs:list[dict]
) -> str:


    """
    构造纯文本 user 内容：问题 + 历史 + 知识库上下文。
    """


    lines=[]


    lines.append("用户问题：")
    lines.append(question)


    if history:

        lines.append("")
        lines.append("对话历史：")

        for item in history:

            lines.append(
                f"{item.get('role', 'user')}: {item.get('content', '')}"
            )


    lines.append("")
    lines.append("知识库上下文：")


    if docs:

        for index, doc in enumerate(docs, 1):

            meta=f"{doc.get('title', '')} ({doc.get('source', '')}) score={doc.get('score', 0)}"

            lines.append(f"[{index}] {meta}")
            lines.append(doc.get("content", ""))

    else:

        lines.append("（未检索到相关知识库内容）")


    lines.append("")
    lines.append("请基于以上知识库上下文回答用户问题，并引用知识来源。")


    return "\n".join(lines)



async def chat(
        question:str,
        history:list[dict]|None=None,
        context:dict|None=None,
        provider:str|None=None,
        model:str|None=None
):


    """
    V4 RAG安全助手


    支持:

    - 多轮对话
    - 知识库检索
    - 引用来源
    - LLM降级

    """


    cache_key = (
        "chat:"
        +
        hashlib.sha256(
            question.encode("utf-8")
        ).hexdigest()
    )



    if cache_get:


        try:


            cached = await cache_get(
                cache_key
            )


            if cached:

                return cached


        except Exception:

            pass




    docs = await _retrieve_context(
        question
    )



    trimmed_history = _trim_history(
        history or []
    )



    result = None


    # LLM 仅在可用时调用；纯文本网关 chat_text。
    # 商业化模型选择：provider/model 可选参数（缺省走平台默认 LLMClient）
    selected_provider = (provider or "").strip().lower()
    if llm.available or (selected_provider and selected_provider != "openai"):


        user_text = _build_user_text(
            question,
            trimmed_history,
            docs
        )


        try:

            if selected_provider:

                from app.providers.base import ProviderError

                from app.providers.registry import get_provider

                prov = get_provider(selected_provider)

                if not prov.available:

                    raise ProviderError(f"provider {selected_provider} 凭据未配置")

                answer_text = await prov.chat(
                    CHAT_SYSTEM_PROMPT,
                    user_text,
                    model=model
                )

                usage = dict(
                    getattr(
                        prov,
                        "last_usage",
                        {"prompt_tokens": 0, "completion_tokens": 0}
                    )
                )

                used_model = model or prov.model

            else:

                answer_text = await llm.chat_text(
                    CHAT_SYSTEM_PROMPT,
                    user_text
                )

                usage = dict(
                    getattr(
                        llm,
                        "last_usage",
                        {"prompt_tokens": 0, "completion_tokens": 0}
                    )
                )

                used_model = model or getattr(
                    llm,
                    "last_model",
                    settings.llm_model
                )


            if not answer_text or not str(answer_text).strip():

                raise ValueError(
                    "empty llm response"
                )


            sources = _format_sources(docs)


            result = {
                "answer":
                    str(answer_text),
                "sources":
                    sources,
                "citations":
                    sources,
                "model":
                    used_model,
                "provider":
                    selected_provider or "openai",
                "usage":
                    usage,
                "fallback":
                    False
            }


        except Exception:

            result = None



    if result is None:

        result = _fallback_answer(
            question,
            docs
        )



    if cache_set:


        try:


            await cache_set(
                cache_key,
                result,
                ttl=CHAT_CACHE_TTL
            )


        except Exception:

            pass


    return result

# =====================================================
# Legacy Compatibility
# =====================================================

answer = chat
