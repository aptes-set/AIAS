"""把 probe 结果 + LLM 分析合并成"给人填的表单描述"。

为什么要单独一层：同一份逻辑有两条路径要用——
  · 前端/按钮 → /api/v1/runtime/tasks/{id}/login-handoff（runtime 端点）
  · 模型 → login_handoff 工具
两处各写一份必然漂移（我第一次就只接到了工具上，前端拿不到 LLM 字段）。
"""
from __future__ import annotations

from typing import Any


async def enrich(probed: dict[str, Any]) -> dict[str, Any]:
    """返回 {roles, fields, analysis, captcha, captcha_kind, submit}。

    fields 是 LLM 给出的结构化字段（可能为 None）；roles 是"key→选择器"的统一视图，
    LLM 有结果就用它的，否则退回 helper 的规则推断。
    """
    analysis: dict[str, Any] | None = None
    try:
        from app.captcha.analyzer import analyze_login_page

        analysis = await analyze_login_page(probed)
    except Exception:  # noqa: BLE001 分析失败不影响接管，只退回规则
        analysis = None

    captcha = probed.get("captcha") or {}
    kind = str((analysis or {}).get("captcha_kind") or captcha.get("kind") or "none")
    if analysis and analysis.get("fields"):
        fields = list(analysis["fields"])
        roles = {item["key"]: item["selector"] for item in fields}
        submit = {
            "selector": analysis.get("submit_selector")
            or (probed.get("submit") or {}).get("selector") or "",
            "text": (probed.get("submit") or {}).get("text") or "",
        }
    else:
        fields = None
        roles = probed.get("roles") or {}
        submit = probed.get("submit") or {}

    return {
        "roles": roles,
        "fields": fields,
        "analysis": {k: v for k, v in (analysis or {}).items() if k != "fields"} if analysis else None,
        "captcha": captcha,
        "captcha_kind": kind,
        "submit": submit,
    }
