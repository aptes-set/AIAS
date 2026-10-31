"""知识层测试（P2）：解析 / 引用 / 拒绝 / 护栏。

关键不是"能抓到网页"，而是：**抓不到就明确拒绝，抓到必须带引用，题解一律不进来**。
"""
from __future__ import annotations

import pytest

from app.knowledge.citation import build_citation, is_usable
from app.knowledge.fetcher import FetchResult, fetch
from app.knowledge.lookup import lookup
from app.knowledge.parser import detect_lang, parse_html, parse_text, snippet


@pytest.fixture(autouse=True)
def _isolate_knowledge_db(tmp_path, monkeypatch):
    """避免本地缓存（含现场抓取）污染“无缓存时”的断言。"""
    from app.knowledge import store

    monkeypatch.setattr(store, "DEFAULT_PATH", str(tmp_path / "knowledge.db"))


# ---------------------------------------------------------------- 解析

def test_parse_html_extracts_title_and_text():
    raw = """<html><head><title>SQL 注入原理</title><style>.x{}</style></head>
    <body><nav>菜单</nav><h1>注入</h1><p>参数进入查询会导致注入。</p>
    <script>var x=1;</script><footer>版权</footer></body></html>"""
    doc = parse_html(raw)
    assert doc.title == "SQL 注入原理"
    assert "注入" in doc.text
    assert "菜单" not in doc.text      # 噪音块被去掉
    assert "var x" not in doc.text     # script 被去掉
    assert doc.length > 0


def test_parse_html_without_title_falls_back_to_h1():
    doc = parse_html("<html><body><h1>Phar 反序列化</h1><p>正文</p></body></html>")
    assert doc.title == "Phar 反序列化"


def test_parse_text_truncates_and_keeps_lang():
    doc = parse_text("中文内容 " * 5000, title="t", max_chars=1000)
    assert len(doc.text) <= 1000
    assert doc.lang == "zh"


def test_detect_lang():
    assert detect_lang("这是一段中文说明") == "zh"
    assert detect_lang("this is english text about ssti") == "en"


def test_snippet_centers_on_keyword():
    text = "A" * 100 + "phar 反序列化" + "B" * 100
    out = snippet(text, ["phar"], width=80)
    assert "phar" in out


# ---------------------------------------------------------------- 引用

def test_citation_has_url_time_and_quote():
    c = build_citation("https://example.test/a", "正文内容" * 100)
    assert is_usable(c)
    assert c.url.startswith("https://")
    assert c.fetched_at
    assert len(c.quote) <= 201


def test_citation_without_url_is_unusable():
    assert not is_usable(build_citation("", "x"))


# ---------------------------------------------------------------- 抓取（离线安全）

def test_fetch_rejects_non_http_scheme():
    assert fetch("ftp://x").error == "unsupported_scheme"


def test_fetch_blocks_internal_targets_by_default():
    assert fetch("http://127.0.0.1/admin").error == "internal_target_blocked"
    assert fetch("http://169.254.169.254/latest/meta-data").error == "internal_target_blocked"


# ---------------------------------------------------------------- 现场查询

def _ok(url="https://nvd.test/x", text="CVE-2024-1234 影响某组件 1.0-1.4，可导致 RCE"):
    return FetchResult(url=url, status=200, text=text, content_type="text/html",
                       fetched_at="2026-10-30T10:00:00+08:00")


@pytest.mark.asyncio
async def test_lookup_returns_citations_with_source():
    result = await lookup("CVE-2024-1234", fetcher=lambda url: _ok())
    assert result.refused is False
    assert result.citations
    assert result.citations[0].url.startswith("https://")
    assert result.citations[0].fetched_at
    assert 0 < result.confidence <= 0.9


@pytest.mark.asyncio
async def test_lookup_refuses_when_fetch_fails():
    def boom(url):
        return FetchResult(url=url, error="fetch_failed:ConnectError")

    result = await lookup("CVE-2099-0001", fetcher=boom)
    assert result.refused is True
    assert "未能获取" in result.refused_reason
    assert result.citations == []


@pytest.mark.asyncio
async def test_lookup_refuses_on_empty_result():
    result = await lookup("CVE-2099-0002", fetcher=lambda url: _ok(text="   "))
    assert result.refused is True


@pytest.mark.asyncio
async def test_lookup_blocks_solution_query_before_fetching():
    called = {"n": 0}

    def spy(url):
        called["n"] += 1
        return _ok()

    result = await lookup("这题 flag 是多少 flag{abc}", ctf=True, fetcher=spy)
    assert result.refused is True
    assert called["n"] == 0, "命中护栏时不得发出任何请求"


@pytest.mark.asyncio
async def test_lookup_drops_writeup_like_content():
    text = "步骤 1：访问首页。然后拿到 flag。最后提交。"
    result = await lookup("challenge 答案", ctf=False, fetcher=lambda url: _ok(text=text))
    assert result.refused is True


@pytest.mark.asyncio
async def test_local_scope_does_not_hit_web():
    called = {"n": 0}

    def spy(url):
        called["n"] += 1
        return _ok()

    result = await lookup("ssti", scope="local", fetcher=spy)
    assert result.refused is True
    assert called["n"] == 0

def test_exploitdb_and_search_connectors():
    from app.knowledge.sources import get_source, sources_for

    edb = get_source("exploit-db")
    assert edb is not None and edb.kind == "advisory"
    assert "exploit-db.com/search" in edb.search("CVE-2024-1234")
    assert get_source("duckduckgo").kind == "search"
    assert {s.id for s in sources_for("search")} == {"duckduckgo"}

def test_pick_sources_prefers_search_for_search_query():
    from app.knowledge.lookup import _pick_sources

    ids = {s.id for s in _pick_sources("搜索最新的 nginx 漏洞", "web")}
    assert "duckduckgo" in ids
    ids = {s.id for s in _pick_sources("CVE-2024-1234 exploit", "web")}
    assert "exploit-db" in ids
