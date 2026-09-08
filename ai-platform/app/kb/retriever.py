"""
V4 Hybrid Knowledge Retriever

职责:

1. 向量检索
2. BM25检索
3. 混合排序
4. 漏洞上下文增强
5. RAG上下文生成

支持:

Qdrant / InMemoryStore

以及

BM25 local fallback

"""


from __future__ import annotations


import math
import re

from dataclasses import dataclass, field
from typing import Any


from app.config import settings


# =====================================================
# Hit Model
# =====================================================


@dataclass
class Hit:
    """统一检索命中结果：五字段全部存在，metadata 为 dict。"""

    text: str

    score: float

    vector_score: float

    bm25_score: float

    metadata: dict = field(default_factory=dict)


# =====================================================
# BM25 简化实现
# =====================================================


class BM25Retriever:


    def __init__(
            self,
            documents:list
    ):


        self.documents = documents

    def tokenize(
            self,
            text:str
    ):


        """
        与嵌入侧一致的混合分词：ASCII 词 + 中文 bigram。
        """


        from app.kb.embeddings import tokenize

        return tokenize(
            text
        )


    @staticmethod
    def _content(doc) -> str:

        """
        兼容 Chunk 对象与 dict 文档两种语料形态。
        """

        if isinstance(doc, dict):
            return doc.get("content") or doc.get("text") or ""

        return getattr(doc, "text", "") or getattr(doc, "content", "")


    def search(
            self,
            query:str,
            top_k:int=5
    ):


        query_tokens=self.tokenize(
            query
        )


        result=[]



        for doc in self.documents:


            content=self._content(
                doc
            )

            tokens=self.tokenize(
                content
            )


            score=0


            for token in query_tokens:


                score += tokens.count(
                    token
                )


            if score:


                result.append(
                    {

                        "score":
                            float(score),


                        "document":
                            doc

                    }
                )



        result.sort(
            key=lambda x:x["score"],
            reverse=True
        )


        return result[:top_k]




# =====================================================
# Vector Retriever
# =====================================================


class VectorRetriever:



    def __init__(self):

        self.client=None


        self.local_vectors=[]


    async def search(
            self,
            embedding:list[float],
            top_k:int=5
    ):


        if self.client:


            return await self.qdrant_search(
                embedding,
                top_k
            )

        return self.local_search(
            embedding,
            top_k
        )



    def cosine(
            self,
            a,
            b
    ):


        if not a or not b:
            return 0


        dot=sum(
            x*y
            for x,y in zip(a,b)
        )


        na=math.sqrt(
            sum(
                x*x
                for x in a
            )
        )


        nb=math.sqrt(
            sum(
                x*x
                for x in b
            )
        )


        if na==0 or nb==0:
            return 0

        return dot/(na*nb)



    def local_search(
            self,
            embedding,
            top_k
    ):


        results=[]


        for item in self.local_vectors:


            score=self.cosine(
                embedding,
                item["embedding"]
            )


            results.append(
                {
                    "score":

                        score,


                    "document":

                        item["document"]
                }
            )



        results.sort(
            key=lambda x:x["score"],
            reverse=True
        )


        return results[:top_k]


    async def qdrant_search(
            self,
            embedding,
            top_k
    ):


        return []




# =====================================================
# Hybrid Retriever
# =====================================================


