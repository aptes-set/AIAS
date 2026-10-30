"""Differential oracle and anomaly classification tests."""
from app.research.oracle import classify_anomaly, compare_responses


def resp(status=200, body="hello world", headers=None, elapsed=10):
    return {"status": status, "body": body, "headers": headers or {}, "elapsed_ms": elapsed}


def test_identical_response_is_not_anomaly():
    r = compare_responses(resp(), resp())
    assert r["anomaly"] is False
    assert r["score"] == 0


def test_sql_error_is_high_signal():
    r = compare_responses(resp(), resp(500, "You have an error in your SQL syntax near '1''"))
    assert r["anomaly"] is True
    assert any(s["type"] == "error_signature" and s.get("kind") == "sql" for s in r["signals"])
    hyps = classify_anomaly(r["signals"], family="sqli")
    assert hyps[0]["cwe"] == "CWE-89"
    assert hyps[0]["confidence"] >= 70


def test_path_content_signature():
    r = compare_responses(resp(), resp(200, "root:x:0:0:root:/root:/bin/bash\n"))
    kinds = {s.get("kind") for s in r["signals"]}
    assert "file" in kinds
    assert classify_anomaly(r["signals"])[0]["cwe"] == "CWE-22"


def test_reflection_marker():
    r = compare_responses(resp(), resp(200, '<div>sx9f3a-0001</div>'), marker="sx9f3a-0001")
    assert any(s["type"] == "reflection" for s in r["signals"])
    hyps = classify_anomaly(r["signals"], family="xss")
    assert hyps[0]["cwe"] == "CWE-79"


def test_encoded_reflection_scores_lower():
    raw = compare_responses(resp(), resp(200, "<div>sx9f3a</div>"), marker="sx9f3a")
    enc = compare_responses(resp(), resp(200, "<div>&lt;x&gt;</div>"), marker="sx9f3a")
    assert raw["score"] > enc["score"]


def test_length_delta():
    base = resp(200, "x" * 200)
    probe = resp(200, "y" * 900)
    r = compare_responses(base, probe)
    assert any(s["type"] == "length_delta" for s in r["signals"])


def test_timing_signal():
    base = resp(200, "ok", elapsed=50)
    probe = resp(200, "ok", elapsed=3500)
    r = compare_responses(base, probe)
    assert any(s["type"] == "timing" for s in r["signals"])


def test_sensitive_marker_leak():
    r = compare_responses(resp(200, "welcome"), resp(200, "email: victim@example.com"),
                          sensitive_markers=["victim@example.com"])
    assert any(s["type"] == "sensitive_leak" for s in r["signals"])
    assert any(h["cwe"] == "CWE-639" for h in classify_anomaly(r["signals"]))


def test_error_signature_not_fired_when_baseline_also_has_it():
    base = resp(500, "SQL syntax error")
    probe = resp(500, "SQL syntax error again")
    r = compare_responses(base, probe)
    assert not any(s["type"] == "error_signature" for s in r["signals"])


def test_status_class_change():
    r = compare_responses(resp(200), resp(302))
    assert any(s["type"] == "status_class_change" for s in r["signals"])


def test_template_error_classification():
    r = compare_responses(resp(), resp(500, "jinja2.exceptions.TemplateSyntaxError: unexpected '}'"))
    assert any(s.get("kind") == "template" for s in r["signals"])
    assert classify_anomaly(r["signals"])[0]["cwe"] == "CWE-1336"


def test_no_hypothesis_without_signal():
    assert classify_anomaly([]) == []
