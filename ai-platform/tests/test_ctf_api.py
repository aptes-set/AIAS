"""P7 CTF HTTP API 测试：本地真实平台 + egress 校验。"""
from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.bench.p5_ctf_real import FLAG, _Server
from app.routers.ctf import CTFRunRequest, ctf_run


@pytest.mark.asyncio
async def test_ctf_api_runs_local_platform(monkeypatch):
    monkeypatch.setenv("ALLOW_INTERNAL_TARGETS", "1")
    with _Server() as srv:
        out = await ctf_run(CTFRunRequest(
            baseUrl=srv.base, username="alice", password="pw",
            challengeId="1", flag=FLAG,
        ))
    assert out["ok"] is True
    assert out["run"]["status"] == "submitted"


@pytest.mark.asyncio
async def test_ctf_api_rejects_non_http():
    with pytest.raises(HTTPException) as exc:
        await ctf_run(CTFRunRequest(baseUrl="file:///etc/passwd", username="a", password="b"))
    assert exc.value.status_code == 400
