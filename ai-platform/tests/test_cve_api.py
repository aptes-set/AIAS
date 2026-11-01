"""CP-7 API 路由单测（TestClient，DB 用临时文件）。"""

import importlib
import os

import pytest
from fastapi.testclient import TestClient

from app.cve.store import build
from app.main import app

cve_router = importlib.import_module("app.routers.cve")

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures", "cve")


@pytest.fixture()
def client():
    return TestClient(app)


@pytest.fixture()
def db_path(tmp_path):
    path = str(tmp_path / "cve.db")
    build(
        path,
        nvd_files=[os.path.join(FIXTURES, "nvdcve-2.0-2021.json")],
        cpe_files=[os.path.join(FIXTURES, "nvdcpe-2.0-chunk-00001.json")],
        kev_path=os.path.join(FIXTURES, "kev.json"),
        epss_path=os.path.join(FIXTURES, "epss.csv"),
    )
    return path


def test_stats_503_when_db_missing(client, monkeypatch, tmp_path):
    monkeypatch.setattr(cve_router, "DB_PATH", str(tmp_path / "missing.db"))
    body = client.get("/api/v1/cve/stats").json()
    assert body["data"]["available"] is False


def test_fingerprint_match(client, monkeypatch, db_path):
    monkeypatch.setattr(cve_router, "DB_PATH", db_path)
    r = client.post(
        "/api/v1/cve/fingerprint",
        json={"fingerprints": [{"vendor": "apache", "product": "http_server", "version": "2.4.49"}]},
    )
    body = r.json()
    assert body["code"] == 200
    ids = [m["cve_id"] for m in body["data"]["matches"]]
    assert "CVE-2021-41773" in ids
    assert body["data"]["matches"][0]["patterns"]


def test_fingerprint_503_without_db(client, monkeypatch, tmp_path):
    monkeypatch.setattr(cve_router, "DB_PATH", str(tmp_path / "missing.db"))
    r = client.post(
        "/api/v1/cve/fingerprint",
        json={"fingerprints": [{"vendor": "a", "product": "b"}]},
    )
    assert r.json()["code"] == 503


def test_fingerprint_validation_empty_list(client):
    r = client.post("/api/v1/cve/fingerprint", json={"fingerprints": []})
    assert r.status_code == 422


def test_detail_not_found(client, monkeypatch, db_path):
    monkeypatch.setattr(cve_router, "DB_PATH", db_path)
    body = client.get("/api/v1/cve/CVE-1999-0001").json()
    assert body["code"] == 404


def test_detail_found_with_patterns(client, monkeypatch, db_path):
    monkeypatch.setattr(cve_router, "DB_PATH", db_path)
    body = client.get("/api/v1/cve/CVE-2021-41773").json()
    assert body["code"] == 200
    assert body["data"]["cvss_score"] == 9.8
    assert body["data"]["patterns"][0]["pattern"] == "path_traversal"


def test_search_requires_query(client, monkeypatch, db_path):
    monkeypatch.setattr(cve_router, "DB_PATH", db_path)
    assert client.get("/api/v1/cve/search").json()["code"] == 400
    body = client.get("/api/v1/cve/search", params={"q": "traversal"}).json()
    assert body["code"] == 200 and body["data"]["results"]


def test_refresh_from_local_feed(client, monkeypatch, tmp_path):
    db = str(tmp_path / "refresh.db")
    monkeypatch.setattr(cve_router, "DB_PATH", db)
    body = client.post("/api/v1/cve/refresh", json={
        "nvdDir": FIXTURES,
        "cpeDir": FIXTURES,
        "kevPath": os.path.join(FIXTURES, "kev.json"),
        "epssPath": os.path.join(FIXTURES, "epss.csv"),
    }).json()
    assert body["code"] == 200, body
    assert os.path.exists(db)
    assert client.get("/api/v1/cve/stats").json()["data"]["available"] is True


def test_experience_by_cwe_without_db(client, monkeypatch, tmp_path):
    monkeypatch.setattr(cve_router, "DB_PATH", str(tmp_path / "missing.db"))
    body = client.post("/api/v1/cve/experience", json={"cwe": ["CWE-89"]}).json()
    assert body["code"] == 200
    assert body["data"]["patterns"][0]["pattern"] == "sqli"


def test_experience_requires_args(client):
    assert client.post("/api/v1/cve/experience", json={}).json()["code"] == 400
