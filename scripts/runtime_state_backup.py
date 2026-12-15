#!/usr/bin/env python3
"""Backup / verify / restore AIAS single-node runtime state stores.

Backup uses sqlite3 online backup API for SQLite and byte copy for JSON stores,
writes manifest.json + manifest.sha256, and never writes the source databases.
Restore always targets a fresh directory for a drill; it never overwrites the
live data directory unless the operator explicitly points --target there.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
AI = ROOT / "ai-platform"
if str(AI) not in sys.path:
    sys.path.insert(0, str(AI))

from app.runtime.state_ops import (  # noqa: E402
    STORE_SPECS,
    backup_state,
    restore_backup,
    verify_backup,
)

NAME_ARGS = {
    "asset_ledger": "asset_db", "exploration": "exploration_db",
    "matrix": "matrix_db", "verification": "verification_db",
    "task_goals": "goals_path", "task_assets": "task_assets_path",
    "task_constraints": "constraints_path", "task_scope": "scope_path",
}


def _overrides(args: argparse.Namespace) -> dict[str, str]:
    out: dict[str, str] = {}
    base = Path(args.data_dir).expanduser() if getattr(args, "data_dir", None) else None
    for spec in STORE_SPECS:
        value = getattr(args, NAME_ARGS[spec.key], None)
        if value:
            out[spec.key] = str(Path(value).expanduser())
        elif base is not None:
            out[spec.key] = str(base / spec.default_name)
    return out


def _add_source_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--data-dir")
    parser.add_argument("--asset-db")
    parser.add_argument("--exploration-db")
    parser.add_argument("--matrix-db")
    parser.add_argument("--verification-db")
    parser.add_argument("--goals-path")
    parser.add_argument("--task-assets-path")
    parser.add_argument("--constraints-path")
    parser.add_argument("--scope-path")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="action", required=True)

    backup = sub.add_parser("backup")
    backup.add_argument("--output", required=True)
    _add_source_args(backup)

    verify = sub.add_parser("verify")
    verify.add_argument("--backup-dir", required=True)

    restore = sub.add_parser("restore")
    restore.add_argument("--backup-dir", required=True)
    restore.add_argument("--target", required=True)

    args = parser.parse_args(argv)
    if args.action == "backup":
        result = backup_state(args.output, _overrides(args))
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
        return 0 if result.get("complete") else 1
    if args.action == "verify":
        result = verify_backup(args.backup_dir)
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
        return 0 if result["ok"] else 1
    result = restore_backup(args.backup_dir, args.target)
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
