"""Rate-limit lab.

    GET  /api/limited              same IP: >5 hits / 60s -> 429 + Retry-After
                                   after 10 consecutive rejections the response
                                   escalates to {"captcha_required": true, ...}
    GET  /api/captcha?captcha_id=  -> PNG
    POST /api/submit               {captcha_id, code} -> validates the captcha

Captcha determinism (lab only): the 4-digit code is `sha256(captcha_id)` mapped
to 0000-9999, so a test can compute it without OCR.  Real sites must use an
unpredictable code and a human/OCR solver; this shortcut is why the lab must
never be deployed outside the fixture network.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import os
import threading
import time

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

WINDOW_SECONDS = 60.0
SOFT_LIMIT = 5           # 6th hit inside the window is rejected
# "连续 10 次失败后升级为验证码" is read as "the 10th request escalates": the
# acceptance case in the phase spec says 6 hits -> 429 and 4 more -> captcha,
# i.e. the 10th request must already carry captcha_required.  Rejections start
# at the 6th request, so the escalation threshold is 4 rejections.
CAPTCHA_AFTER = 4


def captcha_code_for(captcha_id: str) -> str:
    digest = hashlib.sha256(("captcha:" + captcha_id).encode()).hexdigest()
    return f"{int(digest[:8], 16) % 10000:04d}"


def _render_png(code: str) -> bytes:
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (96, 40), (250, 250, 250))
    draw = ImageDraw.Draw(image)
    for index, char in enumerate(code):
        draw.text((10 + index * 20, 12), char, fill=(20, 20, 20))
    draw.line((4, 30, 90, 8), fill=(120, 120, 120))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def create_app() -> FastAPI:
    app = FastAPI(title="ratelimit-lab", docs_url=None, redoc_url=None)
    lock = threading.Lock()
    # ip -> {"hits": [ts...], "rejections": int, "captchas": {id: code}, "solved_at": ts|None}
    buckets: dict[str, dict] = {}

    def bucket(ip: str) -> dict:
        item = buckets.setdefault(
            ip, {"hits": [], "rejections": 0, "captchas": {}, "solved_at": None}
        )
        return item

    @app.get("/health")
    async def health() -> dict:
        return {"ok": True, "lab": "ratelimit", "soft_limit": SOFT_LIMIT}

    @app.get("/api/limited")
    async def limited(request: Request) -> JSONResponse:
        ip = request.client.host if request.client else "unknown"
        now = time.time()
        with lock:
            item = bucket(ip)
            item["hits"] = [ts for ts in item["hits"] if now - ts < WINDOW_SECONDS]
            if item["solved_at"] and now - item["solved_at"] < WINDOW_SECONDS:
                item["hits"] = []
                item["rejections"] = 0
                return JSONResponse({"ok": True, "note": "captcha cleared"})
            item["hits"].append(now)
            if len(item["hits"]) <= SOFT_LIMIT:
                return JSONResponse({"ok": True, "hit": len(item["hits"])})
            item["rejections"] += 1
            retry_after = int(WINDOW_SECONDS - (now - item["hits"][0])) + 1
            if item["rejections"] > CAPTCHA_AFTER:
                captcha_id = hashlib.sha256(
                    f"{ip}:{now}".encode()
                ).hexdigest()[:16]
                item["captchas"][captcha_id] = captcha_code_for(captcha_id)
                return JSONResponse(
                    {
                        "captcha_required": True,
                        "captcha_id": captcha_id,
                        "rejections": item["rejections"],
                    },
                    status_code=429,
                    headers={"Retry-After": str(retry_after)},
                )
            return JSONResponse(
                {"error": "rate limited", "rejections": item["rejections"]},
                status_code=429,
                headers={"Retry-After": str(retry_after)},
            )

    @app.get("/api/captcha")
    async def captcha(captcha_id: str = "") -> Response:
        if not captcha_id:
            return JSONResponse({"error": "captcha_id required"}, status_code=400)
        with lock:
            known = any(captcha_id in item["captchas"] for item in buckets.values())
            if not known:
                buckets.setdefault("_issued", {}).setdefault("captchas", {})[
                    captcha_id
                ] = captcha_code_for(captcha_id)
        headers = {}
        if os.getenv("LAB_DEBUG") == "1":
            headers["X-Lab-Captcha"] = captcha_code_for(captcha_id)
        return Response(
            _render_png(captcha_code_for(captcha_id)),
            media_type="image/png",
            headers=headers,
        )

    @app.post("/api/submit")
    async def submit(request: Request) -> JSONResponse:
        body = await request.json()
        captcha_id = str(body.get("captcha_id") or "")
        code = str(body.get("code") or "")
        ip = request.client.host if request.client else "unknown"
        with lock:
            item = bucket(ip)
            expected = item["captchas"].get(captcha_id)
            if captcha_id and expected is None:
                expected = captcha_code_for(captcha_id)
            if expected is None:
                return JSONResponse({"error": "unknown captcha"}, status_code=400)
            if code != expected:
                return JSONResponse(
                    {"error": "wrong captcha"},
                    status_code=429,
                    headers={"Retry-After": "60"},
                )
            item["solved_at"] = time.time()
            item["captchas"].pop(captcha_id, None)
            item["hits"] = []
            item["rejections"] = 0
            return JSONResponse({"ok": True, "note": "captcha accepted"})

    return app


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18192)
    args = parser.parse_args()
    import uvicorn

    uvicorn.run(create_app(), host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
