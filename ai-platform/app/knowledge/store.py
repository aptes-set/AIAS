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
import logging
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

logger = logging.getLogger(__name__)

DEFAULT_PATH = os.getenv("KNOWLEDGE_DB", "/app/data/knowledge.db")
MAX_TEXT = 20000

_SCHEMA = """
CREATE TABLE IF NOT EXISTS knowledge_doc (
    url         TEXT PRIMARY KEY,
    source      TEXT,
    title       TEXT,
    text        TEXT NOT NULL,
    sha256      TEXT NOT NULL,
    fetched_at  TEXT NOT NULL,
    ttl_days    INTEGER NOT NULL DEFAULT 180
);
CREATE INDEX IF NOT EXISTS idx_kdoc_sha ON knowledge_doc(sha256);
CREATE INDEX IF NOT EXISTS idx_kdoc_fetched ON knowledge_doc(fetched_at);
"""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _connect(path: str | None = None) -> sqlite3.Connection:
    target = path or DEFAULT_PATH
    Path(target).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(target)
    conn.executescript(_SCHEMA)
    return conn


def _sha(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8", errors="ignore")).hexdigest()


def remember(url: str, text: str, *, source: str = "", title: str = "",
             ttl_days: int = 180, fetched_at: str = "", path: str | None = None) -> bool:
    """存一份文档。返回 True 表示新增/更新，False 表示同文已存在（去重）。"""
    if not url or not (text or "").strip():
        return False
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
                "INSERT INTO knowledge_doc(url,source,title,text,sha256,fetched_at,ttl_days) "
                "VALUES(?,?,?,?,?,?,?) ON CONFLICT(url) DO UPDATE SET "
                "source=excluded.source, title=excluded.title, text=excluded.text, "
                "sha256=excluded.sha256, fetched_at=excluded.fetched_at, ttl_days=excluded.ttl_days",
                (url, source, title, text[:MAX_TEXT], digest, fetched, int(ttl_days)),
            )
        return True
    except Exception:  # noqa: BLE001  缓存失败绝不能影响主流程
        logger.exception("knowledge remember failed url=%s", url)
        return False


def recall(query: str, *, limit: int = 3, include_stale: bool = False,
           path: str | None = None) -> list[dict]:
    """按关键词召回本地缓存（简单 LIKE；够用且可解释）。"""
    terms = [t for t in (query or "").split() if len(t) >= 2][:5]
    if not terms:
        return []
    try:
        with _connect(path) as conn:
            where = " OR ".join(["text LIKE ?" for _ in terms] + ["title LIKE ?" for _ in terms])
            params = [f"%{t}%" for t in terms] * 2
            rows = conn.execute(
                "SELECT url,source,title,text,fetched_at,ttl_days FROM knowledge_doc "
                f"WHERE {where} ORDER BY fetched_at DESC LIMIT ?",
                (*params, max(1, int(limit))),
            ).fetchall()
    except Exception:  # noqa: BLE001
        logger.exception("knowledge recall failed")
        return []

    out: list[dict] = []
    for url, source, title, text, fetched_at, ttl_days in rows:
        stale = _is_stale(fetched_at, ttl_days)
        if stale and not include_stale:
            continue
        out.append({
            "url": url, "source": source or "", "title": title or "",
            "text": text or "", "fetched_at": fetched_at or "",
            "stale": stale,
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
