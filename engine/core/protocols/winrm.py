"""WinRM 暴露与认证方式探测（CP-3.6，纯标准库）。

只做 HTTP(S) POST /wsman 的 401/认证头判定：
- 401 + `WWW-Authenticate: Negotiate/NTLM` → WinRM 开放，需认证
- 200 → 极少见（可能未授权）
不实现 NTLM 认证（capability=detect_only），因此不能声明"弱口令已验证"。
"""
from __future__ import annotations

import asyncio
import base64
import ssl

from . import ntlm
from .base import ProbeResult, make_result

REQUEST = (
    "POST /wsman HTTP/1.1\r\n"
    "Host: {host}\r\n"
    "Content-Type: application/soap+xml;charset=UTF-8\r\n"
    "Content-Length: 0\r\n"
    "Connection: close\r\n"
    "\r\n"
)


def parse_headers(raw: str) -> dict:
    lines = raw.split("\r\n")
    status = 0
    if lines and lines[0].startswith("HTTP/"):
        parts = lines[0].split()
        if len(parts) >= 2 and parts[1].isdigit():
            status = int(parts[1])
    headers = {}
    for line in lines[1:]:
        if not line or ":" not in line:
            continue
        k, v = line.split(":", 1)
        headers[k.strip().lower()] = v.strip()
    return {"status": status, "headers": headers}


def classify(status: int, headers: dict) -> dict:
    auth = headers.get("www-authenticate", "")
    low = auth.lower()
    scheme = None
    if "negotiate" in low:
        scheme = "Negotiate"
    elif "ntlm" in low:
        scheme = "NTLM"
    elif "basic" in low:
        scheme = "Basic"
    return {
        "status": status,
        "auth_scheme": scheme,
        "www_authenticate": auth[:200],
        "requires_auth": status == 401,
        "unauthorized_access": status == 200,
    }


async def _read_all(reader, timeout: float) -> str:
    data = b""
    while True:
        chunk = await asyncio.wait_for(reader.read(4096), timeout=timeout)
        if not chunk:
            break
        data += chunk
        if len(data) > 8192:
            break
    return data.decode("utf-8", errors="replace")


async def probe(host: str, port: int = 5985, timeout: float = 4.0) -> ProbeResult:
    res = make_result("winrm", host, port, capability="detect_only")
    tls = port == 5986
    try:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(host, port, ssl=ctx if tls else None), timeout=timeout
        )
    except Exception as e:  # noqa: BLE001
        res.error = f"connect: {type(e).__name__}: {e}"
        return res

    res.reachable = True
    try:
        writer.write(REQUEST.format(host=host).encode())
        await writer.drain()
        raw = await _read_all(reader, timeout)
        parsed = parse_headers(raw)
        info = classify(parsed["status"], parsed["headers"])
        info["tls"] = tls
        res.evidence = info
        res.vulnerable = bool(info["unauthorized_access"])
    except Exception as e:  # noqa: BLE001
        res.error = f"probe: {type(e).__name__}: {e}"
    finally:
        try:
            writer.close()
        except Exception:  # noqa: BLE001
            pass
    return res


async def _http_request(host: str, port: int, headers: dict, timeout: float, tls: bool):
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    reader, writer = await asyncio.wait_for(
        asyncio.open_connection(host, port, ssl=ctx if tls else None), timeout=timeout
    )
    try:
        lines = [
            "POST /wsman HTTP/1.1",
            f"Host: {host}",
            "Content-Type: application/soap+xml;charset=UTF-8",
            "Content-Length: 0",
            "Connection: close",
        ]
        for k, v in headers.items():
            lines.append(f"{k}: {v}")
        writer.write(("\r\n".join(lines) + "\r\n\r\n").encode())
        await writer.drain()
        raw = await _read_all(reader, timeout)
    finally:
        try:
            writer.close()
        except Exception:  # noqa: BLE001
            pass

    head, _, body = raw.partition("\r\n\r\n")
    parsed = parse_headers(head)
    return parsed["status"], parsed["headers"], body


def _extract_token(header_value: str) -> str | None:
    v = (header_value or "").strip()
    if not v.lower().startswith("negotiate"):
        return None
    parts = v.split(" ", 1)
    return parts[1].strip() if len(parts) == 2 else None


async def probe_auth(
    host: str,
    port: int = 5985,
    username: str = "",
    password: str = "",
    domain: str = "",
    timeout: float = 6.0,
) -> ProbeResult:
    """WinRM NTLM 弱口令验证（单组凭据，调用方负责限速）。"""
    res = make_result("winrm", host, port, capability="detect_auth")
    tls = port == 5986
    if not username:
        res.error = "username required"
        return res

    try:
        type1 = base64.b64encode(ntlm.build_negotiate(domain)).decode()
        status, headers, _ = await _http_request(
            host, port, {"Authorization": f"Negotiate {type1}"}, timeout, tls
        )
    except Exception as e:  # noqa: BLE001
        res.error = f"negotiate: {type(e).__name__}: {e}"
        return res

    res.reachable = status > 0
    token = _extract_token(headers.get("www-authenticate", ""))
    if not token:
        res.error = f"no NTLM challenge (status={status})"
        res.evidence = {"status": status}
        return res

    try:
        raw2 = base64.b64decode(token)
        type2 = ntlm.find_type2(raw2) or raw2
        challenge = ntlm.parse_challenge(type2)
        type3 = base64.b64encode(
            ntlm.build_authenticate(
                username, password, domain,
                challenge["server_challenge"], challenge["target_info"],
            )
        ).decode()
        status2, headers2, _ = await _http_request(
            host, port, {"Authorization": f"Negotiate {type3}"}, timeout, tls
        )
    except Exception as e:  # noqa: BLE001
        res.error = f"authenticate: {type(e).__name__}: {e}"
        return res

    ok = status2 in (200, 201, 204)
    res.vulnerable = ok
    res.evidence = {
        "status": status2,
        "authenticated": ok,
        "auth_scheme": "Negotiate",
        "domain": domain,
        "server_header": (headers2.get("server") or "")[:100],
    }
    return res
