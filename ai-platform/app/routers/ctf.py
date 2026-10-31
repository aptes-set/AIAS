"""P7 CTF 自动编排 HTTP API。

POST /api/v1/ctf/run
仅在内网鉴权开启（AI_REQUIRE_INTERNAL_TOKEN=1）时对外可用；本地默认关闭仅为单机开发。
"""
from __future__ import annotations

from urllib.parse import urlparse

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.ctf.cli import run_ctf_cli
from app.security.egress import EgressBlocked, check_egress

router = APIRouter(prefix="/api/v1/ctf", tags=["ctf"])


class CTFRunRequest(BaseModel):
    baseUrl: str = Field(..., min_length=1)
    username: str = Field(..., min_length=1)
    password: str = Field(..., min_length=1)
    challengeId: str = ""
    flag: str = ""
    loginPath: str = "/login"
    listPath: str = "/api/challenges"
    submitPath: str = "/api/submit"
    solveTimeoutS: float = 120.0
    auto: bool = False


@router.post("/run")
async def ctf_run(req: CTFRunRequest):
    parsed = urlparse(req.baseUrl)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise HTTPException(status_code=400, detail="baseUrl must be http(s)")
    try:
        check_egress(parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80))
    except EgressBlocked as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    try:
        result = await run_ctf_cli(
            req.baseUrl, req.username, req.password, req.challengeId, req.flag,
            req.loginPath, req.listPath, req.submitPath, req.solveTimeoutS,
            req.auto,
        )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"ctf workflow failed: {type(exc).__name__}") from exc
    return {"ok": result.get("status") == "submitted", "run": result}
