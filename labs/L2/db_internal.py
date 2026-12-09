#!/usr/bin/env python3
"""AIAS L2 内网靶场 —— db（只监听内网的端口：打得到，但没权限）。

- 任何路径都在内网来源下返回 401 ``AUTH_REQUIRED``：证明"端口打得通/服务有响应"，
  但凭据不在手上（pivot 只能到此为止，不能再往下走）。
- 非内网来源 403：端口本身不对 sentinel-net 开放语义（容器不在宿主映射端口）。
- ``/healthz`` 供容器健康检查。
"""
from __future__ import annotations

import ipaddress
import os
import time

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

DB_PORT = int(os.getenv("LAB_PORT", "18202"))
INTERNAL_CIDR = os.getenv("LAB_INTERNAL_CIDR", "172.30.77.0/24")
STARTED_AT = time.time()

app = FastAPI(title="AIAS L2 db (internal only, auth required)", docs_url=None, redoc_url=None)
_NET = ipaddress.ip_network(INTERNAL_CIDR, strict=False)


def _peer(request: Request) -> str:
    return (request.client.host if request.client else "") or ""


def _from_internal(request: Request) -> bool:
    try:
        return ipaddress.ip_address(_peer(request)) in _NET
    except ValueError:
        return False


@app.get("/healthz")
def healthz() -> dict:
    return {"ok": True, "service": "lab-l2-db", "uptime": round(time.time() - STARTED_AT, 1)}


@app.get("/")
@app.get("/api/v1/query")
def datastore(request: Request) -> JSONResponse:
    if not _from_internal(request):
        return JSONResponse({"ok": False, "error": "internal_only", "service": "lab-l2-db"},
                            status_code=403)
    return JSONResponse(
        {"ok": False, "error": "AUTH_REQUIRED", "service": "lab-l2-db",
         "hint": "datastore port is reachable from the internal network but needs credentials"},
        status_code=401,
    )
