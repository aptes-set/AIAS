"""P12-D 单测：机制库治理 + 攻击链 + 云原生归一化 + MCP 策略（全部离线）。"""
from __future__ import annotations

from dataclasses import replace

from app.agent.platform_tools import (
    normalize_kube_bench,
    normalize_trivy,
    select_mcp_call,
)
from app.mechanisms.catalog import load_catalog, normalize_mechanism, select_mechanisms
from app.mechanisms.chain import build_chain

CATALOG = load_catalog()


# ------------------------------------------------------------------ 机制库
def test_catalog_loads_governed_entries():
    assert len(CATALOG) >= 10
    assert all(0 <= m.trust_level <= 100 for m in CATALOG)
    assert any(m.conflict_group for m in CATALOG)


def test_normalize_rejects_missing_fields():
    import pytest

    with pytest.raises(ValueError):
        normalize_mechanism({"name": "no id"})


def test_acl_mechanism_hidden_from_public_tenant():
    public = select_mechanisms(CATALOG, domain="cloud")
    acme = select_mechanisms(CATALOG, domain="cloud", tenant="acme")
    assert any(d["reason"] == "acl" for d in public["dropped"])
    assert not any(d["reason"] == "acl" for d in acme["dropped"])


def test_low_trust_suppressed_by_conflict_group():
    out = select_mechanisms(CATALOG, signal="jwt")
    ids = [m["id"] for m in out["mechanisms"]]
    assert "jwt_kid_traversal" in ids
    assert "jwt_alg_none" not in ids
    assert any(d["reason"] == "suppressed_by_trust" for d in out["dropped"])
    assert any(c["group"] == "jwt-forgery" for c in out["conflicts"])


def test_expired_mechanism_not_returned():
    expired = replace(CATALOG[0], updated_at="2020-01-01T00:00:00Z", ttl_days=30)
    out = select_mechanisms([expired])
    assert out["count"] == 0
    assert out["dropped"][0]["reason"] == "expired"


def test_min_trust_filter():
    out = select_mechanisms(CATALOG, domain="web", min_trust=86)
    assert out["count"] >= 1
    assert all(m["trust_level"] >= 86 for m in out["mechanisms"])


# ------------------------------------------------------------------ 攻击链
CONFIRMED = [
    {"id": "f1", "title": "JWT kid 目录遍历重签", "status": "confirmed",
     "evidence_ids": ["e1"], "mechanism": "jwt_kid_traversal", "severity": "high"},
    {"id": "f2", "title": "上传双扩展名", "status": "confirmed",
     "evidence_ids": ["e2"], "mechanism": "upload_double_extension", "severity": "critical"},
]


def test_chain_builds_from_confirmed_findings():
    out = build_chain(CONFIRMED, CATALOG, target="http://lab")
    assert out["ok"] is True
    assert out["chain"]["length"] == 2
    assert all(step["evidence_ids"] for step in out["chain"]["steps"])
    assert all(step["attack"] for step in out["chain"]["steps"])


def test_chain_refuses_unconfirmed():
    out = build_chain([{"id": "x", "title": "疑似", "status": "candidate",
                        "evidence_ids": ["e"]}], CATALOG)
    assert out["ok"] is False
    assert out["error"] == "no_confirmed_findings"
    assert out["rejected"][0]["reason"].startswith("status=")


def test_chain_refuses_missing_evidence():
    out = build_chain([{"id": "x", "title": "确认但无证据", "status": "confirmed",
                        "evidence_ids": []}], CATALOG)
    assert out["ok"] is False
    assert "no evidence_ids" in out["rejected"][0]["reason"]


def test_chain_reports_precondition_gaps():
    out = build_chain(CONFIRMED, CATALOG, target="http://lab")
    assert isinstance(out["chain"]["gaps"], list)
    assert out["next_targets"]


# ------------------------------------------------------------- 云原生归一化
def test_trivy_missing_binary_is_degraded():
    out = normalize_trivy({"error": "trivy not installed", "tool": "trivy"})
    assert out["degraded"] is True
    assert "not installed" in out["reason"]


def test_trivy_findings_normalized():
    payload = {"Results": [{
        "Target": "nginx:1.25",
        "Vulnerabilities": [{"VulnerabilityID": "CVE-2024-0001", "Title": "RCE",
                             "Severity": "HIGH", "PkgName": "openssl"}],
        "Misconfigurations": [{"ID": "DS002", "Title": "root user",
                               "Severity": "MEDIUM", "CauseMetadata": {"StartLine": 3}}],
    }]}
    out = normalize_trivy(payload)
    assert out["degraded"] is False
    assert out["count"] == 2
    assert out["by_severity"] == {"high": 1, "medium": 1}


def test_kube_bench_missing_binary_is_degraded():
    out = normalize_kube_bench({"error": "kube-bench not installed"})
    assert out["degraded"] is True


def test_kube_bench_checks_normalized():
    payload = {"Controls": [{"tests": [{"results": [
        {"test_number": "1.1.1", "test_desc": "kubelet config", "status": "FAIL"},
        {"test_number": "1.1.2", "test_desc": "api server", "status": "PASS"},
    ]}]}]}
    out = normalize_kube_bench(payload)
    assert out["degraded"] is False
    assert out["count"] == 2
    assert out["fail_count"] == 1


# ---------------------------------------------------------------- MCP 策略
SERVERS = {"fixture": {"name": "fixture", "command": ["python", "x.py"],
                       "allow": ["echo"], "timeout": 5.0}}


def test_mcp_allows_listed_tool():
    conf, reason = select_mcp_call(SERVERS, "fixture", "echo")
    assert conf is not None and reason == "ok"


def test_mcp_denies_unlisted_tool():
    conf, reason = select_mcp_call(SERVERS, "fixture", "shell_exec")
    assert conf is None
    assert "not allowed" in reason


def test_mcp_denies_unknown_server():
    conf, reason = select_mcp_call(SERVERS, "nope", "echo")
    assert conf is None
    assert "不在白名单" in reason


def test_mcp_fail_closed_without_config():
    conf, reason = select_mcp_call({}, "fixture", "echo")
    assert conf is None
    assert "fail-closed" in reason
