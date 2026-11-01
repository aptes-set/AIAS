"""P7 CTF 工具：登录 / 选题 / 附件 / 提交 flag（走内核治理）。"""
from __future__ import annotations

import os

from app.ctf.client import get_client

CTF_TOOL_SCHEMAS = [
    {"type": "function", "function": {
        "name": "ctf_login", "description": "Log in to a CTF platform and keep the session cookies.",
        "parameters": {"type": "object", "properties": {
            "baseUrl": {"type": "string", "description": "Platform base URL"},
            "path": {"type": "string", "description": "Login endpoint path, e.g. /api/login"},
            "username": {"type": "string"}, "password": {"type": "string"},
            "userField": {"type": "string", "description": "Username field name (default username)"},
            "passField": {"type": "string", "description": "Password field name (default password)"},
            "asJson": {"type": "boolean", "description": "Send JSON instead of form data"},
        }, "required": ["baseUrl", "path", "username", "password"]}}},
    {"type": "function", "function": {
        "name": "ctf_list_challenges", "description": "List challenges from the logged-in CTF session.",
        "parameters": {"type": "object", "properties": {
            "baseUrl": {"type": "string"}, "path": {"type": "string"}},
            "required": ["baseUrl", "path"]}}},
    {"type": "function", "function": {
        "name": "ctf_download_attachment", "description": "Download a challenge attachment into the task attachment directory.",
        "parameters": {"type": "object", "properties": {
            "baseUrl": {"type": "string"}, "url": {"type": "string"},
            "dest": {"type": "string", "description": "Optional subdirectory under CTF_ATTACHMENT_DIR"},
        }, "required": ["baseUrl", "url"]}}},
    {"type": "function", "function": {
        "name": "ctf_submit_flag", "description": "Submit a flag to the platform.",
        "parameters": {"type": "object", "properties": {
            "baseUrl": {"type": "string"}, "path": {"type": "string"},
            "challengeId": {"type": "string"}, "flag": {"type": "string"},
            "challengeField": {"type": "string", "description": "Default challenge_id"},
            "flagField": {"type": "string", "description": "Default flag"},
            "asJson": {"type": "boolean", "description": "Send JSON instead of form data"},
        }, "required": ["baseUrl", "path", "challengeId", "flag"]}}},
    {"type": "function", "function": {
        "name": "ctf_dasctf_submit",
        "description": "Submit a flag to DASCTF using the target access URL; resolves challenge_id from /targets/my/non-competition. Requires DASCTF_TOKEN and DASCTF_PRACTICE_ID env.",
        "parameters": {"type": "object", "properties": {
            "targetUrl": {"type": "string", "description": "DASCTF target access URL"},
            "flag": {"type": "string"},
            "practiceId": {"type": "string", "description": "Optional; defaults to DASCTF_PRACTICE_ID"},
            "riskToken": {"type": "string", "description": "Optional gocaptcha/risk token from human verification"},
            "captchaCode": {"type": "string", "description": "Optional human captcha code"},
        }, "required": ["targetUrl", "flag"]}}},
]


async def ctf_login(args: dict, user_id: int = 0, task_id: str = "") -> dict:
    base = str(args.get("baseUrl") or "").strip()
    if not base:
        return {"error": "baseUrl required"}
    client = get_client(user_id, base)
    return await client.login(
        str(args.get("path") or "/login"),
        str(args.get("username") or ""), str(args.get("password") or ""),
        user_field=str(args.get("userField") or "username"),
        pass_field=str(args.get("passField") or "password"),
        as_json=bool(args.get("asJson")),
    )


async def ctf_list_challenges(args: dict, user_id: int = 0, task_id: str = "") -> dict:
    base = str(args.get("baseUrl") or "").strip()
    if not base:
        return {"error": "baseUrl required"}
    return await get_client(user_id, base).list_challenges(str(args.get("path") or "/api/challenges"))


async def ctf_download_attachment(args: dict, user_id: int = 0, task_id: str = "") -> dict:
    base = str(args.get("baseUrl") or "").strip()
    url = str(args.get("url") or "").strip()
    if not base or not url:
        return {"error": "baseUrl and url required"}
    return await get_client(user_id, base).download(
        url, task_id=task_id, dest=str(args.get("dest") or ""))


async def ctf_submit_flag(args: dict, user_id: int = 0, task_id: str = "") -> dict:
    base = str(args.get("baseUrl") or "").strip()
    flag = str(args.get("flag") or "").strip()
    if not base or not flag:
        return {"error": "baseUrl and flag required"}
    return await get_client(user_id, base).submit_flag(
        str(args.get("path") or "/api/submit"), str(args.get("challengeId") or ""), flag,
        challenge_field=str(args.get("challengeField") or "challenge_id"),
        flag_field=str(args.get("flagField") or "flag"),
        as_json=bool(args.get("asJson", True)),
    )


async def ctf_dasctf_submit(args: dict, user_id: int = 0, task_id: str = "") -> dict:
    """DASCTF practice submit: target access_url -> challenge_id -> flag."""
    from app.ctf.dasctf import DASCTFClient
    token = os.getenv("DASCTF_TOKEN", "").strip()
    practice_id = str(args.get("practiceId") or os.getenv("DASCTF_PRACTICE_ID", "")).strip()
    target_url = str(args.get("targetUrl") or "").strip()
    flag = str(args.get("flag") or "").strip()
    if not token:
        return {"error": "DASCTF_TOKEN not configured"}
    if not practice_id or not target_url or not flag:
        return {"error": "practiceId, targetUrl and flag required"}
    client = DASCTFClient(token)
    try:
        try:
            target = await client.resolve_target(target_url)
        except Exception as exc:  # noqa: BLE001
            return {"error": f"target resolve failed: {type(exc).__name__}: {exc}"}
        challenge_id = str(target.get("challenge_id") or "")
        if not challenge_id:
            return {"error": "challenge_id not resolved", "target": target}
        risk_token = str(args.get("riskToken") or args.get("captchaCode") or "").strip()
        result = await client.submit_flag(
            practice_id, challenge_id, flag, risk_token=risk_token)
        return {"ok": True, "target": target, "result": result}
    except Exception as exc:  # noqa: BLE001
        text = str(exc)
        if "RISK_CHALLENGE" in text or "429" in text or "captcha" in text.lower():
            return {
                "__pause__": {
                    "reason": "captcha",
                    "payload": {"provider": "gocaptcha", "action": "dasctf_submit",
                                "targetUrl": target_url, "flag": flag},
                    "hint": "DASCTF 提交触发验证码/风控，需要人工完成验证后恢复",
                }
            }
        return {"error": f"DASCTF submit failed: {type(exc).__name__}: {exc}"}
    finally:
        await client.close()


CTF_HANDLERS = {
    "ctf_login": ctf_login,
    "ctf_list_challenges": ctf_list_challenges,
    "ctf_download_attachment": ctf_download_attachment,
    "ctf_submit_flag": ctf_submit_flag,
    "ctf_dasctf_submit": ctf_dasctf_submit,
}
