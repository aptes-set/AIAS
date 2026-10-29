"""CP-7 容器内离线冒烟（ai-platform 侧）。

覆盖：CPE 解析 / 版本比较 / 缓存构建 / 指纹匹配 / 经验库映射 / 路由注册 / 降级。
不依赖网络、不依赖真实 CVE DB（用 tests/fixtures 构建临时小库）。

运行：
    docker cp scripts/cp7_smoke.py sentinel-ai:/tmp/cp7_smoke.py
    docker exec -e PYTHONPATH=/app -w /app sentinel-ai python /tmp/cp7_smoke.py
"""

from __future__ import annotations

import os
import sys
import tempfile

PASS = 0
FAIL = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"[PASS] {name} {detail}")
    else:
        FAIL += 1
        print(f"[FAIL] {name} {detail}")


def main() -> int:
    from app.cve import Fingerprint, CveStore, match_fingerprints
    from app.cve.cpe import compare_versions, parse_cpe
    from app.cve.experience import enrich, pattern_hints
    from app.cve.store import build

    fx = os.path.join(os.path.dirname(__file__) or ".", "tests", "fixtures", "cve")
    if not os.path.isdir(fx):
        fx = "/app/tests/fixtures/cve"
    feed = os.path.join(fx, "nvdcve-2.0-2021.json")
    cpe = os.path.join(fx, "nvdcpe-2.0-chunk-00001.json")
    kev = os.path.join(fx, "kev.json")
    epss = os.path.join(fx, "epss.csv")

    c = parse_cpe("cpe:2.3:a:apache:http_server:2.4.49:*:*:*:*:*:*:*")
    check("cpe_parse", c is not None and c.vendor == "apache" and c.version == "2.4.49")
    check("version_compare", compare_versions("2.4.9", "2.4.49") == -1 and compare_versions("2.4.50", "2.4.49") == 1)

    tmp = tempfile.mkdtemp(prefix="cp7smoke")
    db = os.path.join(tmp, "cve.db")
    info = build(db, nvd_files=[feed], cpe_files=[cpe], kev_path=kev, epss_path=epss)
    check("db_build", info["cve_count"] == 4 and info["cpe_match_count"] >= 4,
          f"cve={info['cve_count']} cpe={info['cpe_match_count']}")

    store = CveStore(db)
    check("db_stats", store.stats()["cve_count"] == 4)
    check("db_get", (store.get("CVE-2021-41773") or {}).get("cvss_score") == 9.8)

    res = match_fingerprints(store, [Fingerprint("apache", "http_server", "2.4.49")])
    ids = [m["cve_id"] for m in res["matches"]]
    check("match_exact", ids and ids[0] == "CVE-2021-41773" and "CVE-2021-42013" in ids)

    kev_res = match_fingerprints(store, [Fingerprint("apache", "http_server", "2.4.49")], kev_only=True)
    check("match_kev_only", [m["cve_id"] for m in kev_res["matches"]] == ["CVE-2021-41773"])

    range_res = match_fingerprints(store, [Fingerprint("acme", "widget", "1.2")])
    check("match_range", [m["cve_id"] for m in range_res["matches"]] == ["CVE-2021-99999"])

    hints = pattern_hints(["CWE-89", "CWE-22", "CWE-89"])
    check("experience_patterns", [h["pattern"] for h in hints] == ["sqli", "path_traversal"])

    enriched = enrich({"cve_id": "CVE-2021-41773", "cwe": "CWE-22", "kev": 1, "epss": 0.9, "cvss_score": 9.8})
    check("experience_recall", "path_traversal" in enriched["recall_terms"] and enriched["rank_boost"] > 1.0)

    from app.main import app

    paths = set(app.openapi()["paths"])
    need = {
        "/api/v1/cve/stats",
        "/api/v1/cve/fingerprint",
        "/api/v1/cve/search",
        "/api/v1/cve/experience",
    }
    check("routes_registered", need <= paths, f"missing={need - paths}")

    missing = CveStore(os.path.join(tmp, "nope.db")).stats()
    check("db_missing_degrades", missing["available"] is False)

    print()
    print(f"CP-7 smoke: pass={PASS} fail={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
