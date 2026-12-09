"""CP-7.4：kube-bench 结果归一化与降级单测。"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import pytest

from core.vuln_engine import kube_bench

REPORT = {
    "Controls": [
        {
            "id": "1",
            "version": "1.8",
            "node_type": "master",
            "tests": [
                {
                    "section": "1.1",
                    "results": [
                        {"test_number": "1.1.1", "test_desc": "API server pod spec file permissions", "status": "PASS"},
                        {"test_number": "1.1.2", "test_desc": "API server anonymous auth", "status": "FAIL",
                         "remediation": "Set --anonymous-auth=false"},
                        {"test_number": "1.1.3", "test_desc": "Admission control", "status": "WARN"},
                    ],
                }
            ],
        }
    ]
}


def test_normalize_counts():
    out = kube_bench.normalize_report(REPORT)
    assert out["counts"]["PASS"] == 1
    assert out["counts"]["FAIL"] == 1
    assert out["counts"]["WARN"] == 1


def test_normalize_findings_only_fail_warn():
    out = kube_bench.normalize_report(REPORT)
    ids = [f["id"] for f in out["findings"]]
    assert ids == ["1.1.2", "1.1.3"]
    assert out["findings"][0]["severity"] == "HIGH"
    assert out["findings"][1]["severity"] == "MEDIUM"


def test_finding_carries_remediation():
    out = kube_bench.normalize_report(REPORT)
    assert "anonymous-auth" in out["findings"][0]["remediation"]


def test_empty_report():
    out = kube_bench.normalize_report({})
    assert out["count"] == 0


def test_missing_binary_degrades(monkeypatch):
    monkeypatch.setattr(kube_bench, "_binary", lambda: None)
    out = kube_bench.run()
    assert out["error"] == "kube-bench not installed"


def test_run_parses_json(monkeypatch):
    monkeypatch.setattr(kube_bench, "_binary", lambda: "/usr/local/bin/kube-bench")
    monkeypatch.setattr(kube_bench, "_looks_like_node", lambda: True)
    monkeypatch.setattr(
        kube_bench, "_run",
        lambda args, timeout=300: {"exit_code": 1, "stdout": json.dumps(REPORT), "stderr": ""},
    )
    out = kube_bench.run()
    assert out["tool"] == "kube-bench"
    assert out["source"] == "node-live"
    assert out["count"] == 2


def test_run_invalid_json(monkeypatch):
    monkeypatch.setattr(kube_bench, "_binary", lambda: "/usr/local/bin/kube-bench")
    monkeypatch.setattr(kube_bench, "_looks_like_node", lambda: True)
    monkeypatch.setattr(kube_bench, "_run", lambda args, timeout=300: {"exit_code": 0, "stdout": "not json"})
    out = kube_bench.run()
    assert "invalid json" in out["error"]


def test_off_node_without_report_is_explicit_error(monkeypatch):
    """非节点容器里 kube-bench 会刷出假 FAIL：必须显式报错，不许当成功。"""
    monkeypatch.setattr(kube_bench, "_binary", lambda: "/usr/local/bin/kube-bench")
    monkeypatch.setattr(kube_bench, "_looks_like_node", lambda: False)
    monkeypatch.delenv(kube_bench.NODE_REPORT_ENV, raising=False)
    out = kube_bench.run()
    assert "必须在 Kubernetes 节点内运行" in out["error"]
    assert "count" not in out
