"""P2-07 登录流程测试：多步骤状态机 / 会话隔离 / TTL / 验证码 / 冷却 / 刷脸 / 浏览器回退。

全部走 ``httpx.MockTransport``，不打真实网络；adapter 目录指向 tmp，避免污染仓库配置。
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.auth import registry, service, sessions

ADAPTER_DIR = Path(__file__).resolve().parents[1] / "app" / "auth" / "adapters"

# 只挂 auth 路由，避免拉起整个 app（Qdrant/LLM 等与用例无关）
from fastapi import FastAPI  # noqa: E402
import importlib  # noqa: E402

_auth_module = importlib.import_module("app.routers.auth")
APP = FastAPI()
APP.include_router(_auth_module.router)

PASSWORD = "S3cret!pw-2026"
EMAIL = "lab@aias.test"


def api() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=APP),
        base_url="http://aias.test",
        timeout=10,
    )


class FakeLab:
    """靶场后端的假实现，行为可切换（ok/bad_captcha/html/biometric/boom）。"""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.payloads: list[dict[str, Any]] = []
        self.captcha_seq = 0
        self.mode = "ok"
        self.email_seen = ""
        self.last_send_payload: dict[str, Any] | None = None

    # -- httpx.MockTransport handler ------------------------------------ #
    async def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.calls.append((request.method, path))

        if path == "/auth-lab/captcha":
            self.captcha_seq += 1
            return httpx.Response(
                200, json={"captcha_id": f"cid-{self.captcha_seq}", "image": "BASE64IMG"}
            )

        body: dict[str, Any] = json.loads(request.content.decode() or "{}")
        self.payloads.append(body)

        if path == "/auth-lab/send-code":
            self.last_send_payload = body
            return httpx.Response(200, json={"ok": True, "cooldown_seconds": 30,
                                             "email": body.get("email")})

        if path == "/auth-lab/login":
            if self.mode == "boom":
                raise RuntimeError(f"upstream exploded with {body.get('password')}")
            if self.mode == "biometric":
                return httpx.Response(200, text="<html><body>请完成人脸识别（活体检测）</body></html>",
                                      headers={"content-type": "text/html"})
            if self.mode == "html":
                return httpx.Response(200, text="<html><body>Please enable JavaScript</body></html>",
                                      headers={"content-type": "text/html"})

            step = body.get("step")
            if step == "credentials":
                if body.get("email") and body.get("password"):
                    self.email_seen = str(body["email"])
                    return httpx.Response(200, json={"ok": True, "next": "verify"})
                return httpx.Response(200, json={"ok": False, "message": "邮箱或密码错误"})
            if step == "verify":
                if self.mode == "bad_captcha" or body.get("captchaCode") == "wrong":
                    return httpx.Response(200, json={"ok": False, "message": "验证码错误"})
                if body.get("email") != self.email_seen:
                    return httpx.Response(200, json={"ok": False, "message": "缺少邮箱"})
                if not body.get("email_code") or not body.get("captchaId"):
                    return httpx.Response(200, json={"ok": False, "message": "缺少验证码"})
                return httpx.Response(200, json={"ok": True, "token": "tok-abc"})
            return httpx.Response(200, json={"ok": False, "message": "unknown step"})

        return httpx.Response(404, json={"ok": False, "message": "not found"})


def _plain_adapter() -> dict[str, Any]:
    """无验证码/无发送验证码的单步骤 adapter（负向用例）。"""
    return {
        "id": "plain-login",
        "label": "无验证码登录",
        "login_url": "/plain",
        "version": 2,
        "browser": {"fallback": True, "mode": "host", "biometric_markers": ["刷脸"]},
        "steps": [
            {
                "id": "login",
                "title": "账号密码",
                "fields": [
                    {"key": "username", "label": "用户名", "label_orig": "Username", "type": "text", "required": True},
                    {"key": "password", "label": "密码", "label_orig": "Password", "type": "password", "required": True},
                ],
            }
        ],
        "submit": {
            "endpoint": "/plain/login",
            "method": "POST",
            "mapping": {"username": "values.username", "password": "values.password"},
            "success": {"path": "ok", "equals": True},
        },
    }


@pytest.fixture
def lab(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """tmp adapter 目录 + MockTransport + 干净会话。"""
    shutil.copy(ADAPTER_DIR / "lab-login.json", tmp_path / "lab-login.json")
    (tmp_path / "plain-login.json").write_text(
        json.dumps(_plain_adapter(), ensure_ascii=False), encoding="utf-8"
    )
    monkeypatch.setenv("AUTH_ADAPTER_DIR", str(tmp_path))
    registry.reload()

    fake = FakeLab()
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


async def _challenge(client: httpx.AsyncClient, task_id: str, adapter_id: str = "lab-login") -> dict[str, Any]:
    resp = await client.post(
        "/api/v1/auth/challenge", json={"adapter_id": adapter_id, "task_id": task_id}
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]


async def _submit(
    client: httpx.AsyncClient,
    token: str,
    values: dict[str, Any],
    *,
    task_id: str = "t-1",
    adapter_id: str = "lab-login",
    step: str | None = None,
) -> httpx.Response:
    payload: dict[str, Any] = {
        "adapter_id": adapter_id,
        "task_id": task_id,
        "session_token": token,
        "values": values,
    }
    if step is not None:
        payload["step"] = step
    return await client.post("/api/v1/auth/submit", json=payload)


# --------------------------------------------------------------------------- #
# 多步骤状态机
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_challenge_shape(lab: FakeLab):
    async with api() as client:
        data = await _challenge(client, "t-1")
    assert data["session_token"]
    assert data["step"] == "credentials"
    assert [f["key"] for f in data["fields"]] == ["email", "password"]
    assert [s["id"] for s in data["steps"]] == ["credentials", "verify"]
    assert data["captcha"] is None  # 首步骤无验证码
    assert data["send_code"]["cooldown_seconds"] == 30
    assert data["send_code"]["manual_only"] is True
    assert data["login_url"] == "/auth-lab/login"
    assert data["expires_in"] > 0


@pytest.mark.asyncio
async def test_two_step_flow_to_done(lab: FakeLab):
    async with api() as client:
        data = await _challenge(client, "t-1")
        token = data["session_token"]

        first = await _submit(client, token, {"email": EMAIL, "password": PASSWORD})
        assert first.status_code == 200, first.text
        step1 = first.json()["data"]
        assert step1["ok"] is True
        assert step1["step"] == "credentials"
        assert step1["next_step"] == "verify"
        assert step1["status"] == "waiting_captcha"
        assert step1["captcha"]["id"] == "cid-1"  # 进入 verify 时取的新验证码
        assert [f["key"] for f in step1["fields"]] == [
            "email_code", "captchaCode", "question", "invite", "nickname",
        ]

        second = await _submit(
            client, token,
            {"email_code": "123456", "captchaCode": "ab12", "question": "母亲的名字"},
        )
        step2 = second.json()["data"]
        assert step2["ok"] is True
        assert step2["next_step"] is None
        assert step2["status"] == "auth_completed"
        assert step2["fields"] == []
        assert step2["body"]["token"] == "tok-abc"

    # 凭据步骤不带空验证码；验证步骤复用第一步的 email（会话记忆，不必重填）
    creds_payload = lab.payloads[0]
    assert creds_payload["step"] == "credentials"
    assert creds_payload == {"step": "credentials", "email": EMAIL, "password": PASSWORD}
    verify_payload = lab.payloads[-1]
    assert verify_payload["email"] == EMAIL
    assert verify_payload["captchaId"] == "cid-1"


@pytest.mark.asyncio
async def test_wrong_captcha_keeps_step_and_retry(lab: FakeLab):
    async with api() as client:
        token = (await _challenge(client, "t-1"))["session_token"]
        await _submit(client, token, {"email": EMAIL, "password": PASSWORD})

        bad = await _submit(
            client, token,
            {"email_code": "123456", "captchaCode": "wrong", "question": "母亲的名字"},
        )
        body = bad.json()["data"]
        assert body["ok"] is False
        assert body["step"] == "verify"          # 保持当前步骤
        assert body["next_step"] is None
        assert body["status"] == "waiting_captcha"
        assert body["retryable"] is True
        assert "验证码" in body["message"]
        assert [f["key"] for f in body["fields"]][0] == "email_code"

        good = await _submit(
            client, token,
            {"email_code": "123456", "captchaCode": "ab12", "question": "母亲的名字"},
        )
        assert good.json()["data"]["status"] == "auth_completed"


@pytest.mark.asyncio
async def test_missing_required_field_does_not_call_upstream(lab: FakeLab):
    async with api() as client:
        token = (await _challenge(client, "t-1"))["session_token"]
        calls_before = len(lab.calls)
        resp = await _submit(client, token, {"email": EMAIL})
        data = resp.json()["data"]
        assert data["ok"] is False
        assert data["step"] == "credentials"
        assert "缺少必填字段" in data["message"]
        assert "密码" in data["message"]
        assert len(lab.calls) == calls_before  # 未发起上游请求


# --------------------------------------------------------------------------- #
# 会话隔离
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_cross_task_token_forbidden(lab: FakeLab):
    async with api() as client:
        token = (await _challenge(client, "task-A"))["session_token"]
        resp = await _submit(client, token, {"email": EMAIL, "password": PASSWORD}, task_id="task-B")
        assert resp.status_code == 403
        assert "其他任务" in resp.json()["detail"]


@pytest.mark.asyncio
async def test_cross_adapter_token_forbidden(lab: FakeLab):
    async with api() as client:
        token = (await _challenge(client, "t-1", adapter_id="lab-login"))["session_token"]
        resp = await _submit(
            client, token, {"username": "u", "password": PASSWORD},
            adapter_id="plain-login",
        )
        assert resp.status_code == 403


@pytest.mark.asyncio
async def test_expired_session_returns_410(lab: FakeLab):
    async with api() as client:
        token = (await _challenge(client, "t-1"))["session_token"]
        base = sessions.now()
        sessions.set_clock(lambda: base + 601)  # TTL=600s
        try:
            resp = await _submit(client, token, {"email": EMAIL, "password": PASSWORD})
        finally:
            sessions.reset_clock()
        assert resp.status_code == 410
        assert "过期" in resp.json()["detail"]


@pytest.mark.asyncio
async def test_unknown_token_returns_404(lab: FakeLab):
    async with api() as client:
        resp = await _submit(client, "not-a-token", {"email": EMAIL, "password": PASSWORD})
        assert resp.status_code == 404


@pytest.mark.asyncio
async def test_unknown_adapter_returns_404(lab: FakeLab):
    async with api() as client:
        resp = await client.post(
            "/api/v1/auth/challenge", json={"adapter_id": "no-such-adapter", "task_id": "t-1"}
        )
        assert resp.status_code == 404


@pytest.mark.asyncio
async def test_cross_task_send_code_forbidden(lab: FakeLab):
    async with api() as client:
        token = (await _challenge(client, "task-A"))["session_token"]
        resp = await client.post(
            "/api/v1/auth/send-code",
            json={"adapter_id": "lab-login", "task_id": "task-B", "session_token": token,
                  "values": {"email": EMAIL}},
        )
        assert resp.status_code == 403


# --------------------------------------------------------------------------- #
# 验证码刷新 / 发送验证码冷却
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_captcha_refresh_returns_new_image(lab: FakeLab):
    async with api() as client:
        token = (await _challenge(client, "t-1"))["session_token"]
        first = await client.post(
            "/api/v1/auth/captcha/refresh",
            json={"adapter_id": "lab-login", "task_id": "t-1", "session_token": token},
        )
        assert first.status_code == 200, first.text
        assert first.json()["data"]["captcha"]["id"] == "cid-1"

        second = await client.post(
            "/api/v1/auth/captcha/refresh",
            json={"adapter_id": "lab-login", "task_id": "t-1", "session_token": token},
        )
        assert second.json()["data"]["captcha"]["id"] == "cid-2"
        assert second.json()["data"]["captcha"]["image"] == "BASE64IMG"


@pytest.mark.asyncio
async def test_captcha_refresh_requires_session_token(lab: FakeLab):
    async with api() as client:
        resp = await client.post(
            "/api/v1/auth/captcha/refresh",
            json={"adapter_id": "lab-login", "task_id": "t-1", "session_token": "bogus"},
        )
        assert resp.status_code == 404


@pytest.mark.asyncio
async def test_adapter_without_captcha_rejects_refresh(lab: FakeLab):
    async with api() as client:
        token = (await _challenge(client, "t-1", adapter_id="plain-login"))["session_token"]
        resp = await client.post(
            "/api/v1/auth/captcha/refresh",
            json={"adapter_id": "plain-login", "task_id": "t-1", "session_token": token},
        )
        assert resp.status_code == 400


@pytest.mark.asyncio
async def test_send_code_cooldown_429_then_recover(lab: FakeLab):
    async with api() as client:
        token = (await _challenge(client, "t-1"))["session_token"]
        first = await client.post(
            "/api/v1/auth/send-code",
            json={"adapter_id": "lab-login", "task_id": "t-1", "session_token": token,
                  "values": {"email": EMAIL}},
        )
        assert first.status_code == 200, first.text
        assert first.json()["data"]["cooldown_seconds"] == 30
        assert lab.last_send_payload == {"email": EMAIL}

        again = await client.post(
            "/api/v1/auth/send-code",
            json={"adapter_id": "lab-login", "task_id": "t-1", "session_token": token,
                  "values": {"email": EMAIL}},
        )
        assert again.status_code == 429
        assert again.headers.get("Retry-After")
        assert "冷却" in again.json()["detail"]

        # 冷却结束后（会话里已记住 email，不必重填）可再次发送
        base = sessions.now()
        sessions.set_clock(lambda: base + 31)
        try:
            recovered = await client.post(
                "/api/v1/auth/send-code",
                json={"adapter_id": "lab-login", "task_id": "t-1", "session_token": token,
                      "values": {}},
            )
        finally:
            sessions.reset_clock()
        assert recovered.status_code == 200
        assert lab.last_send_payload == {"email": EMAIL}


@pytest.mark.asyncio
async def test_adapter_without_send_code_rejected(lab: FakeLab):
    async with api() as client:
        token = (await _challenge(client, "t-1", adapter_id="plain-login"))["session_token"]
        resp = await client.post(
            "/api/v1/auth/send-code",
            json={"adapter_id": "plain-login", "task_id": "t-1", "session_token": token,
                  "values": {"username": "u"}},
        )
        assert resp.status_code == 400
        assert "send_code" in resp.json()["detail"]


@pytest.mark.asyncio
async def test_challenge_and_submit_never_auto_send_code(lab: FakeLab):
    """验收：不自动点击"发送验证码"——challenge/submit 全链路零 send-code 调用。"""
    async with api() as client:
        token = (await _challenge(client, "t-1"))["session_token"]
        await _submit(client, token, {"email": EMAIL, "password": PASSWORD})
        await _submit(
            client, token,
            {"email_code": "123456", "captchaCode": "ab12", "question": "母亲的名字"},
        )
    assert not [c for c in lab.calls if c[1] == "/auth-lab/send-code"]


# --------------------------------------------------------------------------- #
# 刷脸 / 浏览器回退
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_blocked_biometric(lab: FakeLab):
    lab.mode = "biometric"
    async with api() as client:
        token = (await _challenge(client, "t-1"))["session_token"]
        resp = await _submit(client, token, {"email": EMAIL, "password": PASSWORD})
        data = resp.json()["data"]
    assert data["ok"] is False
    assert data["blocked_biometric"] is True
    assert data["needs_browser"] is True
    assert data["status"] == "blocked_biometric"
    assert data["retryable"] is False
    assert "刷脸" in data["message"] or "活体" in data["message"]
    # 不尝试填写/重试：只发了一次 login 请求（外加 0 次 captcha）
    assert [c[1] for c in lab.calls] == ["/auth-lab/login"]


@pytest.mark.asyncio
async def test_needs_browser_on_non_json_page(lab: FakeLab):
    lab.mode = "html"
    async with api() as client:
        token = (await _challenge(client, "t-1"))["session_token"]
        data = (await _submit(client, token, {"email": EMAIL, "password": PASSWORD})).json()["data"]
    assert data["ok"] is False
    assert data["needs_browser"] is True
    assert data["status"] == "waiting_browser"
    assert "浏览器" in data["message"]


# --------------------------------------------------------------------------- #
# 参数与错误码
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_invalid_step_param_400(lab: FakeLab):
    async with api() as client:
        token = (await _challenge(client, "t-1"))["session_token"]
        resp = await _submit(client, token, {"email": EMAIL, "password": PASSWORD}, step="nope")
        assert resp.status_code == 400
        assert "未知步骤" in resp.json()["detail"]


@pytest.mark.asyncio
async def test_upstream_failure_502(lab: FakeLab):
    lab.mode = "boom"
    async with api() as client:
        token = (await _challenge(client, "t-1"))["session_token"]
        resp = await _submit(client, token, {"email": EMAIL, "password": PASSWORD})
        assert resp.status_code == 502
        detail = resp.json()["detail"]
        assert "上游调用失败" in detail
        assert PASSWORD not in detail  # 异常信息也脱敏


@pytest.mark.asyncio
async def test_adapters_listing_has_steps(lab: FakeLab):
    async with api() as client:
        resp = await client.get("/api/v1/auth/adapters")
    items = resp.json()["data"]
    by_id = {item["id"]: item for item in items}
    assert set(by_id) == {"lab-login", "plain-login"}
    assert [s["id"] for s in by_id["lab-login"]["steps"]] == ["credentials", "verify"]
    assert by_id["lab-login"]["has_captcha"] is True
    assert by_id["plain-login"]["has_captcha"] is False


# --------------------------------------------------------------------------- #
# 未知页面字段识别（discover 端点）
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_discover_endpoint_maps_fields(lab: FakeLab):
    html = (
        '<label for="e">邮箱</label><input id="e" name="email" type="text">'
        '<label for="p">密码</label><input id="p" name="password" type="password">'
    )
    async with api() as client:
        resp = await client.post("/api/v1/auth/discover", json={"html": html})
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert [f["key"] for f in data["fields"]] == ["email", "password"]
    assert data["fields"][0]["label"] == "邮箱"
    assert data["needs_browser"] is False


@pytest.mark.asyncio
async def test_discover_endpoint_flags_unknown_for_browser(lab: FakeLab):
    html = '<input name="mystery" type="text" placeholder="随便填">'
    async with api() as client:
        resp = await client.post(
            "/api/v1/auth/discover", json={"html": html, "page_text": "请完成刷脸验证"}
        )
    data = resp.json()["data"]
    assert data["needs_browser"] is True
    assert data["unknown_fields"][0]["type"] is None  # 不猜类型
    assert data["biometric_detected"] is True
