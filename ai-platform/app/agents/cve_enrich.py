"""CVE 上下文注入（CP-7 与 Planner 的衔接）。

不改变既有确定性分支的生成逻辑，只做两件事：
1. 对给定指纹（vendor/product/version）匹配 CVE，把 Top-N 与 CWE→pattern 附到 plan 上；
2. 给每个已生成的分支标注 ``cve_hints``（该分支机制相关的高危 CVE / KEV 标记），
   供前端展示与验证优先级排序。

失败即降级：DB 缺失 / 指纹为空 / 异常，都不影响原 plan 返回。
"""

from __future__ import annotations

from typing import Any

from app.cve import CveStore, Fingerprint, match_fingerprints, pattern_hints

MAX_HINTS = 5


def _as_fingerprints(items: Any) -> list[Fingerprint]:
    out: list[Fingerprint] = []
    for item in items or []:
        if isinstance(item, Fingerprint):
            out.append(item)
            continue
        if not isinstance(item, dict):
            continue
        vendor = (item.get("vendor") or "").strip()
        product = (item.get("product") or "").strip()
        if not vendor or not product:
            continue
        out.append(Fingerprint(
            vendor=vendor,
            product=product,
            version=str(item.get("version") or ""),
            part=str(item.get("part") or ""),
            source=str(item.get("source") or ""),
        ))
    return out


def enrich_plan(planned: dict[str, Any], fingerprints: Any = None,
                store: CveStore | None = None) -> dict[str, Any]:
    fps = _as_fingerprints(fingerprints)
    if not fps:
        return planned

    try:
        store = store or CveStore()
        if not store.available:
            planned["cve"] = {"available": False, "reason": "CVE_DB_MISSING"}
            return planned
        result = match_fingerprints(store, fps, min_confidence=0.5, limit=MAX_HINTS)
    except Exception as exc:  # noqa: BLE001 — CVE 只是增强，不能影响规划
        planned["cve"] = {"available": False, "reason": f"{type(exc).__name__}: {exc}"}
        return planned

    matches = result.get("matches") or []
    patterns: list[str] = []
    for m in matches:
        for hint in pattern_hints(m.get("cwe") or []):
            if hint["pattern"] not in patterns:
                patterns.append(hint["pattern"])

    planned["cve"] = {
        "available": True,
        "fingerprints": [{"vendor": f.vendor, "product": f.product, "version": f.version} for f in fps],
        "matches": matches,
        "patterns": patterns,
        "stats": result.get("stats"),
    }

    for branch in planned.get("branches") or []:
        is_dict = isinstance(branch, dict)
        family = ((branch.get("family") if is_dict else getattr(branch, "family", "")) or "").lower()
        hints = [m for m in matches if family and family in (m.get("cwe") or [])]
        if not hints and family:
            hints = [m for m in matches
                     if family in {h["pattern"] for h in pattern_hints(m.get("cwe") or [])}]
        if not hints:
            hints = matches[:2]
        payload = [
            {
                "cve_id": m["cve_id"],
                "cvss": m.get("cvss_score"),
                "kev": m.get("kev"),
                "confidence": m.get("confidence_label"),
            }
            for m in hints[:2]
        ]
        if is_dict:
            branch["cve_hints"] = payload
        else:
            try:
                setattr(branch, "cve_hints", payload)
            except Exception:  # noqa: BLE001 — 不可写对象就跳过
                pass
    return planned
