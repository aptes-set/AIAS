"""知识入库（P2 第二波）：把抓到的文档落成可复用的本地缓存。

为什么需要：
- 现场查询每次都联网，**同一份 NVD 页面会被抓 N 次**（慢且不礼貌）；
- 断网时无法给答案，有了缓存就可以"降级但有引用"；
- 采集管道的第一块：先能"存"，再谈"抽取/图谱/审核"。

存储：SQLite（``data/knowledge.db``，随 data 卷持久化）。
- 主键 ``url``；``sha256`` 用于去重（同文不同 URL 只留一份正文）；
- ``fetched_at`` + ``ttl_days`` 决定是否过期；
- 只存**公开可引用**的摘要正文，不存付费墙内容（ADR-006）。
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

logger = logging.getLogger(__name__)

DEFAULT_PATH = os.getenv("KNOWLEDGE_DB", "/app/data/knowledge.db")
MAX_TEXT = 20000
#: 语法/索引版本：变更时触发一次全量重建（A5-4）
GRAM_VERSION = "1"
#: 只对前 N 个字符建 bigram（正文可能 20k 字符，全建索引太大）
GRAM_TEXT_LIMIT = 3000
#: 抽取字段版本：升级时对老库补算一次
FIELDS_VERSION = "1"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS knowledge_doc (
    url         TEXT PRIMARY KEY,
    source      TEXT,
    title       TEXT,
    text        TEXT NOT NULL,
    sha256      TEXT NOT NULL,
    fetched_at  TEXT NOT NULL,
    ttl_days    INTEGER NOT NULL DEFAULT 180,
    fields      TEXT
);
CREATE INDEX IF NOT EXISTS idx_kdoc_sha ON knowledge_doc(sha256);
CREATE INDEX IF NOT EXISTS idx_kdoc_fetched ON knowledge_doc(fetched_at);
-- A5-4：中文没有空格，不能靠 LIKE 整词命中。用「字符 bigram 倒排」做子串召回。
CREATE TABLE IF NOT EXISTS knowledge_gram (
    doc_url TEXT NOT NULL,
    gram    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_kgram_gram ON knowledge_gram(gram);
CREATE INDEX IF NOT EXISTS idx_kgram_doc ON knowledge_gram(doc_url);
CREATE TABLE IF NOT EXISTS knowledge_meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);
"""

_CJK = re.compile(r"[\u4e00-\u9fff]")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _normalize(text: str) -> str:
    """小写 + 去掉空白/标点；保留字母数字与 CJK。"""
    text = (text or "").lower()
    return "".join(ch for ch in text if ch.isalnum())


def _grams(text: str, *, limit: int = GRAM_TEXT_LIMIT) -> list[str]:
    """字符 bigram（覆盖中文：不需要分词，2 字词也能召回）。"""
    norm = _normalize(text)[:limit]
    if len(norm) < 2:
        return []
    return [norm[i:i + 2] for i in range(len(norm) - 1)]


def _insert_grams(conn: sqlite3.Connection, url: str, title: str, text: str) -> None:
    conn.execute("DELETE FROM knowledge_gram WHERE doc_url=?", (url,))
    grams = sorted(set(_grams(f"{title or ''} {text or ''}")))
    if grams:
        conn.executemany(
            "INSERT INTO knowledge_gram(doc_url, gram) VALUES(?, ?)",
            [(url, gram) for gram in grams],
        )


def _ensure_grams(conn: sqlite3.Connection) -> None:
    """老库/首次升级时补建 bigram 索引（只做一次，版本号记在 meta 表）。"""
    try:
        row = conn.execute(
            "SELECT value FROM knowledge_meta WHERE key='gram_version'"
        ).fetchone()
    except sqlite3.Error:
        return
    if row and row[0] == GRAM_VERSION:
        return
    try:
        rows = conn.execute("SELECT url, title, text FROM knowledge_doc").fetchall()
        conn.execute("DELETE FROM knowledge_gram")
        for url, title, text in rows:
            _insert_grams(conn, url, title, text)
        conn.execute(
            "INSERT INTO knowledge_meta(key, value) VALUES('gram_version', ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (GRAM_VERSION,),
        )
        conn.commit()
    except sqlite3.Error:
        logger.exception("knowledge gram backfill failed")


