"""协议探测分发（CP-3）：按协议名并发探测，统一返回。"""
from __future__ import annotations

import asyncio
from typing import Any, Iterable, Optional

from . import k8s, ldap, memcached, mssql, portscan, rdp, smb, snmp, winrm
from .base import ProbeResult

DEFAULT_PORTS = {
    "memcached": 11211,
    "snmp": 161,
    "rdp": 3389,
    "mssql": 1433,
    "ldap": 389,
    "smb": 445,
    "portscan": 0,
    "winrm": 5985,
    "k8s": 6443,
}

# protocol -> (probe_fn, default_port)
_PROBES = {
    "memcached": memcached.probe,
    "snmp": snmp.probe,
    "rdp": rdp.probe,
    "mssql": mssql.probe,
    "ldap": ldap.probe,
    "smb": smb.probe,
    "portscan": portscan.probe,
    "winrm": winrm.probe,
    "k8s": k8s.probe,
}

SUPPORTED = tuple(_PROBES)


async def probe_one(protocol: str, host: str, port: Optional[int] = None,
                    timeout: float = 4.0, auth: Optional[dict] = None) -> ProbeResult:
    fn = _PROBES.get(protocol)
    if fn is None:
        return ProbeResult(
            protocol=protocol, host=host, port=port or 0,
            error=f"NOT_IMPLEMENTED: {protocol}",
            capability="not_implemented",
        )
    if auth and protocol == "winrm" and auth.get("username"):
        return await winrm.probe_auth(
            host, port or DEFAULT_PORTS["winrm"],
            username=str(auth.get("username") or ""),
            password=str(auth.get("password") or ""),
            domain=str(auth.get("domain") or ""),
            timeout=max(timeout, 5.0),
        )
    if auth and protocol == "smb" and auth.get("username"):
        return await smb.authenticate(
            host, port or DEFAULT_PORTS["smb"],
            username=str(auth.get("username") or ""),
            password=str(auth.get("password") or ""),
            domain=str(auth.get("domain") or ""),
            timeout=max(timeout, 6.0),
        )
    if auth and protocol == "mssql" and auth.get("username"):
        return await mssql.authenticate(
            host, port or DEFAULT_PORTS["mssql"],
            username=str(auth.get("username") or ""),
            password=str(auth.get("password") or ""),
            domain=str(auth.get("domain") or ""),
            timeout=max(timeout, 6.0),
        )
    if protocol == "portscan":
        ports = port if isinstance(port, (list, tuple)) else None
        return await fn(host, ports, timeout)
    return await fn(host, port or DEFAULT_PORTS[protocol], timeout)


async def probe_all(
    host: str,
    protocols: Optional[Iterable[str]] = None,
    *,
    timeout: float = 4.0,
    port_overrides: Optional[dict[str, int]] = None,
    auth: Optional[dict] = None,
) -> list[dict[str, Any]]:
    names = list(protocols or SUPPORTED)
    overrides = port_overrides or {}
    tasks = [
        probe_one(p, host, overrides.get(p), timeout, auth)
        for p in names
    ]
    results = await asyncio.gather(*tasks, return_exceptions=True)
    out: list[dict[str, Any]] = []
    for name, item in zip(names, results):
        if isinstance(item, Exception):
            out.append(ProbeResult(protocol=name, host=host,
                                   port=overrides.get(name, DEFAULT_PORTS.get(name, 0)),
                                   error=f"{type(item).__name__}: {item}").to_dict())
        else:
            out.append(item.to_dict())
    return out
