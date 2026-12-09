"""IDOR lab: one codebase, two modes (safe / vuln), two ports.

Run standalone:
    LAB_MODE=safe python labs/idor/app.py --port 18181
    LAB_MODE=vuln python labs/idor/app.py --port 18182

Mode semantics
    safe  every object-level and function-level access is authorized
    vuln  object-level check is missing (horizontal) and the admin endpoint
          only checks "is logged in" (vertical)

Session isolation
    The `sid` cookie is an HMAC over the username keyed by a *per-mode* secret,
    so a cookie minted by one instance is rejected (401) by the other.  That is
    the "two ports must not share sids" acceptance case.

Determinism
    Randomized tokens come from `secrets`, but nothing in the tests depends on
    their value; users, emails and order ids are fixed constants.

Acceptance switches (per app instance, so the safe instance is never disturbed)
    POST /_config {"force_500": true}   every /api/* answers 500
    POST /_config {"partial": true}     only alice->bob leaks (one direction)
    GET  /_state                        current switches
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import os
import secrets

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

MODE_SECRETS = {"safe": "idor-safe-secret-v1", "vuln": "idor-vuln-secret-v1"}

USERS: dict[str, dict] = {
    "alice": {
        "id": "alice",
        "email": "alice@example.com",
        "role": "user",
        "orders": ["A-1001", "A-1002"],
    },
    "bob": {
        "id": "bob",
        "email": "bob@example.com",
        "role": "user",
        "orders": ["B-2001", "B-2002"],
    },
    "admin": {
        "id": "admin",
        "email": "admin@example.com",
        "role": "admin",
        "orders": ["ADM-9001"],
    },
}

_STATE_DEFAULTS: dict[str, bool] = {"force_500": False, "partial": False}


def _sign(mode: str, user: str) -> str:
    return hmac.new(
        MODE_SECRETS[mode].encode(), user.encode(), hashlib.sha256
    ).hexdigest()[:32]


def _current_user(request: Request, mode: str) -> str | None:
    sid = request.cookies.get("sid") or ""
    for name in USERS:
        if sid and hmac.compare_digest(sid, _sign(mode, name)):
            return name
    return None


def create_app(mode: str | None = None) -> FastAPI:
    mode = (mode or os.getenv("LAB_MODE") or "safe").strip().lower()
    if mode not in MODE_SECRETS:
        raise ValueError(f"LAB_MODE must be safe|vuln, got {mode!r}")

    app = FastAPI(title=f"idor-lab-{mode}", docs_url=None, redoc_url=None)
    state: dict[str, bool] = dict(_STATE_DEFAULTS)

    @app.get("/health")
    async def health() -> dict:
        return {"ok": True, "mode": mode, "users": list(USERS)}

    @app.get("/_state")
    async def state_view() -> dict:
        return {"mode": mode, **state}

    @app.post("/_config")
    async def config(request: Request) -> dict:
        body = await request.json()
        if "force_500" in body:
            state["force_500"] = bool(body["force_500"])
        if "partial" in body:
            state["partial"] = bool(body["partial"])
        return {"ok": True, **state}

    @app.middleware("http")
    async def fault_injection(request: Request, call_next):
        if state["force_500"] and request.url.path.startswith("/api/"):
            return JSONResponse({"error": "lab_injected_500"}, status_code=500)
        return await call_next(request)

    @app.post("/login")
    async def login(request: Request) -> JSONResponse:
        body = await request.json()
        user = str(body.get("user") or "")
        if user not in USERS:
            return JSONResponse({"error": "unknown user"}, status_code=400)
        resp = JSONResponse({"ok": True, "user": user, "role": USERS[user]["role"]})
        resp.set_cookie(
            "sid", _sign(mode, user), httponly=True, samesite="lax", path="/"
        )
        return resp

    @app.get("/api/me")
    async def me(request: Request) -> JSONResponse:
        user = _current_user(request, mode)
        if user is None:
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        record = USERS[user]
        return JSONResponse(
            {
                "user": record["id"],
                "email": record["email"],
                "role": record["role"],
                "orders": record["orders"],
            }
        )

    @app.get("/api/users/{user_id}/orders")
    async def user_orders(user_id: str, request: Request) -> JSONResponse:
        current = _current_user(request, mode)
        if current is None:
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        if user_id not in USERS:
            return JSONResponse({"error": "not found"}, status_code=404)
        owner = current == user_id or USERS[current]["role"] == "admin"
        if not owner:
            if mode == "safe":
                return JSONResponse(
                    {"error": "forbidden", "reason": "object_owner_check"},
                    status_code=403,
                )
            # "partial" models a half-broken check: only alice->bob leaks.
            if state["partial"] and not (current == "alice" and user_id == "bob"):
                return JSONResponse(
                    {"error": "forbidden", "reason": "partial_check"}, status_code=403
                )
        target = USERS[user_id]
        return JSONResponse(
            {
                "user": target["id"],
                "email": target["email"],
                "owner": target["id"],
                "orders": target["orders"],
            }
        )

    @app.get("/api/admin/users")
    async def admin_users(request: Request) -> JSONResponse:
        current = _current_user(request, mode)
        if current is None:
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        if mode == "safe" and USERS[current]["role"] != "admin":
            return JSONResponse(
                {"error": "forbidden", "reason": "role_check"}, status_code=403
            )
        return JSONResponse(
            {
                "users": [
                    {"id": r["id"], "email": r["email"], "role": r["role"]}
                    for r in USERS.values()
                ]
            }
        )

    return app


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18181)
    parser.add_argument("--mode", default=None, choices=["safe", "vuln"])
    args = parser.parse_args()
    import uvicorn

    uvicorn.run(create_app(args.mode), host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
