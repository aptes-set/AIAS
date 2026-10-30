"""知识层（P2）：采集 → 解析 → 引用 → 现场查询。

设计约束（ADR-006）：
- **结构化目录是权威**，文档只做"帮写参数 + 提供引用"；
- 每个结果必须带 ``url + fetched_at``，缺元数据直接丢弃；
- 查不到必须 ``refused=true``，不许编。
"""
from app.knowledge.citation import Citation, build_citation
from app.knowledge.fetcher import FetchResult, fetch
from app.knowledge.lookup import LookupResult, lookup
from app.knowledge.parser import ParsedDoc, parse_html, parse_text
from app.knowledge.sources import SOURCES, Source, sources_for

__all__ = [
    "Citation",
    "build_citation",
    "FetchResult",
    "fetch",
    "LookupResult",
    "lookup",
    "ParsedDoc",
    "parse_html",
    "parse_text",
    "SOURCES",
    "Source",
    "sources_for",
]
