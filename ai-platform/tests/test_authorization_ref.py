"""CP-10：真实资产授权凭证强制校验。"""

from fastapi.testclient import TestClient

from app.main import app


def test_real_asset_requires_authorization_ref():
    c = TestClient(app)
    r = c.post("/api/v1/agent/users/1/pentest/start",
               json={"url": "https://example.com", "assetType": "real"})
    body = r.json()
    assert body["code"] == 400
    assert "authorizationRef" in body["message"]


def test_real_asset_blank_ref_rejected():
    c = TestClient(app)
    r = c.post("/api/v1/agent/users/1/pentest/start",
               json={"url": "https://example.com", "assetType": "real", "authorizationRef": "  "})
    assert r.json()["code"] == 400


def test_sandbox_does_not_require_ref():
    c = TestClient(app)
    r = c.post("/api/v1/agent/users/1/pentest/start",
               json={"url": "https://example.com", "assetType": "sandbox"})
    body = r.json()
    assert "authorizationRef" not in (body.get("message") or "")
