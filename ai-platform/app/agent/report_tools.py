"""P5 报告工具：``report_finalize`` / ``poc_create``。

契约：`docs/contracts/v8/P5-P6-P12A-CONTRACT.md` §0（导出约定）、§2（内部 API）、§3（九段）。

- 导出 ``REPORT_TOOL_SCHEMAS``（OpenAI function 风格 list）与 ``REPORT_HANDLERS``（dict）；
- handler 签名固定 ``async def h(args: dict, user_id: int = 0, task_id: str = "") -> dict``，
  **异常一律不外抛**（失败返回 ``{"error": ...}``），供 lead 用
  ``ToolSpec(name, handler, extra=("user_id", "task_id"))`` 接线；
- ``report_finalize`` 不给 markdown 时先读 backend 内部 API（tree/attempts/evidence/findings/
  pocs/claims/experiments），取不到的端点退化成“只写已知字段”，再由 ``compose_report`` 合成；
- 写报告走 ``POST /api/internal/v1/tasks/{id}/report``（backend ``uk_report_task`` 保证幂等：
  重复调用返回同一 report_id，本工具不自己造第二份）。
"""
from __future__ import annotations

import logging
import os
from typing import Any, Mapping

import httpx

from app.report.nine_sections import compose_report
from app.report.poc import build_poc_payload

logger = logging.getLogger(__name__)

HTTP_TIMEOUT = float(os.getenv("REPORT_TOOL_TIMEOUT", "60"))

# 测试注入点：``report_tools.TRANSPORT = httpx.MockTransport(handler)``
TRANSPORT: httpx.AsyncBaseTransport | None = None

REPORT_TOOL_EXTRA = ("user_id", "task_id")


def _backend_url() -> str:
    return os.getenv("BACKEND_URL", "http://backend:8080").rstrip("/")


def _headers() -> dict[str, str]:
    token = os.getenv("INTERNAL_API_TOKEN", "")
    headers = {"Content-Type": "application/json"}
    if token:
        headers["X-Internal-Token"] = token
    return headers


def _client() -> httpx.AsyncClient:
    kwargs: dict[str, Any] = {"timeout": HTTP_TIMEOUT}
    if TRANSPORT is not None:
        kwargs["transport"] = TRANSPORT
    return httpx.AsyncClient(trust_env=False, **kwargs)


def _backend_result(resp: httpx.Response) -> tuple[bool, Any, str, Any]:
    """内部接口统一返回 ``{code,message,data}``；HTTP 200 也可能带业务错误码（如 40002）。"""
    if resp.status_code >= 400:
        return False, resp.status_code, resp.text[:200], None
    try:
        body = resp.json() or {}
    except Exception:  # noqa: BLE001 非 JSON 一律当失败，不做静默降级
        return False, resp.status_code, resp.text[:200], None
    if isinstance(body, Mapping):
        code = body.get("code")
        if code is not None:
            try:
                numeric = int(code)
            except (TypeError, ValueError):
                numeric = 200
            if numeric != 200:
                return False, numeric, str(body.get("message") or "")[:200], None
        return True, code if code is not None else 200, "", body.get("data")
    return True, 200, "", body


async def _get_json(client: httpx.AsyncClient, path: str) -> tuple[Any, str]:
    """GET 内部接口，返回 ``(data, error)``；任何异常/非 200 都退化成 error 字符串。"""
    url = f"{_backend_url()}{path}"
    try:
        resp = await client.get(url, headers=_headers())
    except Exception as exc:  # noqa: BLE001 网络错误不打断报告
        return None, f"GET {path} 请求失败：{exc}"
    ok, code, message, data = _backend_result(resp)
    if not ok:
        return None, f"GET {path} -> code={code} {message}"
    return data, ""


def _as_dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _as_list(value: Any) -> list[Any]:
    if isinstance(value, (list, tuple)):
        return list(value)
    return []


