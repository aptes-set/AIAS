"""Auth bootstrap: register/login a throwaway account and keep the session.

Many CTF/web targets hide /upload and /download behind auth; verifying them
without a session produces only login-page 200s (the exact "everything fails"
false negative).  This uses the existing 6.0 session tool, not a new mechanism.
"""
from __future__ import annotations

import json
import secrets
from typing import Any
from urllib.parse import urljoin, urlparse

FORM_HEADERS = {"Content-Type": "application/x-www-form-urlencoded"}


async def bootstrap_auth(
    base_url: str,
    execute_tool,
    *,
    user_id: int,
    task_id: str,
    event_bus: Any = None,
) -> dict:
    parsed = urlparse(base_url)
    base = f"{parsed.scheme}://{parsed.netloc}/" if parsed.netloc else base_url
    username = "ai" + secrets.token_hex(4)
    password = "Ai" + secrets.token_hex(6)

    def emit(payload: dict) -> None:
        if event_bus is not None:
            try:
                event_bus.emit(payload)
            except Exception:  # noqa: BLE001
                pass

    async def post(path: str, data: dict) -> dict:
        try:
            return await execute_tool(
                "http_request",
                {"method": "POST", "url": urljoin(base, path.lstrip("/")),
                 "body": "&".join(f"{k}={v}" for k, v in data.items()),
                 "headers": FORM_HEADERS, "bodyEncoding": "raw",
                 "followRedirects": True, "timeout": 10},
                user_id=user_id, task_id=task_id,
            )
        except Exception as exc:  # noqa: BLE001
            return {"error": f"{type(exc).__name__}: {exc}"}

    reg = await post("register", {"username": username, "password": password})
    reg_status = reg.get("status")
    reg_body = str(reg.get("body") or "")
    emit({"type": "thinking", "agent": "auth", "phase": "register",
          "content": f"注册一次性账号 {username} -> status={reg_status} body={reg_body[:120]}"})
    if reg_status is None:
        return {"ok": False, "reason": reg.get("error") or "register failed"}

    session_id = f"ai-{task_id}-{secrets.token_hex(3)}"
    try:
        created = await execute_tool(
            "session_create",
            {"sessionId": session_id, "label": "ai-user", "roleTag": "user",
             "username": username, "password": password,
             "loginUrl": urljoin(base, "login"),
             "loginPayload": {"username": username, "password": password},
             "headers": FORM_HEADERS, "autoLogin": True},
            user_id=user_id, task_id=task_id,
        )
    except Exception as exc:  # noqa: BLE001
        created = {"error": f"{type(exc).__name__}: {exc}"}

    ok = bool(isinstance(created, dict) and not created.get("error")
              and int(created.get("cookiesCount") or 0) > 0)
    emit({"type": "thinking", "agent": "auth", "phase": "login",
          "content": f"session_create autoLogin -> {'ok' if ok else created.get('error')}"})
    return {
        "ok": ok,
        "username": username,
        "session_id": session_id,
        "register_status": reg_status,
        "login": created,
        "reason": None if ok else (created.get("error") if isinstance(created, dict) else "login failed"),
    }
