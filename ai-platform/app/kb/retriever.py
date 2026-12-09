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
from app.kb.governance import (
    Candidate,
    GovernanceDecision,
    KnowledgeMeta,
    RetrievalActor,
    TenantRequired,
    actor_key,
    apply_policy,
    get_actor,
    require_actor,
    tenant_for_engagement,
)


# =====================================================
# Hit Model
# =====================================================


@dataclass
class Hit:
    """统一检索命中结果：五字段全部存在，metadata 为 dict。

    P8 追加的治理字段（全部有默认值，老调用方不受影响）：
    ``trust_level`` / ``doc_id`` / ``tenant`` / ``version`` /
    ``conflict``（R-d 显式冲突）/ ``conflict_group`` / ``alternatives``（同组其它版本）/
    ``governance``（本次检索的剔除统计）。
    """

    text: str

    score: float

    vector_score: float

    bm25_score: float

    metadata: dict = field(default_factory=dict)

    trust_level: int = 0

    doc_id: str = ""

    tenant: str = ""

    version: int = 0

    conflict: bool = False

    conflict_group: str = ""

    alternatives: list[dict] = field(default_factory=list)

    governance: dict = field(default_factory=dict)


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
            corpus=None,
            auto_load:bool=True
    ):

        self.provider = provider

        self.store = store

        self.corpus = corpus or []

        # auto_load=False：语料/存储完全由调用方给定（单测与 e2e 用独立集合，
        # 不能被"顺手加载主知识库"污染）
        self.auto_load = bool(auto_load)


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
            meta = KnowledgeMeta.from_payload(document)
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
                # 治理字段：dict/payload 形态也要能判定
                **meta.as_payload(),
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

        """兼容入口：只返回命中；治理结论丢弃（内部走 _search_core_governed）。"""

        hits, _decision = self._search_core_governed(
            query,
            embedding=embedding,
            vuln_type=vuln_type,
            top_k=top_k,
        )

        return hits


    def _apply_governance(
            self,
            hits:list[Hit],
            actor:RetrievalActor|None=None
    ) -> tuple[list[Hit], GovernanceDecision]:

        """P8 四规则落地点：R-b 过期 → R-c ACL → R-a trust → R-d 冲突标记。

        返回（保留的 Hit 列表，治理结论）。Hit 上同时写好
        trust_level/doc_id/tenant/version/conflict/alternatives，调用方不必再查一次。
        """

        who = actor or get_actor()

        entries: list[Candidate] = []

        for index, hit in enumerate(hits):

            meta = KnowledgeMeta.from_payload(
                hit.metadata or {}
            )

            entries.append(
                Candidate(
                    key=f"i{index}",
                    meta=meta,
                    score=float(hit.score),
                    title=str((hit.metadata or {}).get("title") or ""),
                    snippet=(hit.text or "")[:160],
                )
            )

        decision = apply_policy(entries, actor=who)

        kept: set[str] = set(decision.kept)

        out: list[Hit] = []

        for entry in entries:

            if entry.key not in kept:
                continue

            hit = hits[int(entry.key[1:])]

            hit.trust_level = entry.meta.trust_level
            hit.doc_id = entry.meta.doc_id
            hit.tenant = entry.meta.tenant
            hit.version = entry.meta.version
            hit.conflict_group = entry.meta.conflict_group
            alternatives = decision.alternatives.get(entry.key) or []
            hit.alternatives = alternatives
            hit.conflict = bool(alternatives)
            hit.governance = {
                "dropped_reasons": decision.dropped_reasons(),
                "conflict": decision.conflict,
                "actor": who.as_dict(),
            }

            out.append(hit)

        return out, decision


    def _search_core_governed(
            self,
            query:str,
            embedding:list[float]|None=None,
            vuln_type:str|None=None,
            top_k:int=5,
            actor:RetrievalActor|None=None
    ) -> tuple[list[Hit], GovernanceDecision]:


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

        # P8：治理四规则必须在截断 top_k 之前执行——
        # 先截断会让"低 trust 内容挤掉高 trust 内容"变成看不见的静默错误。
        governed, decision = self._apply_governance(results, actor=actor)


        return governed[:top_k], decision



    # -------------------------------------------------
    # main search
    # -------------------------------------------------

    async def search(
            self,
            query:str,
            embedding:list[float]|None=None,
            vuln_type:str|None=None,
            top_k:int=5,
            actor:RetrievalActor|None=None
    ) -> list[Hit]:


        # P14 fail-closed：没有租户身份就不检索（不降级成 public，避免跨租户看到东西）
        require_actor(purpose="retriever.search")

        self._ensure_ready()


        # 缓存键必须带请求方身份：同 query 不同 tenant 的可见集不同
        cache_key=(query, top_k, vuln_type, actor_key(actor))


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



    async def search_governed(
            self,
            query:str,
            embedding:list[float]|None=None,
            vuln_type:str|None=None,
            top_k:int=5,
            actor:RetrievalActor|None=None
    ) -> tuple[list[Hit], GovernanceDecision]:

        """检索 + 治理结论（不走缓存：证据类调用要看到真实的剔除原因）。"""

        require_actor(purpose="retriever.search_governed")

        self._ensure_ready()


        return self._search_core_governed(
            query,
            embedding=embedding,
            vuln_type=vuln_type,
            top_k=top_k,
            actor=actor,
        )



    def search_sync(
            self,
            query:str,
            top_k:int=5,
            vuln_type:str|None=None
    ) -> list[Hit]:


        """
        同步检索入口：供脚本/非异步场景使用。
        """


        require_actor(purpose="retriever.search_sync")

        self._ensure_ready()


        cache_key=(query, top_k, vuln_type, actor_key())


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


        if not self.auto_load:

            # 调用方自备 corpus（=[]）/provider/store：不碰主知识库
            self._ready = True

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


async def hybrid_search_governed(
        query:str,
        top_k:int=5,
        actor:RetrievalActor|None=None
) -> tuple[list[Hit], GovernanceDecision]:

    """模块级入口：检索 + 治理结论（四规则剔除明细 + 冲突候选清单）。"""

    return await retriever.search_governed(
        query,
        top_k=top_k,
        actor=actor,
    )
