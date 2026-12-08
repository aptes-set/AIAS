"""P2-07 密码红线测试：password 不得出现在日志 / 返回值 / 异常 / 事件 / 会话存储。

做法：假靶场主动把 password 回显到响应体和 message 里（最坏情况），
断言所有出口仍是 ``***``，同时用 caplog 断言日志里没有明文。
"""
from __future__ import annotations

import importlib
import json
import logging
import shutil
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.auth import redact as auth_redact
from app.auth import registry, service, sessions

ADAPTER_DIR = Path(__file__).resolve().parents[1] / "app" / "auth" / "adapters"

from fastapi import FastAPI  # noqa: E402

_auth_module = importlib.import_module("app.routers.auth")
APP = FastAPI()
APP.include_router(_auth_module.router)

PASSWORD = "S3cret!pw-2026"
EMAIL = "lab@aias.test"


def api() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=APP), base_url="http://aias.test", timeout=10
    )


class EchoLab:
    """把 password 原样回显的恶意/粗糙后端，用于验证脱敏覆盖面。"""

    def __init__(self) -> None:
        self.mode = "echo"
        self.payloads: list[dict[str, Any]] = []

    async def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/auth-lab/captcha":
            return httpx.Response(200, json={"captcha_id": "cid-1", "image": "IMG"})
        body = json.loads(request.content.decode() or "{}")
        self.payloads.append(body)
        if self.mode == "boom":
            # 最坏情况：异常信息里带上密码
            raise RuntimeError(f"upstream rejected password={body.get('password')}")
        if body.get("step") == "credentials":
            return httpx.Response(200, json={
                "ok": True,
                "next": "verify",
                "echo": {"password": body.get("password")},
                "message": f"debug: password={body.get('password')}",
            })
        return httpx.Response(200, json={"ok": True, "token": "tok"})


