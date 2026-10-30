"""CP-10：真实资产授权凭证为“提示不拦截”（平台无核验手段）。"""

from fastapi.testclient import TestClient

from app.main import app


def _start(**extra):
    c = TestClient(app)
    body = {"url": "https://example.com", "assetType": "real"}
    body.update(extra)
    return c.post("/api/v1/agent/users/1/pentest/start", json=body).json()


def test_real_without_ref_is_not_blocked():
    body = _start()
    assert "authorizationRef" not in (body.get("message") or "")


def test_real_blank_ref_is_not_blocked():
    body = _start(authorizationRef="   ")
    assert "authorizationRef" not in (body.get("message") or "")
