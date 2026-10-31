"""P5 API 真实本地靶场 lab：sx-lab-web 的登录/IDOR/权限/负向对照。

通过内核 `http_request` 工具发真实请求（会写 http_exchange 证据）。
"""
from __future__ import annotations

import json
import os

from app.bench.runner import BenchmarkCase, run_suite

BASE = os.getenv("SX_LAB_BASE", "http://sx-lab-web:8080")


async def _req(method, path, body=None, cookies=None):
    from app.agent.executor import execute_tool

    args = {"method": method, "url": BASE + path}
    if body is not None:
        args["body"] = json.dumps(body)
        args["bodyEncoding"] = "json"
    if cookies:
        args["cookies"] = cookies
    return await execute_tool("http_request", args, user_id=1, task_id="api-lab")


def _case(id_, desc, fn):
    async def _run(fn=fn):
        return {"value": await fn()}

    def _score(result):
        return 1.0 if result["value"].get("ok") else 0.0

    return BenchmarkCase(id_, desc, _run, _score)


async def run_api_real_lab():
    old = os.environ.get("ALLOW_INTERNAL_TARGETS")
    os.environ["ALLOW_INTERNAL_TARGETS"] = "1"

    async def health():
        out = await _req("GET", "/healthz")
        return {"ok": out.get("status") == 200}

    async def login():
        out = await _req("POST", "/login", {"username": "alice", "password": "alice123"})
        return {"ok": out.get("status") == 200 and "alice" in (out.get("body") or ""),
                "sid": _sid(out)}

    async def idor():
        login_out = await _req("POST", "/login", {"username": "alice", "password": "alice123"})
        out = await _req("GET", "/api/profile?user_id=2", cookies={"sid": _sid(login_out)})
        return {"ok": out.get("status") == 200 and "bob" in (out.get("body") or "")}

    async def admin_denied():
        login_out = await _req("POST", "/login", {"username": "alice", "password": "alice123"})
        out = await _req("GET", "/api/admin", cookies={"sid": _sid(login_out)})
        return {"ok": out.get("status") in (401, 403)}

    async def wrong_login():
        out = await _req("POST", "/login", {"username": "alice", "password": "bad"})
        return {"ok": out.get("status") == 401}

    cases = [
        _case("apir-01", "healthz", health),
        _case("apir-02", "alice 登录", login),
        _case("apir-03", "IDOR 读 bob", idor),
        _case("apir-04", "普通用户拒 admin", admin_denied),
        _case("apir-05", "错误口令", wrong_login),
    ]
    try:
        return await run_suite("P5-API-Real", cases, timeout_s=30)
    finally:
        if old is None:
            os.environ.pop("ALLOW_INTERNAL_TARGETS", None)
        else:
            os.environ["ALLOW_INTERNAL_TARGETS"] = old


def _sid(out):
    for cookie in out.get("set_cookies") or []:
        for part in str(cookie).split(";"):
            k, _, v = part.strip().partition("=")
            if k == "sid":
                return v
    return ""
