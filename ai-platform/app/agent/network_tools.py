"""P5 网络域包工具：DNS、TLS 证书、端口探测。

只读、有超时；端口/TLS 探测先过 egress 检查。测试用注入/纯函数，不依赖外网。
"""
from __future__ import annotations

import asyncio
import socket
import ssl
from datetime import datetime, timezone

from app.security.egress import EgressBlocked, check_egress

MAX_PORTS = 200
TIMEOUT = 3.0


def analyze_cert(cert: dict, *, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    out = {"subject": cert.get("subject"), "issuer": cert.get("issuer"),
           "not_before": cert.get("notBefore"), "not_after": cert.get("notAfter"),
           "sans": [v for _, v in (cert.get("subjectAltName") or [])][:50]}
    try:
        expiry = datetime.strptime(cert.get("notAfter", ""), "%b %d %H:%M:%S %Y %Z")
        expiry = expiry.replace(tzinfo=timezone.utc)
        out["days_left"] = (expiry - now).days
        out["expired"] = out["days_left"] < 0
        out["expiring_soon"] = 0 <= out["days_left"] <= 30
    except (ValueError, TypeError):
        out["days_left"] = None
    return out


async def dns_lookup(args: dict) -> dict:
    host = str(args.get("host") or "").strip()
    if not host:
        return {"error": "host required"}
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror as exc:
        return {"host": host, "error": f"dns: {exc}"}
    addrs = sorted({info[4][0] for info in infos})
    return {"host": host, "addresses": addrs,
            "ipv4": [a for a in addrs if ":" not in a],
            "ipv6": [a for a in addrs if ":" in a]}


async def tls_cert_info(args: dict) -> dict:
    host = str(args.get("host") or "").strip()
    port = int(args.get("port") or 443)
    if not host:
        return {"error": "host required"}
    try:
        check_egress(host, port)
    except EgressBlocked as exc:
        return {"error": str(exc)}
    try:
        ctx = ssl.create_default_context()
        with socket.create_connection((host, port), timeout=TIMEOUT) as sock:
            with ctx.wrap_socket(sock, server_hostname=host) as tls:
                cert = tls.getpeercert()
                version = tls.version()
    except (OSError, ssl.SSLError) as exc:
        return {"host": host, "port": port, "error": f"tls: {exc}"}
    out = analyze_cert(cert or {})
    out.update({"host": host, "port": port, "tls_version": version})
    return out


async def _probe_port(host: str, port: int, timeout: float) -> bool:
    try:
        check_egress(host, port)
    except EgressBlocked:
        return False
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(host, port), timeout=timeout)
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:  # noqa: BLE001
            pass
        return True
    except (OSError, asyncio.TimeoutError):
        return False


async def port_scan(args: dict) -> dict:
    host = str(args.get("host") or "").strip()
    ports_raw = args.get("ports") or [21, 22, 25, 80, 443, 445, 3306, 3389, 6379, 8080]
    if isinstance(ports_raw, str):
        ports = [int(p) for p in ports_raw.replace("-", ",").split(",") if p.strip().isdigit()]
    else:
        ports = [int(p) for p in ports_raw][:MAX_PORTS]
    if not host or not ports:
        return {"error": "host and ports required"}
    timeout = min(max(float(args.get("timeout") or TIMEOUT), 0.2), 10.0)
    open_ports = []
    for port in ports[:MAX_PORTS]:
        if await _probe_port(host, port, timeout):
            open_ports.append(port)
    return {"host": host, "open": open_ports, "checked": min(len(ports), MAX_PORTS)}


NETWORK_TOOL_SCHEMAS = [
    {"type": "function", "function": {
        "name": "dns_lookup", "description": "Resolve A/AAAA addresses for a host.",
        "parameters": {"type": "object", "properties": {"host": {"type": "string"}},
                       "required": ["host"]}}},
    {"type": "function", "function": {
        "name": "tls_cert_info", "description": "Fetch TLS certificate subject/issuer/SAN/expiry.",
        "parameters": {"type": "object", "properties": {
            "host": {"type": "string"}, "port": {"type": "integer"}}, "required": ["host"]}}},
    {"type": "function", "function": {
        "name": "port_scan", "description": "TCP connect scan a small port list (max 200).",
        "parameters": {"type": "object", "properties": {
            "host": {"type": "string"},
            "ports": {"type": "array", "items": {"type": "integer"}},
            "timeout": {"type": "number"}}, "required": ["host"]}}},
]

NETWORK_HANDLERS = {
    "dns_lookup": dns_lookup,
    "tls_cert_info": tls_cert_info,
    "port_scan": port_scan,
}
