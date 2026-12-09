"""Real local-login captcha flow (AIAS's own /api/captcha + /api/auth/login)."""
from __future__ import annotations

import os
from typing import Any

import httpx


def backend_url() -> str:
    return (os.getenv("BACKEND_URL") or "http://backend:8080").rstrip("/")


async def fetch_captcha() -> dict[str, Any]:
    async with httpx.AsyncClient(trust_env=False, timeout=10) as client:
        response = await client.get(f"{backend_url()}/api/captcha")
        response.raise_for_status()
        body = response.json()
    if body.get("code") not in (200, None) or not body.get("captchaId"):
        raise RuntimeError(f"captcha fetch failed: {str(body)[:200]}")
    return {
        "captcha_id": body.get("captchaId"),
        "image": body.get("image"),
        "image_prefix": "data:image/png;base64,",
    }


async def login(username: str, password: str, captcha_id: str, captcha_code: str) -> dict[str, Any]:
    async with httpx.AsyncClient(trust_env=False, timeout=15) as client:
        response = await client.post(
            f"{backend_url()}/api/auth/login",
            json={
                "username": username,
                "password": password,
                "captchaId": captcha_id,
                "captchaCode": captcha_code,
            },
        )
        body = response.json()
    if response.status_code >= 400 or body.get("code") != 200:
        raise RuntimeError(body.get("message") or f"login failed: {response.status_code}")
    data = body.get("data") or {}
    return {
        "username": data.get("username") or username,
        "access_token": data.get("accessToken"),
        "refresh_token": data.get("refreshToken"),
        "must_change_password": bool(data.get("mustChangePassword")),
        "raw_keys": sorted(data.keys()),
    }
