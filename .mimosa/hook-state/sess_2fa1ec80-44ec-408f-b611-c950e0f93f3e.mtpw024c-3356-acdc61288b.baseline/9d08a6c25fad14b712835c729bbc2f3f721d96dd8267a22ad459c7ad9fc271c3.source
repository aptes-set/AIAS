"""混合检索：Qdrant/进程内向量检索 + BM25 关键词检索，加权合并。

- 向量分支：query 嵌入后取 topN，余弦（或 Qdrant Cosine）相似度；
- BM25 分支：rank_bm25 全语料打分，按结果集最大值归一化到 [0,1]；
- 合并：score = w_vec * vec_norm + w_bm25 * bm25_norm（权重见 settings）。
- 语料来源：优先本地知识目录（KNOWLEDGE_DIR），为空且配置 Qdrant 时 scroll 重建。
- 检索结果缓存（模块七）：相同 query 短 TTL 缓存，见 retriever.search 的 cache 参数。
"""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field

from rank_bm25 import BM25Okapi

from app.config import settings
from app.kb.embeddings import EmbeddingProvider, tokenize
from app.kb.loader import Chunk, load_corpus
from app.kb.vector_store import VectorStore, get_vector_store

logger = logging.getLogger(__name__)

# 检索结果缓存条目有效期（秒）——短 TTL，仅吸收高频重复查询
_SEARCH_CACHE_TTL = 300


@dataclass
class SearchHit:
    text: str
    score: float            # 混合加权总分
    vector_score: float
    bm25_score: float
    metadata: dict = field(default_factory=dict)


