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
        self._client = httpx.AsyncClient(trust_env=False, 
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

    async def list_my_targets(self, *, status: str = "running") -> list[dict]:
        body = await self._json("GET", "/api/v1/targets/my/non-competition/",
                                params={"status": status} if status else None)
        data = body.get("data") or body
        if isinstance(data, dict):
            items = data.get("items") or data.get("data") or []
        elif isinstance(data, list):
            items = data
        else:
            items = []
        return [x for x in items if isinstance(x, dict)]

    async def resolve_target(self, access_url: str) -> dict:
        """通过 access_url 反查 target/challenge，避免把 flag 提交到猜的 challenge。"""
        wanted = (access_url or "").rstrip("/")
        for item in await self.list_my_targets():
            if str(item.get("access_url") or "").rstrip("/") == wanted:
                return item
        raise DASCTFError(f"target not found for url: {access_url}")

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

    async def submit_flag(self, practice_id: str, challenge_id: str, flag: str,
                          *, risk_token: str = "") -> dict:
        payload: dict[str, Any] = {"flag": flag}
        headers: dict[str, str] = {}
        if risk_token:
            # gocaptcha 前端通常回传一次性 risk token；同时放在头与体，兼容不同网关。
            payload["gocaptcha_token"] = risk_token
            payload["risk_token"] = risk_token
            headers["X-Risk-Token"] = risk_token
            headers["X-Gocaptcha-Token"] = risk_token
        body = await self._json(
            "POST", f"/api/v1/practice/{practice_id}/challenges/{challenge_id}/submit/",
            json=payload, headers=headers)
        return body.get("data") or body

    async def destroy_target(self, practice_id: str, challenge_id: str) -> dict:
        return await self._json(
            "DELETE", f"/api/v1/practice/{practice_id}/challenges/{challenge_id}/target/")
