"""来源注册表（P2）。

只列**官方/可公开访问**的来源，优先 API/RSS。每个来源带 ``ttl_days``：
CVE/公告类 7 天，方法论文档 180 天——过期结果降权并标 ``stale``（ADR-006 §6.5）。
"""
from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import quote_plus


@dataclass(frozen=True)
class Source:
    id: str
    name: str
    base: str
    kind: str            # api | advisory | docs
    ttl_days: int
    search_url: str = ""

    def search(self, query: str) -> str:
        if not self.search_url:
            return self.base
        return self.search_url.format(q=quote_plus(query or ""))


SOURCES: tuple[Source, ...] = (
    Source("nvd", "NVD", "https://services.nvd.nist.gov/rest/json/cves/2.0",
           "api", 7, "https://services.nvd.nist.gov/rest/json/cves/2.0?keywordSearch={q}"),
    Source("github-advisory", "GitHub Advisory",
           "https://api.github.com/advisories", "advisory", 7,
           "https://api.github.com/advisories?query={q}"),
    Source("cisa-kev", "CISA KEV",
           "https://www.cisa.gov/known-exploited-vulnerabilities-catalog", "advisory", 7),
    Source("owasp", "OWASP", "https://owasp.org/www-project-top-ten/", "docs", 180),
    Source("portswigger", "PortSwigger Web Security Academy",
           "https://portswigger.net/web-security/all-materials", "docs", 180),
    Source("ctf-wiki", "CTF Wiki", "https://ctf-wiki.org/", "docs", 180),
    Source("exploit-db", "Exploit-DB",
           "https://www.exploit-db.com/", "advisory", 7,
           "https://www.exploit-db.com/search?q={q}"),
    Source("duckduckgo", "DuckDuckGo HTML",
           "https://html.duckduckgo.com/html/", "search", 1,
           "https://html.duckduckgo.com/html/?q={q}"),
)


def sources_for(kind: str = "") -> list[Source]:
    if not kind:
        return list(SOURCES)
    return [s for s in SOURCES if s.kind == kind]


def get_source(source_id: str) -> Source | None:
    for source in SOURCES:
        if source.id == source_id:
            return source
    return None
