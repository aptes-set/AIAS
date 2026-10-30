"""知识入库测试（P2 第二波）：存、去重、过期、召回。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.knowledge import store


def _db(tmp_path):
    return str(tmp_path / "knowledge_test.db")


def test_remember_and_recall(tmp_path):
    db = _db(tmp_path)
    assert store.remember("https://nvd.test/a", "CVE-2024-1 影响组件 1.0", source="nvd",
                          title="NVD 条目", path=db) is True
    rows = store.recall("CVE-2024-1", path=db)
    assert len(rows) == 1
    assert rows[0]["url"] == "https://nvd.test/a"
    assert rows[0]["stale"] is False


def test_same_content_different_url_is_deduped(tmp_path):
    db = _db(tmp_path)
    text = "同一篇文档内容"
    assert store.remember("https://a.test/x", text, path=db) is True
    assert store.remember("https://b.test/y", text, path=db) is False
    assert len(store.recall("同一篇", path=db)) == 1


def test_same_url_updates_in_place(tmp_path):
    db = _db(tmp_path)
    store.remember("https://a.test/x", "第一版内容", path=db)
    store.remember("https://a.test/x", "第二版内容 更新", path=db)
    rows = store.recall("第二版", path=db)
    assert len(rows) == 1


def test_stale_docs_are_filtered_by_default(tmp_path):
    db = _db(tmp_path)
    old = (datetime.now(timezone.utc) - timedelta(days=400)).isoformat(timespec="seconds")
    store.remember("https://old.test/x", "过期内容 about ssti", ttl_days=30,
                   fetched_at=old, path=db)
    assert store.recall("ssti", path=db) == []
    assert len(store.recall("ssti", include_stale=True, path=db)) == 1


def test_recall_requires_terms(tmp_path):
    db = _db(tmp_path)
    store.remember("https://a.test/x", "内容", path=db)
    assert store.recall("", path=db) == []
    assert store.recall("a", path=db) == []   # 单字符不召回，避免噪音


def test_stats_counts_by_source(tmp_path):
    db = _db(tmp_path)
    store.remember("https://a.test/1", "第一条 unique-one", source="nvd", path=db)
    store.remember("https://a.test/2", "第二条 unique-two", source="nvd", path=db)
    store.remember("https://a.test/3", "第三条 unique-three", source="owasp", path=db)
    info = store.stats(path=db)
    assert info["docs"] == 3
    assert info["by_source"]["nvd"] == 2
    assert info["by_source"]["owasp"] == 1


def test_empty_input_is_ignored(tmp_path):
    db = _db(tmp_path)
    assert store.remember("", "x", path=db) is False
    assert store.remember("https://a.test/x", "   ", path=db) is False
