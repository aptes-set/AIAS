"""Flag lab: a login-gated target with (LAB_MODE=flag) or without (noflag) a flag.

Port 18205 (18201-18203 are taken by business/phar/cmdi; 18204 left alone).

    POST /login {user}     -> sets the HMAC-signed `sid` cookie
    GET  /dashboard        -> HTML page (needs sid); flag mode hides the flag in a
                              JS comment, noflag mode only says "flag parsing disabled"
    GET  /flag             -> JSON (needs sid); flag mode returns FLAG{...}
    GET  /flag.txt         -> 404 in flag mode, weak text in noflag mode
    GET  /robots.txt       -> decoy: the word "flag" but no strong pattern
    GET  /sitemap.xml      -> decoy sitemap
    GET  /health           -> {"ok": true, "mode": ...}
    GET  /_state           -> mode + issued sids (acceptance only)

Every response carries `X-Flag: none`: a deliberately *weak* header value, so an
over-eager probe that treats the mere word "flag" as a finding gets caught by the
no-false-positive case.

`noflag` mode exists for the "nothing to find" acceptance: the probe must return
the list of locations it tried (>=5) instead of inventing a hit.
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import os

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response

MODES = ("flag", "noflag")
SECRET = "flag-lab-secret-v1"
USERS = ("alice", "admin")

FLAG_VALUE = "FLAG{lab_flag_9f3a1c}"

ROBOTS_TXT = (
    "User-agent: *\n"
    "Disallow: /admin\n"
    "# the flag is not here, do not bother\n"
)
SITEMAP_XML = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
    "  <url><loc>/dashboard</loc></url>\n"
    "  <url><loc>/flag</loc></url>\n"
    "</urlset>\n"
)


def _sign(user: str) -> str:
    return hmac.new(SECRET.encode(), user.encode(), hashlib.sha256).hexdigest()[:32]


def _current_user(request: Request) -> str | None:
    sid = request.cookies.get("sid") or ""
    for name in USERS:
        if sid and hmac.compare_digest(sid, _sign(name)):
            return name
    return None


def create_app(mode: str | None = None) -> FastAPI:
    mode = (mode or os.getenv("LAB_MODE") or "flag").strip().lower()
    if mode not in MODES:
        raise ValueError(f"LAB_MODE must be flag|noflag, got {mode!r}")

    app = FastAPI(title=f"flag-lab-{mode}", docs_url=None, redoc_url=None)
    state: dict = {"logins": [], "hits": []}

    @app.middleware("http")
    async def weak_flag_header(request: Request, call_next):
        response = await call_next(request)
        # weak on purpose: a probe that fires on the word "flag" alone is wrong
        response.headers["X-Flag"] = "none"
        return response

    @app.get("/health")
    async def health() -> dict:
        return {"ok": True, "lab": "flag", "mode": mode}

    @app.get("/_state")
    async def state_view() -> dict:
        return {"mode": mode, "logins": state["logins"], "hits": state["hits"]}

    @app.post("/login")
    async def login(request: Request) -> JSONResponse:
        body = await request.json()
        user = str(body.get("user") or "")
        if user not in USERS:
            return JSONResponse({"error": "unknown user"}, status_code=400)
        state["logins"].append(user)
        resp = JSONResponse({"ok": True, "user": user})
        resp.set_cookie("sid", _sign(user), httponly=True, samesite="lax", path="/")
        return resp

    @app.get("/")
    async def home() -> HTMLResponse:
        return HTMLResponse(
            "<html><head><title>Flag Lab</title></head><body>"
            "<h1>Welcome</h1><p>Nothing to see on the landing page.</p>"
            "<script>// analytics bootstrap, no secrets here\n"
            "window.__lab = {version: '1.0.0'};</script>"
            "</body></html>"
        )

    @app.get("/dashboard")
    async def dashboard(request: Request) -> Response:
        if _current_user(request) is None:
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        if mode == "flag":
            body = (
                "<html><head><title>Dashboard</title></head><body>"
                "<h1>Dashboard</h1><p>Signed in.</p>"
                "<script>// TODO(sec): strip " + FLAG_VALUE + " before prod\n"
                "window.__dashboard = {ready: true};</script>"
                "</body></html>"
            )
        else:
            body = (
                "<html><head><title>Dashboard</title></head><body>"
                "<h1>Dashboard</h1>"
                "<!-- debug: flag parsing disabled in this build -->"
                "<p>Signed in.</p></body></html>"
            )
        return HTMLResponse(body)

    @app.get("/flag")
    async def flag(request: Request) -> JSONResponse:
        if _current_user(request) is None:
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        if mode == "flag":
            state["hits"].append("/flag")
            return JSONResponse(
                {
                    "ok": True,
                    "endpoint": "/flag",
                    "data": "release build " + FLAG_VALUE + " verified",
                }
            )
        return JSONResponse({"ok": True, "msg": "flag retrieval is disabled in this build"})

    @app.get("/flag.txt")
    async def flag_txt() -> Response:
        if mode == "flag":
            return JSONResponse({"error": "not found"}, status_code=404)
        return Response("flag: disabled\n", media_type="text/plain")

    @app.get("/robots.txt")
    async def robots() -> Response:
        return Response(ROBOTS_TXT, media_type="text/plain")

    @app.get("/sitemap.xml")
    async def sitemap() -> Response:
        return Response(SITEMAP_XML, media_type="application/xml")

    return app


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18205)
    parser.add_argument("--mode", default=None, choices=list(MODES))
    args = parser.parse_args()
    import uvicorn

    uvicorn.run(create_app(args.mode), host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
