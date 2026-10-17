"""AI 中台 → 后端 REST 客户端（内部接口，X-Internal-Token + X-User-Id）。"""
from __future__ import annotations

import os
import httpx

BACKEND_URL = os.getenv("BACKEND_URL", "http://backend:8080").rstrip("/")
INTERNAL_API_TOKEN = os.getenv("INTERNAL_API_TOKEN", "")
TIMEOUT = 30.0


def _headers(user_id: int = 0) -> dict:
    h = {"Content-Type": "application/json"}
    if INTERNAL_API_TOKEN:
        h["X-Internal-Token"] = INTERNAL_API_TOKEN
    if user_id:
        h["X-User-Id"] = str(user_id)
    return h


def _unwrap(resp_json) -> dict:
    if isinstance(resp_json, dict) and resp_json.get("code") == 200:
        return resp_json.get("data") or {}
    return resp_json if isinstance(resp_json, dict) else {"raw": str(resp_json)}


async def write_http_exchange(payload: dict, user_id: int) -> dict:
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as c:
            r = await c.post(f"{BACKEND_URL}/api/internal/evidence/http-exchange",
                             json=payload, headers=_headers(user_id))
            r.raise_for_status()
            return _unwrap(r.json())
    except Exception as e:
        return {"error": f"write_http_exchange failed: {type(e).__name__}: {e}"}


async def get_http_exchange(exchange_id, user_id: int) -> dict:
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as c:
            r = await c.get(f"{BACKEND_URL}/api/internal/evidence/http-exchange/{exchange_id}",
                            headers=_headers(user_id))
            r.raise_for_status()
            return _unwrap(r.json())
    except Exception as e:
        return {"error": f"get_http_exchange failed: {type(e).__name__}: {e}"}


async def create_session(payload: dict, user_id: int) -> dict:
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as c:
            r = await c.post(f"{BACKEND_URL}/api/internal/ai-session",
                             json=payload, headers=_headers(user_id))
            r.raise_for_status()
            return _unwrap(r.json())
    except Exception as e:
        return {"error": f"create_session failed: {type(e).__name__}: {e}"}


async def update_session(session_id: str, payload: dict, user_id: int) -> dict:
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as c:
            r = await c.put(f"{BACKEND_URL}/api/internal/ai-session/{session_id}",
                            json=payload, headers=_headers(user_id))
            r.raise_for_status()
            return _unwrap(r.json())
    except Exception as e:
        return {"error": f"update_session failed: {type(e).__name__}: {e}"}


async def get_session(session_id: str, user_id: int) -> dict:
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as c:
            r = await c.get(f"{BACKEND_URL}/api/internal/ai-session/{session_id}",
                            headers=_headers(user_id))
            r.raise_for_status()
            return _unwrap(r.json())
    except Exception as e:
        return {"error": f"get_session failed: {type(e).__name__}: {e}"}
