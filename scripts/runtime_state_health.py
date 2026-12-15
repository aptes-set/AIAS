#!/usr/bin/env python3
"""Read-only health check for AIAS single-node runtime state stores.

Exit code 0 only when all four SQLite stores and JSON task stores are present,
readable, writable, schema-ok and PRAGMA integrity_check=ok.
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

from app.runtime.state_ops import STORE_SPECS, health_check  # noqa: E402


def _overrides(args: argparse.Namespace) -> dict[str, str]:
    out: dict[str, str] = {}
    base = Path(args.data_dir).expanduser() if args.data_dir else None
    names = {
        "asset_ledger": args.asset_db, "exploration": args.exploration_db,
        "matrix": args.matrix_db, "verification": args.verification_db,
        "task_goals": args.goals_path, "task_assets": args.task_assets_path,
        "task_constraints": args.constraints_path, "task_scope": args.scope_path,
    }
    for spec in STORE_SPECS:
        value = names.get(spec.key)
        if value:
            out[spec.key] = str(Path(value).expanduser())
        elif base is not None:
            out[spec.key] = str(base / spec.default_name)
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", help="treat all default store filenames as relative to this directory")
    parser.add_argument("--asset-db")
    parser.add_argument("--exploration-db")
    parser.add_argument("--matrix-db")
    parser.add_argument("--verification-db")
    parser.add_argument("--goals-path")
    parser.add_argument("--task-assets-path")
    parser.add_argument("--constraints-path")
    parser.add_argument("--scope-path")
    args = parser.parse_args(argv)
    report = health_check(_overrides(args))
    print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
