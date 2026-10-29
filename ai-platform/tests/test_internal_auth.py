"""ai-platform 内网鉴权中间件测试。"""

import pytest
from fastapi.testclient import TestClient

from app.main import app

TOKEN = "unit-test-internal-token"


@pytest.fixture()
def client():
    return TestClient(app)


def test_health_exempt_when_enabled(client, monkeypatch):
    monkeypatch.setenv("AI_REQUIRE_INTERNAL_TOKEN", "1")
    monkeypatch.setenv("INTERNAL_API_TOKEN", TOKEN)
    assert client.get("/health").status_code == 200


def test_protected_requires_token(client, monkeypatch):
    monkeypatch.setenv("AI_REQUIRE_INTERNAL_TOKEN", "1")
    monkeypatch.setenv("INTERNAL_API_TOKEN", TOKEN)
    r = client.get("/api/v1/cve/stats")
    assert r.status_code == 401


def test_protected_with_token(client, monkeypatch):
    monkeypatch.setenv("AI_REQUIRE_INTERNAL_TOKEN", "1")
    monkeypatch.setenv("INTERNAL_API_TOKEN", TOKEN)
    r = client.get("/api/v1/cve/stats", headers={"X-Internal-Token": TOKEN})
    assert r.status_code == 200


def test_wrong_token_rejected(client, monkeypatch):
    monkeypatch.setenv("AI_REQUIRE_INTERNAL_TOKEN", "1")
    monkeypatch.setenv("INTERNAL_API_TOKEN", TOKEN)
    r = client.get("/api/v1/cve/stats", headers={"X-Internal-Token": "nope"})
    assert r.status_code == 401


def test_missing_config_fails_closed(client, monkeypatch):
    monkeypatch.setenv("AI_REQUIRE_INTERNAL_TOKEN", "1")
    monkeypatch.setenv("INTERNAL_API_TOKEN", "")
    r = client.get("/api/v1/cve/stats")
    assert r.status_code == 503


def test_disabled_allows_anonymous(client, monkeypatch):
    monkeypatch.setenv("AI_REQUIRE_INTERNAL_TOKEN", "0")
    r = client.get("/api/v1/cve/stats")
    assert r.status_code == 200
