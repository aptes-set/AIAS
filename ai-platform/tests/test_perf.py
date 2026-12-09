"""模块七验收测试：并发限制、批量归纳、检索缓存。

LLM 通过 monkeypatch 模拟并统计在飞请求数，验证信号量上限生效。
"""
import asyncio

import pytest
from fastapi.testclient import TestClient

from app import concurrency as concurrency_module
from app.main import app
from app.services import analyzer as analyzer_module

client = TestClient(app)


@pytest.fixture(autouse=True)
def fresh_cache(monkeypatch):
    from app.cache import TTLCache

    monkeypatch.setattr(analyzer_module, "cache", TTLCache())


def test_analyze_concurrency_semaphore(monkeypatch):
    """并发限制：模拟慢速 LLM，观察同时在飞请求数不超过信号量上限。"""
    state = {"in_flight": 0, "max_in_flight": 0}

    async def slow_chat_json(system_prompt, user_prompt, history=None, temperature=0.2):
        state["in_flight"] += 1
        state["max_in_flight"] = max(state["max_in_flight"], state["in_flight"])
        await asyncio.sleep(0.05)
        state["in_flight"] -= 1
        return {
            "risk_type": "other",
            "confidence": 0.4,
            "explanation": "并发测试",
            "fix_suggestion": "无",
        }

    monkeypatch.setattr(analyzer_module.llm, "available", True)
    monkeypatch.setattr(analyzer_module.llm, "chat_json", slow_chat_json)
    # analyzer 模块以 `from ... import analyze_semaphore` 持有名字，需在原地替换
    monkeypatch.setattr(analyzer_module, "analyze_semaphore", asyncio.Semaphore(2))

    import httpx

    async def burst():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:

            async def fire(i):
                r = await http.post("/api/v1/analyze-js", json={"code_snippet": f"console.log({i})"})
                assert r.status_code == 200

            await asyncio.gather(*(fire(i) for i in range(10)))

    asyncio.run(burst())

    assert state["max_in_flight"] <= 2, f"实际最大在飞 {state['max_in_flight']}，超过信号量上限 2"


def test_retriever_search_cache():
    """检索缓存：同一查询第二次应命中缓存（结果一致且 provider 无变化）。"""
    from app.config import settings
    from app.kb.embeddings import LocalHashingEmbeddingProvider
    from app.kb.loader import load_corpus
    from app.kb.retriever import HybridRetriever
    from app.kb.vector_store import InMemoryStore

    r = HybridRetriever(
        provider=LocalHashingEmbeddingProvider(),
        store=InMemoryStore(),
        corpus=load_corpus(settings.knowledge_dir),
    )
    first = r.search_sync("订单越权访问", top_k=3)
    assert len(r._cache) == 1, "首次查询应写入缓存"
    second = r.search_sync("订单越权访问", top_k=3)
    assert [h.text for h in first] == [h.text for h in second]
    # 不同查询不共享缓存条目
    r.search_sync("XSS 防御", top_k=3)
    assert len(r._cache) == 2


def test_summarize_batch_fallback(monkeypatch):
    # 2026-12-10 ?? NEW-06????? DEEPSEEK_API_KEY?fallback ?? False?
    # ???????"????"??????? LLM??????????? key?
    from app.services import batch as batch_module
    monkeypatch.setattr(batch_module.llm, "available", False)
    """批量归纳（降级模式）：分批正确、分组计数覆盖全部条目。"""
    items = []
    for i in range(45):
        items.append({"vuln_name": f"漏洞{i} SQL注入风险" if i % 2 == 0 else f"漏洞{i} 越权访问", "level": "高危", "description": "测试条目"})
    res = client.post("/api/v1/summarize-batch", json=items)
    assert res.status_code == 200
    body = res.json()
    assert body["total"] == 45
    # 默认每批 20 条 → 3 批
    assert body["batch_count"] == 3
    assert body["fallback"] is True
    assert body["summary"]
    group_total = sum(g["count"] for g in body["groups"])
    assert group_total == 45, "分组计数必须覆盖全部条目"


def test_summarize_batch_llm_path(monkeypatch):
    """批量归纳（LLM 模拟）：批间循环调用并合并分组。"""
    from app.services import batch as batch_module

    calls = {"n": 0}

    async def fake_chat_json(system_prompt, user_prompt, history=None, temperature=0.2):
        calls["n"] += 1
        return {"batch_summary": f"第 {calls['n']} 批归纳完成", "groups": [{"name": "注入类", "count": 15}]}

    monkeypatch.setattr(batch_module.llm, "available", True)
    monkeypatch.setattr(batch_module.llm, "chat_json", fake_chat_json)

    items = [{"vuln_name": f"SQL 注入 {i}", "level": "高危", "description": ""} for i in range(30)]
    res = client.post("/api/v1/summarize-batch", json=items)
    body = res.json()
    assert body["fallback"] is False
    assert body["batch_count"] == 2  # 30 条 → 2 批
    assert calls["n"] == 2
    assert sum(g["count"] for g in body["groups"]) == 30


def test_summarize_batch_empty_rejected():
    res = client.post("/api/v1/summarize-batch", json=[])
    assert res.status_code == 422
