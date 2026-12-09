"""A7-5：credential.use 工具（凭据经纪）单测。"""
from __future__ import annotations

import json

import pytest

from app.agent import executor
from app.clients import backend as backend_client


@pytest.mark.asyncio
async def test_credential_use_logs_in_without_leaking_secret(monkeypatch):
    calls = {}

    async def resolve(user_id, label, kind=""):
        assert user_id == 7 and label == "alice" and kind == "basic"
        return {"username": "alice", "password": "alice123"}

    async def session_create(args, user_id, task_id=""):
        calls.update(args)
        return {"sessionId": args["sessionId"], "roleTag": "user", "cookiesCount": 1}

    monkeypatch.setattr(backend_client, "resolve_credential_by_label", resolve)
    monkeypatch.setattr(executor, "_dispatch_session_create", session_create)

    out = await executor._dispatch_credential_use({
        "principal": "alice", "kind": "basic", "loginUrl": "http://lab/login",
        "loginPayload": {"username": "{{username}}", "password": "{{password}}"},
        "roleTag": "user", "sessionId": "s-1",
    }, user_id=7)

    assert out["status"] == 200
    body = json.loads(out["body"])
    assert body["ok"] is True and body["roleTag"] == "user"
    assert "alice123" not in json.dumps(out)
    assert calls["loginPayload"] == {"username": "alice", "password": "alice123"}
    assert calls["autoLogin"] is True


@pytest.mark.asyncio
async def test_credential_use_missing_credential(monkeypatch):
    async def resolve(user_id, label, kind=""):
        return {}

    monkeypatch.setattr(backend_client, "resolve_credential_by_label", resolve)
    out = await executor._dispatch_credential_use(
        {"principal": "nobody", "loginUrl": "http://lab/login"}, user_id=7)
    assert out["status"] == 404
    assert "credential_not_found" in out["body"]


@pytest.mark.asyncio
async def test_credential_use_requires_principal():
    out = await executor._dispatch_credential_use({"loginUrl": "http://lab/login"}, user_id=7)
    assert out["status"] == 400
