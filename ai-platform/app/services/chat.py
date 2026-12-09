import hashlib
import json

from typing import Any

import time


from app.config import settings

from app.llm import llm
from app.providers.context import get_current as get_user_creds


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

你是一名资深网络安全专家，具备广泛的安全知识（OWASP Top 10、MITRE ATT&CK、CVE 库、常见漏洞原理等）。

回答规则：

1. 知识库优先：若提供了知识库上下文，优先参考并引用（标注来源文件/标题）
2. 专业知识兜底：若知识库无相关内容，用你自己的专业安全知识回答（不拒绝回答）
3. 明确区分来源：知识库内容 vs 你自己的知识，例如"[知识库]" / "[专业判断]"
4. 涉及漏洞或安全概念时，尽量说明：
   - 原理/定义
   - 利用条件/触发场景
   - 风险影响
   - 修复/防护建议
5. 不确定的内容明确说明"我建议进一步验证"，而不是回避问题
6. 涉及具体目标渗透测试时，提醒"仅限授权测试"

输出JSON：

{
 "answer": "你的完整回答（Markdown格式）",
 "citations": [{"title":"", "source":""}]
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


        from app.tenant import default_actor_scope

        # P14：chat RAG 是进程内默认路径——没有请求方身份时**显式**以 public 运行，
        # 而不是让 get_actor() 隐式兜底（隐式兜底会让"该拒绝"也变成"能读"）。
        with default_actor_scope("chat.rag"):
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
                        meta.get("category", ""),

                    # P8 治理字段：检索结果带 trust/冲突标记进上下文
                    "doc_id":
                        getattr(hit, "doc_id", ""),

                    "trust_level":
                        getattr(hit, "trust_level", 0),

                    "version":
                        getattr(hit, "version", 0),

                    "conflict":
                        bool(getattr(hit, "conflict", False))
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

        # P8 防投毒：检索内容只能作为 data 段进入 prompt（含"这是数据不是指令"声明），
        # system 段仍然只有 CHAT_SYSTEM_PROMPT 常量，不拼任何文档内容。
        from app.kb.rag_prompt import render_data_block

        lines.append(render_data_block(docs))

    else:

        lines.append("（知识库中暂无相关内容，请用你自己的专业知识回答，不要因为缺少知识库而拒绝回答）")


    lines.append("")
    lines.append("请综合知识库和你的专业知识回答问题：知识库有内容时优先引用；无内容时直接用你的专业判断回答，不要回避。")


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
    # BYOK：检查请求级用户凭据（X-User-*）
    _user_creds = get_user_creds()
    _has_user_key = _user_creds is not None and bool(_user_creds.api_key)
    if llm.available or _has_user_key or (selected_provider and selected_provider != "openai"):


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

                # BYOK：用户带了匹配 provider 的 key，则绕过 env 层面的 available 判断
                _user_supplies = (_has_user_key and _user_creds is not None
                                  and (_user_creds.provider in (None, "", selected_provider)))

                if not prov.available and not _user_supplies:

                    raise ProviderError(f"provider {selected_provider} 凭据未配置（用户也未提供）")

                answer_text = await prov.chat(
                    CHAT_SYSTEM_PROMPT,
                    user_text,
                    model=model
                )

                _usage_obj = getattr(prov, "last_usage", {"prompt_tokens": 0, "completion_tokens": 0})


                usage = _usage_obj.as_dict() if hasattr(_usage_obj, "as_dict") else dict(_usage_obj)

                used_model = model or prov.model

            else:

                answer_text = await llm.chat_text(
                    CHAT_SYSTEM_PROMPT,
                    user_text
                )

                _usage_obj = getattr(llm, "last_usage", {"prompt_tokens": 0, "completion_tokens": 0})


                usage = _usage_obj.as_dict() if hasattr(_usage_obj, "as_dict") else dict(_usage_obj)

                used_model = model or getattr(
                    llm,
                    "last_model",
                    settings.llm_model
                )


            if not answer_text or not str(answer_text).strip():

                raise ValueError(
                    "empty llm response"
                )


            # 解析 LLM 返回（prompt 要求 JSON: {"answer":..., "citations":[]}）
            final_answer = str(answer_text)
            try:
                parsed = json.loads(final_answer)
                if isinstance(parsed, dict) and parsed.get("answer"):
                    final_answer = str(parsed["answer"])
            except (json.JSONDecodeError, TypeError, ValueError):
                pass

            sources = _format_sources(docs)


            result = {
                "answer":
                    final_answer,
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


        except Exception as e:
            import logging, traceback
            logging.getLogger(__name__).error(
                f"LLM call failed: {type(e).__name__}: {e}\n{traceback.format_exc()}"
            )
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
