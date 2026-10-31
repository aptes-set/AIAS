"""现场查询（P2）：本地优先 → 现场检索 → 带引用回答；查不到就拒绝。

对外契约（04-CONTRACTS §3.4 / ADR-006 §6.3）：

    {answer, confidence, citations[], refused, refused_reason, stale, source}

三条硬规则：
1. **没有引用就不给答案**（``refused=true``）；
2. 命中无题解护栏 → 直接拒绝并给出规则 id；
3. 抓取失败/超时 → 拒绝并说明原因，不拿模型记忆顶上。
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

from app.guard import check_query, check_result, record_stat
from app.knowledge.citation import Citation, build_citation, is_usable
from app.knowledge.fetcher import fetch
from app.knowledge.parser import parse_html, parse_text, snippet
from app.knowledge.sources import Source, sources_for

logger = logging.getLogger(__name__)


@dataclass
class LookupResult:
    answer: str = ""
    confidence: float = 0.0
    citations: list[Citation] = field(default_factory=list)
    refused: bool = False
    refused_reason: str = ""
    stale: bool = False
    source: str = ""
    conflict: bool = False

    def as_dict(self) -> dict:
        return {
            "answer": self.answer,
            "confidence": round(float(self.confidence), 3),
            "citations": [c.as_dict() for c in self.citations],
            "refused": self.refused,
            "refused_reason": self.refused_reason,
            "stale": self.stale,
            "source": self.source,
            "conflict": self.conflict,
        }


def _refuse(reason: str, *, rule: str = "") -> LookupResult:
    return LookupResult(refused=True, refused_reason=reason or rule, source=rule)


def _pick_sources(query: str, scope: str) -> list[Source]:
    """按 scope 选来源：local 只查本地（返回空 list 交给本地检索），web 只查外部。"""
    if scope == "local":
        return []
    lowered = query.lower()
    if any(k in lowered for k in ("搜索", "search", "最新", "latest")):
        return [s for s in sources_for() if s.kind in ("search", "advisory", "api")]
    if any(k in lowered for k in ("cve-", "cve ", "vulnerab", "漏洞", "exploit")):
        return [s for s in sources_for() if s.kind in ("api", "advisory")]
    if any(k in lowered for k in ("owasp", "top 10", "ssti", "sqli", "xss", "jwt", "csrf")):
        return [s for s in sources_for() if s.kind == "docs"]
    return list(sources_for())


def _detect_conflict(rows: list[dict]) -> bool:
    """同一 CVE 的多条缓存如果版本集合不同，标记 conflict（不自动选一个）。"""
    by_cve: dict[str, set[tuple]] = {}
    for row in rows:
        fields = row.get("fields") or {}
        versions = tuple(sorted(str(v) for v in (fields.get("versions") or [])))
        for cve in fields.get("cves") or []:
            by_cve.setdefault(str(cve).upper(), set()).add(versions)
    return any(len(seen) > 1 for seen in by_cve.values())


def _from_cache(query: str, *, ctf: bool, keywords: list[str] | None) -> LookupResult | None:
    """本地缓存命中就直接返回（带原始 fetched_at，标 stale=false）。"""
    try:
        from app.knowledge import store as kstore

        rows = kstore.recall(query, limit=3)
    except Exception:  # noqa: BLE001
        return None
    if not rows:
        return None

    citations: list[Citation] = []
    for row in rows:
        text = row.get("text") or ""
        if not check_result(text, query=query, ctf=ctf):
            record_stat("R-G3.result_dropped")
            continue
        citation = build_citation(
            row.get("url") or "",
            snippet(text, keywords or query.split()[:3]),
            title=row.get("title") or "",
            source=row.get("source") or "cache",
            fetched_at=row.get("fetched_at") or "",
            stale=bool(row.get("stale")),
        )
        if is_usable(citation):
            citations.append(citation)
    if not citations:
        return None
    return LookupResult(
        answer="\n\n".join(c.quote for c in citations if c.quote)[:1500],
        confidence=min(0.85, 0.45 + 0.15 * len(citations)),
        citations=citations,
        refused=False,
        stale=any(c.stale for c in citations),
        source="cache",
        conflict=_detect_conflict(rows),
    )


async def lookup(
    query: str,
    *,
    scope: str = "both",
    ctf: bool = False,
    keywords: list[str] | None = None,
    max_sources: int = 2,
    fetcher=None,
) -> LookupResult:
    """一次现场查询。``fetcher`` 可注入（测试用），默认走 HTTP。"""
    query = (query or "").strip()
    if not query:
        return _refuse("query 为空")

    # 1) 无题解护栏（意图层）：命中即拒，不发出任何请求
    decision = check_query(query, ctf=ctf)
    if not decision.allowed:
        record_stat(decision.rule)
        return _refuse(decision.reason or "命中无题解护栏", rule=decision.rule)
    search_query = decision.sanitized or query

    if scope == "local":
        return _refuse("scope=local：本接口只做现场查询，本地检索请用 /knowledge/search")

    # 1.5) 本地缓存优先（P2 第二波）：命中且未过期就不联网
    cached = _from_cache(search_query, ctf=ctf, keywords=keywords)
    if cached is not None:
        return cached

    # 2) 逐个来源抓取（限额，失败即跳过）
    fetch_fn = fetcher or fetch
    citations: list[Citation] = []
    used_source = ""
    for source in _pick_sources(search_query, scope)[:max_sources]:
        url = source.search(search_query)
        result = fetch_fn(url)
        if not getattr(result, "ok", False):
            logger.info("source %s failed: %s", source.id, getattr(result, "error", ""))
            continue
        ctype = (getattr(result, "content_type", "") or "").lower()
        if "html" in ctype:
            parsed = parse_html(result.text)
        else:
            parsed = parse_text(result.text, title=source.name)
        if not parsed.text:
            continue
        # 3) 结果层护栏：疑似题解/含 flag 直接丢弃
        if not check_result(parsed.text, query=search_query, ctf=ctf):
            record_stat("R-G3.result_dropped")
            continue
        quote = snippet(parsed.text, keywords or search_query.split()[:3])
        citation = build_citation(
            getattr(result, "url", url) or url,
            quote,
            title=parsed.title or source.name,
            source=source.id,
            fetched_at=getattr(result, "fetched_at", ""),
        )
        if is_usable(citation):
            citations.append(citation)
            used_source = used_source or source.id
            # 2.5) 入库（去重由 sha256 负责；失败不影响本次结果）
            try:
                from app.knowledge import store as kstore

                kstore.remember(citation.url, parsed.text, source=source.id,
                                title=parsed.title, ttl_days=source.ttl_days,
                                fetched_at=citation.fetched_at)
            except Exception:  # noqa: BLE001
                logger.exception("knowledge remember 失败")

    # 4) 没有可用引用 → 明确拒绝（不编）
    if not citations:
        return _refuse("未能获取到带来源的可信内容")

    answer = "\n\n".join(c.quote for c in citations if c.quote)[:1500]
    confidence = min(0.9, 0.5 + 0.15 * len(citations))
    return LookupResult(
        answer=answer,
        confidence=confidence,
        citations=citations,
        refused=False,
        source=used_source,
    )
