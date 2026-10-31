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

@pytest.mark.asyncio
async def test_ctf_workflow_solve_timeout(monkeypatch):
    import asyncio

    from app.agent.executor import execute_tool
    from app.ctf.workflow import CTFWorkflow

    monkeypatch.setenv("ALLOW_INTERNAL_TARGETS", "1")

    async def slow(_challenge, _attachments):
        await asyncio.sleep(5)
        return "flag{too-late}"

    with _Server() as srv:
        run = await CTFWorkflow(execute_tool, solve_fn=slow, user_id=1,
                                task_id="ctf-timeout", solve_timeout_s=0.01).run(
            base_url=srv.base, username="alice", password="pw",
            challenge_id="1", login_path="/login", list_path="/api/challenges",
        )
    assert run.status == "solve_timeout"
