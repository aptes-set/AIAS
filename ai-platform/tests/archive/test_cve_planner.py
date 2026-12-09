"""CP-7 × Planner：CVE 上下文注入分支规划单测。"""

import os

import pytest
from fastapi.testclient import TestClient

from app.agents import planning
from app.agents.cve_enrich import enrich_plan
from app.cve import CveStore
from app.cve.store import build
from app.main import app

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures", "cve")


@pytest.fixture()
def store(tmp_path):
    path = str(tmp_path / "cve.db")
    build(
        path,
        nvd_files=[os.path.join(FIXTURES, "nvdcve-2.0-2021.json")],
        cpe_files=[os.path.join(FIXTURES, "nvdcpe-2.0-chunk-00001.json")],
        kev_path=os.path.join(FIXTURES, "kev.json"),
        epss_path=os.path.join(FIXTURES, "epss.csv"),
    )
    return CveStore(path)


def _plan():
    return {"ok": True, "family": "lfi",
            "branches": [{"family": "lfi", "name": "lfi-traversal"}]}


def test_enrich_attaches_matches(store):
    out = enrich_plan(_plan(), [{"vendor": "apache", "product": "http_server", "version": "2.4.49"}], store=store)
    assert out["cve"]["available"] is True
    ids = [m["cve_id"] for m in out["cve"]["matches"]]
    assert "CVE-2021-41773" in ids
    assert "path_traversal" in out["cve"]["patterns"]


def test_enrich_adds_branch_hints(store):
    out = enrich_plan(_plan(), [{"vendor": "apache", "product": "http_server", "version": "2.4.49"}], store=store)
    hints = out["branches"][0]["cve_hints"]
    assert hints and hints[0]["cve_id"].startswith("CVE-")


def test_enrich_no_fingerprints_is_noop(store):
    out = enrich_plan(_plan(), [], store=store)
    assert "cve" not in out


def test_enrich_skips_invalid_fingerprint(store):
    out = enrich_plan(_plan(), [{"vendor": "", "product": "x"}], store=store)
    assert "cve" not in out


def test_enrich_missing_db_degrades(tmp_path):
    out = enrich_plan(_plan(), [{"vendor": "a", "product": "b"}], store=CveStore(str(tmp_path / "nope.db")))
    assert out["cve"]["available"] is False
    assert out["cve"]["reason"] == "CVE_DB_MISSING"


def test_enrich_never_raises_on_bad_store():
    class Broken:
        available = True

        def candidates(self, *a, **k):
            raise RuntimeError("boom")

    out = enrich_plan(_plan(), [{"vendor": "a", "product": "b"}], store=Broken())
    assert out["cve"]["available"] is False


def test_plan_passes_fingerprints_through(store, monkeypatch):
    monkeypatch.setattr("app.agents.cve_enrich.CveStore", lambda *a, **k: store)
    planned = planning.plan(
        "GET http://t/api/file?path=../../etc/passwd HTTP/1.1",
        family="lfi",
        fingerprints=[{"vendor": "apache", "product": "http_server", "version": "2.4.49"}],
    )
    assert planned["cve"]["available"] is True
    branch = planned["branches"][0]
    hints = branch["cve_hints"] if isinstance(branch, dict) else getattr(branch, "cve_hints", None)
    assert hints


def test_plan_without_fingerprints_has_no_cve_key(store, monkeypatch):
    monkeypatch.setattr("app.agents.cve_enrich.CveStore", lambda *a, **k: store)
    planned = planning.plan("GET http://t/api/file?path=../../etc/passwd HTTP/1.1", family="lfi")
    assert "cve" not in planned


def test_plan_api_returns_cve_block(store, monkeypatch):
    monkeypatch.setattr("app.agents.cve_enrich.CveStore", lambda *a, **k: store)
    client = TestClient(app)
    r = client.post(
        "/api/v1/agent/users/1/pentest/plan",
        json={
            "signal": "GET http://t/api/file?path=../../etc/passwd HTTP/1.1",
            "family": "lfi",
            "fingerprints": [{"vendor": "apache", "product": "http_server", "version": "2.4.49"}],
        },
    )
    body = r.json()
    assert body["code"] == 200
    assert body["data"]["cve"]["available"] is True
