"""Normalize tool output into a bounded Observation.

Full artifacts remain in backend evidence/artifact storage; the LLM gets
summary + evidence IDs, not an unbounded blob.
"""
from __future__ import annotations

import json
from typing import Any


def normalize(tool: str, result: Any) -> dict[str, Any]:
    doc = result if isinstance(result, dict) else {"value": result}
    evidence_ids = []
    for key in ("exchange_id", "exchangeId"):
        if doc.get(key) not in (None, ""):
            evidence_ids.append(str(doc[key]))
    for v in doc.get("evidence_ids") or []:
        if str(v) not in evidence_ids:
            evidence_ids.append(str(v))
    artifacts = []
    for key in ("artifactPath", "artifact_path", "screenshot"):
        if doc.get(key):
            artifacts.append({"kind": key, "path": str(doc[key])})
    return {
        "tool": tool,
        "ok": not bool(doc.get("error")),
        "error": doc.get("error"),
        "summary": _summary(doc),
        "evidence_ids": evidence_ids,
        "artifacts": artifacts,
        "hypothesis_id": doc.get("hypothesis_id"),
        "raw_keys": sorted(doc.keys())[:30],
    }


def _summary(doc: dict) -> str:
    for key in ("summary", "body_preview", "text", "content", "stdout", "message"):
        value = doc.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()[:1200]
        if value is not None and not isinstance(value, (dict, list)):
            return str(value)[:1200]
    return json.dumps(doc, ensure_ascii=False, default=str)[:1200]
