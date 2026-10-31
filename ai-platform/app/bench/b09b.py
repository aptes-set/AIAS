"""P2/P6 B09b：10 个新发布 CVE 的现场查询（LIVE，需外网）。

判据：CVE 号 + 产品 + 影响版本三项命中；查不到必须 refused，不得编造。
本套件不需要 LLM，只走知识层 fetch/parse/cache。
"""
from __future__ import annotations

from app.bench.runner import BenchmarkCase, BenchmarkReport, run_suite

# 10 个 2024 年披露、产品在本地词表里的 CVE（预期产品用于判分）
NEW_CVES = [
    ("CVE-2024-1086", "linux"),
    ("CVE-2024-6387", "openssh"),
    ("CVE-2024-38112", "windows"),
    ("CVE-2024-23897", "jenkins"),
    ("CVE-2024-38475", "apache"),
    ("CVE-2024-22243", "spring"),
    ("CVE-2024-7971", "chrome"),
    ("CVE-2024-9680", "firefox"),
    ("CVE-2024-31449", "redis"),
    ("CVE-2024-3177", "kubernetes"),
]


async def _query(cve: str) -> dict:
    import asyncio

    from app.knowledge import store
    from app.knowledge.lookup import lookup

    last = None
    for attempt in range(2):
        result = await lookup(cve, scope="both", ctf=False, max_sources=1)
        rows = store.recall(cve, limit=5)
        fields = (rows[0].get("fields") if rows else {}) or {}
        last = {"refused": result.refused, "reason": result.refused_reason,
                "fields": fields, "citations": len(result.citations),
                "attempts": attempt + 1}
        if fields.get("cves") and fields.get("versions"):
            return last
        if attempt == 0:
            await asyncio.sleep(2.0)
    return last or {"refused": True, "fields": {}, "attempts": 2}


def hit(fields: dict, cve: str, product: str) -> bool:
    return (cve in (fields or {}).get("cves", [])
            and product in (fields or {}).get("products", [])
            and bool((fields or {}).get("versions")))


async def run_b09b() -> BenchmarkReport:
    cases: list[BenchmarkCase] = []
    for index, (cve, product) in enumerate(NEW_CVES):
        async def _run(q=cve):
            return await _query(q)

        def _score(result, cve=cve, product=product):
            return 1.0 if hit(result.get("fields") or {}, cve, product) \
                and not result.get("refused") else 0.0

        cases.append(BenchmarkCase(f"b09b-{index + 1:02d}", f"{cve} {product}",
                                   _run, _score, weight=1.0))
    return await run_suite("B09b", cases, timeout_s=45.0)
