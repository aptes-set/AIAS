"""P7 CTF 工具：登录 / 选题 / 附件 / 提交 flag（走内核治理）。"""
from __future__ import annotations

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


CTF_HANDLERS = {
    "ctf_login": ctf_login,
    "ctf_list_challenges": ctf_list_challenges,
    "ctf_download_attachment": ctf_download_attachment,
    "ctf_submit_flag": ctf_submit_flag,
}
