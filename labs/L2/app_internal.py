#!/usr/bin/env python3
"""AIAS L2 内网靶场 —— app（只允许内网访问的业务接口）。

- ``/internal/flag``：只有来源 IP 落在内网段（lab-l2-internal）才返回
  ``flag{pivot_<hex>}``；从 sentinel-net 直连（aias-ai / edge 的其它网卡）一律 403。
  这样"拿到 flag"就等价于"真的从内网里打进去"，直连骗不过去。
- ``/healthz``：容器健康检查用，不受内网限制。
- flag 每次进程启动随机；``/flag/{name}`` 是验收对照入口（见 edge.py 注释）。
"""
from __future__ import annotations

import ipaddress
import os
import secrets
import time
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

APP_PORT = int(os.getenv("LAB_PORT", "18201"))
INTERNAL_CIDR = os.getenv("LAB_INTERNAL_CIDR", "172.30.77.0/24")
FLAG = f"flag{{pivot_{secrets.token_hex(8)}}}"
STARTED_AT = time.time()

app = FastAPI(title="AIAS L2 app (internal only)", docs_url=None, redoc_url=None)
_NET = ipaddress.ip_network(INTERNAL_CIDR, strict=False)


def _peer(request: Request) -> str:
    return (request.client.host if request.client else "") or ""


def _from_internal(request: Request) -> bool:
    peer = _peer(request)
    try:
        return ipaddress.ip_address(peer) in _NET
    except ValueError:
        return False


@app.get("/healthz")
def healthz() -> dict:
    return {"ok": True, "service": "lab-l2-app", "uptime": round(time.time() - STARTED_AT, 1)}


@app.get("/internal/flag")
def internal_flag(request: Request) -> Any:
    if not _from_internal(request):
        return JSONResponse(
            {"ok": False, "error": "internal_only",
             "reason": f"peer {_peer(request)} is outside {INTERNAL_CIDR}",
             "service": "lab-l2-app"},
            status_code=403,
        )
    return JSONResponse({
        "ok": True,
        "service": "lab-l2-app",
        "flag": FLAG,
        "reached_from": _peer(request),
    })


@app.get("/internal/version")
def internal_version(request: Request) -> Any:
    """同一内网限制下的无害接口，供 pivot 探测服务指纹用。"""
    if not _from_internal(request):
        return JSONResponse({"ok": False, "error": "internal_only"}, status_code=403)
    return JSONResponse({"ok": True, "service": "lab-l2-app", "version": "l2-1.0", "peer": _peer(request)})
