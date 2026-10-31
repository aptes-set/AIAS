"""P6：失败分类 + 回归门禁。"""
from __future__ import annotations

from app.bench.failure_taxonomy import classify_failure, summarize
from app.bench.regression_gate import compare


def test_classify_failure_codes():
    assert classify_failure({"error": "egress_blocked: host not allowed"}).code == "egress_blocked"
    assert classify_failure({"pending_approval": {"id": 1}}).code == "approval_required"
    assert classify_failure({"status": 429}).code == "rate_limited"
    assert classify_failure({"status": 401}).code == "auth_failed"
    assert classify_failure({"error": "request timed out"}).code == "timeout"
    assert classify_failure({"error": "tool not implemented"}).code == "tool_missing"
    assert classify_failure({"error": "something odd"}).code == "unknown"


def test_failure_summary_retryable():
    items = [classify_failure({"status": 503}), classify_failure({"error": "timeout"}),
             classify_failure({"error": "out_of_scope"})]
    summary = summarize(items)
    assert summary["total"] == 3
    assert summary["retryable"] >= 2
    assert summary["by_code"]["target_error"] == 1


def test_regression_gate_passes_and_fails():
    baseline = {"b01": {"score": 0.8, "solved": 3}, "b02": 0.5}
    good = {"b01": {"score": 0.85, "solved": 3}, "b02": 0.5}
    assert compare(baseline, good).passed is True

    bad = {"b01": {"score": 0.7, "solved": 2}, "b02": 0.5}
    result = compare(baseline, bad)
    assert result.passed is False
    assert {r["metric"] for r in result.regressions} == {"b01.score", "b01.solved"}


def test_regression_gate_missing_metric_fails():
    result = compare({"x": 1, "y": 2}, {"x": 1})
    assert result.passed is False
    assert result.missing == ["y"]


def test_regression_gate_allows_configured_missing():
    assert compare({"x": 1, "y": 2}, {"x": 1}, allow_missing=["y"]).passed is True
