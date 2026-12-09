"""Blind login lab (Phase 7 · 5th dimension: blind test).

A login surface with **no** of the usual tells:

  * field names are `account` / `secret` (not username / password)
  * the path is `/auth/signin` (not /login)
  * the captcha is rendered **before** the account fields
  * the visible labels are neutral ("Member access") and the form is rendered by
    a small inline JS bundle, so an HTML-only probe has to read the JS text

The point: prove the login-wall detector does not depend on field names, paths
or DOM order.  `scripts/e2e/verify_blind.py` runs it three times and counts how
often the login surface (roles + fields) is identified.
"""
from __future__ import annotations

import argparse
import os

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse

FIELD_JS = """
const FIELDS = [
  {name: 'account', type: 'text', label: 'Member ID'},
  {name: 'secret', type: 'password', label: 'Passphrase'},
  {name: 'captcha', type: 'text', label: 'Code'}
];
"""

PAGE = """<!doctype html>
<html><head><title>Member access</title>
<style>body{font-family:sans-serif}.box{width:320px;margin:80px auto}</style>
</head>
<body><div class="box">
  <h1>Member access</h1>
  <form method="post" action="/auth/signin">
    <div class="row"><img id="cap" src="/captcha.png" alt="code"></div>
    <div class="row"><input id="f0" name="captcha" type="text" placeholder="Enter the code"></div>
    <div class="row"><input id="f1" name="account" type="text" placeholder="Member ID"></div>
    <div class="row"><input id="f2" name="secret" type="password" placeholder="Passphrase"></div>
    <button type="submit">Continue</button>
  </form>
</div>
<script>%s</script>
</body></html>
""" % FIELD_JS


def create_app() -> FastAPI:
    app = FastAPI(title="blind-login-lab", docs_url=None, redoc_url=None)
    state = {"signed_in": False}

    @app.get("/health")
    async def health() -> dict:
        return {"ok": True, "lab": "blind", "field_names": ["account", "secret"]}

    @app.get("/", response_class=HTMLResponse)
    async def root() -> HTMLResponse:
        return HTMLResponse(PAGE)

    @app.get("/auth/signin", response_class=HTMLResponse)
    async def signin_page() -> HTMLResponse:
        return HTMLResponse(PAGE)

    @app.get("/captcha.png")
    async def captcha_png():
        from PIL import Image
        import io as _io

        image = Image.new("RGB", (60, 24), (255, 255, 255))
        buffer = _io.BytesIO()
        image.save(buffer, format="PNG")
        from fastapi import Response

        return Response(buffer.getvalue(), media_type="image/png")

    @app.post("/auth/signin")
    async def signin(request: Request) -> JSONResponse:
        body = await request.json()
        if body.get("account") and body.get("secret") and body.get("captcha"):
            state["signed_in"] = True
            return JSONResponse({"ok": True, "next": "/v2/member/7/purchases"})
        return JSONResponse({"error": "invalid"}, status_code=401)

    @app.get("/v2/member/{member_id}/purchases")
    async def purchases(member_id: str) -> JSONResponse:
        if not state["signed_in"]:
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        return JSONResponse(
            {"member": member_id, "email": f"m{member_id}@example.com", "purchases": ["P-1", "P-2"]}
        )

    return app


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18204)
    args = parser.parse_args()
    import uvicorn

    uvicorn.run(create_app(), host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
