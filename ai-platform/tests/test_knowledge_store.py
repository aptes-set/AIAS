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


# ---------------------------------------------------------------- A5-4 中文 bigram 召回


def test_chinese_query_matches_despite_spaces(tmp_path):
    """旧 LIKE 实现会被空格打败：查 "SQL注入" 命不中正文 "SQL 注入"。"""
    db = _db(tmp_path)
    store.remember("https://owasp.test/sqli", "SQL 注入漏洞的利用方式：联合查询与盲注",
                   title="SQL 注入", source="owasp", path=db)
    rows = store.recall("SQL注入", path=db)
    assert rows and rows[0]["url"] == "https://owasp.test/sqli"


def test_chinese_cross_word_query(tmp_path):
    """两个词在正文里不相邻（注入…利用），bigram 只要覆盖一半就算命中。"""
    db = _db(tmp_path)
    store.remember("https://a.test/x", "SQL 注入漏洞的利用方式与绕过技巧", path=db)
    rows = store.recall("注入 利用", path=db)
    assert rows and rows[0]["url"] == "https://a.test/x"


def test_recall_ranks_more_overlap_first(tmp_path):
    db = _db(tmp_path)
    store.remember("https://a.test/more", "SQL 注入 利用 盲注 联合查询", path=db)
    store.remember("https://b.test/less", "SQL 注入 简介", path=db)
    rows = store.recall("SQL注入利用", path=db, limit=2)
    assert [r["url"] for r in rows][:1] == ["https://a.test/more"]


def test_english_partial_still_matches(tmp_path):
    db = _db(tmp_path)
    store.remember("https://a.test/e", "vulnerability detection with rules", path=db)
    assert store.recall("vuln", path=db)


def test_legacy_db_gets_grams_backfilled(tmp_path):
    """老库没有 gram/meta：recall 时自动补建（一次性）。"""
    import sqlite3

    db = _db(tmp_path)
    store.remember("https://a.test/x", "SQL 注入 利用", path=db)
    conn = sqlite3.connect(db)
    conn.execute("DELETE FROM knowledge_gram")
    conn.execute("DELETE FROM knowledge_meta")
    conn.commit()
    conn.close()

    rows = store.recall("SQL注入", path=db)
    assert rows and rows[0]["url"] == "https://a.test/x"


def test_cve_query_does_not_match_another_cve(tmp_path):
    """bigram 召回不能把 CVE-2099-0001 召回成 CVE-2024-1234（必须整串出现）。"""
    db = _db(tmp_path)
    store.remember("https://nvd.test/x", "CVE-2024-1234 影响组件 1.0-1.4", path=db)
    assert store.recall("CVE-2099-0001", path=db) == []

def test_extracts_structured_fields(tmp_path):
    db = _db(tmp_path)
    store.remember(
        "https://nvd.test/cve", "CVE-2024-1234 nginx 1.2.3 SQL injection 远程代码执行",
        title="NVD", path=db,
    )
    rows = store.recall("CVE-2024-1234", path=db)
    fields = rows[0]["fields"]
    assert "CVE-2024-1234" in fields["cves"]
    assert "nginx" in fields["products"]
    assert "1.2.3" in fields["versions"]
    assert "sqli" in fields["techniques"]
    assert "rce" in fields["techniques"]


def test_conflict_detected_for_same_cve_with_different_versions(tmp_path):
    from app.knowledge.lookup import _detect_conflict

    db = _db(tmp_path)
    store.remember("https://a.test/1", "CVE-2024-1234 nginx 1.2.3", path=db)
    store.remember("https://b.test/2", "CVE-2024-1234 nginx 1.2.4", path=db)
    rows = store.recall("CVE-2024-1234", path=db, limit=5)
    assert len(rows) >= 2
    assert _detect_conflict(rows) is True


def test_legacy_fields_are_backfilled(tmp_path):
    import sqlite3

    db = _db(tmp_path)
    store.remember("https://a.test/x", "CVE-2024-9999 nginx 2.0.1", path=db)
    conn = sqlite3.connect(db)
    conn.execute("UPDATE knowledge_doc SET fields=NULL")
    conn.execute("DELETE FROM knowledge_meta WHERE key='fields_version'")
    conn.commit()
    conn.close()
    rows = store.recall("CVE-2024-9999", path=db)
    assert "CVE-2024-9999" in rows[0]["fields"]["cves"]
