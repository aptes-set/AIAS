"""DASCTF 练习场适配器（Bearer token）。

DASCTF 前端用 ``localStorage.token``，请求头 ``Authorization: Bearer ...``；
不是 Cookie。练习场 API 与前端的通用 CTFWorkflow 不同，故单独适配。
"""
from __future__ import annotations

import asyncio
from typing import Any

import httpx


class DASCTFError(RuntimeError):
    pass


class DASCTFClient:
    def __init__(self, token: str, *, base_url: str = "https://ctf2.dasctf.com",
                 transport: httpx.AsyncBaseTransport | None = None,
                 timeout: float = 30.0) -> None:
        if not token or not token.strip():
            raise DASCTFError("missing DASCTF token")
        self.base_url = base_url.rstrip("/")
        self._client = httpx.AsyncClient(
            base_url=self.base_url, timeout=timeout, follow_redirects=True,
            transport=transport,
            headers={"Authorization": f"Bearer {token.strip()}",
                     "Accept": "application/json"},
        )

    async def close(self) -> None:
        await self._client.aclose()

    async def _json(self, method: str, path: str, **kwargs: Any) -> dict:
        resp = await self._client.request(method, path, **kwargs)
        try:
            body = resp.json()
        except ValueError:
            body = {"raw": resp.text[:500]}
        if resp.status_code >= 400:
            raise DASCTFError(f"{method} {path} -> {resp.status_code}: {str(body)[:300]}")
        return body

    async def list_challenges(self, practice_id: str, *, category: str = "WEB",
                              solved: bool = False, page: int = 1,
                              page_size: int = 100) -> dict:
        params = {"category": category, "solved": str(bool(solved)).lower(),
                  "page": page, "page_size": page_size}
        return await self._json("GET", f"/api/v1/practice/{practice_id}/challenges/",
                                params=params)

    async def get_target(self, practice_id: str, challenge_id: str) -> dict:
        body = await self._json(
            "GET", f"/api/v1/practice/{practice_id}/challenges/{challenge_id}/target/")
        return body.get("data") or {}

    async def start_target(self, practice_id: str, challenge_id: str) -> dict:
        body = await self._json(
            "POST", f"/api/v1/practice/{practice_id}/challenges/{challenge_id}/target/",
            json={})
        return body.get("data") or {}

    async def wait_target(self, practice_id: str, challenge_id: str, *,
                          timeout_s: float = 120.0, interval_s: float = 3.0) -> dict:
        deadline = asyncio.get_running_loop().time() + timeout_s
        last: dict = {}
        while asyncio.get_running_loop().time() < deadline:
            last = await self.get_target(practice_id, challenge_id)
            if last.get("status") == "running" and last.get("access_url"):
                return last
            if last.get("status") in {"error", "failed"}:
                raise DASCTFError(f"target failed: {last.get('status')}")
            await asyncio.sleep(interval_s)
        raise DASCTFError(f"target timeout: {last.get('status') or 'unknown'}")

    async def submit_flag(self, practice_id: str, challenge_id: str, flag: str) -> dict:
        body = await self._json(
            "POST", f"/api/v1/practice/{practice_id}/challenges/{challenge_id}/submit/",
            json={"flag": flag})
        return body.get("data") or body

    async def destroy_target(self, practice_id: str, challenge_id: str) -> dict:
        return await self._json(
            "DELETE", f"/api/v1/practice/{practice_id}/challenges/{challenge_id}/target/")
