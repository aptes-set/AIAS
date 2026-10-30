"""Research bridge: surface + inline JS taint + oracle metadata.

Runs without extra target traffic (uses the already-fetched baseline).  The AI
can then use the inventory/taint findings in later intents, and the report can
show that the 6.0 research capability actually participated.
"""
from __future__ import annotations

import re
from typing import Any

from app.research.surface import build_surface
from app.research.taint import analyze_js


def analyze_research(url: str, baseline: dict | None = None) -> dict[str, Any]:
    body = str((baseline or {}).get("body") or "")
    surface = build_surface(seed_url=url, html=body[:300000], max_endpoints=150)
    scripts = re.findall(r"<script[^>]*>(.*?)</script>", body, re.I | re.S)
    flows: list[dict] = []
    high = 0
    for code in scripts[:3]:
        if len(code.strip()) < 20:
            continue
        try:
            result = analyze_js(code[:524288], filename="inline.js")
        except Exception:  # noqa: BLE001
            continue
        for f in result.get("flows") or []:
            item = {
                "source": ", ".join(f.get("sources") or []),
                "sink": f.get("sink"),
                "severity": f.get("severity"),
                "line": f.get("line"),
                "sanitized": f.get("sanitized"),
            }
            flows.append(item)
            if str(item.get("severity")).lower() in ("high", "critical") and not item.get("sanitized"):
                high += 1
    endpoints = surface.get("endpoints") or []
    return {
        "surface": {
            "endpoints": len(endpoints),
            "params": surface.get("stats", {}).get("params"),
            "forms": surface.get("stats", {}).get("forms"),
            "top": [{"method": e.get("method"), "path": e.get("path"),
                     "score": e.get("score")} for e in endpoints[:10]],
        },
        "taint": {
            "flow_count": len(flows),
            "high_count": high,
            "flows": flows[:20],
        },
        "oracle": {"baseline_fingerprint": True},
        "notes": surface.get("notes") or [],
    }
