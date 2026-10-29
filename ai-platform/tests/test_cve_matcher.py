"""CP-7.2：指纹 → CVE 匹配单测（含区间、去重、误报抑制）。"""

import os

import pytest

from app.cve import CveStore, Fingerprint, fingerprint_from_cpe, match_fingerprints
from app.cve.store import build

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures", "cve")
FEED = os.path.join(FIXTURES, "nvdcve-2.0-2021.json")
CPE = os.path.join(FIXTURES, "nvdcpe-2.0-chunk-00001.json")
KEV = os.path.join(FIXTURES, "kev.json")
EPSS = os.path.join(FIXTURES, "epss.csv")


@pytest.fixture()
def store(tmp_path):
    path = str(tmp_path / "cve.db")
    build(path, nvd_files=[FEED], cpe_files=[CPE], kev_path=KEV, epss_path=EPSS)
    return CveStore(path)


def test_exact_version_match(store):
    res = match_fingerprints(store, [Fingerprint("apache", "http_server", "2.4.49")])
    ids = [m["cve_id"] for m in res["matches"]]
    assert ids[0] == "CVE-2021-41773"
    assert "CVE-2021-42013" in ids
    assert all(m["confidence_label"] == "exact" for m in res["matches"])


def test_exact_version_excludes_other_version(store):
    res = match_fingerprints(store, [Fingerprint("apache", "http_server", "2.4.50")])
    ids = [m["cve_id"] for m in res["matches"]]
    assert "CVE-2021-42013" in ids
    assert "CVE-2021-41773" not in ids


def test_range_match(store):
    res = match_fingerprints(store, [Fingerprint("acme", "widget", "1.2")])
    assert [m["cve_id"] for m in res["matches"]] == ["CVE-2021-99999"]
    assert res["matches"][0]["confidence_label"] == "range"


def test_range_excludes_outside(store):
    res = match_fingerprints(store, [Fingerprint("acme", "widget", "2.0")])
    assert res["matches"] == []
    assert res["unmatched"]


def test_min_confidence_filters_range(store):
    res = match_fingerprints(
        store, [Fingerprint("acme", "widget", "1.2")], min_confidence=1.0
    )
    assert res["matches"] == []


def test_min_cvss_filters(store):
    res = match_fingerprints(
        store, [Fingerprint("apache", "http_server", "2.4.49")], min_cvss=9.9
    )
    assert res["matches"] == []


def test_kev_only(store):
    res = match_fingerprints(
        store, [Fingerprint("apache", "http_server", "2.4.49")], kev_only=True
    )
    assert [m["cve_id"] for m in res["matches"]] == ["CVE-2021-41773"]
    assert res["matches"][0]["kev"] is True


def test_dedupe_across_fingerprints(store):
    fps = [
        Fingerprint("apache", "http_server", "2.4.49", source="banner"),
        Fingerprint("APACHE", "HTTP_SERVER", "2.4.49", source="cpe"),
    ]
    res = match_fingerprints(store, fps)
    ids = [m["cve_id"] for m in res["matches"]]
    assert len(ids) == len(set(ids))
    assert res["stats"]["fingerprints"] == 2


def test_score_sorted_desc(store):
    res = match_fingerprints(store, [Fingerprint("apache", "http_server", "2.4.49")])
    scores = [m["score"] for m in res["matches"]]
    assert scores == sorted(scores, reverse=True)


def test_limit_applied(store):
    res = match_fingerprints(
        store, [Fingerprint("apache", "http_server", "2.4.49")], limit=1
    )
    assert len(res["matches"]) == 1


def test_empty_vendor_unmatched(store):
    res = match_fingerprints(store, [Fingerprint("", "http_server", "2.4.49")])
    assert res["matches"] == []
    assert res["unmatched"][0]["reason"]


def test_fingerprint_from_cpe(store):
    fp = fingerprint_from_cpe("cpe:2.3:a:apache:http_server:2.4.49:*:*:*:*:*:*:*")
    assert fp.vendor == "apache" and fp.version == "2.4.49"
    res = match_fingerprints(store, [fp])
    assert res["matches"]


def test_fingerprint_from_wildcard_cpe(store):
    fp = fingerprint_from_cpe("cpe:2.3:a:acme:widget:*:*:*:*:*:*:*:*")
    assert fp.version == ""
    res = match_fingerprints(store, [fp], min_confidence=0.0)
    assert any(m["cve_id"] == "CVE-2021-99999" for m in res["matches"])


def test_by_fingerprint_reports_candidates(store):
    res = match_fingerprints(store, [Fingerprint("apache", "http_server", "2.4.49")])
    assert res["by_fingerprint"][0]["candidates"] >= 2
    assert res["by_fingerprint"][0]["hits"] >= 2


def test_patterns_attached_via_experience(store):
    from app.cve import enrich

    res = match_fingerprints(store, [Fingerprint("apache", "http_server", "2.4.49")])
    m = res["matches"][0]
    hinted = enrich({"cwe": ",".join(m["cwe"]), "kev": m["kev"], "epss": m["epss"], "cvss_score": m["cvss_score"]})
    assert hinted["patterns"]
