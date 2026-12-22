"""W2：状态健康、SQLite 在线备份、临时恢复与损坏检测。"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from app.runtime.asset_ledger import AssetLedgerStore
from app.runtime.attack_matrix import MatrixLedger
from app.runtime.exploration_store import ExplorationStore
from app.runtime.matrix_runtime import MatrixLedgerStore
from app.runtime.state_ops import (
    STORE_SPECS, backup_state, health_check, restore_backup, verify_backup,
)
from app.runtime.task_assets import TaskAssetStore
from app.runtime.task_constraints import ConstraintStore
from app.runtime.task_goals import TaskGoalStore
from app.runtime.task_views import TaskScopeStore
from app.runtime.verification_store import VerificationStore

ROOT = Path(__file__).resolve().parents[2]


def _make_state(root: Path) -> dict[str, str]:
    root.mkdir(parents=True, exist_ok=True)
    paths = {spec.key: str(root / spec.default_name) for spec in STORE_SPECS}
    asset = AssetLedgerStore(paths["asset_ledger"])
    asset.save({"version": 1, "assets": [{"id": 1, "host": "app.example"}]})
    asset.close()
    exploration = ExplorationStore(paths["exploration"])
    exploration.save("task-1", {"version": 1, "nodes": [{"id": "i1"}]})
    exploration.close()
    matrix = MatrixLedgerStore(path=paths["matrix"])
    matrix.mutate("task-1", lambda ledger, meta: (
        True, "seeded", MatrixLedger(budget=2.0)))
    verifications = VerificationStore(paths["verification"])
    verifications.save({
        "task_id": "task-1", "finding_key": "fnd_0123456789ab",
        "title": "IDOR", "status": "confirmed", "verdict": "confirmed",
        "confidence": 0.9, "evidence_ref": "obs_0123456789abcdef",
        "read_only": True, "calls": [{"ok": True}],
    })
    goals = TaskGoalStore(path=paths["task_goals"])
    goals.add_goal("task-1", "check authorization boundary")
    assets = TaskAssetStore(path=paths["task_assets"])
    assets.attach("task-1", [1])
    constraints = ConstraintStore(path=paths["task_constraints"])
    constraints.add_constraint("task-1", "allow", "only staging")
    scope = TaskScopeStore(path=paths["task_scope"])
    scope.add_scope("task-1", "domain", "app.example", "in scope")
    return paths


def test_health_reports_paths_integrity_schema_and_rows(tmp_path):
    paths = _make_state(tmp_path)
    report = health_check(paths)
    assert report["ok"] is True, report
    assert report["failed"] == []
    by_key = {item["key"]: item for item in report["stores"]}
    for key in ("asset_ledger", "exploration", "matrix", "verification"):
        entry = by_key[key]
        assert entry["path"] == paths[key]
        assert entry["writable"] is True
        assert entry["integrity"] == "ok"
        assert entry["schema"]["user_version"] == 0
        assert entry["schema"]["rows"]
        assert entry["schema"]["expected_table_present"] is True
    for key in ("task_goals", "task_assets", "task_constraints", "task_scope"):
        entry = by_key[key]
        assert entry["healthy"] is True and entry["task_count"] == 1
        assert entry["row_count"] == 1


def test_health_detects_corrupt_sqlite_and_cli_exits_nonzero(tmp_path):
    paths = _make_state(tmp_path)
    Path(paths["exploration"]).write_bytes(b"this is not a sqlite database")
    report = health_check(paths)
    assert report["ok"] is False
    assert "exploration" in report["failed"]
    bad = next(item for item in report["stores"] if item["key"] == "exploration")
    assert bad["healthy"] is False and bad.get("error")

    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "runtime_state_health.py"),
         "--data-dir", str(tmp_path)],
        cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=60,
    )
    assert proc.returncode != 0
    payload = json.loads(proc.stdout)
    assert payload["ok"] is False and "exploration" in payload["failed"]


def test_backup_uses_online_copy_manifest_sha_and_does_not_touch_original(tmp_path):
    paths = _make_state(tmp_path / "live")
    import hashlib

    before = {key: hashlib.sha256(Path(path).read_bytes()).hexdigest()
              for key, path in paths.items()}
    backup_dir = tmp_path / "backup"
    manifest = backup_state(backup_dir, paths)

    assert manifest["complete"] is True
    assert len(manifest["entries"]) == len(STORE_SPECS)
    assert all(not entry.get("skipped") for entry in manifest["entries"])
    assert all(len(entry["sha256"]) == 64 for entry in manifest["entries"])
    assert (backup_dir / "manifest.json").is_file()
    assert (backup_dir / "manifest.sha256").is_file()
    assert verify_backup(backup_dir)["ok"] is True
    # 原库字节未变：backup API 是只读读取源库。
    after = {key: hashlib.sha256(Path(path).read_bytes()).hexdigest()
             for key, path in paths.items()}
    assert after == before


def test_restore_to_temp_dir_preserves_key_data_and_health(tmp_path):
    paths = _make_state(tmp_path / "live")
    backup_dir = tmp_path / "backup"
    backup_state(backup_dir, paths)
    target = tmp_path / "restored"
    result = restore_backup(backup_dir, target)

    assert result["ok"] is True, result
    assert result["health"]["ok"] is True
    restored = result["restored"]
    assert AssetLedgerStore(restored["asset_ledger"]).load()["assets"][0]["host"] == "app.example"
    assert ExplorationStore(restored["exploration"]).load("task-1")["nodes"][0]["id"] == "i1"
    assert MatrixLedgerStore(path=restored["matrix"]).read("task-1")[0].budget_total == 2.0
    verification = VerificationStore(restored["verification"])
    assert verification.count("task-1") == 1
    assert verification.list_for_task("task-1")[0]["verdict"] == "confirmed"
    assert json.loads(Path(restored["task_goals"]).read_text(encoding="utf-8"))[
        "tasks"]["task-1"]["goals"][0]["text"] == "check authorization boundary"
    assert json.loads(Path(restored["task_assets"]).read_text(encoding="utf-8"))[
        "tasks"]["task-1"] == [1]


def test_backup_cli_round_trip(tmp_path):
    live = tmp_path / "live"
    _make_state(live)
    backup_dir = tmp_path / "cli-backup"
    restored = tmp_path / "cli-restored"
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "runtime_state_backup.py"),
         "backup", "--data-dir", str(live), "--output", str(backup_dir)],
        cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    manifest = json.loads(proc.stdout)
    assert manifest["complete"] is True
    proc2 = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "runtime_state_backup.py"),
         "restore", "--backup-dir", str(backup_dir), "--target", str(restored)],
        cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=60,
    )
    assert proc2.returncode == 0, proc2.stderr
    payload = json.loads(proc2.stdout)
    assert payload["ok"] is True and payload["health"]["failed"] == []
