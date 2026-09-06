"""模块二验收测试：知识库解析分块、混合检索与 /api/v1/search 接口。

测试全部使用本地哈希嵌入 + 进程内向量库，不依赖 Qdrant/OpenAI，保证离线可重复。
"""
import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.kb.embeddings import LocalHashingEmbeddingProvider, tokenize
from app.kb.loader import load_corpus
from app.kb.retriever import HybridRetriever
from app.kb.vector_store import InMemoryStore
from app.main import app

client = TestClient(app)


@pytest.fixture(scope="module")
def retriever() -> HybridRetriever:
    corpus = load_corpus(settings.knowledge_dir)
    assert len(corpus) >= 10, "示例知识文档应至少产生 10 个 chunk"
    return HybridRetriever(
        provider=LocalHashingEmbeddingProvider(),
        store=InMemoryStore(),
        corpus=corpus,
    )


def test_loader_parses_front_matter():
    corpus = load_corpus(settings.knowledge_dir)
    sql_chunks = [c for c in corpus if c.source == "sql-injection.md"]
    assert sql_chunks, "SQL 注入文档应被加载"
    sample = sql_chunks[0]
    assert sample.title == "SQL 注入漏洞原理与修复"
    assert "sqli" in sample.tags
    assert sample.category == "web-security"


def test_chunking_splits_by_heading():
    corpus = load_corpus(settings.knowledge_dir)
    chunks = [c for c in corpus if c.source == "idor.md"]
    # idor.md 有 4 个二级标题，应切出多个 chunk
    assert len(chunks) >= 3


def test_tokenizer_mixed_language():
    tokens = tokenize("SQL注入 sqli_test")
    assert "sqli_test" in tokens
    assert any("\u6ce8\u5165" in t for t in tokens)  # 中文 bigram"注入"


def test_hybrid_search_sqli(retriever):
    hits = retriever.search_sync("什么是SQL注入，如何防范", top_k=3)
    assert hits, "应返回检索结果"
    top_meta = hits[0].metadata
    assert "sql" in top_meta["title"].lower() or "sqli" in top_meta["tags"]
    # 混合评分组成完整
    assert 0.0 <= hits[0].score <= 1.0 + 1e-6
    assert hits[0].vector_score >= 0 and hits[0].bm25_score >= 0


def test_hybrid_search_hardcoded_secret(retriever):
    hits = retriever.search_sync("前端硬编码 api key 泄露", top_k=3)
    assert hits
    sources = {h.metadata["source"] for h in hits}
    assert "hardcoded-secrets.md" in sources


def test_search_api_contract():
    res = client.post("/api/v1/search", json={"query": "XSS 跨站脚本", "top_k": 3})
    assert res.status_code == 200
    body = res.json()
    assert body["total"] >= 1
    hit = body["results"][0]
    for key in ("text", "score", "vector_score", "bm25_score", "metadata"):
        assert key in hit
    assert hit["metadata"]["source"] == "xss.md"


def test_search_api_empty_query_rejected():
    res = client.post("/api/v1/search", json={"query": "", "top_k": 3})
    assert res.status_code == 422