class HybridRetriever:



    def __init__(
            self,
            provider=None,
            store=None,
            corpus=None
    ):

        self.provider = provider

        self.store = store

        self.corpus = corpus or []


        self._cache: dict = {}


        self._ready = False

        self.bm25 = BM25Retriever(
            self.corpus
        )


        self.vector = (
            store
            if store is not None
            else VectorRetriever()
        )


    def _doc_meta(
            self,
            document
    ) -> dict:


        """
        统一抽取 metadata dict（兼容 Chunk 与 dict）。
        """


        if isinstance(document, dict):
            return {
                "source":
                    document.get("source", ""),
                "title":
                    document.get("title", ""),
                "category":
                    document.get("category", ""),
                "tags":
                    document.get("tags", []) or [],
                "cve_id":
                    document.get("cve_id", ""),
                "chunk_index":
                    document.get("chunk_index", 0),
                "cwe_refs":
                    document.get("cwe_refs", []) or [],
                "severity":
                    document.get("severity", ""),
            }


        if hasattr(document, "metadata") and callable(getattr(document, "metadata", None)):
            return document.metadata()


        return {}


    def _doc_id(
            self,
            document
    ):


        """
        稳定去重键：chunk.id 优先，否则用文本内容哈希，禁止 id(dict)。
        """


        doc_key=getattr(document, "id", None)

        if isinstance(document, dict):
            doc_key=document.get("id")

        if doc_key:
            return f"id:{doc_key}"


        text=self.bm25._content(document)

        import hashlib

        return "text:" + hashlib.sha256(
            text.encode(errors="ignore")
        ).hexdigest()


    def merge_score(
            self,
            vector_score,
            keyword_score
    ):


        return round(
            vector_score * 0.65
            +
            min(
                keyword_score/10,
                1
            )
            *0.35,

            4
        )



    def _vector_hits(
            self,
            query:str,
            embedding:list[float]|None,
            top_k:int
    ):


        """
        向量检索：provider 存在时计算嵌入并查 store；
        任一环节失败则返回空（只走 BM25），不抛异常。
        """


        if self.provider is None or self.store is None:
            return []


        try:


            vector=embedding

            if not vector:

                vector=self.provider.embed([query])[0]


            if not vector:
                return []


            signature=getattr(self.provider, "signature", "")

            return self.store.search(
                vector,
                top_k,
                signature
            )


        except Exception:

            return []


    def _search_core(
            self,
            query:str,
            embedding:list[float]|None=None,
            vuln_type:str|None=None,
            top_k:int=5
    ) -> list[Hit]:


        vector_results=[]


        # BM25 噪声阈值：query 词在文档中出现不足 3 次视为偶然共现，
        # 避免无关键词的弱命中拉低融合语义（如代码片段与知识库的偶发重合）
        keyword_results=[
            item
            for item in self.bm25.search(
                query,
                top_k
            )
            if item["score"] >= 3
        ]


        for item in self._vector_hits(
            query,
            embedding,
            top_k
        ):


            payload=getattr(item, "payload", None) or {}

            chunk_id=getattr(item, "chunk_id", "") or payload.get("chunk_id", "")

            document=None


            # 优先从语料中还原完整 Chunk（payload 只存元数据）
            for doc in self.corpus:

                if getattr(doc, "id", None) == chunk_id:

                    document=doc
                    break

            if document is None and isinstance(payload, dict) and payload.get("text"):
                document=payload


            if document is None:
                continue


            vector_results.append(
                {
                    "score":
                        float(getattr(item, "score", 0.0)),
                    "document":
                        document
                }
            )



        merged={}


        for item in keyword_results:


            doc_key=self._doc_id(
                item["document"]
            )


            merged[doc_key]={


                "document":

                    item["document"],


                "keyword_score":

                    item["score"],


                "vector_score":

                    0.0

            }



        for item in vector_results:


            doc_key=self._doc_id(
                item["document"]
            )


            if doc_key not in merged:

                merged[doc_key]={


                    "document":

                        item["document"],


                    "keyword_score":

                        0.0,


                    "vector_score":

                        item["score"]

                }

            else:

                merged[doc_key][
                    "vector_score"
                ]=item["score"]



        results=[]


        for item in merged.values():


            score=self.merge_score(
                item["vector_score"],
                item["keyword_score"]
            )


            document=item["document"]


            text=self.bm25._content(document)


            # V4漏洞类型增强
            if vuln_type:

                if vuln_type.lower() in text.lower():
                    score +=0.1


            results.append(
                Hit(
                    text=text,

                    score=min(
                        float(score),
                        1
                    ),

                    vector_score=float(item["vector_score"]),

                    bm25_score=float(item["keyword_score"]),

                    metadata=self._doc_meta(document)
                )
            )


        results.sort(
            key=lambda x:x.score,
            reverse=True
        )


        return results[:top_k]



    # -------------------------------------------------
    # main search
    # -------------------------------------------------

    async def search(
            self,
            query:str,
            embedding:list[float]|None=None,
            vuln_type:str|None=None,
            top_k:int=5
    ) -> list[Hit]:


        self._ensure_ready()


        cache_key=(query, top_k, vuln_type)


        if cache_key in self._cache:
            return list(self._cache[cache_key])


        hits=self._search_core(
            query,
            embedding=embedding,
            vuln_type=vuln_type,
            top_k=top_k
        )


        self._cache[cache_key]=hits


        return list(hits)



    def search_sync(
            self,
            query:str,
            top_k:int=5,
            vuln_type:str|None=None
    ) -> list[Hit]:


        """
        同步检索入口：供脚本/非异步场景使用。
        """


        self._ensure_ready()


        cache_key=(query, top_k, vuln_type)


        if cache_key in self._cache:
            return list(self._cache[cache_key])


        hits=self._search_core(
            query,
            embedding=None,
            vuln_type=vuln_type,
            top_k=top_k
        )


        self._cache[cache_key]=hits


        return list(hits)



    def _ensure_ready(self):


        """
        懒加载：corpus 为空时加载主知识库 + 嵌入 provider + 主集合向量库。
        """


        if self._ready:
            return


        try:

            from app.kb.loader import load_corpus
            from app.kb.embeddings import get_embedding_provider
            from app.kb.vector_store import get_vector_store


            if not self.corpus:
                self.corpus = load_corpus(settings.knowledge_dir)
                self.bm25 = BM25Retriever(self.corpus)

            if self.provider is None:
                self.provider = get_embedding_provider()

            if self.store is None:
                # collection 为空时使用主集合
                self.store = get_vector_store(None)

            self._cache.clear()


        except Exception:

            # 知识库不可用时保持空语料，BM25 返回空结果
            pass


        finally:

            self._ready = True



# =====================================================
# Singleton
# =====================================================


retriever = HybridRetriever()


async def hybrid_search(
        query:str,
        top_k:int=5
) -> list[Hit]:


    """
    模块级混合检索入口：使用全局懒加载 retriever。
    """


    return await retriever.search(
        query,
        top_k=top_k
    )
