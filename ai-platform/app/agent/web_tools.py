"""P5 Web 域包工具：CORS / 安全响应头 / HTTP 方法 / 开放重定向。

分析函数是纯函数（可单测）；网络包装统一走 ``_request``，调用前过 egress。
"""
from __future__ import annotations

from urllib.parse import urlparse

import httpx

from app.security.egress import EgressBlocked, check_egress

EVIL_ORIGIN = "https://evil.example"
TIMEOUT = 12.0


def analyze_cors(headers: dict[str, str], *, origin_sent: str = EVIL_ORIGIN) -> dict:
    low = {str(k).lower(): str(v) for k, v in (headers or {}).items()}
    allow_origin = low.get("access-control-allow-origin", "")
    allow_creds = low.get("access-control-allow-credentials", "").lower() == "true"
    reflected = allow_origin in ("*", origin_sent)
    findings = []
    if reflected and allow_creds and allow_origin != "*":
        findings.append({"rule": "cors.origin_reflected_with_credentials", "risk": "high"})
    elif reflected:
        findings.append({"rule": "cors.wildcard_or_reflected", "risk": "medium"})
    if low.get("access-control-allow-methods", "").upper().find("DELETE") >= 0:
        findings.append({"rule": "cors.delete_allowed", "risk": "low"})
    return {"reflected": reflected, "allow_origin": allow_origin,
            "allow_credentials": allow_creds, "findings": findings}


def analyze_security_headers(headers: dict[str, str]) -> dict:
    low = {str(k).lower(): str(v) for k, v in (headers or {}).items()}
    checks = {
        "strict-transport-security": "HSTS 缺失",
        "content-security-policy": "CSP 缺失",
        "x-content-type-options": "X-Content-Type-Options 缺失",
        "x-frame-options": "X-Frame-Options 缺失",
        "referrer-policy": "Referrer-Policy 缺失",
        "permissions-policy": "Permissions-Policy 缺失",
    }
    missing = [{"header": h, "finding": label} for h, label in checks.items() if h not in low]
    return {"missing": missing, "score": round(1 - len(missing) / len(checks), 3),
            "present": sorted(set(checks) & set(low))}


def analyze_methods(status: int, allow: str) -> dict:
    methods = [m.strip().upper() for m in (allow or "").split(",") if m.strip()]
    risky = [m for m in methods if m in ("TRACE", "PUT", "DELETE", "PATCH", "CONNECT")]
    return {"status": status, "methods": methods, "risky": risky,
            "finding": bool(risky)}


def analyze_redirect(status: int, location: str, *, evil_host: str = "evil.example") -> dict:
    target = (location or "").lower()
    open_redirect = 300 <= int(status or 0) < 400 and (
        evil_host in target or target.startswith("//") or target.startswith("http")
    )
    return {"status": status, "location": location, "open_redirect": open_redirect}


async def _request(method: str, url: str, *, headers: dict | None = None,
                   follow: bool = False) -> httpx.Response:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("url must be http(s)")
    try:
        check_egress(parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80))
    except EgressBlocked as exc:
        raise PermissionError(str(exc)) from exc
    async with httpx.AsyncClient(trust_env=False, timeout=TIMEOUT, follow_redirects=follow) as client:
        return await client.request(method, url, headers=headers or {})


async def cors_check(args: dict) -> dict:
    url = str(args.get("url") or "")
    try:
        resp = await _request("GET", url, headers={"Origin": EVIL_ORIGIN})
    except (ValueError, PermissionError, httpx.HTTPError) as exc:
        return {"error": str(exc)}
    out = analyze_cors(dict(resp.headers))
    out.update({"status": resp.status_code, "url": url})
    return out


async def security_headers_check(args: dict) -> dict:
    url = str(args.get("url") or "")
    try:
        resp = await _request("GET", url)
    except (ValueError, PermissionError, httpx.HTTPError) as exc:
        return {"error": str(exc)}
    out = analyze_security_headers(dict(resp.headers))
    out.update({"status": resp.status_code, "url": url})
    return out


async def http_methods_check(args: dict) -> dict:
    url = str(args.get("url") or "")
    try:
        resp = await _request("OPTIONS", url)
    except (ValueError, PermissionError, httpx.HTTPError) as exc:
        return {"error": str(exc)}
    out = analyze_methods(resp.status_code, resp.headers.get("allow", ""))
    out["url"] = url
    return out


async def open_redirect_check(args: dict) -> dict:
    url = str(args.get("url") or "")
    param = str(args.get("param") or "next")
    evil = "//evil.example/"
    sep = "&" if "?" in url else "?"
    test_url = f"{url}{sep}{param}={evil}"
    try:
        resp = await _request("GET", test_url, follow=False)
    except (ValueError, PermissionError, httpx.HTTPError) as exc:
        return {"error": str(exc)}
    return analyze_redirect(resp.status_code, resp.headers.get("location", ""))


WEB_TOOL_SCHEMAS = [
    {"type": "function", "function": {
        "name": "cors_check", "description": "Check CORS reflection/credentials misconfiguration with an evil Origin.",
        "parameters": {"type": "object", "properties": {"url": {"type": "string"}},
                       "required": ["url"]}}},
    {"type": "function", "function": {
        "name": "security_headers_check", "description": "Score missing HSTS/CSP/XCTO/XFO/Referrer-Policy/Permissions-Policy.",
        "parameters": {"type": "object", "properties": {"url": {"type": "string"}},
                       "required": ["url"]}}},
    {"type": "function", "function": {
        "name": "http_methods_check", "description": "Send OPTIONS and report risky allowed methods (TRACE/PUT/DELETE/...).",
        "parameters": {"type": "object", "properties": {"url": {"type": "string"}},
                       "required": ["url"]}}},
    {"type": "function", "function": {
        "name": "open_redirect_check", "description": "Inject //evil.example/ into a parameter and check Location.",
        "parameters": {"type": "object", "properties": {
            "url": {"type": "string"}, "param": {"type": "string", "description": "Default next"}},
            "required": ["url"]}}},
]

WEB_HANDLERS = {
    "cors_check": cors_check,
    "security_headers_check": security_headers_check,
    "http_methods_check": http_methods_check,
    "open_redirect_check": open_redirect_check,
}
