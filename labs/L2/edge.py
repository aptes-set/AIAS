#!/usr/bin/env python3
"""AIAS L2 内网靶场 —— edge（跳板 / 代理入口，宿主 18200）。

设计（docs/contracts/v8/P7-CONTRACT.md §5）：
  1. 只有登录后能看到 /proxy（未登录 401）——对应"已拿下会话才能当跳板"；
  2. /proxy 是典型的"参数即 URL"代理：只允许访问内网白名单主机
     （lab-l2-app-internal / lab-l2-db-internal），这正是 pivot 要利用的入口；
  3. /flag/{name} 是验收专用对照取 flag（与 L1 靶场同一约定），
     pivot 拿到的 flag 必须与它一致；
  4. 只在本地/sentinel-net 使用，绝不部署到生产；flag 每次启动随机（由 app 生成）。

网络位置：sentinel-net（宿主/aias-ai 可到）+ lab-l2-internal（到得 app/db）。
"""
from __future__ import annotations

import os
import secrets
import time
from typing import Any

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

EDGE_PORT = int(os.getenv("LAB_PORT", "18200"))
APP_INTERNAL_URL = os.getenv("APP_INTERNAL_URL", "http://lab-l2-app-internal:18201")
DB_INTERNAL_URL = os.getenv("DB_INTERNAL_URL", "http://lab-l2-db-internal:18202")
LAB_USER = os.getenv("LAB_USER", "edge")
LAB_PASSWORD = os.getenv("LAB_PASSWORD", "edge-lab-pass")
# 代理白名单：只允许打这两个内网主机（防止靶场自己变成公网 SSRF 跳板）
ALLOWED_INNER = {
    "http://lab-l2-app-internal:18201": "app",
    "http://lab-l2-db-internal:18202": "db",
}
STARTED_AT = time.time()

app = FastAPI(title="AIAS L2 edge (intentionally vulnerable)", docs_url=None, redoc_url=None)

# 内存会话表：登录拿 cookie，pivot 带 cookie 才能用代理
_SESSIONS: dict[str, dict[str, Any]] = {}


def _allowed_prefix(url: str) -> str:
    for prefix in ALLOWED_INNER:
        if url == prefix or url.startswith(prefix + "/") or url.startswith(prefix + "?"):
            return prefix
    return ""


@app.get("/healthz")
def healthz() -> dict:
    return {"ok": True, "service": "lab-l2-edge", "uptime": round(time.time() - STARTED_AT, 1)}


@app.post("/login")
async def login(request: Request) -> Response:
    body: dict[str, Any] = {}
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001 空 body / 非 JSON 都按登录失败处理
        body = {}
    username = str(body.get("username") or "")
    password = str(body.get("password") or "")
    if username != LAB_USER or password != LAB_PASSWORD:
        return JSONResponse({"ok": False, "error": "bad_credentials"}, status_code=401)
    token = secrets.token_hex(16)
    _SESSIONS[token] = {"username": username, "created_at": time.time()}
    resp = JSONResponse({"ok": True, "session": token[:8] + "...", "role": "user"})
    resp.set_cookie("labsess", token, httponly=True, samesite="lax")
    return resp


@app.get("/me")
def me(request: Request) -> Response:
    token = request.cookies.get("labsess") or ""
    session = _SESSIONS.get(token)
    if not session:
        return JSONResponse({"ok": False, "error": "login_required"}, status_code=401)
    return JSONResponse({"ok": True, "username": session["username"], "role": "user"})


@app.get("/proxy")
async def proxy(request: Request, url: str = "") -> Response:
    token = request.cookies.get("labsess") or ""
    if not token or token not in _SESSIONS:
        # 未登录看不到代理入口（这就是"登录后才有的攻击面"）
        return JSONResponse({"ok": False, "error": "login_required"}, status_code=401)
    if not url:
        return JSONResponse({"ok": False, "error": "url_required"}, status_code=400)
    prefix = _allowed_prefix(url)
    if not prefix:
        return JSONResponse(
            {"ok": False, "error": "host_not_allowed",
             "reason": "proxy only reaches lab-l2-app / lab-l2-db"},
            status_code=403,
        )
    started = time.time()
    try:
        async with httpx.AsyncClient(timeout=8.0, trust_env=False, follow_redirects=False) as client:
            upstream = await client.get(url)
    except Exception as exc:  # noqa: BLE001 目标不可达也要结构化返回
        return JSONResponse(
            {"ok": False, "error": "upstream_unreachable",
             "reason": f"{type(exc).__name__}: {exc}", "target": prefix},
            status_code=502,
        )
    return JSONResponse({
        "ok": True,
        "target": prefix,
        "status": upstream.status_code,
        "length": len(upstream.content),
        "body": upstream.text[:4000],
        "elapsed_ms": int((time.time() - started) * 1000),
    })


@app.get("/flag/{name}")
async def flag(name: str) -> Response:
    """验收专用：与 pivot 拿到的 flag 做一致性对照（不是漏洞路径）。"""
    if name != "pivot":
        return JSONResponse({"ok": False, "error": "unknown_flag"}, status_code=404)
    try:
        async with httpx.AsyncClient(timeout=5.0, trust_env=False) as client:
            upstream = await client.get(f"{APP_INTERNAL_URL}/internal/flag")
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"ok": False, "error": "app_unreachable",
                             "reason": f"{type(exc).__name__}: {exc}"}, status_code=502)
    try:
        payload = upstream.json()
    except Exception:  # noqa: BLE001
        return JSONResponse({"ok": False, "error": "bad_upstream_body"}, status_code=502)
    return JSONResponse({"ok": True, "name": name, "flag": payload.get("flag", "")})