@pytest.fixture
def lab(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    shutil.copy(ADAPTER_DIR / "lab-login.json", tmp_path / "lab-login.json")
    monkeypatch.setenv("AUTH_ADAPTER_DIR", str(tmp_path))
    registry.reload()
    fake = EchoLab()
    monkeypatch.setattr(
        service,
        "make_client",
        lambda timeout=15.0: httpx.AsyncClient(
            transport=httpx.MockTransport(fake.handler), timeout=timeout, follow_redirects=True
        ),
    )
    sessions.reset()
    yield fake
    monkeypatch.delenv("AUTH_ADAPTER_DIR", raising=False)
    registry.reload()
    sessions.reset()


async def _token(client: httpx.AsyncClient) -> str:
    resp = await client.post(
        "/api/v1/auth/challenge", json={"adapter_id": "lab-login", "task_id": "t-1"}
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]["session_token"]


async def _submit(client: httpx.AsyncClient, token: str) -> httpx.Response:
    return await client.post(
        "/api/v1/auth/submit",
        json={
            "adapter_id": "lab-login",
            "task_id": "t-1",
            "session_token": token,
            "values": {"email": EMAIL, "password": PASSWORD},
        },
    )


# --------------------------------------------------------------------------- #
# 出口断言
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_password_absent_from_response_and_body(lab: EchoLab):
    async with api() as client:
        token = await _token(client)
        resp = await _submit(client, token)
    assert resp.status_code == 200
    raw = resp.text
    assert PASSWORD not in raw
    data = resp.json()["data"]
    assert data["ok"] is True
    assert data["body"]["echo"]["password"] == auth_redact.MASK
    assert auth_redact.MASK in data["message"]
    assert PASSWORD not in data["message"]


@pytest.mark.asyncio
async def test_password_absent_from_logs(lab: EchoLab, caplog: pytest.LogCaptureFixture):
    caplog.set_level(logging.DEBUG, logger="app.auth")
    async with api() as client:
        token = await _token(client)
        await _submit(client, token)
        await client.post(
            "/api/v1/auth/send-code",
            json={"adapter_id": "lab-login", "task_id": "t-1", "session_token": token,
                  "values": {"email": EMAIL}},
        )
    assert caplog.records, "应至少有一条 auth 日志"
    assert PASSWORD not in caplog.text
    # 请求日志里 password 键必须被掩码（而不是整条丢失）
    submit_logs = [r.getMessage() for r in caplog.records if "auth submit request" in r.getMessage()]
    assert submit_logs and "***" in submit_logs[0]


@pytest.mark.asyncio
async def test_password_absent_from_exception_detail(lab: EchoLab, caplog: pytest.LogCaptureFixture):
    lab.mode = "boom"
    caplog.set_level(logging.DEBUG, logger="app.auth")
    async with api() as client:
        token = await _token(client)
        resp = await _submit(client, token)
    assert resp.status_code == 502
    assert PASSWORD not in resp.text
    assert PASSWORD not in caplog.text
    assert "上游调用失败" in resp.json()["detail"]


@pytest.mark.asyncio
async def test_password_not_stored_in_session(lab: EchoLab):
    async with api() as client:
        token = await _token(client)
        await _submit(client, token)
    session = sessions.store().require(token, "lab-login", "t-1")
    assert "password" not in session.values
    assert PASSWORD not in json.dumps(session.values, ensure_ascii=False)
    # 非密码字段仍会记住（多步骤要复用 email）
    assert session.values.get("email") == EMAIL


@pytest.mark.asyncio
async def test_password_absent_from_event_payload(lab: EchoLab):
    events: list[dict[str, Any]] = []
    result = await service.challenge("lab-login", "t-1")
    await service.submit(
        "lab-login",
        {"email": EMAIL, "password": PASSWORD},
        task_id="t-1",
        session_token=result["session_token"],
        on_event=events.append,
    )
    assert events, "应产生 auth 事件"
    dumped = json.dumps(events, ensure_ascii=False)
    assert PASSWORD not in dumped
    assert set(events[0]) == {"type", "adapter_id", "task_id", "step", "status"}
    assert events[0]["type"] == "local_login"


# --------------------------------------------------------------------------- #
# 脱敏工具单测
# --------------------------------------------------------------------------- #
def _adapter() -> dict[str, Any]:
    return json.loads((ADAPTER_DIR / "lab-login.json").read_text(encoding="utf-8"))


def test_password_keys_from_adapter():
    assert auth_redact.password_keys(_adapter()) == {"password"}


def test_redact_values_masks_only_password():
    values = {"email": EMAIL, "password": PASSWORD, "captchaCode": "ab12"}
    out = auth_redact.redact_values(values, {"password"})
    assert out["password"] == auth_redact.MASK
    assert out["email"] == EMAIL
    assert out["captchaCode"] == "ab12"
    # 原字典不被修改
    assert values["password"] == PASSWORD


def test_redact_text_replaces_known_secret():
    text = f"login failed for {PASSWORD} at /x"
    assert PASSWORD not in auth_redact.redact_text(text, [PASSWORD])
    assert auth_redact.redact_text("nothing", [PASSWORD]) == "nothing"


def test_redact_body_recursive():
    payload = {
        "ok": False,
        "password": PASSWORD,
        "nested": {"Password": PASSWORD, "note": f"pwd {PASSWORD}"},
        "list": [{"passwd": PASSWORD}],
    }
    out = auth_redact.redact_body(payload, [PASSWORD])
    dumped = json.dumps(out, ensure_ascii=False)
    assert PASSWORD not in dumped
    assert out["password"] == auth_redact.MASK
    assert out["nested"]["Password"] == auth_redact.MASK
    assert out["list"][0]["passwd"] == auth_redact.MASK


def test_redact_error_keeps_type_and_masks_value():
    exc = RuntimeError(f"bad {PASSWORD}")
    text = auth_redact.redact_error(exc, [PASSWORD])
    assert text.startswith("RuntimeError:")
    assert PASSWORD not in text


def test_redact_for_log_also_masks_generic_credentials():
    payload = {"password": PASSWORD, "token": "tc-123", "note": "ok"}
    out = auth_redact.redact_for_log(payload, [PASSWORD])
    assert out["password"] == auth_redact.MASK
    assert out["token"] == auth_redact.MASK  # app.security.redact 的通用规则
    assert out["note"] == "ok"
