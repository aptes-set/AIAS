"""引用构造（ADR-006 §6.2）。

报告里任何来自外部文档的论断都必须能回溯：URL + 抓取时间 + 短引用。
**没有引用的结论不允许写进报告。**
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone

MAX_QUOTE = 200


@dataclass
class Citation:
    url: str
    title: str = ""
    quote: str = ""
    fetched_at: str = ""
    source: str = ""
    stale: bool = False

    def as_dict(self) -> dict:
        return {
            "url": self.url,
            "title": self.title,
            "quote": self.quote,
            "fetched_at": self.fetched_at,
            "source": self.source,
            "stale": self.stale,
        }


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def build_citation(
    url: str,
    text: str = "",
    *,
    title: str = "",
    source: str = "",
    fetched_at: str = "",
    stale: bool = False,
    quote_at: int = 0,
) -> Citation:
    """从正文里截一段作为短引用（最多 200 字），并带上时间。"""
    snippet = ""
    if text:
        start = max(0, min(int(quote_at or 0), max(0, len(text) - 1)))
        snippet = text[start:start + MAX_QUOTE].strip()
        if len(text) > start + MAX_QUOTE:
            snippet = snippet.rstrip() + "…"
    return Citation(
        url=url,
        title=title,
        quote=snippet,
        fetched_at=fetched_at or _now(),
        source=source,
        stale=stale,
    )


def is_usable(citation: Citation) -> bool:
    """引用可用性：必须有 URL 与时间，否则按"不可用"处理（宁可不说）。"""
    return bool(citation.url) and bool(citation.fetched_at)
