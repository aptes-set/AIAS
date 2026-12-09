"""AI 中台 → 后端 REST 客户端（内部接口，X-Internal-Token + X-User-Id）。"""
from __future__ import annotations

import json
import os

import httpx

from app.collector.redact import MASK, redact_exchange

BACKEND_URL = os.getenv("BACKEND_URL", "http://backend:8080").rstrip("/")
INTERNAL_API_TOKEN = os.getenv("INTERNAL_API_TOKEN", "")
TIMEOUT = 30.0


def _headers(user_id: int = 0) -> dict:
    h = {"Content-Type": "application/json"}
    if INTERNAL_API_TOKEN:
        h["X-Internal-Token"] = INTERNAL_API_TOKEN
    if user_id:
        h["X-User-Id"] = str(user_id)
    # P14：内部调用带租户身份（无身份则不带，由对端 fail-closed）
    try:
        from app.tenant import outbound_tenant_headers

        h.update(outbound_tenant_headers())
    except Exception:  # noqa: BLE001 租户头缺失不应打断既有写入链路
        pass
    return h


def _unwrap(resp_json) -> dict:
    if isinstance(resp_json, dict) and resp_json.get("code") == 200:
        return resp_json.get("data") or {}
    return resp_json if isinstance(resp_json, dict) else {"raw": str(resp_json)}


def _parse_json_str(v):
    if isinstance(v, str) and v.strip():
        try:
            return json.loads(v)
        except Exception:
            return v
    return v


def _get_content_type(headers) -> str | None:
    if not isinstance(headers, dict):
        return None
    for k, v in headers.items():
        if str(k).lower() == "content-type":
            return v if isinstance(v, str) else str(v)
    return None


def _redact_payload(payload: dict) -> dict:
    """
    在写入 http_exchange 前统一脱敏（SP-04）。
    返回新 payload，不修改入参。
    """
    p = dict(payload)

    req_headers_raw = p.get("requestHeaders")
    req_headers = _parse_json_str(req_headers_raw)
    if not isinstance(req_headers, dict):
        req_headers = {}
    resp_headers_raw = p.get("responseHeaders")
    resp_headers = _parse_json_str(resp_headers_raw)
    if not isinstance(resp_headers, dict):
        resp_headers = {}

    req_ct = _get_content_type(req_headers)
    resp_ct = _get_content_type(resp_headers)

    r = redact_exchange(
        request_headers=req_headers,
        request_body=p.get("requestBody"),
        request_content_type=req_ct,
        response_body=p.get("responseBody"),
        response_content_type=resp_ct,
    )

    p["requestHeaders"] = json.dumps(r["request_headers"], ensure_ascii=False)
    p["requestBody"] = r["request_body"]
    p["responseBody"] = r["response_body"]
    p["bodyTruncated"] = int(bool(r["request_body_truncated"] or r["response_body_truncated"]))
    p["bodyOmitted"] = int(bool(r["request_body_omitted"] or r["response_body_omitted"]))
    if "source" not in p or p["source"] is None:
        p["source"] = "engine"

    # requestCookies 是 JSON string（{"sid":"abc"}），也要脱敏
    cookies_raw = p.get("requestCookies")
    cookies = _parse_json_str(cookies_raw)
    if isinstance(cookies, dict) and cookies:
        p["requestCookies"] = json.dumps(
            {k: MASK for k in cookies.keys()}, ensure_ascii=False
        )
    elif isinstance(cookies, str) and cookies and cookies != MASK:
        p["requestCookies"] = MASK

    return p


async def write_http_exchange(payload: dict, user_id: int) -> dict:
    try:
        safe = _redact_payload(payload)
    except Exception as e:
        return {"error": f"write_http_exchange redact failed: {type(e).__name__}: {e}"}
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=TIMEOUT) as c:
            r = await c.post(f"{BACKEND_URL}/api/internal/evidence/http-exchange",
                             json=safe, headers=_headers(user_id))
            r.raise_for_status()
            return _unwrap(r.json())
    except Exception as e:
        return {"error": f"write_http_exchange failed: {type(e).__name__}: {e}"}


async def get_http_exchange(exchange_id, user_id: int) -> dict:
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=TIMEOUT) as c:
            r = await c.get(f"{BACKEND_URL}/api/internal/evidence/http-exchange/{exchange_id}",
                            headers=_headers(user_id))
            r.raise_for_status()
            return _unwrap(r.json())
    except Exception as e:
        return {"error": f"get_http_exchange failed: {type(e).__name__}: {e}"}


async def create_session(payload: dict, user_id: int) -> dict:
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=TIMEOUT) as c:
            r = await c.post(f"{BACKEND_URL}/api/internal/ai-session",
                             json=payload, headers=_headers(user_id))
            r.raise_for_status()
            return _unwrap(r.json())
    except Exception as e:
        return {"error": f"create_session failed: {type(e).__name__}: {e}"}


async def update_session(session_id: str, payload: dict, user_id: int) -> dict:
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=TIMEOUT) as c:
            r = await c.put(f"{BACKEND_URL}/api/internal/ai-session/{session_id}",
                            json=payload, headers=_headers(user_id))
            r.raise_for_status()
            return _unwrap(r.json())
    except Exception as e:
        return {"error": f"update_session failed: {type(e).__name__}: {e}"}


