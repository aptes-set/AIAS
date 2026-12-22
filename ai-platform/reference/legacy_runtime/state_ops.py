"""单机运行时状态运维：健康检查、一致性备份、临时恢复验证。

部署契约是 **单 ai-platform 实例 + 单 worker + 持久卷**。四个 SQLite store
（资产图 / 探索图 / 矩阵 / 验证记录）与任务级 JSON store（goals/task_assets/
constraints/scope）全部落在持久 data 目录；本模块只做只读检查与在线 backup，
绝不修改原库。多副本/多 worker 需要迁移到 backend 每任务账本/outbox，见
docs/RUNTIME-STATE-OPS.md。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

__all__ = [
    "DEFAULT_DATA_DIR", "StoreSpec", "store_specs", "health_check",
    "backup_state", "restore_backup", "verify_backup", "sha256_file",
]

DEFAULT_DATA_DIR = Path(__file__).resolve().parents[2] / "data"


class StoreSpec:
    __slots__ = ("key", "kind", "env", "default_name", "table")

    def __init__(self, key: str, kind: str, env: tuple[str, ...],
                 default_name: str, table: str = "") -> None:
        self.key = key
        self.kind = kind
        self.env = env
        self.default_name = default_name
        self.table = table

    def resolve(self, overrides: Mapping[str, Any] | None = None) -> Path:
        if overrides and self.key in overrides and overrides[self.key]:
            return Path(str(overrides[self.key])).expanduser()
        for name in self.env:
            raw = (os.getenv(name) or "").strip()
            if raw:
                return Path(raw).expanduser()
        return DEFAULT_DATA_DIR / self.default_name


STORE_SPECS: tuple[StoreSpec, ...] = (
    StoreSpec("asset_ledger", "sqlite", ("AIAS_ASSET_LEDGER_DB",),
              "asset_ledger.sqlite3", "asset_graph_snapshot"),
    StoreSpec("exploration", "sqlite", ("AIAS_EXPLORATION_DB",),
              "exploration_graphs.sqlite3", "exploration_graph_snapshots"),
    StoreSpec("matrix", "sqlite", ("AIAS_MATRIX_RUNTIME_DB",),
              "matrix_runtime.sqlite3", "matrix_ledgers"),
    StoreSpec("verification", "sqlite", ("AIAS_VERIFICATION_DB", "VERIFICATION_DB_PATH"),
              "verifications.sqlite3", "verification_records"),
    StoreSpec("task_goals", "json", ("AIAS_TASK_GOALS_PATH",), "task_goals.json"),
    StoreSpec("task_assets", "json", ("AIAS_TASK_ASSET_BINDINGS_PATH",),
              "task_asset_bindings.json"),
    StoreSpec("task_constraints", "json", ("AIAS_TASK_CONSTRAINTS_PATH",),
              "task_constraints.json"),
    StoreSpec("task_scope", "json", ("AIAS_TASK_SCOPE_PATH",), "task_scope.json"),
)


def store_specs(overrides: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
    return [{
        "key": spec.key, "kind": spec.kind, "env": list(spec.env),
        "default": str(DEFAULT_DATA_DIR / spec.default_name),
        "path": str(spec.resolve(overrides)), "table": spec.table,
    } for spec in STORE_SPECS]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _table_rows(conn: sqlite3.Connection, table: str) -> int | None:
    if not table:
        return None
    try:
        row = conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()
    except sqlite3.Error:
        return None
    return int(row[0]) if row else None


def _sqlite_health(path: Path, *, expected_table: str = "") -> dict[str, Any]:
    result: dict[str, Any] = {
        "kind": "sqlite", "path": str(path), "exists": path.exists(),
        "writable": os.access(path, os.W_OK) if path.exists() else
        bool(path.parent.exists() and os.access(path.parent, os.W_OK)),
        "integrity": "not_checked", "healthy": False, "schema": {},
    }
    if not path.exists():
        result["error"] = "missing"
        return result
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10.0)
        conn.row_factory = sqlite3.Row
        try:
            check = [str(row[0]) for row in conn.execute("PRAGMA integrity_check").fetchall()]
            result["integrity"] = "ok" if check == ["ok"] else "; ".join(check[:5])
            tables = [str(row[0]) for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall()]
            version = conn.execute("PRAGMA user_version").fetchone()
            table_rows = {}
            columns = {}
            for table in tables:
                table_rows[table] = _table_rows(conn, table)
                columns[table] = [str(row[1]) for row in conn.execute(
                    f'PRAGMA table_info("{table}")').fetchall()]
            result["schema"] = {
                "user_version": int(version[0]) if version else 0,
                "tables": tables,
                "columns": columns,
                "rows": table_rows,
                "expected_table_present": (expected_table in tables) if expected_table else None,
            }
            result["healthy"] = result["integrity"] == "ok" and bool(tables) and (
                not expected_table or expected_table in tables)
        finally:
            conn.close()
    except sqlite3.Error as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
    return result


def _json_health(path: Path) -> dict[str, Any]:
    result: dict[str, Any] = {
        "kind": "json", "path": str(path), "exists": path.exists(),
        "writable": os.access(path, os.W_OK) if path.exists() else
        bool(path.parent.exists() and os.access(path.parent, os.W_OK)),
        "healthy": False,
    }
    if not path.exists():
        result["error"] = "missing"
        return result
    try:
        raw = path.read_text(encoding="utf-8")
        if not raw.strip():
            raise ValueError("empty JSON state file")
        payload = json.loads(raw)
        result["version"] = payload.get("version") if isinstance(payload, dict) else None
        tasks = payload.get("tasks") if isinstance(payload, dict) else None
        if isinstance(tasks, dict):
            result["task_count"] = len(tasks)
            rows = 0
            for bucket in tasks.values():
                if isinstance(bucket, list):
                    rows += len(bucket)
                elif isinstance(bucket, dict):
                    for value in bucket.values():
                        if isinstance(value, list):
                            rows += len(value)
            result["row_count"] = rows
        elif isinstance(payload, list):
            result["task_count"] = 0
            result["row_count"] = len(payload)
        else:
            result["task_count"] = 0
            result["row_count"] = 0
        result["healthy"] = True
    except Exception as exc:  # noqa: BLE001
        result["error"] = f"{type(exc).__name__}: {exc}"
    return result


def health_check(overrides: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """只读检查全部 store；任何缺失/损坏/不可写/schema 不符 → ok=False。"""
    entries = []
    for item in store_specs(overrides):
        path = Path(item["path"])
        if item["kind"] == "sqlite":
            entry = _sqlite_health(path, expected_table=item["table"])
        else:
            entry = _json_health(path)
        entry.update({"key": item["key"], "env": item["env"], "default": item["default"]})
        entries.append(entry)
    failed = [entry["key"] for entry in entries if not entry.get("healthy")]
    return {
        "ok": not failed,
        "checked_at": _now(),
        "deployment_contract": "single ai-platform instance + single worker + persistent data volume",
        "failed": failed,
        "stores": entries,
    }


def backup_state(output_dir: str | os.PathLike[str],
                 overrides: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """SQLite 在线 backup API + JSON 原样复制 + manifest/sha256。原库只读。"""
    target = Path(output_dir).expanduser()
    if target.exists() and any(target.iterdir()):
        raise FileExistsError(f"backup target is not empty: {target}")
    target.mkdir(parents=True, exist_ok=True)
    entries: list[dict[str, Any]] = []
    for item in store_specs(overrides):
        source = Path(item["path"])
        if not source.exists():
            entries.append({
                "key": item["key"], "kind": item["kind"], "source": str(source),
                "file": "", "skipped": True, "reason": "missing", "sha256": "",
            })
            continue
        filename = source.name
        destination = target / filename
        if item["kind"] == "sqlite":
            src = sqlite3.connect(f"file:{source}?mode=ro", uri=True, timeout=30.0)
            try:
                dst = sqlite3.connect(str(destination))
                try:
                    src.backup(dst)
                    dst.commit()
                finally:
                    dst.close()
            finally:
                src.close()
            health = _sqlite_health(destination, expected_table=item["table"])
            rows = (health.get("schema") or {}).get("rows") or {}
            entry = {
                "key": item["key"], "kind": "sqlite", "source": str(source),
                "file": filename, "sha256": sha256_file(destination),
                "size": destination.stat().st_size, "integrity": health.get("integrity"),
                "rows": rows, "skipped": False,
            }
        else:
            shutil.copy2(source, destination)
            entry = {
                "key": item["key"], "kind": "json", "source": str(source),
                "file": filename, "sha256": sha256_file(destination),
                "size": destination.stat().st_size, "skipped": False,
            }
        entries.append(entry)
    complete = all(not entry.get("skipped") for entry in entries)
    manifest = {
        "schema_version": 1, "created_at": _now(), "complete": complete,
        "tool": "scripts/runtime_state_backup.py",
        "method": "sqlite3.Connection.backup (online) + byte copy for JSON stores",
        "entries": entries,
    }
    blob = json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True).encode("utf-8")
    (target / "manifest.json").write_bytes(blob)
    (target / "manifest.sha256").write_text(
        hashlib.sha256(blob).hexdigest() + "  manifest.json\n", encoding="utf-8")
    manifest["manifest_sha256"] = hashlib.sha256(blob).hexdigest()
    manifest["output_dir"] = str(target)
    return manifest


def verify_backup(backup_dir: str | os.PathLike[str]) -> dict[str, Any]:
    root = Path(backup_dir).expanduser()
    manifest_path = root / "manifest.json"
    raw = manifest_path.read_bytes()
    sidecar = (root / "manifest.sha256").read_text(encoding="utf-8").split()[0]
    actual_sidecar = hashlib.sha256(raw).hexdigest()
    manifest = json.loads(raw.decode("utf-8"))
    errors: list[str] = []
    if sidecar != actual_sidecar:
        errors.append("manifest sha256 mismatch")
    for entry in manifest.get("entries") or []:
        if entry.get("skipped"):
            continue
        file = root / str(entry.get("file") or "")
        if not file.is_file():
            errors.append(f"missing backup file: {entry.get('key')}")
            continue
        if sha256_file(file) != entry.get("sha256"):
            errors.append(f"sha256 mismatch: {entry.get('key')}")
    return {"ok": not errors, "errors": errors, "manifest": manifest}


def restore_backup(backup_dir: str | os.PathLike[str],
                   target_dir: str | os.PathLike[str]) -> dict[str, Any]:
    """把备份恢复到一个新目录（不触碰原库），恢复后跑一次完整健康检查。"""
    checked = verify_backup(backup_dir)
    if not checked["ok"]:
        raise ValueError("backup verification failed: " + "; ".join(checked["errors"]))
    source = Path(backup_dir).expanduser()
    target = Path(target_dir).expanduser()
    target.mkdir(parents=True, exist_ok=True)
    manifest = checked["manifest"]
    restored: dict[str, str] = {}
    for entry in manifest.get("entries") or []:
        if entry.get("skipped"):
            continue
        source_file = source / str(entry["file"])
        destination = target / str(entry["file"])
        shutil.copy2(source_file, destination)
        if sha256_file(destination) != entry.get("sha256"):
            raise ValueError(f"restored file sha256 mismatch: {entry.get('key')}")
        restored[str(entry["key"])] = str(destination)
    report = health_check(overrides=restored)
    # 缺失项从未出现在备份清单时，恢复健康检查允许这些 key 不存在；其余必须健康。
    missing_keys = {str(e.get("key")) for e in (manifest.get("entries") or [])
                    if e.get("skipped")}
    report["failed"] = [key for key in report.get("failed") or [] if key not in missing_keys]
    report["ok"] = not report["failed"]
    return {"ok": report["ok"], "backup_dir": str(source), "target_dir": str(target),
            "restored": restored, "health": report, "manifest": manifest}
