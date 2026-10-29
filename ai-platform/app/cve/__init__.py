"""CP-7 CVE 能力：本地缓存查询 + 指纹匹配 + 经验库映射。

对外只暴露确定性能力；数据来自离线构建的 SQLite（``CVE_DB_PATH``）。
"""

from __future__ import annotations

from .cpe import (
    Cpe,
    compare_versions,
    escape,
    match_version,
    normalize_name,
    parse_cpe,
    unescape,
    version_in_range,
)
from .experience import enrich, pattern_hints, rank_boost, recall_terms
from .feed import (
    iter_cpe_products,
    iter_cve_records,
    list_cpe_chunk_files,
    list_feed_files,
)
from .matcher import Fingerprint, fingerprint_from_cpe, match_fingerprints
from .store import CveStore, build

__all__ = [
    "Cpe",
    "CveStore",
    "Fingerprint",
    "build",
    "compare_versions",
    "enrich",
    "escape",
    "fingerprint_from_cpe",
    "iter_cpe_products",
    "iter_cve_records",
    "list_cpe_chunk_files",
    "list_feed_files",
    "match_fingerprints",
    "match_version",
    "normalize_name",
    "parse_cpe",
    "pattern_hints",
    "rank_boost",
    "recall_terms",
    "unescape",
    "version_in_range",
]
