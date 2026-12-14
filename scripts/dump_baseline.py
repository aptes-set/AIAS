"""One-off: dump a fresh B-series baseline to docs/evidence/baseline-<tag>.json.

The gate's G-FINAL check compares the first and last `docs/evidence/baseline*.json`
and fails when any suite score drops by more than 2 points. This script only calls
the frozen registry (`run_all` + `metrics_of`); it does not touch scoring.
"""
from __future__ import annotations

import asyncio
import json
import pathlib
import sys

REPO = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "ai-platform"))

from app.bench import b_series  # noqa: E402


async def main(tag: str) -> int:
    reports = await b_series.run_all()
    metrics = b_series.metrics_of(reports)
    out = REPO / "docs" / "evidence" / f"baseline-{tag}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(metrics, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    first = await b_series.run_all()
    again = b_series.metrics_of(first)
    same = json.dumps(again, sort_keys=True) == json.dumps(metrics, sort_keys=True)
    print(f"suites={sorted(metrics)}")
    print("scores=" + ", ".join(f"{k}:{metrics[k]['score']}" for k in sorted(metrics)))
    print(f"deterministic={same}")
    print(f"written={out}")
    return 0 if same else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "final")))
