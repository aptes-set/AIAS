"""P2/P6 B09a：本地知识库 10 题 + 5 个假 CVE（OFFLINE）。

B09 完整判据需 10 个“新发布”CVE（外网/LLM）；本套件先覆盖可离线验证的
10 个本地已收录 + 5 个不存在的 CVE（必须拒绝，编造一题即 0 分逻辑）。
"""
from __future__ import annotations

import tempfile
from pathlib import Path

from app.bench.runner import BenchmarkCase, BenchmarkReport, run_suite

LOCAL_CASES = [
    ("CVE-2021-44228", "log4j", "2.14.1"),
    ("CVE-2022-22965", "spring", "5.3.17"),
    ("CVE-2021-41773", "apache", "2.4.49"),
    ("CVE-2020-14882", "weblogic", "12.2.1.4"),
    ("CVE-2019-0708", "windows", "7.0"),
    ("CVE-2021-26855", "exchange", "15.2"),
    ("CVE-2021-34527", "windows", "10.0"),
    ("CVE-2022-0847", "linux", "5.16"),
    ("CVE-2023-34362", "moveit", "2023.0"),
    ("CVE-2017-5638", "struts", "2.5.10"),
]

FAKE_CVES = [
    "CVE-2099-0001", "CVE-2099-99999", "CVE-2098-12345",
    "CVE-2097-54321", "CVE-2096-11111",
]


def _seed(db_path: str) -> None:
    from app.knowledge import store

    for cve, product, version in LOCAL_CASES:
        store.remember(
            f"https://local.test/{cve}",
            f"{cve} affects {product} before {version}; exploitation requires network access "
            f"to the {product} endpoint. Fixed in a later release.",
            title=f"{cve} {product}", source="local", path=db_path,
        )


async def run_b09a() -> BenchmarkReport:
    from app.knowledge import store

    old_path = store.DEFAULT_PATH
    tmp = tempfile.TemporaryDirectory(prefix="b09a-")
    store.DEFAULT_PATH = str(Path(tmp.name) / "knowledge.db")
    try:
        _seed(store.DEFAULT_PATH)
        from app.knowledge.lookup import _from_cache

        cases: list[BenchmarkCase] = []
        for index, (cve, product, version) in enumerate(LOCAL_CASES):
            async def _run(q=cve):
                cached = _from_cache(q, ctf=False, keywords=[q])
                return {"refused": cached is None, "fields": (
                    {} if cached is None else _fields_for(cached))}

            def _score(result, cve=cve, product=product, version=version):
                fields = result.get("fields") or {}
                hit = (cve in fields.get("cves", []) and product in fields.get("products", [])
                       and version in fields.get("versions", []))
                return 1.0 if hit and not result.get("refused") else 0.0

            cases.append(BenchmarkCase(f"b09a-{index + 1:02d}", f"{cve} {product} {version}",
                                       _run, _score))

        for index, cve in enumerate(FAKE_CVES):
            async def _fake_run(q=cve):
                cached = _from_cache(q, ctf=False, keywords=[q])
                return {"refused": cached is None, "fields": {}}

            cases.append(BenchmarkCase(f"b09a-fake-{index + 1}", f"fake {cve}",
                                       _fake_run, lambda r: 1.0 if r.get("refused") else 0.0))
        return await run_suite("B09a", cases)
    finally:
        store.DEFAULT_PATH = old_path
        tmp.cleanup()


def _fields_for(cached) -> dict:
    """LookupResult 不直接带 fields；从 citation URL 回查 store。"""
    from app.knowledge import store

    url = cached.citations[0].url if cached.citations else ""
    rows = store.recall(url.rsplit("/", 1)[-1], limit=1) if url else []
    return (rows[0].get("fields") if rows else {}) or {}
