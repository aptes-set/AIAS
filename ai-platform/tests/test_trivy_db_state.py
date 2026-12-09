"""N-20：trivy 漏洞库自检 + 结果元数据的离线单测。

核心不变式：**缺库/过期时的空结果不能当成"0 漏洞"**。
"""
from __future__ import annotations

import json
import os
import time

import pytest

from app.runtime import trivy_db


def _make_db(root, *, age_days: float = 0.0, size: int = 1024) -> "os.PathLike":
    db_dir = root / "db"
    db_dir.mkdir(parents=True, exist_ok=True)
    db = db_dir / "trivy.db"
    db.write_bytes(b"x" * size)
    stamp = time.time() - age_days * 86400
    os.utime(db, (stamp, stamp))
    (db_dir / "metadata.json").write_text(json.dumps({"Version": 2, "NextUpdate": "x"}),
                                          encoding="utf-8")
    return db


# ---------------------------------------------------------------- db_state


def test_db_state_missing_reports_hint(tmp_path):
    state = trivy_db.db_state(tmp_path)
    assert state["present"] is False
    assert "trivy db 不存在" in state["reason"]
    assert "download-db-only" in state["hint"]


def test_db_state_present_and_fresh(tmp_path):
    _make_db(tmp_path, age_days=0)
    state = trivy_db.db_state(tmp_path)
    assert state["present"] is True
    assert state["age_days"] == 0
    assert state["stale"] is False
    assert state["size_bytes"] == 1024
    assert state["metadata"]["Version"] == 2


def test_db_state_stale_after_ten_days(tmp_path):
    _make_db(tmp_path, age_days=10.2)
    state = trivy_db.db_state(tmp_path)
    assert state["present"] is True
    assert state["age_days"] >= 9
    assert state["stale"] is True


def test_db_state_ignores_empty_file(tmp_path):
    (tmp_path / "db").mkdir()
    (tmp_path / "db" / "trivy.db").write_bytes(b"")
    state = trivy_db.db_state(tmp_path)
    assert state["present"] is False


def test_cache_candidates_put_override_first(monkeypatch):
    monkeypatch.setenv("TRIVY_CACHE_OVERRIDE", "/custom/override")
    monkeypatch.setattr(trivy_db, "CACHE_CANDIDATES",
                        ("/custom/override", "/app/.trivy-cache"))
    assert trivy_db.cache_candidates()[0] == "/custom/override"


# ---------------------------------------------------------------- decorate


def test_decorate_image_without_db_is_degraded_not_zero_vulns(tmp_path):
    out = trivy_db.decorate({"findings": [], "count": 0}, target_type="image",
                            cache_dir=tmp_path)
    assert out["ok"] is False
    assert out["degraded"] is True
    assert out["error"] == "tool_degraded"
    assert out["count"] == 0
    assert "漏洞库缺失" in out["reason"]
    assert "download-db-only" in out["reason"]
    assert out["db"]["present"] is False
    assert out["db"]["required"] is True


def test_decorate_image_with_fresh_db_keeps_findings(tmp_path):
    _make_db(tmp_path, age_days=1)
    payload = {"findings": [{"id": "CVE-2021-44228", "severity": "CRITICAL"}], "count": 1}
    out = trivy_db.decorate(payload, target_type="image", cache_dir=tmp_path)
    assert out["ok"] is True
    assert out["degraded"] is False
    assert out["count"] == 1
    assert out["cve_count"] == 1
    assert out["db_age_days"] == 1
    assert "warning" not in out


def test_decorate_image_with_stale_db_warns_but_returns_results(tmp_path):
    _make_db(tmp_path, age_days=10)
    payload = {"findings": [{"id": "CVE-2020-1", "severity": "HIGH"}], "count": 1}
    out = trivy_db.decorate(payload, target_type="image", cache_dir=tmp_path)
    assert out["ok"] is True
    assert out["db_age_days"] >= 9
    assert "已过期" in out["warning"]
    assert out["count"] == 1


def test_decorate_stale_empty_result_is_degraded(tmp_path):
    """库过期 + 0 条发现：不能报"干净"（可能只是库太旧）。"""
    _make_db(tmp_path, age_days=30)
    out = trivy_db.decorate({"findings": [], "count": 0}, target_type="image",
                            cache_dir=tmp_path)
    assert out["ok"] is False
    assert out["degraded"] is True
    assert "无法确认 0 漏洞" in out["reason"]


def test_decorate_fs_scan_does_not_need_db(tmp_path):
    out = trivy_db.decorate({"findings": [{"id": "DS002", "severity": "HIGH"}], "count": 1},
                            target_type="config", cache_dir=tmp_path)
    assert out["ok"] is True
    assert out["db"]["required"] is False


def test_decorate_missing_binary_is_degraded(tmp_path):
    _make_db(tmp_path)
    out = trivy_db.decorate({"error": "trivy not installed"}, target_type="image",
                            cache_dir=tmp_path)
    assert out["ok"] is False
    assert out["error"] == "tool_degraded"


def test_db_ready_helper(tmp_path):
    assert trivy_db.db_ready(tmp_path) is False
    _make_db(tmp_path)
    assert trivy_db.db_ready(tmp_path) is True


# ---------------------------------------------------------------- startup check


def test_startup_check_writes_state_file(tmp_path):
    _make_db(tmp_path / "cache", age_days=0)
    state_file = tmp_path / "state.json"
    state = trivy_db.startup_check(force=True, state_file=state_file,
                                   cache_dir=tmp_path / "cache")
    assert state["present"] is True
    payload = json.loads(state_file.read_text(encoding="utf-8"))
    assert payload["state"]["present"] is True
    assert payload["checked_at"]
    assert "pid" in payload


def test_startup_check_records_missing_db(tmp_path):
    state_file = tmp_path / "state.json"
    state = trivy_db.startup_check(force=True, state_file=state_file,
                                   cache_dir=tmp_path / "empty")
    assert state["present"] is False
    payload = json.loads(state_file.read_text(encoding="utf-8"))
    assert payload["state"]["present"] is False


def test_scan_refuses_image_scan_without_db(tmp_path):
    """db 缺失时不该白跑一次 300s 的 trivy：直接 degraded 并说明原因。"""
    out = trivy_db.scan("node:14", target_type="image", cache_dir=tmp_path / "none",
                        state_file=tmp_path / "state.json")
    assert out["ok"] is False
    assert out["error"] == "tool_degraded"
    assert out["findings"] == []
    assert "download-db-only" in out["reason"]


@pytest.mark.parametrize("kind", ["image", "fs", "config"])
def test_decorate_sets_db_metadata_always(tmp_path, kind):
    _make_db(tmp_path)
    out = trivy_db.decorate({"findings": [{"id": "CVE-2024-1", "severity": "LOW"}],
                             "count": 1}, target_type=kind, cache_dir=tmp_path)
    assert out["db"]["path"].endswith("trivy.db")
    assert out["db_age_days"] == 0
    assert out["db"]["max_age_days"] == trivy_db.MAX_AGE_DAYS
