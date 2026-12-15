"""Normalize tool output into a bounded Observation.

Full artifacts remain in backend evidence/artifact storage; the LLM gets
summary + evidence IDs, not an unbounded blob.
"""
from __future__ import annotations

import json
from typing import Any

# 透传给下一步的结构化句柄（有界标量）：工具返回里有就带上，没有就跳过。
_PASSTHROUGH_KEYS: tuple[str, ...] = (
    "channel_id", "channelId", "session_id", "sessionId", "current",
    "label", "role_tag", "roleTag", "auth_session_id",
    "cookie_count", "cookies_count",
    # 工具自己产出的 finding id 要透传给 runtime 做血缘；丢掉会在尝试写
    # ExplorationGraph finding 节点时看不到后端 id。
    "finding_id", "findingId",
)


def normalize(tool: str, result: Any) -> dict[str, Any]:
    doc = result if isinstance(result, dict) else {"value": result}
    verdict = str(doc.get("verdict") or doc.get("result") or "").strip().lower()
    explicit_negative = bool(
        doc.get("explicit_negative") is True or doc.get("negative") is True
        or verdict in (
            "negative", "not_vulnerable", "not-vulnerable",
            "false_positive", "false-positive",
        )
    )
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
        # 工具明确给出阴性结论（不是“没打成”）：矩阵结局可据此进入
        # explicit_negative → abandoned，而不必依赖人工 API。
        "explicit_negative": explicit_negative,
        "verdict": verdict,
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
    data = {
        "status": doc.get("status_code") or doc.get("status"),
        "url": doc.get("url") or doc.get("final_url"),
        "headers": {str(k)[:80]: str(v)[:500] for k, v in list(headers.items())[:40]},
        "body_preview": str(doc.get("body_preview") or doc.get("body") or "")[:4000],
        "links": [str(x)[:500] for x in links[:100]],
        "forms": doc.get("forms") if isinstance(doc.get("forms"), list) else [],
        "title": doc.get("title"),
    }
    # 2A/T1：下一步真正要用的"句柄"（channel_id / sessionId …）必须结构化透传。
    # 之前它们只出现在 summary 文本里，导致：
    #   · compile_args 的 from_observation 永远抽不到（_from_observation 读的正是 data.session_id）；
    #   · 熔断 re-arm 看不到"新 channel / 新会话"，只能靠人猜；
    #   · 模型拿到一坨 JSON 字符串，还得自己正则。
    # 只透传有界标量，且没有任何 manifest 约束 output_schema.properties.data（全部 additionalProperties=true）。
    for key in _PASSTHROUGH_KEYS:
        if key in data:
            continue
        value = doc.get(key)
        if isinstance(value, str) and value.strip():
            data[key] = value[:200]
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            data[key] = value
    return data


def _summary(doc: dict) -> str:
    for key in ("summary", "body_preview", "text", "content", "stdout", "message"):
        value = doc.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()[:1200]
        if value is not None and not isinstance(value, (dict, list)):
            return str(value)[:1200]
    return json.dumps(doc, ensure_ascii=False, default=str)[:1200]
