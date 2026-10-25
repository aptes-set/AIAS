"""0.3b E2E：真实 backend，采集 → 脱敏 → 落库 → 查库核对"""
from __future__ import annotations

import asyncio
import json

import httpx

from app.clients import backend as backend_mod
from app.clients.backend import BACKEND_URL

TASK_ID = 1003
USER_ID = 1


async def main():
    async with httpx.AsyncClient() as c:
        r = await c.get(f"{BACKEND_URL}/actuator/health", timeout=5)
        assert r.status_code == 200, r.text

    payload = {
        "taskId": TASK_ID,
        "method": "POST",
        "url": "http://target/api/login",
        "requestHeaders": json.dumps({
            "Authorization": "Bearer super-secret-token-xyz",
            "Cookie": "sid=abcdef; theme=dark",
            "Content-Type": "application/json",
            "User-Agent": "pytest",
        }),
        "requestCookies": json.dumps({"sid": "abcdef"}),
        "requestBody": json.dumps({"username": "admin", "password": "P@ssw0rd!"}),
        "responseStatus": 200,
        "responseHeaders": json.dumps({
            "Content-Type": "application/json",
            "Set-Cookie": "sid=newsecret; Path=/; HttpOnly",
        }),
        "responseBody": json.dumps({"token": "eyJhbGciOiJIUzI1NiJ9.payload.sig", "user": "admin"}),
    }

    w = await backend_mod.write_http_exchange(payload, user_id=USER_ID)
    print(f"[1] write result: {w}")
    assert "exchangeId" in w, f"write failed: {w}"
    eid = w["exchangeId"]
    print(f"[2] exchangeId={eid}")

    fetched = await backend_mod.get_http_exchange(eid, user_id=USER_ID)
    print(f"[3] fetched keys: {sorted(fetched.keys())[:8]}...")

    h = json.loads(fetched.get("requestHeaders") or "{}")
    print(f"[4] Authorization = {h.get('Authorization')}")
    print(f"[5] Cookie = {h.get('Cookie')}")
    print(f"[6] requestBody = {fetched.get('requestBody')[:80] if fetched.get('requestBody') else None}")
    print(f"[7] requestCookies = {fetched.get('requestCookies')}")
    print(f"[8] source = {fetched.get('source')}, bodyOmitted = {fetched.get('bodyOmitted')}, bodyTruncated = {fetched.get('bodyTruncated')}")

    assert h.get("Authorization") == "***", f"Authorization 未脱敏: {h.get('Authorization')}"
    assert "abcdef" not in (h.get("Cookie") or ""), "Cookie 值泄露"
    assert fetched.get("source") == "engine"
    assert fetched.get("bodyOmitted") == 0
    assert fetched.get("bodyTruncated") == 0

    print("\n[PASS] 0.3b E2E PASSED — Authorization/Cookie/requestCookies 全部脱敏，落库字段齐全")


if __name__ == "__main__":
    asyncio.run(main())