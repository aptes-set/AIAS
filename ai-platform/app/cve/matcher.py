"""指纹 → CVE 匹配（CP-7.2）。

流程：
1. 归一 vendor/product，从 ``cpe_match`` 取候选（索引命中，避免全表扫）；
2. 用 NVD 区间字段判定目标版本是否受影响；
3. 计算置信度（exact / range / wildcard）与排序分（CVSS + KEV + EPSS）；
4. 按 CVE 去重并做误报抑制（``min_confidence`` / ``min_cvss`` / Rejected 过滤）。

排序分不是"真实可利用性"，只是给 7.3 召回排序用的启发式权重。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable

from .cpe import match_version, normalize_name, parse_cpe

CONFIDENCE = {"exact": 1.0, "range": 0.9, "wildcard": 0.3}


@dataclass
class Fingerprint:
    vendor: str
    product: str
    version: str = ""
    part: str = ""
    source: str = ""

    def normalized(self) -> "Fingerprint":
        return Fingerprint(
            vendor=normalize_name(self.vendor),
            product=normalize_name(self.product),
            version=(self.version or "").strip(),
            part=(self.part or "").strip().lower(),
            source=self.source,
        )


def fingerprint_from_cpe(uri: str) -> Fingerprint | None:
    cpe = parse_cpe(uri)
    if cpe is None:
        return None
    return Fingerprint(
        vendor=cpe.vendor,
        product=cpe.product,
        version="" if cpe.is_wildcard_version else cpe.version,
        part=cpe.part,
        source="cpe:" + cpe.to_uri(),
    )


def _score(cvss: float | None, kev: int, epss: float | None, confidence: float) -> float:
    base = (cvss or 0.0) * 10.0
    return round(base + (15.0 if kev else 0.0) + (epss or 0.0) * 10.0 + confidence * 5.0, 3)


def match_fingerprints(
    store,
    fingerprints: Iterable[Fingerprint],
    *,
    min_cvss: float = 0.0,
    min_confidence: float = 0.5,
    kev_only: bool = False,
    limit: int = 50,
) -> dict:
    """返回 {matches, by_fingerprint, unmatched, stats}。"""
    fps = [f.normalized() for f in fingerprints]
    best: dict[str, dict] = {}
    by_fp: list[dict] = []
    unmatched: list[dict] = []

    for fp in fps:
        if not fp.vendor or not fp.product:
            unmatched.append({"fingerprint": fp.__dict__, "reason": "vendor/product 为空"})
            continue
        candidates = store.candidates(fp.vendor, fp.product)
        hits = 0
        for c in candidates:
            ok, confidence = match_version(
                c.get("version") or "",
                fp.version,
                start_including=c.get("version_start_including"),
                start_excluding=c.get("version_start_excluding"),
                end_including=c.get("version_end_including"),
                end_excluding=c.get("version_end_excluding"),
            )
            if not ok:
                continue
            conf = CONFIDENCE.get(confidence, 0.3)
            if conf < min_confidence:
                continue
            cvss = c.get("cvss_score")
            if cvss is not None and float(cvss) < min_cvss:
                continue
            if kev_only and not c.get("kev"):
                continue
            hits += 1
            item = {
                "cve_id": c["cve_id"],
                "cvss_score": cvss,
                "cvss_severity": c.get("cvss_severity"),
                "kev": bool(c.get("kev")),
                "epss": c.get("epss") or 0.0,
                "cwe": (c.get("cwe") or "").split(",") if c.get("cwe") else [],
                "description": (c.get("description") or "")[:300],
                "matched_cpe": c.get("criteria"),
                "matched_version": fp.version,
                "confidence": conf,
                "confidence_label": confidence,
                "score": _score(cvss, c.get("kev") or 0, c.get("epss"), conf),
                "fingerprint": {"vendor": fp.vendor, "product": fp.product, "version": fp.version},
            }
            prev = best.get(item["cve_id"])
            if prev is None or item["score"] > prev["score"]:
                best[item["cve_id"]] = item
        by_fp.append(
            {
                "vendor": fp.vendor,
                "product": fp.product,
                "version": fp.version,
                "candidates": len(candidates),
                "hits": hits,
            }
        )
        if hits == 0:
            unmatched.append({"fingerprint": fp.__dict__, "reason": "无版本匹配的 CPE"})

    matches = sorted(best.values(), key=lambda x: (-x["score"], x["cve_id"]))
    matches = matches[:limit]
    return {
        "matches": matches,
        "by_fingerprint": by_fp,
        "unmatched": unmatched,
        "stats": {
            "fingerprints": len(fps),
            "unique_cves": len(matches),
            "kev_hits": sum(1 for m in matches if m["kev"]),
            "filters": {
                "min_cvss": min_cvss,
                "min_confidence": min_confidence,
                "kev_only": kev_only,
            },
        },
    }
