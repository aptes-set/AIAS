"""构建离线 CVE 缓存（CP-7.1）。

用法（宿主执行，纯标准库）：

    py -3.10 scripts/build_cve_cache.py \
        --nvd-dir D:/projects/sentinel-offline/nvd \
        --cpe-dir D:/projects/sentinel-offline/cpe/extract/nvdcpe-2.0-chunks \
        --kev D:/projects/sentinel-offline/feeds/known_exploited_vulnerabilities.json \
        --epss D:/projects/sentinel-offline/feeds/epss_scores-current.csv.gz \
        --out data/cve.db

冒烟（只取每个 feed 前 N 条）：

    py -3.10 scripts/build_cve_cache.py --nvd-dir ... --limit 200 --out data/cve.smoke.db
"""

from __future__ import annotations

import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.cve import build  # noqa: E402
from app.cve.feed import list_cpe_chunk_files, list_feed_files  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="Build offline CVE SQLite cache from NVD 2.0 feeds")
    ap.add_argument("--nvd-dir", help="directory with nvdcve-2.0-*.json.gz")
    ap.add_argument("--cpe-dir", help="directory with nvdcpe-2.0-chunk-*.json")
    ap.add_argument("--kev", help="CISA KEV json")
    ap.add_argument("--epss", help="EPSS csv(.gz)")
    ap.add_argument("--out", default=os.path.join("data", "cve.db"))
    ap.add_argument("--limit", type=int, default=0, help="max records per feed (smoke only)")
    ap.add_argument("--feeds", default="", help="comma separated feed basenames (subset)")
    args = ap.parse_args()

    if not args.nvd_dir and not args.cpe_dir:
        ap.error("至少需要 --nvd-dir 或 --cpe-dir")

    files = list_feed_files(args.nvd_dir) if args.nvd_dir else []
    if args.feeds:
        wanted = {x.strip() for x in args.feeds.split(",") if x.strip()}
        files = [f for f in files if os.path.basename(f) in wanted]
    cpe_files = list_cpe_chunk_files(args.cpe_dir) if args.cpe_dir else []

    print(f"feeds={len(files)} cpe_chunks={len(cpe_files)} out={args.out} limit={args.limit or 'none'}")

    def progress(name: str, count: int, elapsed: float) -> None:
        print(f"  {name}: {count} records in {elapsed:.1f}s", flush=True)

    started = time.time()
    info = build(
        args.out,
        nvd_files=files,
        cpe_files=cpe_files,
        kev_path=args.kev,
        epss_path=args.epss,
        limit=args.limit or None,
        progress=progress,
    )
    print(f"done in {time.time() - started:.1f}s")
    for k, v in info.items():
        if k in ("feeds", "cpe_chunks"):
            print(f"  {k}: {len(v)}")
        else:
            print(f"  {k}: {v}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
