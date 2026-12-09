"""P7 CTF 平台客户端：登录、选题、附件下载、提交 flag。

不绑定某一家平台：URL/字段名由调用方传入；会话 cookie 按 (user, base_url) 复用。
所有工具调用仍先过内核的 Scope/Approval/只读/预算策略。
"""
from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path
from typing import Any

import httpx

ATTACHMENT_ROOT = os.getenv("CTF_ATTACHMENT_DIR", "/app/data/ctf_attachments")
MAX_ATTACHMENT_BYTES = int(os.getenv("CTF_MAX_ATTACHMENT_BYTES", "20971520"))
_SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")


def safe_name(name: str) -> str:
    base = os.path.basename(name or "").strip()
    base = _SAFE_NAME.sub("_", base).strip("._")
    return base[:120] or "attachment.bin"


class CTFClient:
    def __init__(self, base_url: str, *, transport: httpx.AsyncBaseTransport | None = None,
                 timeout: float = 20.0) -> None:
        self.base_url = base_url.rstrip("/")
        self._client = httpx.AsyncClient(trust_env=False, base_url=self.base_url, timeout=timeout,
                                         follow_redirects=True, transport=transport)

    @property
    def cookies(self) -> dict[str, str]:
        return dict(self._client.cookies)

    async def login(self, path: str, username: str, password: str, *,
                    user_field: str = "username", pass_field: str = "password",
                    as_json: bool = False, extra: dict | None = None) -> dict:
        payload = {user_field: username, pass_field: password, **(extra or {})}
        if as_json:
            resp = await self._client.post(path, json=payload)
        else:
            resp = await self._client.post(path, data=payload)
        return {"ok": resp.status_code < 400, "status": resp.status_code,
                "cookies": sorted(self.cookies.keys()),
                "body": resp.text[:500]}

    async def list_challenges(self, path: str) -> dict:
        resp = await self._client.get(path)
        body = resp.text[:2000]
        return {"ok": resp.status_code < 400, "status": resp.status_code,
                "cookies": sorted(self.cookies.keys()), "body": body}

    async def submit_flag(self, path: str, challenge_id: str, flag: str, *,
                          challenge_field: str = "challenge_id",
                          flag_field: str = "flag", as_json: bool = True) -> dict:
        payload = {challenge_field: challenge_id, flag_field: flag}
        resp = (await self._client.post(path, json=payload)) if as_json else \
            (await self._client.post(path, data=payload))
        return {"ok": resp.status_code < 400, "status": resp.status_code,
                "body": resp.text[:1000]}

    async def download(self, url: str, *, task_id: str = "", dest: str = "",
                       max_bytes: int = MAX_ATTACHMENT_BYTES) -> dict:
        root = Path(dest or os.path.join(ATTACHMENT_ROOT, safe_name(task_id or "default")))
        root.mkdir(parents=True, exist_ok=True)
        async with self._client.stream("GET", url) as resp:
            if resp.status_code >= 400:
                return {"ok": False, "status": resp.status_code}
            declared = int(resp.headers.get("content-length") or 0)
            if declared and declared > max_bytes:
                return {"ok": False, "error": f"attachment too large: {declared} bytes"}
            name = safe_name(url.split("?")[0].rsplit("/", 1)[-1] or "attachment.bin")
            target = (root / name).resolve()
            if root.resolve() not in target.parents and target.parent != root.resolve():
                return {"ok": False, "error": "path traversal blocked"}
            digest = hashlib.sha256()
            size = 0
            with open(target, "wb") as fh:
                async for chunk in resp.aiter_bytes():
                    size += len(chunk)
                    if size > max_bytes:
                        fh.close()
                        target.unlink(missing_ok=True)
                        return {"ok": False, "error": f"attachment exceeds {max_bytes} bytes"}
                    digest.update(chunk)
                    fh.write(chunk)
        return {"ok": True, "status": resp.status_code, "path": str(target),
                "size": size, "sha256": digest.hexdigest()}

    async def close(self) -> None:
        await self._client.aclose()


_CLIENTS: dict[tuple[int, str], CTFClient] = {}


def get_client(user_id: int, base_url: str, *,
               transport: httpx.AsyncBaseTransport | None = None) -> CTFClient:
    key = (int(user_id), base_url.rstrip("/"))
    client = _CLIENTS.get(key)
    if client is None:
        client = CTFClient(base_url, transport=transport)
        _CLIENTS[key] = client
    return client


def reset_clients() -> None:
    _CLIENTS.clear()