class HybridRetriever:
    """懒初始化检索器：首次查询时构建 BM25 索引与向量库连接。"""

    def __init__(
        self,
        provider: EmbeddingProvider | None = None,
        store: VectorStore | None = None,
        corpus: list[Chunk] | None = None,
    ) -> None:
        self._provider = provider
        self._store = store
        self._corpus = corpus
        self._corpus_sig = ""
        self._bm25: BM25Okapi | None = None
        self._chunk_by_id: dict[str, Chunk] = {}
        self._lock = asyncio.Lock()
        self._cache: dict[str, tuple[float, list[SearchHit]]] = {}

    def _resolve_deps(self) -> None:
        if self._provider is None:
            from app.kb.embeddings import get_embedding_provider

            self._provider = get_embedding_provider()
        if self._store is None:
            self._store = get_vector_store()

    async def _ensure_index(self) -> bool:
        """构建 BM25 语料；返回语料是否非空。幂等且线程/协程安全。"""
        if self._bm25 is not None:
            return len(self._chunk_by_id) > 0
        async with self._lock:
            if self._bm25 is not None:
                return len(self._chunk_by_id) > 0
            self._resolve_deps()
            corpus = self._corpus
            if corpus is None:
                corpus = load_corpus(settings.knowledge_dir)
            if not corpus and settings.qdrant_url:
                # 本地目录为空且配置了 Qdrant 时，从向量库反向重建语料
                corpus = self._load_corpus_from_qdrant()
            self._corpus_sig = self._provider.signature
            if corpus:
                self._chunk_by_id = {c.id: c for c in corpus}
                tokenized = [tokenize(c.text) for c in corpus]
                self._bm25 = BM25Okapi(tokenized)
            else:
                self._chunk_by_id = {}
                self._bm25 = None
            logger.info("知识库索引构建完成：%d 个 chunk，provider=%s", len(self._chunk_by_id), self._corpus_sig)
            return len(self._chunk_by_id) > 0

    def _load_corpus_from_qdrant(self) -> list[Chunk]:
        try:
            chunks = self._store.scroll_all()
        except Exception as exc:  # Qdrant 不可达时静默降级为空语料
            logger.warning("从 Qdrant 重建语料失败：%s", exc)
            return []
        return [c for c, _sig in chunks]

    async def _rerank(self, query: str, pool: list[tuple[str, tuple[float, float, float]]]) -> list[tuple[str, tuple[float, float, float]]]:
        """对候选池重排：
        1) 词法重排（默认）：标题命中 +0.1，中文 bigram 命中比例 / 英文短语整体命中 +0.15~0.2；
        2) LLM 精排（可选，RERANK_LLM_ENABLED=true 且 LLM 可用）：按语义相关性重排候选。
        重排仅调整排序，不改变分数本身（score 仍为混合检索得分）。"""
        if len(pool) <= 1:
            return pool

        # 词法加成
        boosted: list[tuple[float, str, tuple[float, float, float]]] = []
        tokens = set(tokenize(query))
        for cid, score_t in pool:
            chunk = self._chunk_by_id.get(cid)
            if chunk is None:
                boosted.append((score_t[0], cid, score_t))
                continue
            title_l = (chunk.title or "").lower()
            text_l = (chunk.text or "").lower()
            boost = 0.0
            meaningful = [t for t in tokens if len(t) > 1]
            if meaningful and any(t in title_l for t in meaningful):
                boost += 0.1
            zh_bigrams = [t for t in meaningful if not t.isascii() and len(t) == 2]
            if zh_bigrams:
                boost += 0.15 * (sum(1 for b in zh_bigrams if b in text_l) / len(zh_bigrams))
            elif len(query.strip()) >= 4 and query.strip().lower() in text_l:
                boost += 0.2
            boosted.append((score_t[0] + boost, cid, score_t))

        pool = [(cid, score_t) for _, cid, score_t in sorted(boosted, key=lambda x: x[0], reverse=True)]

        # LLM 精排（可选）
        if settings.rerank_llm_enabled:
            try:
                from app.llm import llm

                if llm.available:
                    lines = []
                    for i, (cid, _s) in enumerate(pool):
                        chunk = self._chunk_by_id.get(cid)
                        if chunk:
                            lines.append(f"{i}. [{chunk.title}] {chunk.text[:80]}")
                    raw = await llm.chat_json(
                        "你是检索精排器。给定查询与候选文档列表，输出 JSON {\"order\": [按相关性从高到低排列的候选序号数组]}，只输出 JSON。",
                        f"【查询】{query}\n【候选】\n" + "\n".join(lines),
                        temperature=0.0,
                    )
                    if raw and isinstance(raw.get("order"), list):
                        order = [int(x) for x in raw["order"] if isinstance(x, (int, float)) and 0 <= int(x) < len(pool)]
                        if order:
                            rest = [p for i, p in enumerate(pool) if i not in set(order)]
                            pool = [pool[i] for i in order] + rest
            except Exception as exc:
                logger.warning("LLM 精排失败，保持词法重排结果：%s", exc)
        return pool

    def _bm25_scores(self, query: str) -> dict[str, float]:
        if self._bm25 is None:
            return {}
        scores = self._bm25.get_scores(tokenize(query))
        return {cid: float(s) for cid, s in zip(self._chunk_by_id.keys(), scores)}

    def _normalize(self, values: dict[str, float]) -> dict[str, float]:
        """按最大值归一化到 [0,1]；全 0 时保持全 0，避免除零。"""
        max_val = max(values.values(), default=0.0)
        if max_val <= 0:
            return {k: 0.0 for k in values}
        return {k: v / max_val for k, v in values.items()}

    async def search(self, query: str, top_k: int = 5, use_cache: bool = True) -> list[SearchHit]:
        query = (query or "").strip()
        if not query:
            return []
        cache_key = f"{query}::k{top_k}::{self._provider.signature if self._provider else 'auto'}"
        if use_cache:
            cached = self._cache.get(cache_key)
            if cached and time.monotonic() - cached[0] < _SEARCH_CACHE_TTL:
                return cached[1]

        has_corpus = await self._ensure_index()
        if not has_corpus:
            return []

        # ---- 向量分支 ----
        vector_scores: dict[str, float] = {}
        try:
            qvec = (await asyncio.to_thread(self._provider.embed, [query]))[0]
            for hit in await asyncio.to_thread(self._store.search, qvec, max(top_k * 3, 10), self._corpus_sig):
                vector_scores[hit.chunk_id] = hit.score
        except Exception as exc:
            logger.warning("向量检索失败，降级 BM25：%s", exc)

        # ---- BM25 分支 ----
        bm25_raw = await asyncio.to_thread(self._bm25_scores, query)
        vec_norm = self._normalize(vector_scores)
        bm25_norm = self._normalize(bm25_raw)

        # ---- 加权合并 ----
        merged: dict[str, tuple[float, float, float]] = {}
        for cid in set(vec_norm) | set(bm25_norm):
            vs = vec_norm.get(cid, 0.0)
            bs = bm25_norm.get(cid, 0.0)
            score = settings.retrieval_vector_weight * vs + settings.retrieval_bm25_weight * bs
            merged[cid] = (score, vs, bs)
        candidates = sorted(merged.items(), key=lambda kv: kv[1][0], reverse=True)

        # ---- Rerank（生产化精排）：先在扩大候选集上重排，再截断 top_k ----
        if settings.rerank_enabled:
            pool = candidates[: min(top_k * 4, 40)]
            pool = await self._rerank(query, pool)
        else:
            pool = candidates
        ranked = pool[:top_k]

        hits = []
        for cid, (score, vs, bs) in ranked:
            chunk = self._chunk_by_id.get(cid)
            if chunk is None:
                continue
            hits.append(
                SearchHit(
                    text=chunk.text,
                    score=round(score, 4),
                    vector_score=round(vs, 4),
                    bm25_score=round(bs, 4),
                    metadata=chunk.metadata(),
                )
            )
        if use_cache:
            # 简单容量控制：缓存超限直接清空，避免高频不同 query 占用内存
            if len(self._cache) > 256:
                self._cache.clear()
            self._cache[cache_key] = (time.monotonic(), hits)
        return hits

    def search_sync(self, query: str, top_k: int = 5, use_cache: bool = True) -> list[SearchHit]:
        """同步包装（仅限 CLI/脚本场景调用，禁止在事件循环内使用）。"""
        import asyncio as _asyncio

        return _asyncio.run(self.search(query, top_k=top_k, use_cache=use_cache))

    def invalidate(self) -> None:
        """知识库重新导入后调用，强制重建索引与缓存。"""
        self._bm25 = None
        self._chunk_by_id = {}
        self._cache.clear()
        self._corpus = None


# 进程级单例：API 路由与导入脚本共用
retriever = HybridRetriever()
