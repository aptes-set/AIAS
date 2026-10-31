"""P7 CTFWorkflow 资源上限测试。"""
from __future__ import annotations

import json

import pytest

from app.ctf.workflow import CTFWorkflow


@pytest.mark.asyncio
async def test_attachment_count_is_capped():
    files = [f"/f{i}" for i in range(30)]
    listing = json.dumps({"items": [{"id": "1", "title": "x", "files": files}]})

    async def tool(name, args, **_):
        if name == "ctf_login":
            return {"ok": True, "status": 200}
        if name == "ctf_list_challenges":
            return {"ok": True, "body": listing}
        if name == "ctf_download_attachment":
            return {"ok": True}
        if name == "ctf_submit_flag":
            return {"ok": True, "status": 200}
        return {}

    run = await CTFWorkflow(tool, solve_fn=lambda c, a: _flag(), max_attachments=3).run(
        base_url="http://lab", username="u", password="p", challenge_id="1")
    assert len(run.attachments) == 3


async def _flag():
    return "flag{x}"

@pytest.mark.asyncio
async def test_solve_result_dict_contract():
    async def tool(name, args, **_):
        if name == "ctf_login":
            return {"ok": True}
        if name == "ctf_list_challenges":
            return {"ok": True, "body": '{"items":[{"id":"1","title":"x","files":[]}]}'}
        if name == "ctf_submit_flag":
            return {"ok": True, "status": 200}
        return {}

    async def solve(_challenge, _attachments):
        return {"flag": "flag{dict}", "confidence": 0.9, "notes": "unit"}

    run = await CTFWorkflow(tool, solve_fn=solve).run(
        base_url="http://lab", username="u", password="p", challenge_id="1")
    assert run.status == "submitted"
    assert run.flag == "flag{dict}"
    assert run.solve_meta["confidence"] == 0.9