def _pick(source: Mapping[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in source and source.get(key) not in (None, "", [], {}):
            return source.get(key)
    return None


_TASK_SOURCES: tuple[tuple[str, str], ...] = (
    ("task", ""),
    ("context", "/context"),
    ("tree", "/tree"),
    ("attempts", "/attempts"),
    ("evidence", "/evidence"),
    ("findings", "/findings"),
    ("pocs", "/pocs"),
    ("claims", "/claims"),
    ("experiments", "/experiments"),
)


async def _collect_task_data(task_id: str, *, kind: str = "", reason: str = "") -> tuple[
        dict[str, Any], dict[str, str]]:
    """从 backend 内部 API 拉任务数据，拼成 compose_report 的入参。

    契约只保证 ``/tree`` 与 ``/report``；其余端点“如存在”才读到，404/500 都只记进
    ``fetch_errors`` 并退化为空列表（报告照样出，缺的段写 insufficient_data）。
    """
    base = f"/api/internal/v1/tasks/{task_id}"
    raw: dict[str, Any] = {}
    errors: dict[str, str] = {}
    async with _client() as client:
        for key, suffix in _TASK_SOURCES:
            data, error = await _get_json(client, base + suffix)
            if error:
                errors[key] = error
                raw[key] = [] if key not in ("task", "context", "tree") else {}
                continue
            raw[key] = data

    task_view = _as_dict(raw.get("task"))
    context = _as_dict(raw.get("context"))
    tree = _as_dict(raw.get("tree"))
    attempts = _as_list(raw.get("attempts")) or _as_list(tree.get("attempts"))
    budget = _as_dict(_pick(context, "budget") or {})

    data = {
        "task": {
            "id": _pick(task_view, "taskId", "task_id", "id") or task_id,
            "target_url": _pick(task_view, "target", "targetUrl", "target_url"),
            "mode": _pick(task_view, "mode"),
            "state": _pick(task_view, "state"),
            "authorization_ref": _pick(task_view, "authorizationRef", "authorization_ref"),
        },
        "scope": _as_dict(_pick(task_view, "scope") or {}),
        "context": {
            "budget": budget,
            "steps": _pick(context, "steps", "steps_spent", "stepsSpent"),
            "seconds": _pick(context, "seconds", "seconds_spent", "secondsSpent"),
            "tokens": _pick(context, "tokens", "tokens_spent", "tokensSpent"),
        },
        "tree": tree,
        "attempts": attempts,
        "evidence": _as_list(raw.get("evidence")),
        "findings": _as_list(raw.get("findings")),
        "pocs": _as_list(raw.get("pocs")),
        "claims": _as_list(raw.get("claims")),
        "experiments": _as_list(raw.get("experiments")),
        "kind": kind or "incomplete",
        "reason": reason,
    }
    return data, errors


async def report_finalize(args: dict | None = None, user_id: int = 0,
                          task_id: str = "") -> dict[str, Any]:
    """生成/写入报告：九段 markdown + five_lens，幂等（同任务只一份）。"""
    raw = dict(args or {})
    try:
        if not task_id:
            return {"error": "report_finalize 需要任务上下文（task_id 缺失）"}

        markdown = str(raw.get("markdown") or "").strip()
        reason = str(raw.get("reason") or "").strip()
        kind = str(raw.get("kind") or "").strip().lower()
        five_lens = raw.get("five_lens") if isinstance(raw.get("five_lens"), Mapping) else None

        sections: list[dict[str, Any]] = []
        fetch_errors: dict[str, str] = {}
        need_fetch = (not markdown) or five_lens is None or kind not in ("final", "incomplete")
        if need_fetch:
            data, fetch_errors = await _collect_task_data(task_id, kind=kind, reason=reason)
            if kind not in ("final", "incomplete"):
                kind = str(data.get("kind") or "incomplete").lower()
                if kind not in ("final", "incomplete"):
                    kind = "incomplete"
            composed = compose_report(data)
            sections = composed["sections"]
            if not markdown:
                markdown = composed["markdown"]
            if five_lens is None:
                five_lens = composed["five_lens"]
        if kind not in ("final", "incomplete"):
            kind = "incomplete"
        if not markdown:
            return {"error": "report_finalize 生成的 markdown 为空（compose_report 异常）"}

        payload = {
            "kind": kind,
            "markdown": markdown,
            "five_lens": dict(five_lens or {}),
            "reason": reason,
        }
        async with _client() as client:
            resp = await client.post(
                f"{_backend_url()}/api/internal/v1/tasks/{task_id}/report",
                headers=_headers(),
                json=payload,
            )
        ok, code, message, data = _backend_result(resp)
        if not ok:
            return {"error": f"report_finalize code={code}: {message}",
                    "fetch_errors": fetch_errors}
        report_view = _as_dict(data)
        return {
            "ok": True,
            "report_id": _pick(report_view, "id", "report_id", "reportId"),
            "kind": _pick(report_view, "kind") or kind,
            "sections": sections,
            "report_version": _pick(report_view, "report_version", "reportVersion"),
            "regenerated": report_view.get("regenerated"),
            "markdown_chars": len(markdown),
            "fetch_errors": fetch_errors,
        }
    except Exception as exc:  # noqa: BLE001 handler 绝不外抛
        logger.exception("report_finalize failed task_id=%s", task_id)
        return {"error": f"report_finalize failed: {exc}"}


async def poc_create(args: dict | None = None, user_id: int = 0,
                     task_id: str = "") -> dict[str, Any]:
    """写一条 PoC（``POST /api/internal/v1/tasks/{id}/pocs``）。"""
    raw = dict(args or {})
    try:
        if not task_id:
            return {"error": "poc_create 需要任务上下文（task_id 缺失）"}
        finding_id = str(raw.get("finding_id") or raw.get("findingId") or "").strip()
        payload, error = build_poc_payload(raw, task_id=task_id, finding_id=finding_id)
        if error:
            return {"error": error}
        # P5-05 门禁只认 verified=1 的 PoC；只在调用方显式给值时才透传，绝不默认冒充“已复现”
        if raw.get("verified") is not None:
            payload["verified"] = str(raw.get("verified")).strip().lower() in ("1", "true", "yes")
        async with _client() as client:
            resp = await client.post(
                f"{_backend_url()}/api/internal/v1/tasks/{task_id}/pocs",
                headers=_headers(),
                json=payload,
            )
        ok, code, message, data = _backend_result(resp)
        if not ok:
            return {"error": f"poc_create code={code}: {message}"}
        view = _as_dict(data)
        return {
            "ok": True,
            "poc_id": _pick(view, "id", "poc_id", "pocId"),
            "finding_id": _pick(view, "finding_id", "findingId") or finding_id or None,
            "confidence": payload["confidence"],
            "evidence_ids": payload["evidence_ids"],
        }
    except Exception as exc:  # noqa: BLE001 handler 绝不外抛
        logger.exception("poc_create failed task_id=%s", task_id)
        return {"error": f"poc_create failed: {exc}"}


REPORT_TOOL_SCHEMAS: list[dict[str, Any]] = [
    {"type": "function", "function": {
        "name": "report_finalize",
        "description": (
            "写出任务报告并落库（九段固定中文结构 + five_lens），按 task_id 幂等："
            "同一任务重复调用返回同一 report_id。不给 markdown 时先读 backend 任务数据"
            "（tree/attempts/evidence/findings/pocs/claims/experiments）再合成；"
            "没数据的段落写 insufficient_data，禁止编造。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "markdown": {"type": "string",
                             "description": "可选；不给则由 compose_report 从任务数据合成"},
                "five_lens": {
                    "type": "object",
                    "description": "{attack_surface,dataflow,code_audit,business,evidence_chain}，"
                                   "每项 {verdict,evidence_ids,confidence}",
                },
                "reason": {"type": "string", "description": "收尾原因（incomplete 必须写）"},
                "kind": {"type": "string", "enum": ["final", "incomplete"],
                         "description": "final=证据充分可交付；incomplete=stop/超时/失败/预算耗尽"},
            },
            "required": [],
        },
    }},
    {"type": "function", "function": {
        "name": "poc_create",
        "description": (
            "把一次真实复现写成 task_poc（request/response/reproduce_steps/expected/"
            "evidence_ids/confidence），返回 poc_id。confirmed finding 必须有 verified PoC。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "finding_id": {"type": "string", "description": "可选；绑定的 finding id"},
                "name": {"type": "string", "description": "PoC 名称（必填）"},
                "request": {"type": "string",
                            "description": "原始请求（含 method/path/headers/body，必填）"},
                "response": {"type": "string", "description": "原始响应或 OOB 回调记录"},
                "reproduce_steps": {
                    "type": "array", "items": {"type": "string"},
                    "description": "复现步骤（按顺序）",
                },
                "expected": {"type": "string", "description": "期望结果/判定依据"},
                "evidence_ids": {"type": "array", "items": {"type": "string"}},
                "confidence": {"type": "string", "enum": ["low", "medium", "high"]},
                "verified": {"type": "boolean",
                             "description": "是否真的复现过；true 才能满足 P5-05 的 confirmed 门禁"},
            },
            "required": ["name", "request"],
        },
    }},
]

REPORT_HANDLERS: dict[str, Any] = {
    "report_finalize": report_finalize,
    "poc_create": poc_create,
}
