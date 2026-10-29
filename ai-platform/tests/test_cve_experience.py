"""CP-7.3：CVE/CWE → 机制映射与召回排序单测。"""

from app.cve.experience import enrich, pattern_hints, rank_boost, recall_terms


def test_pattern_hints_sqli():
    hints = pattern_hints(["CWE-89"])
    assert hints[0]["pattern"] == "sqli"
    assert hints[0]["confidence"] == 0.9


def test_pattern_hints_dedup():
    hints = pattern_hints(["CWE-22", "CWE-23"])
    assert len(hints) == 1
    assert hints[0]["pattern"] == "path_traversal"


def test_pattern_hints_multiple_keep_order():
    hints = pattern_hints(["CWE-89", "CWE-79", "CWE-502"])
    assert [h["pattern"] for h in hints] == ["sqli", "xss", "deserialization"]


def test_pattern_hints_unknown_ignored():
    assert pattern_hints(["CWE-99999", "", None]) == []


def test_pattern_hints_case_insensitive():
    assert pattern_hints(["cwe-79"])[0]["pattern"] == "xss"


def test_recall_terms_contains_id_and_cwe():
    terms = recall_terms({"cve_id": "CVE-2021-41773", "cwe": "CWE-22"})
    assert "CVE-2021-41773" in terms
    assert "CWE-22" in terms
    assert "Path Traversal" in terms
    assert "path_traversal" in terms


def test_recall_terms_extra_and_dedup():
    terms = recall_terms({"cve_id": "CVE-2021-1", "cwe": ""}, extra=["apache", "apache"])
    assert terms.count("apache") == 1


def test_rank_boost_kev_and_epss():
    plain = rank_boost({"kev": 0, "epss": 0.0, "cvss_score": 0.0})
    boosted = rank_boost({"kev": 1, "epss": 0.5, "cvss_score": 9.8})
    assert plain == 0.0
    assert boosted > 1.0


def test_rank_boost_tolerates_bad_values():
    assert rank_boost({"kev": 1, "epss": "bad", "cvss_score": None}) == 1.0


def test_enrich_adds_fields():
    out = enrich({"cve_id": "CVE-2021-41773", "cwe": "CWE-22", "kev": 1, "epss": 0.9, "cvss_score": 9.8})
    assert set(out) >= {"patterns", "recall_terms", "rank_boost"}
    assert out["patterns"][0]["pattern"] == "path_traversal"
    assert out["rank_boost"] > 1.0
