"""P7 CTF 自动编排：登录 → 选题 → 附件 → 解题 → 提交。

只编排，不实现解题：``solve_fn(challenge, attachments) -> flag`` 由调用方注入
（LLM/agent/人工）。每一步都走注入的 ``tool_fn``，因此内核治理仍然生效。
"""
from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from typing import Awaitable, Callable
from urllib.parse import urljoin

ToolFn = Callable[..., Awaitable[dict]]
SolveFn = Callable[[dict, list[dict]], Awaitable[str | dict]]


@dataclass
class CTFRun:
    status: str = "init"          # init|login_failed|no_challenge|no_flag|solve_timeout|submitted|error
    challenge: dict = field(default_factory=dict)
    attachments: list[dict] = field(default_factory=list)
    flag: str = ""
    submit: dict = field(default_factory=dict)
    solve_meta: dict = field(default_factory=dict)
    steps: list[dict] = field(default_factory=list)
    error: str = ""

    def as_dict(self) -> dict:
        return {"status": self.status, "challenge": self.challenge,
                "attachments": self.attachments, "flag": self.flag,
                "submit": self.submit, "solve_meta": self.solve_meta,
                "steps": self.steps, "error": self.error}


def _parse_challenges(payload: dict) -> list[dict]:
    body = payload.get("body") if isinstance(payload, dict) else None
    data = payload.get("json") if isinstance(payload, dict) else None
    if data is None and isinstance(body, str):
        try:
            data = json.loads(body)
        except (ValueError, TypeError):
            data = None
    if isinstance(data, dict):
        data = data.get("challenges") or data.get("items") or data.get("data") or []
    if not isinstance(data, list):
        return []
    out = []
    for item in data:
        if not isinstance(item, dict):
            continue
        out.append({
            "id": str(item.get("id") or item.get("challenge_id") or item.get("slug") or ""),
            "title": str(item.get("title") or item.get("name") or ""),
            "files": item.get("files") or item.get("attachments") or [],
            "raw": item,
        })
    return out


def _file_urls(challenge: dict, base_url: str) -> list[str]:
    urls = []
    for item in challenge.get("files") or []:
        if isinstance(item, str):
            urls.append(urljoin(base_url + "/", item))
        elif isinstance(item, dict):
            value = item.get("url") or item.get("download_url") or item.get("path")
            if value:
                urls.append(urljoin(base_url + "/", str(value)))
    return urls


class CTFWorkflow:
    def __init__(self, tool_fn: ToolFn, *, solve_fn: SolveFn | None = None,
                 user_id: int = 0, task_id: str = "",
                 solve_timeout_s: float = 120.0, max_attachments: int = 20) -> None:
        self._tool = tool_fn
        self._solve = solve_fn
        self.user_id = user_id
        self.task_id = task_id
        self.solve_timeout_s = float(solve_timeout_s or 0)
        self.max_attachments = max(1, int(max_attachments or 1))

    async def _call(self, name: str, args: dict) -> dict:
        return await self._tool(name, args, user_id=self.user_id, task_id=self.task_id)

    async def run(self, *, base_url: str, username: str, password: str,
                  login_path: str = "/login", list_path: str = "/api/challenges",
                  challenge_id: str = "", submit_path: str = "/api/submit",
                  flag_field: str = "flag", challenge_field: str = "challenge_id") -> CTFRun:
        run = CTFRun()
        if not base_url:
            run.status = "error"
            run.error = "base_url required"
            return run

        login = await self._call("ctf_login", {
            "baseUrl": base_url, "path": login_path,
            "username": username, "password": password,
        })
        run.steps.append({"step": "login", "ok": bool(login.get("ok")), "status": login.get("status")})
        if not login.get("ok"):
            run.status = "login_failed"
            run.error = str(login.get("body") or login.get("error") or "")[:300]
            return run

        listing = await self._call("ctf_list_challenges", {"baseUrl": base_url, "path": list_path})
        run.steps.append({"step": "list", "ok": bool(listing.get("ok")), "status": listing.get("status")})
        challenges = _parse_challenges(listing)
        selected = next((c for c in challenges if challenge_id and c["id"] == challenge_id),
                        challenges[0] if challenges else None)
        if selected is None:
            run.status = "no_challenge"
            run.error = "no challenge returned"
            return run
        run.challenge = selected

        for url in _file_urls(selected, base_url)[:self.max_attachments]:
            downloaded = await self._call("ctf_download_attachment", {"baseUrl": base_url, "url": url})
            run.attachments.append({"url": url, **downloaded})
            run.steps.append({"step": "attachment", "url": url, "ok": bool(downloaded.get("ok"))})

        if self._solve is None:
            run.status = "no_flag"
            run.error = "solve_fn not provided"
            return run
        try:
            if self.solve_timeout_s > 0:
                flag = await asyncio.wait_for(
                    self._solve(run.challenge, run.attachments),
                    timeout=self.solve_timeout_s)
            else:
                flag = await self._solve(run.challenge, run.attachments)
        except asyncio.TimeoutError:
            run.status = "solve_timeout"
            run.error = f"solve_fn timeout after {self.solve_timeout_s}s"
            run.steps.append({"step": "solve", "ok": False, "timeout": True})
            return run
        except Exception as exc:  # noqa: BLE001
            run.status = "error"
            run.error = f"solve_fn failed: {type(exc).__name__}"
            run.steps.append({"step": "solve", "ok": False})
            return run
        if isinstance(flag, dict):
            run.solve_meta = {k: v for k, v in flag.items() if k != "flag"}
            flag = flag.get("flag") or ""
        run.flag = str(flag or "").strip()
        run.steps.append({"step": "solve", "ok": bool(run.flag)})
        if not run.flag:
            run.status = "no_flag"
            return run

        submitted = await self._call("ctf_submit_flag", {
            "baseUrl": base_url, "path": submit_path,
            "challengeId": selected["id"], "flag": run.flag,
            "challengeField": challenge_field, "flagField": flag_field,
        })
        run.submit = submitted
        run.steps.append({"step": "submit", "ok": bool(submitted.get("ok")),
                          "status": submitted.get("status")})
        run.status = "submitted" if submitted.get("ok") else "error"
        if not submitted.get("ok"):
            run.error = str(submitted.get("body") or submitted.get("error") or "")[:300]
        return run
