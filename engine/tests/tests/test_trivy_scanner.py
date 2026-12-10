"""CP-7.4：trivy 结果归一化与工具缺失降级单测。"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import pytest

from core.vuln_engine import trivy_scanner


@pytest.fixture(autouse=True)
def _db_present(monkeypatch):
    """N-37：镜像默认不带 trivy 库，单测默认"库已挂好"。

    否则 scan_image 会在库自检处直接返回 tool_degraded，所有解析类用例都不成立
    （缺库那条路径由 test_missing_db_degrades_instead_of_zero_vulns 单独覆盖）。
    真实实现留在 ``_db_ready_real`` 上，供 _db_ready 自身的用例使用。
    """
    real = trivy_scanner._db_ready
    monkeypatch.setattr(trivy_scanner, "_db_ready",
                        lambda cache_dir=trivy_scanner.DEFAULT_CACHE: True)
    monkeypatch.setattr(trivy_scanner, "_db_ready_real", real, raising=False)


REPORT = {
    "SchemaVersion": 2,
    "Results": [
        {
            "Target": "nginx:1.25 (debian 12.5)",
            "Type": "debian",
            "Vulnerabilities": [
                {
                    "VulnerabilityID": "CVE-2024-1111",
                    "PkgName": "openssl",
                    "InstalledVersion": "3.0.11",
                    "FixedVersion": "3.0.13",
                    "Severity": "HIGH",
                    "Title": "openssl flaw",
                    "PrimaryURL": "https://nvd.nist.gov/vuln/detail/CVE-2024-1111",
                },
                {
                    "VulnerabilityID": "CVE-2024-2222",
                    "PkgName": "zlib",
                    "InstalledVersion": "1.2.13",
                    "Severity": "LOW",
                },
            ],
        },
        {
            "Target": "Dockerfile",
            "Type": "dockerfile",
            "Misconfigurations": [
                {
                    "ID": "DS002",
                    "Severity": "MEDIUM",
                    "Title": "Image user should not be root",
                    "Message": "Specify a non-root user",
                }
            ],
        },
    ],
}


def test_normalize_vulnerabilities():
    out = trivy_scanner.normalize_report(REPORT)
    assert out["count"] == 3
    first = out["findings"][0]
    assert first["id"] == "CVE-2024-1111"
    assert first["package"] == "openssl"
    assert first["fixed"] == "3.0.13"


def test_normalize_misconfig():
    out = trivy_scanner.normalize_report(REPORT)
    mis = [f for f in out["findings"] if f["type"] == "misconfig"]
    assert mis and mis[0]["id"] == "DS002"


def test_by_severity_counts():
    out = trivy_scanner.normalize_report(REPORT)
    assert out["by_severity"]["HIGH"] == 1
    assert out["by_severity"]["LOW"] == 1
    assert out["by_severity"]["MEDIUM"] == 1


def test_empty_report():
    out = trivy_scanner.normalize_report({})
    assert out["count"] == 0 and out["findings"] == []


def test_missing_binary_degrades(monkeypatch):
    monkeypatch.setattr(trivy_scanner, "_binary", lambda: None)
    out = trivy_scanner.scan_image("nginx:1.25")
    assert out["error"] == "trivy not installed"


def test_scan_image_parses_json(monkeypatch):
    monkeypatch.setattr(trivy_scanner, "_binary", lambda: "/usr/local/bin/trivy")
    monkeypatch.setattr(
        trivy_scanner,
        "_run",
        lambda args, timeout=300: {"exit_code": 0, "stdout": json.dumps(REPORT), "stderr": ""},
    )
    out = trivy_scanner.scan_image("nginx:1.25")
    assert out["count"] == 3
    assert out["target"] == "nginx:1.25"


def test_scan_invalid_json(monkeypatch):
    monkeypatch.setattr(trivy_scanner, "_binary", lambda: "/usr/local/bin/trivy")
    monkeypatch.setattr(trivy_scanner, "_run", lambda args, timeout=300: {"exit_code": 0, "stdout": "oops"})
    out = trivy_scanner.scan_image("x")
    assert "invalid json" in out["error"]


def test_missing_db_degrades_instead_of_zero_vulns(monkeypatch):
    """N-37/N-20：镜像默认不带库 -> 必须显式 [DEGRADED]，不能返回 0 漏洞。

    判定点是 scan_image 的库自检：缺库时连 trivy 都不调用（调用必然只得到
    "db not found" 或空列表），直接 ok=false + error=tool_degraded + count=0。
    """
    monkeypatch.setattr(trivy_scanner, "_binary", lambda: "/usr/local/bin/trivy")
    monkeypatch.setattr(trivy_scanner, "_db_ready", lambda cache_dir=None: False)
    calls = {"n": 0}

    def fake_run(args, timeout=300):
        calls["n"] += 1
        return {"exit_code": 0, "stdout": "{}"}

    monkeypatch.setattr(trivy_scanner, "_run", fake_run)
    out = trivy_scanner.scan_image("nginx:1.25", cache_dir="/tmp/no-db")
    assert out["ok"] is False
    assert out["degraded"] is True
    assert out["error"] == "tool_degraded"
    assert out["count"] == 0 and out["findings"] == []
    assert calls["n"] == 0
    assert "db" in out["reason"].lower()


def test_db_ready_rejects_empty_or_missing_file(tmp_path):
    """0 字节 trivy.db 等于没库（下到一半被杀 / 挂空目录）。"""
    real = trivy_scanner._db_ready_real
    assert real(str(tmp_path)) is False
    db_dir = tmp_path / "db"
    db_dir.mkdir()
    (db_dir / "trivy.db").write_bytes(b"")
    assert real(str(tmp_path)) is False
    (db_dir / "trivy.db").write_bytes(b"x" * 16)
    assert real(str(tmp_path)) is True


def test_scan_args_force_offline(monkeypatch):
    captured = {}

    def fake_run(args, timeout=300):
        captured["args"] = args
        return {"exit_code": 0, "stdout": "{}"}

    monkeypatch.setattr(trivy_scanner, "_binary", lambda: "/usr/local/bin/trivy")
    monkeypatch.setattr(trivy_scanner, "_run", fake_run)
    trivy_scanner.scan_image("nginx:1.25", cache_dir="/tmp/cache")
    args = captured["args"]
    assert "--skip-db-update" in args
    assert "--skip-java-db-update" in args
    assert "/tmp/cache" in args


def test_scan_image_uses_image_subcommand_and_positional_ref(monkeypatch):
    """回归：trivy 0.76 已移除 --image-ref，且需要 image 子命令。"""
    captured = {}

    def fake_run(args, timeout=300):
        captured["args"] = args
        return {"exit_code": 0, "stdout": "{}"}

    monkeypatch.setattr(trivy_scanner, "_binary", lambda: "/usr/local/bin/trivy")
    monkeypatch.setattr(trivy_scanner, "_run", fake_run)
    trivy_scanner.scan_image("nginx:1.25", insecure=True)
    args = captured["args"]
    assert args[1] == "image"
    assert "nginx:1.25" in args
    assert "--image-ref" not in args
    assert "--insecure" in args


def test_scan_config_uses_misconfig_scanner(monkeypatch):
    captured = {}

    def fake_run(args, timeout=300):
        captured["args"] = args
        return {"exit_code": 0, "stdout": "{}"}

    monkeypatch.setattr(trivy_scanner, "_binary", lambda: "/usr/local/bin/trivy")
    monkeypatch.setattr(trivy_scanner, "_run", fake_run)
    trivy_scanner.scan_config("/app/manifests")
    assert "misconfig" in captured["args"]
    assert captured["args"][1] == "fs"
