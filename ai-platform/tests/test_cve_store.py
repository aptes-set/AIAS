"""CP-7.1：SQLite 缓存构建与查询单测（全部用本地 fixture，离线）。"""

import os

import pytest

from app.cve import CveStore
from app.cve.store import build

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures", "cve")
FEED = os.path.join(FIXTURES, "nvdcve-2.0-2021.json")
CPE = os.path.join(FIXTURES, "nvdcpe-2.0-chunk-00001.json")
KEV = os.path.join(FIXTURES, "kev.json")
EPSS = os.path.join(FIXTURES, "epss.csv")


@pytest.fixture()
def db(tmp_path):
    path = str(tmp_path / "cve.db")
    info = build(path, nvd_files=[FEED], cpe_files=[CPE], kev_path=KEV, epss_path=EPSS)
    return path, info


def test_build_counts(db):
    _, info = db
    assert info["cve_count"] == 4
    assert info["cpe_match_count"] >= 4
    assert info["cpe_products_scanned"] == 2


def test_build_applies_kev(db):
    path, info = db
    assert info["kev_count"] == 1
    assert CveStore(path).get("CVE-2021-41773")["kev"] == 1


def test_build_applies_epss(db):
    path, _ = db
    row = CveStore(path).get("CVE-2021-41773")
    assert row["epss"] == pytest.approx(0.99999, abs=1e-6)


def test_get_cve_detail(db):
    path, _ = db
    row = CveStore(path).get("cve-2021-41773")  # 大小写不敏感
    assert row["cve_id"] == "CVE-2021-41773"
    assert row["cvss_score"] == 9.8
    assert row["cpe_matches"]


def test_get_missing_returns_none(db):
    path, _ = db
    assert CveStore(path).get("CVE-1999-0001") is None


def test_candidates_by_vendor_product(db):
    path, _ = db
    rows = CveStore(path).candidates("Apache", "HTTP Server")
    ids = {r["cve_id"] for r in rows}
    assert ids == {"CVE-2021-41773", "CVE-2021-42013"}


def test_candidates_empty_names(db):
    path, _ = db
    store = CveStore(path)
    assert store.candidates("", "x") == []
    assert store.candidates("x", "") == []


def test_search_by_keyword(db):
    path, _ = db
    rows = CveStore(path).search("path traversal")
    assert any(r["cve_id"] == "CVE-2021-41773" for r in rows)


def test_kev_only(db):
    path, _ = db
    rows = CveStore(path).kev_only()
    assert [r["cve_id"] for r in rows] == ["CVE-2021-41773"]


def test_stats_available(db):
    path, _ = db
    stats = CveStore(path).stats()
    assert stats["available"] is True
    assert stats["cve_count"] == 4


def test_stats_unavailable(tmp_path):
    stats = CveStore(str(tmp_path / "nope.db")).stats()
    assert stats["available"] is False


def test_rejected_status_preserved(db):
    path, _ = db
    row = CveStore(path).get("CVE-2021-88888")
    assert row["status"] == "Rejected"