async def get_session(session_id: str, user_id: int) -> dict:
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=TIMEOUT) as c:
            r = await c.get(f"{BACKEND_URL}/api/internal/ai-session/{session_id}",
                            headers=_headers(user_id))
            r.raise_for_status()
            return _unwrap(r.json())
    except Exception as e:
        return {"error": f"get_session failed: {type(e).__name__}: {e}"}

async def get_task_status(task_id: int, user_id: int = 0) -> dict:
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=TIMEOUT) as c:
            r = await c.get(f"{BACKEND_URL}/api/internal/scan-task/{task_id}/status",
                            headers=_headers(user_id))
            r.raise_for_status()
            return _unwrap(r.json())
    except Exception as e:
        return {"error": f"get_task_status failed: {type(e).__name__}: {e}"}


async def create_scan_task(payload: dict, user_id: int) -> dict:
    """创建 AI 扫描任务（backend 分配 scan_task.id，不下发 MQ）。

    payload: {taskName?, target, scanType?, assetType?, authorizationRef?, options?}
    成功返回 {"taskId": <int>}；失败返回 {"error": ...}（调用方必须检查）。
    """
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=TIMEOUT) as c:
            r = await c.post(f"{BACKEND_URL}/api/internal/scan-task",
                             json=payload, headers=_headers(user_id))
            if r.status_code >= 400:
                return {"error": f"create_scan_task failed: HTTP {r.status_code}: {r.text[:500]}"}
            return _unwrap(r.json())
    except Exception as e:
        return {"error": f"create_scan_task failed: {type(e).__name__}: {e}"}


async def record_attack_experience(payload: dict, user_id: int) -> dict:
    """写入一条攻击经验（CP-3.7）。"""
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=TIMEOUT) as c:
            r = await c.post(f"{BACKEND_URL}/api/internal/attack-experience",
                             json=payload, headers=_headers(user_id))
            r.raise_for_status()
            return _unwrap(r.json())
    except Exception as e:
        return {"error": f"record_attack_experience failed: {type(e).__name__}: {e}"}


async def recall_attack_experience(
    pattern_id: str, *, tech_fingerprint: str | None = None,
    limit: int = 5, user_id: int = 0,
) -> list:
    """按 pattern_id（可选技术指纹）召回历史经验，失败返回 []。"""
    try:
        params = {"patternId": pattern_id, "limit": int(limit)}
        if tech_fingerprint:
            params["techFingerprint"] = tech_fingerprint
        async with httpx.AsyncClient(trust_env=False, timeout=TIMEOUT) as c:
            r = await c.get(f"{BACKEND_URL}/api/internal/attack-experience/recall",
                            params=params, headers=_headers(user_id))
            r.raise_for_status()
            data = _unwrap(r.json())
            return data if isinstance(data, list) else []
    except Exception:
        return []


async def report_stop(task_id: int, reason: str) -> dict:
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=TIMEOUT) as c:
            r = await c.post(f"{BACKEND_URL}/api/internal/scan-task/{task_id}/stop",
                             json={"reason": reason}, headers=_headers())
            r.raise_for_status()
            return _unwrap(r.json())
    except Exception as e:
        return {"error": f"report_stop failed: {type(e).__name__}: {e}"}


async def report_token_usage(task_id: int, delta: int) -> dict:
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=TIMEOUT) as c:
            r = await c.post(f"{BACKEND_URL}/api/internal/scan-task/{task_id}/token-usage",
                             params={"delta": int(delta)}, headers=_headers())
            r.raise_for_status()
            return _unwrap(r.json())
    except Exception as e:
        return {"error": f"report_token_usage failed: {type(e).__name__}: {e}"}
async def resolve_credential_by_label(user_id: int, label: str, kind: str = "") -> dict:
    """凭据经纪：按 principal(label)/kind 解析明文；只给工具层用，不落日志。"""
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=TIMEOUT) as c:
            r = await c.get(
                f"{BACKEND_URL}/api/internal/credentials/resolve-by-label",
                params={"label": label, "kind": kind},
                headers=_headers(user_id),
            )
            r.raise_for_status()
            data = _unwrap(r.json())
            fields = data.get("fields") if isinstance(data, dict) else None
            return fields if isinstance(fields, dict) else {}
    except Exception as e:
        return {"error": f"resolve_credential failed: {type(e).__name__}: {e}"}

async def get_engagement(user_id: int, engagement_id: int) -> dict:
    """内部读取交战详情（ROE/窗口/授权）；失败返回 {"error": ...}。"""
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=TIMEOUT) as c:
            r = await c.get(f"{BACKEND_URL}/api/internal/engagements/{int(engagement_id)}",
                            headers=_headers(user_id))
            r.raise_for_status()
            return _unwrap(r.json())
    except Exception as e:
        return {"error": f"get_engagement failed: {type(e).__name__}: {e}"}

async def consume_approval(user_id: int, approval_id: int) -> dict:
    """消费 once 审批（执行成功后）；task/已消费幂等。"""
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=TIMEOUT) as c:
            r = await c.post(f"{BACKEND_URL}/api/internal/approvals/{int(approval_id)}/consume",
                             headers=_headers(user_id))
            r.raise_for_status()
            return _unwrap(r.json())
    except Exception as e:
        return {"error": f"consume_approval failed: {type(e).__name__}: {e}"}