def _connect(path: str | None = None) -> sqlite3.Connection:
    target = path or DEFAULT_PATH
    Path(target).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(target)
    conn.executescript(_SCHEMA)
    _ensure_grams(conn)
    _ensure_fields(conn)
    return conn


def _ensure_fields(conn: sqlite3.Connection) -> None:
    """老库补 fields 列；并按 FIELDS_VERSION 补算一次抽取字段。"""
    columns = [row[1] for row in conn.execute("PRAGMA table_info(knowledge_doc)")]
    if "fields" not in columns:
        conn.execute("ALTER TABLE knowledge_doc ADD COLUMN fields TEXT")
    row = conn.execute(
        "SELECT value FROM knowledge_meta WHERE key='fields_version'").fetchone()
    if row and row[0] == FIELDS_VERSION:
        return
    from app.knowledge.parser import extract_fields

    rows = conn.execute("SELECT url, title, text FROM knowledge_doc").fetchall()
    for url, title, text in rows:
        fields = extract_fields(f"{title or ''}\n{text or ''}")
        conn.execute("UPDATE knowledge_doc SET fields=? WHERE url=?",
                     (json.dumps(fields, ensure_ascii=False), url))
    conn.execute(
        "INSERT INTO knowledge_meta(key, value) VALUES('fields_version', ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (FIELDS_VERSION,))
    conn.commit()


def _parse_fields(raw) -> dict:
    if not raw:
        return {}
    try:
        value = json.loads(raw)
        return value if isinstance(value, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _sha(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8", errors="ignore")).hexdigest()


def remember(url: str, text: str, *, source: str = "", title: str = "",
             ttl_days: int = 180, fetched_at: str = "", path: str | None = None,
             fields: dict | None = None) -> bool:
    """存一份文档。返回 True 表示新增/更新，False 表示同文已存在（去重）。"""
    if not url or not (text or "").strip():
        return False
    if fields is None:
        from app.knowledge.parser import extract_fields

        fields = extract_fields(f"{title or ''}\n{text or ''}")
    digest = _sha(text)
    fetched = fetched_at or _now().isoformat(timespec="seconds")
    try:
        with _connect(path) as conn:
            dup = conn.execute(
                "SELECT url FROM knowledge_doc WHERE sha256=? LIMIT 1", (digest,)
            ).fetchone()
            if dup and dup[0] != url:
                # 同文不同 URL：不重复存正文，只记一条别名（保留原记录）
                logger.info("knowledge dedupe: %s == %s", url, dup[0])
                return False
            conn.execute(
                "INSERT INTO knowledge_doc(url,source,title,text,sha256,fetched_at,ttl_days,fields) "
                "VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(url) DO UPDATE SET "
                "source=excluded.source, title=excluded.title, text=excluded.text, "
                "sha256=excluded.sha256, fetched_at=excluded.fetched_at, ttl_days=excluded.ttl_days, "
                "fields=excluded.fields",
                (url, source, title, text[:MAX_TEXT], digest, fetched, int(ttl_days),
                 json.dumps(fields, ensure_ascii=False)),
            )
            _insert_grams(conn, url, title, text)
        return True
    except Exception:  # noqa: BLE001  缓存失败绝不能影响主流程
        logger.exception("knowledge remember failed url=%s", url)
        return False


def recall(query: str, *, limit: int = 3, include_stale: bool = False,
           path: str | None = None) -> list[dict]:
    """按关键词召回本地缓存（A5-4：字符 bigram 倒排，中文不需要分词）。

    打分：命中 bigram 数 / 查询 bigram 数；先按命中数取候选，再按 fetched_at 排。
    单字符查询直接放弃（噪音太大）；索引缺失/异常时回退到旧的 LIKE 实现。
    """
    normalized = _normalize(query)
    if len(normalized) < 2:
        return []
    query_grams = sorted(set(_grams(normalized, limit=200)))
    if not query_grams:
        return []

    try:
        with _connect(path) as conn:
            placeholders = ",".join("?" for _ in query_grams)
            scored = conn.execute(
                f"SELECT doc_url, COUNT(*) AS c FROM knowledge_gram "
                f"WHERE gram IN ({placeholders}) GROUP BY doc_url "
                "ORDER BY c DESC LIMIT ?",
                (*query_grams, max(20, int(limit) * 10)),
            ).fetchall()
            if not scored:
                return []
            # 至少覆盖一半查询 bigram，避免长查询只命中一个常用字就召回
            threshold = max(1, (len(query_grams) + 1) // 2)
            candidates = [(url, int(count)) for url, count in scored if int(count) >= threshold]
            if not candidates:
                # 长查询可能因为跨词 bigram 不连续而全不过阈值：退一步取最高分前几个
                candidates = [(url, int(count)) for url, count in scored[:max(1, int(limit))]]
            scores = dict(candidates)
            urls = [url for url, _ in candidates]
            url_placeholders = ",".join("?" for _ in urls)
            rows = conn.execute(
                "SELECT url,source,title,text,fetched_at,ttl_days,fields FROM knowledge_doc "
                f"WHERE url IN ({url_placeholders})",  # nosec B608 - 仅拼接 ? 占位符
                (*urls,),
            ).fetchall()
    except Exception:  # noqa: BLE001
        logger.exception("knowledge recall failed; fallback to LIKE")
        return _recall_like(query, limit=limit, include_stale=include_stale, path=path)

    out: list[dict] = []
    has_cjk = bool(_CJK.search(normalized))
    min_score = max(1, -(-len(query_grams) * 3 // 5))  # ceil(0.6 * n)
    for url, source, title, text, fetched_at, ttl_days, fields_raw in rows:
        stale = _is_stale(fetched_at, ttl_days)
        if stale and not include_stale:
            continue
        # 二次过滤：CVE/英文查询要求"整串出现"（否则 2099 会召回 2024）；
        # 中文按 bigram 覆盖率（≥60%）兜底，因为中文没有空格、跨词是常态。
        doc_norm = _normalize(f"{title or ''} {text or ''}")[:GRAM_TEXT_LIMIT]
        score = scores.get(url, 0)
        if normalized not in doc_norm and not (has_cjk and score >= min_score):
            continue
        out.append({
            "url": url, "source": source or "", "title": title or "",
            "text": text or "", "fetched_at": fetched_at or "",
            "fields": _parse_fields(fields_raw),
            "stale": stale,
            "_score": score,
        })
    out.sort(key=lambda item: (item["_score"], item["fetched_at"]), reverse=True)
    for item in out:
        item.pop("_score", None)
    return out[:max(1, int(limit))]


def _recall_like(query: str, *, limit: int, include_stale: bool,
                 path: str | None) -> list[dict]:
    """旧实现（保留为兜底）：空格分词 + LIKE 整词匹配。"""
    terms = [t for t in (query or "").split() if len(t) >= 2][:5]
    if not terms:
        return []
    try:
        with _connect(path) as conn:
            where = " OR ".join(["text LIKE ?" for _ in terms] + ["title LIKE ?" for _ in terms])
            params = [f"%{t}%" for t in terms] * 2
            rows = conn.execute(
                "SELECT url,source,title,text,fetched_at,ttl_days,fields FROM knowledge_doc "
                f"WHERE {where} ORDER BY fetched_at DESC LIMIT ?",  # nosec B608 - where 只拼 text/title LIKE 占位符
                (*params, max(1, int(limit))),
            ).fetchall()
    except Exception:  # noqa: BLE001
        logger.exception("knowledge recall (LIKE fallback) failed")
        return []
    out: list[dict] = []
    for url, source, title, text, fetched_at, ttl_days, fields_raw in rows:
        stale = _is_stale(fetched_at, ttl_days)
        if stale and not include_stale:
            continue
        out.append({
            "url": url, "source": source or "", "title": title or "",
            "text": text or "", "fetched_at": fetched_at or "",
            "fields": _parse_fields(fields_raw), "stale": stale,
        })
    return out


def _is_stale(fetched_at: str, ttl_days: int) -> bool:
    try:
        ts = datetime.fromisoformat(fetched_at)
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        return _now() - ts > timedelta(days=int(ttl_days or 0))
    except Exception:  # noqa: BLE001
        return True


def stats(path: str | None = None) -> dict:
    try:
        with _connect(path) as conn:
            total = conn.execute("SELECT COUNT(*) FROM knowledge_doc").fetchone()[0]
            sources = conn.execute(
                "SELECT source, COUNT(*) FROM knowledge_doc GROUP BY source"
            ).fetchall()
        return {"docs": int(total), "by_source": {s or "": int(c) for s, c in sources}}
    except Exception:  # noqa: BLE001
        return {"docs": 0, "by_source": {}}
