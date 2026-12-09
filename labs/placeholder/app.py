"""Placeholder lab: a three-step flow whose state only flows forward.

    GET  /step1                     -> {"token": <random>, "next": "/step2"}
    GET  /step2?token=<T>           -> {"session": <S>, "next": "/step3"}   (403 without/with wrong token)
    POST /step3 {session, code}     -> {"ok": true, "flag": ...}            (403 without/with wrong session)

The point of the lab is that step 2 and step 3 are *impossible* to call with
hand-written arguments: the caller has to carry `token` and `session` forward.
That is exactly what the cross-step placeholder resolver has to automate.
"""
from __future__ import annotations

import argparse
import secrets

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

FLAG = "FLAG{placeholder_chain_0k}"
EXPECTED_CODE = "1234"


def create_app() -> FastAPI:
    app = FastAPI(title="placeholder-lab", docs_url=None, redoc_url=None)
    state: dict[str, dict] = {"tokens": {}, "sessions": {}}

    @app.get("/health")
    async def health() -> dict:
        return {"ok": True, "lab": "placeholder", "steps": 3}

    @app.get("/step1")
    async def step1() -> dict:
        token = secrets.token_hex(8)
        state["tokens"][token] = {"used": False}
        return {"token": token, "next": "/step2"}

    @app.get("/step2")
    async def step2(request: Request) -> JSONResponse:
        token = request.query_params.get("token") or ""
        if not token or token not in state["tokens"]:
            return JSONResponse(
                {"error": "token required", "detail": "pass ?token=<from /step1>"},
                status_code=403,
            )
        if state["tokens"][token]["used"]:
            return JSONResponse(
                {"error": "token required", "detail": "token already used"}, status_code=403
            )
        state["tokens"][token]["used"] = True
        session = secrets.token_hex(8)
        state["sessions"][session] = {"token": token}
        return JSONResponse({"session": session, "next": "/step3"})

    @app.post("/step3")
    async def step3(request: Request) -> JSONResponse:
        body = await request.json()
        session = str(body.get("session") or "")
        code = str(body.get("code") or "")
        if not session or session not in state["sessions"]:
            return JSONResponse(
                {"error": "session required", "detail": "pass session from /step2"},
                status_code=403,
            )
        if code != EXPECTED_CODE:
            return JSONResponse({"error": "bad code"}, status_code=403)
        return JSONResponse({"ok": True, "flag": FLAG})

    return app


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18191)
    args = parser.parse_args()
    import uvicorn

    uvicorn.run(create_app(), host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
