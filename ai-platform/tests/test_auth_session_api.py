"""auth_session 内部 HTTP 面测试（``app/routers/auth_session_api.py`` + ``session_client.py``）。

两条链路都测，因为这个子块的"可见行为"就是这两层：

* **本地端点**（TestClient）：create → list → get → revoke → purge 全链路，
  外加 401（没身份）/400（没 label）/404（越权或已吊销）/503（没密钥）四条
  失败映射——前端与 agent 都按 ``detail.code`` 分支，必须稳定；
* **HTTP 客户端**（``session_client``）：用 ``httpx.MockTransport`` 假 backend，
  验证 URL/请求头/信封解析，以及"失败不外抛、只回 ``ok=False``"这条约定。

断言写实：看状态码、看 ``detail.code``、看返回的 data 形状，并确认响应里
**没有** cookie 明文（元信息视图的泄漏面就在这里）。
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import db
from app.auth.session_client import (
    DEFAULT_BACKEND_URL,
    backend_url,
    create_remote,
    get_remote,
    internal_headers,
    list_remote,
    purge_remote,
    revoke_by_label_remote,
    revoke_remote,
)
from app.auth.session_vault import ENV_KEY, AuthSessionVault, session_id_for
from app.routers import auth_session_api

#: 固定假密钥（与 vault 测试不同的一把，避免"只在一处能过"）。
KEY = bytes(reversed(range(32)))
TASK = "task-api-1"
USER = 7
COOKIE_VALUE = "API_PLAINTEXT_COOKIE_VALUE_7c21"
HEADER_VALUE = "API_PLAINTEXT_HEADER_VALUE_2b90"

SESSIONS = f"/api/v1/internal/tasks/{TASK}/sessions"
PURGE = "/api/v1/internal/auth-sessions/purge"


# --------------------------------------------------------------------- 夹具


@pytest.fixture()
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """真实文件库 + 注入保险箱（注入而不是靠全局环境，测试之间互不影响）。"""
    path = tmp_path / "api.db"
    monkeypatch.setenv("AIAS_DB_PATH", str(path))
    monkeypatch.setenv(ENV_KEY, KEY.hex())
    conn = db.open_db(str(path))
    vault = AuthSessionVault(conn, key=KEY)
    auth_session_api.set_service(vault)
    try:
        yield conn, vault
    finally:
        auth_session_api.reset_service()
        conn.close()


@pytest.fixture()
def client(store) -> TestClient:
    app = FastAPI()
    app.include_router(auth_session_api.router)
    with TestClient(app) as test_client:
        yield test_client


def headers(user_id: int = USER) -> dict[str, str]:
    return {"X-User-Id": str(user_id)}


def payload(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "label": "alice",
        "roleTag": "user",
        "cookies": {"sid": COOKIE_VALUE},
        "headers": {"X-Lab-Role": HEADER_VALUE},
        "ttlSeconds": 3600,
    }
    body.update(overrides)
    return body


def test_client_fixture_health(client: TestClient) -> None:
    """先确认路由真的挂上了（否则下面每个用例都会"看起来像业务失败"）。"""
    paths = {route.path for route in auth_session_api.router.routes}
    base = "/api/v1/internal/tasks/{task_id}/sessions"
    assert base in paths
    assert f"{base}/revoke-by-label" in paths
    assert f"{base}/{{session_id}}" in paths
    assert f"{base}/{{session_id}}/revoke" in paths
    assert PURGE in paths


# --------------------------------------------------------------------- 全链路


def test_create_list_get_revoke_purge_full_chain(client: TestClient, store) -> None:
    conn, _vault = store

    # --- create：建/换会话，回元信息
    created = client.post(SESSIONS, json=payload(), headers=headers())
    assert created.status_code == 200, created.text
    body = created.json()
    assert body["code"] == 200
    data = body["data"]
    assert data["id"] == session_id_for(TASK, "alice")
    assert data["cookies_count"] == 1
    assert data["headers_count"] == 1
    assert data["usable"] is True
    assert data["replaced"] is False
    assert "cookies" not in data and "headers" not in data, "create 不得回显明文"
    session_id = data["id"]

    # --- list：只有元信息
    listed = client.get(SESSIONS, headers=headers())
    assert listed.status_code == 200
    sessions = listed.json()["data"]["sessions"]
    assert listed.json()["data"]["count"] == 1
    assert sessions[0]["id"] == session_id
    assert "cookies" not in sessions[0]
    assert sessions[0]["cookie_names"] == ["sid"]

    # --- get：解密后的明文（唯一会给出 cookies 的端点）
    got = client.get(f"{SESSIONS}/{session_id}", headers=headers())
    assert got.status_code == 200
    assert got.json()["data"]["cookies"] == {"sid": COOKIE_VALUE}
    assert got.json()["data"]["headers"] == {"X-Lab-Role": HEADER_VALUE}

    # --- create 同 label：覆盖
    replaced = client.post(SESSIONS, json=payload(cookies={"sid": "rotated"}), headers=headers())
    assert replaced.status_code == 200
    assert replaced.json()["data"]["replaced"] is True
    assert replaced.json()["data"]["id"] == session_id
    assert client.get(f"{SESSIONS}/{session_id}", headers=headers()).json()["data"]["cookies"] == {
        "sid": "rotated"
    }
    assert conn.execute("SELECT COUNT(*) FROM auth_session").fetchone()[0] == 1

    # --- revoke：之后取不到（404）
    revoked = client.post(f"{SESSIONS}/{session_id}/revoke", headers=headers())
    assert revoked.status_code == 200
    assert revoked.json()["data"]["revoked"] is True
    gone = client.get(f"{SESSIONS}/{session_id}", headers=headers())
    assert gone.status_code == 404
    assert gone.json()["detail"]["code"] == "SESSION_NOT_FOUND"

    # --- purge：过宽限期的行被物理删除
    vault_row = conn.execute(
        "SELECT expires_at FROM auth_session WHERE id = ?", (session_id,)
    ).fetchone()
    assert vault_row is not None
    conn.execute(
        "UPDATE auth_session SET revoked_at = ? WHERE id = ?",
        (time.time() - 7 * 3600, session_id),
    )
    purged = client.post(PURGE, json={"graceHours": 6})
    assert purged.status_code == 200
    assert purged.json()["data"]["removed"] == 1
    assert purged.json()["data"]["grace_hours"] == 6
    assert conn.execute("SELECT COUNT(*) FROM auth_session").fetchone()[0] == 0


def test_revoke_by_label_endpoint(client: TestClient) -> None:
    first = client.post(SESSIONS, json=payload(), headers=headers()).json()["data"]["id"]
    second = client.post(
        SESSIONS, json=payload(label="bob"), headers=headers()
    ).json()["data"]["id"]

    out = client.post(f"{SESSIONS}/revoke-by-label", json={"label": "alice"}, headers=headers())
    assert out.status_code == 200
    assert out.json()["data"]["count"] == 1
    assert out.json()["data"]["sessions"][0]["id"] == first

    assert client.get(f"{SESSIONS}/{first}", headers=headers()).status_code == 404
    assert client.get(f"{SESSIONS}/{second}", headers=headers()).status_code == 200

    # label 从查询串给也行（curl 场景）
    queried = client.post(
        f"{SESSIONS}/revoke-by-label?label=bob", headers=headers()
    )
    assert queried.status_code == 200
    assert queried.json()["data"]["count"] == 1


def test_create_accepts_unit_ttl_and_session_id(client: TestClient) -> None:
    created = client.post(
        SESSIONS,
        json=payload(label="worker", sessionId="sess-xyz", ttlSeconds="7d"),
        headers=headers(),
    )
    assert created.status_code == 200
    data = created.json()["data"]
    assert data["id"] == session_id_for(TASK, "sess-xyz")
    assert data["expires_at"] - data["created_at"] == pytest.approx(7 * 86400, abs=2)


# --------------------------------------------------------------------- 失败映射


def test_create_without_user_header_is_401(client: TestClient) -> None:
    resp = client.post(SESSIONS, json=payload())
    assert resp.status_code == 401
    assert resp.json()["detail"]["code"] == "UNAUTHORIZED"
    listed = client.get(SESSIONS)
    assert listed.status_code == 401


def test_create_without_label_is_400(client: TestClient) -> None:
    resp = client.post(SESSIONS, json=payload(label="   "), headers=headers())
    assert resp.status_code == 400
    assert resp.json()["detail"]["code"] == "PARAM_ERROR"
    assert "label" in resp.json()["detail"]["message"]


def test_get_unknown_session_is_404(client: TestClient) -> None:
    resp = client.get(f"{SESSIONS}/does-not-exist", headers=headers())
    assert resp.status_code == 404
    assert resp.json()["detail"]["code"] == "SESSION_NOT_FOUND"


def test_expired_session_is_404_through_api(client: TestClient, store) -> None:
    conn, _vault = store
    session_id = client.post(SESSIONS, json=payload(), headers=headers()).json()["data"]["id"]
    conn.execute(
        "UPDATE auth_session SET expires_at = ? WHERE id = ?",
        (time.time() - 1, session_id),
    )
    resp = client.get(f"{SESSIONS}/{session_id}", headers=headers())
    assert resp.status_code == 404
    assert resp.json()["detail"]["code"] == "SESSION_NOT_FOUND"
    # 列表仍然看得到它（只是 usable=False），便于排障
    listed = client.get(SESSIONS, headers=headers()).json()["data"]["sessions"]
    assert listed[0]["usable"] is False


def test_revoke_foreign_user_is_404(client: TestClient) -> None:
    session_id = client.post(SESSIONS, json=payload(), headers=headers()).json()["data"]["id"]
    resp = client.post(f"{SESSIONS}/{session_id}/revoke", headers=headers(USER + 1))
    assert resp.status_code == 404
    assert resp.json()["detail"]["code"] == "SESSION_NOT_FOUND"


def test_missing_key_is_503_not_plaintext(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """密钥缺失时必须 503（fail-closed），而不是"降级存明文"。"""
    auth_session_api.reset_service()
    monkeypatch.delenv(ENV_KEY, raising=False)

    resp = client.post(SESSIONS, json=payload(), headers=headers())
    assert resp.status_code == 503
    assert resp.json()["detail"]["code"] == "SESSION_KEY_MISSING"
    listed = client.get(SESSIONS, headers=headers())
    assert listed.status_code == 503


# --------------------------------------------------------------------- 客户端


def _recorder(seen: dict[str, Any], *, status: int = 200,
              body: dict[str, Any] | None = None) -> httpx.MockTransport:
    """记录请求并回固定响应的假 backend。"""

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["url"] = str(request.url)
        seen["headers"] = dict(request.headers)
        seen["content"] = request.content
        return httpx.Response(status, json=body if body is not None else {})

    return httpx.MockTransport(handler)


def test_backend_url_env_precedence(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AIAS_BACKEND_URL", raising=False)
    monkeypatch.delenv("BACKEND_URL", raising=False)
    assert backend_url() == DEFAULT_BACKEND_URL
    monkeypatch.setenv("BACKEND_URL", "http://legacy:8080/")
    assert backend_url() == "http://legacy:8080"
    monkeypatch.setenv("AIAS_BACKEND_URL", "http://preferred:9000/")
    assert backend_url() == "http://preferred:9000"
    assert backend_url("http://explicit/") == "http://explicit"


def test_internal_headers_only_send_positive_user(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("INTERNAL_API_TOKEN", "unit-token")
    assert internal_headers(0) == {"X-Internal-Token": "unit-token"}
    assert internal_headers(USER)["X-User-Id"] == str(USER)
    monkeypatch.delenv("INTERNAL_API_TOKEN", raising=False)
    assert internal_headers(USER) == {"X-User-Id": str(USER)}


def test_client_create_remote_hits_backend_contract(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("INTERNAL_API_TOKEN", "unit-token")
    seen: dict[str, Any] = {}
    transport = _recorder(seen, body={"code": 200, "message": "success", "data": {"id": "s-1"}})
    with httpx.Client(transport=transport) as fake:
        out = create_remote(
            TASK, USER, {"label": "alice", "cookies": {"sid": "x"}},
            base_url="http://backend:8080", client=fake,
        )
    assert out["ok"] is True
    assert out["data"] == {"id": "s-1"}
    assert seen["method"] == "POST"
    assert seen["url"] == f"http://backend:8080/api/internal/v1/tasks/{TASK}/sessions"
    assert seen["headers"]["x-internal-token"] == "unit-token"
    assert seen["headers"]["x-user-id"] == str(USER)
    assert b'"label":"alice"' in seen["content"]


def test_client_paths_for_all_actions(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("INTERNAL_API_TOKEN", "unit-token")
    seen: dict[str, Any] = {}
    transport = _recorder(seen, body={"code": 200, "message": "success", "data": {}})
    with httpx.Client(transport=transport) as fake:
        get_remote(TASK, "s-1", USER, client=fake, base_url="http://b:1")
        assert seen["method"] == "GET"
        assert seen["url"] == f"http://b:1/api/internal/v1/tasks/{TASK}/sessions/s-1"

        list_remote(TASK, USER, client=fake, base_url="http://b:1")
        assert seen["url"] == f"http://b:1/api/internal/v1/tasks/{TASK}/sessions"

        revoke_remote(TASK, "s-1", USER, client=fake, base_url="http://b:1")
        assert seen["url"] == f"http://b:1/api/internal/v1/tasks/{TASK}/sessions/s-1/revoke"

        revoke_by_label_remote(TASK, "alice", USER, client=fake, base_url="http://b:1")
        assert seen["url"] == (
            f"http://b:1/api/internal/v1/tasks/{TASK}/sessions/revoke-by-label"
        )
        assert b'"label":"alice"' in seen["content"]

        purge_remote(grace_hours=6, client=fake, base_url="http://b:1")
        assert seen["url"] == "http://b:1/api/internal/v1/auth-sessions/purge"
        assert b'"graceHours":6' in seen["content"]


def test_client_reports_http_failure_without_raising(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("INTERNAL_API_TOKEN", "unit-token")
    seen: dict[str, Any] = {}
    transport = _recorder(seen, status=404, body={"code": 404, "message": "会话不存在"})
    with httpx.Client(transport=transport) as fake:
        out = get_remote(TASK, "gone", USER, client=fake, base_url="http://b:1")
    assert out["ok"] is False
    assert out["status"] == 404
    assert "404" in out["error"]
    assert "会话不存在" in out["error"]


def test_client_swallows_transport_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    """backend 连不上也不能抛：agent 主链路不能被一条会话调用炸掉。"""
    monkeypatch.setenv("INTERNAL_API_TOKEN", "unit-token")

    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("backend down", request=request)

    with httpx.Client(transport=httpx.MockTransport(boom)) as fake:
        out = create_remote(TASK, USER, {"label": "alice"}, client=fake,
                            base_url="http://b:1")
    assert out["ok"] is False
    assert out["status"] == 0
    assert "ConnectError" in out["error"]


def test_client_treats_non_200_envelope_as_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    """HTTP 200 + ``code != 200`` 也是失败（backend Result 信封）。"""
    monkeypatch.setenv("INTERNAL_API_TOKEN", "unit-token")
    seen: dict[str, Any] = {}
    transport = _recorder(seen, status=200, body={"code": 500, "message": "会话序列化失败"})
    with httpx.Client(transport=transport) as fake:
        out = list_remote(TASK, USER, client=fake, base_url="http://b:1")
    assert out["ok"] is False
    assert "backend code 500" in out["error"]
