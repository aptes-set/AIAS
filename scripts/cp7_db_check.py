"""CP-7 CVE 库状态检查（容器内跑）。"""

import os

from app.cve import CveStore


def main() -> int:
    store = CveStore(os.environ.get("CVE_DB_PATH", "data/cve.db"))
    stats = store.stats()
    print(
        f"available={stats.get('available')} cve={stats.get('cve_count')} "
        f"cpe={stats.get('cpe_match_count')} kev={stats.get('kev_count')}"
    )
    return 0 if stats.get("available") else 1


if __name__ == "__main__":
    raise SystemExit(main())
