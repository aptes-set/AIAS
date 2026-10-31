"""P7：CTF 自动编排（登录→选题→附件→解题→提交）。"""
from __future__ import annotations

import pytest

from app.ctf.workflow import CTFWorkflow


class _FakeTools:
    def __init__(self, *, login=True, challenges=None, submit=True):
        self.login = login
        self.challenges = challenges if challenges is not None else [
            {"id": "1", "title": "web", "files": ["/files/a.zip"]},
            {"id": "2", "title": "pwn", "files": []},
        ]
        self.submit = submit
        self.calls = []

    async def __call__(self, name, args, **kwargs):
        self.calls.append((name, args))
        if name == "ctf_login":
            return {"ok": self.login, "status": 200 if self.login else 401}
        if name == "ctf_list_challenges":
            return {"ok": True, "status": 200, "json": {"items": self.challenges}}
        if name == "ctf_download_attachment":
            return {"ok": True, "path": "/tmp/a.zip", "size": 8}
        if name == "ctf_submit_flag":
            return {"ok": self.submit, "status": 200 if self.submit else 400,
                    "body": "correct" if self.submit else "wrong"}
        return {"error": "unexpected"}


@pytest.mark.asyncio
async def test_workflow_happy_path():
    tool = _FakeTools()
    seen = {}

    async def solve(challenge, attachments):
        seen["challenge"] = challenge
        seen["attachments"] = attachments
        return "flag{demo}"

    run = await CTFWorkflow(tool, solve_fn=solve, user_id=7, task_id="t1").run(
        base_url="http://ctf.test", username="alice", password="pw", challenge_id="1")
    assert run.status == "submitted"
    assert run.flag == "flag{demo}"
    assert seen["challenge"]["id"] == "1"
    assert seen["attachments"][0]["path"] == "/tmp/a.zip"
    submit = [c for c in tool.calls if c[0] == "ctf_submit_flag"][0]
    assert submit[1]["challengeId"] == "1"
    assert submit[1]["flag"] == "flag{demo}"
    assert [s["step"] for s in run.steps] == ["login", "list", "attachment", "solve", "submit"]


@pytest.mark.asyncio
async def test_workflow_login_failure_stops():
    run = await CTFWorkflow(_FakeTools(login=False)).run(
        base_url="http://ctf.test", username="a", password="b")
    assert run.status == "login_failed"
    assert not any(s["step"] == "submit" for s in run.steps)


@pytest.mark.asyncio
async def test_workflow_no_challenge_and_no_flag():
    no_chal = await CTFWorkflow(_FakeTools(challenges=[])).run(
        base_url="http://ctf.test", username="a", password="b")
    assert no_chal.status == "no_challenge"

    async def empty(_challenge, _attachments):
        return ""

    no_flag = await CTFWorkflow(_FakeTools(), solve_fn=empty).run(
        base_url="http://ctf.test", username="a", password="b")
    assert no_flag.status == "no_flag"
