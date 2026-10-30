"""Research chain reasoning tests."""
from app.research.chain import build_research_chain


def _f(cwe, endpoint="GET /x", cid="R-1", conf=80):
    return {"id": cid, "cwe": cwe, "endpoint": endpoint, "confidence": conf}


def test_read_file_to_credential_chain():
    r = build_research_chain([_f("CWE-22", "GET /download")])
    assert r["stats"]["nodes"] == 1
    assert any(g["to"] == "credential" for g in r["gaps"])


def test_two_step_chain_edges():
    r = build_research_chain([_f("CWE-22", "GET /download", "R-1"),
                              _f("CWE-798", "GET /config", "R-2")])
    assert r["stats"]["edges"] >= 1
    assert r["chains"]
    assert "read_file" in r["chains"][0]["capabilities"]
    assert "credential" in r["chains"][0]["capabilities"]


def test_sqli_to_credential_chain():
    r = build_research_chain([_f("CWE-89", "POST /search", "R-1"),
                              _f("CWE-798", "env", "R-2")])
    caps = {n["capability"] for n in r["nodes"]}
    assert "data_access" in caps and "credential" in caps
    assert any("data_access" in c["capabilities"] for c in r["chains"])


def test_rce_is_critical_impact():
    r = build_research_chain([_f("CWE-78", "GET /ping")])
    assert r["nodes"][0]["impact"] == "critical"
    assert r["mitre"]["rce"]


def test_upload_opportunity_from_surface():
    surface = {"endpoints": [{"id": "POST /upload/avatar", "path": "/upload/avatar"}]}
    r = build_research_chain([], surface=surface)
    assert any(o["capability"] == "write_file" for o in r["opportunities"])
    assert r["narrative"]


def test_empty_findings_have_narrative():
    r = build_research_chain([])
    assert r["nodes"] == []
    assert "尚无" in r["narrative"][0]
