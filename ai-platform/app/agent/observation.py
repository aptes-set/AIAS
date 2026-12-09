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
        # 必须是字符串：core 工具的输出 schema 里 error 声明为 string，
        # 成功时给 None 会让严格校验判成 output_schema_invalid（P3/P4 真栈缺陷，
        # 表现为"工具明明成功、模型却收到失败"）。空串在下游 if observation.get("error")
        # 判断里同样是假，语义不变。
        "error": str(doc.get("error") or ""),
        "summary": _summary(doc),
        "data": _data(doc),
        # 2026-12-10 审计 NEW-03：验证码暂停标记要跟着 observation 走，
        # 否则新 runtime 看不到它（旧 planner 直接读 result["__pause__"]）。
        "pause": doc.get("__pause__") if isinstance(doc.get("__pause__"), dict) else None,
        "verified": bool(doc.get("verified") or doc.get("is_verified") or doc.get("confirmed")),
        "verification": doc.get("verification") if isinstance(doc.get("verification"), dict) else {},
        "evidence_ids": evidence_ids,
        "artifacts": artifacts,
        "hypothesis_id": doc.get("hypothesis_id"),
        "raw_keys": sorted(doc.keys())[:30],
    }


def _data(doc: dict) -> dict:
    headers = doc.get("headers") or doc.get("response_headers") or {}
    if not isinstance(headers, dict):
        headers = {}
    links = doc.get("links") or doc.get("urls") or []
    if not isinstance(links, list):
        links = []
    return {
        "status": doc.get("status_code") or doc.get("status"),
        "url": doc.get("url") or doc.get("final_url"),
        "headers": {str(k)[:80]: str(v)[:500] for k, v in list(headers.items())[:40]},
        "body_preview": str(doc.get("body_preview") or doc.get("body") or "")[:4000],
        "links": [str(x)[:500] for x in links[:100]],
        "forms": doc.get("forms") if isinstance(doc.get("forms"), list) else [],
        "title": doc.get("title"),
    }


def _summary(doc: dict) -> str:
    for key in ("summary", "body_preview", "text", "content", "stdout", "message"):
        value = doc.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()[:1200]
        if value is not None and not isinstance(value, (dict, list)):
            return str(value)[:1200]
    return json.dumps(doc, ensure_ascii=False, default=str)[:1200]
