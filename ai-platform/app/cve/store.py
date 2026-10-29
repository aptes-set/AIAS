"""本地 CVE / CPE 缓存（SQLite，CP-7.1）。

构建输入全部来自离线资产（NVD 2.0 feeds + CPE Dictionary 2.0 + KEV/EPSS），
不依赖网络；运行时只做只读查询。

表结构：
- ``cve``       一行一个 CVE，含 CVSS/CWE/KEV/EPSS
- ``cpe_match`` 一行一个 NVD cpeMatch（含版本区间），按 (vendor, product) 建索引
- ``meta``      构建元信息（来源、条数、构建时间）
"""

from __future__ import annotations

import csv
import gzip
import json
import os
import sqlite3
import time
from typing import Iterable, Iterator, Optional

from . import feed
from .cpe import normalize_name, parse_cpe

DEFAULT_DB_PATH = os.getenv("CVE_DB_PATH", os.path.join("data", "cve.db"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS cve (
    cve_id        TEXT PRIMARY KEY,
    published     TEXT,
    last_modified TEXT,
    status        TEXT,
    description   TEXT,
    cvss_score    REAL,
    cvss_severity TEXT,
    cvss_version  TEXT,
    cwe           TEXT DEFAULT '',
    kev           INTEGER DEFAULT 0,
    epss          REAL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS cpe_match (
    id                     INTEGER PRIMARY KEY AUTOINCREMENT,
    cve_id                 TEXT NOT NULL,
    criteria               TEXT NOT NULL,
    vulnerable             INTEGER DEFAULT 1,
    version_start_including TEXT,
    version_start_excluding TEXT,
    version_end_including   TEXT,
    version_end_excluding   TEXT,
    match_criteria_id      TEXT,
    part    TEXT,
    vendor  TEXT,
    product TEXT,
    version TEXT
);

CREATE INDEX IF NOT EXISTS idx_cpe_vendor_product ON cpe_match(vendor, product);
CREATE INDEX IF NOT EXISTS idx_cpe_cve ON cpe_match(cve_id);
CREATE INDEX IF NOT EXISTS idx_cve_severity ON cve(cvss_severity);
CREATE INDEX IF NOT EXISTS idx_cve_kev ON cve(kev);
"""


def _connect(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path, timeout=30.0)
    conn.row_factory = sqlite3.Row
    return conn


def _apply_kev(conn: sqlite3.Connection, kev_path: str) -> int:
    if not kev_path or not os.path.isfile(kev_path):
        return 0
    with open(kev_path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    ids = [v.get("cveID") for v in data.get("vulnerabilities") or [] if v.get("cveID")]
    if not ids:
        return 0
    conn.executemany("UPDATE cve SET kev=1 WHERE cve_id=?", [(i,) for i in ids])
    conn.commit()
    return len(ids)


def _iter_epss(epss_path: str) -> Iterator[tuple[str, float]]:
    if not epss_path or not os.path.isfile(epss_path):
        return
    opener = gzip.open if epss_path.endswith(".gz") else open
    with opener(epss_path, "rt", encoding="utf-8", errors="replace") as fh:
        for row in csv.reader(fh):
            if not row:
                continue
            head = row[0].strip()
            if head.startswith("#") or head.lower() == "cve":
                continue
            if len(row) >= 2 and head.upper().startswith("CVE-"):
                try:
                    yield head.upper(), float(row[1])
                except ValueError:
                    continue


def _apply_epss(conn: sqlite3.Connection, epss_path: str, limit: int | None = None) -> int:
    batch: list[tuple[float, str]] = []
    n = 0
    for cve_id, score in _iter_epss(epss_path):
        batch.append((score, cve_id))
        if len(batch) >= 5000:
            conn.executemany("UPDATE cve SET epss=? WHERE cve_id=?", batch)
            n += len(batch)
            batch = []
    if batch:
        conn.executemany("UPDATE cve SET epss=? WHERE cve_id=?", batch)
        n += len(batch)
    conn.commit()
    return n


def build(
    db_path: str,
    *,
    nvd_files: Iterable[str] | None = None,
    nvd_dir: str | None = None,
    cpe_files: Iterable[str] | None = None,
    cpe_dir: str | None = None,
    kev_path: str | None = None,
    epss_path: str | None = None,
    limit: int | None = None,
    progress=None,
) -> dict:
    """构建离线 CVE 缓存，返回统计信息。

    ``limit`` 仅用于测试/冒烟（每个 feed 最多处理多少条）。
    """
    files = list(nvd_files or [])
    if not files and nvd_dir:
        files = feed.list_feed_files(nvd_dir)
    cpe_files = list(cpe_files or [])
    if not cpe_files and cpe_dir:
        cpe_files = feed.list_cpe_chunk_files(cpe_dir)

    os.makedirs(os.path.dirname(os.path.abspath(db_path)) or ".", exist_ok=True)
    if os.path.exists(db_path):
        os.remove(db_path)

    conn = _connect(db_path)
    try:
        conn.execute("PRAGMA journal_mode=OFF")
        conn.execute("PRAGMA synchronous=OFF")
        conn.executescript(SCHEMA)

        cve_rows: list[tuple] = []
        cpe_rows: list[tuple] = []
        n_cve = n_cpe = 0

        def flush(force: bool = False) -> None:
            nonlocal cve_rows, cpe_rows
            if cve_rows and (force or len(cve_rows) >= 2000):
                conn.executemany(
                    "INSERT OR REPLACE INTO cve"
                    "(cve_id,published,last_modified,status,description,"
                    " cvss_score,cvss_severity,cvss_version,cwe)"
                    " VALUES(?,?,?,?,?,?,?,?,?)",
                    cve_rows,
                )
                cve_rows = []
            if cpe_rows and (force or len(cpe_rows) >= 8000):
                conn.executemany(
                    "INSERT INTO cpe_match"
                    "(cve_id,criteria,vulnerable,version_start_including,"
                    " version_start_excluding,version_end_including,"
                    " version_end_excluding,match_criteria_id,"
                    " part,vendor,product,version)"
                    " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                    cpe_rows,
                )
                cpe_rows = []

        for path in files:
            name = os.path.basename(path)
            started = time.time()
            count = 0
            for cve in feed.iter_cve_records(path):
                flat = feed.flatten_cve(cve)
                if not flat["cve_id"]:
                    continue
                cve_rows.append(
                    (
                        flat["cve_id"],
                        flat["published"],
                        flat["last_modified"],
                        flat["status"],
                        flat["description"],
                        flat["cvss_score"],
                        flat["cvss_severity"],
                        flat["cvss_version"],
                        flat["cwe"],
                    )
                )
                for m in feed.iter_cpe_matches(cve):
                    parsed = parse_cpe(m["criteria"])
                    if parsed is None:
                        continue
                    cpe_rows.append(
                        (
                            flat["cve_id"],
                            m["criteria"],
                            m["vulnerable"],
                            m["version_start_including"],
                            m["version_start_excluding"],
                            m["version_end_including"],
                            m["version_end_excluding"],
                            m["match_criteria_id"],
                            parsed.part,
                            normalize_name(parsed.vendor),
                            normalize_name(parsed.product),
                            parsed.version,
                        )
                    )
                count += 1
                if limit and count >= limit:
                    break
                flush()
            flush(force=True)
            n_cve += count
            if progress:
                progress(name, count, time.time() - started)

        # CPE 字典（不含 CVE 关联，仅统计/名称归一可用；真实关联仍以 cpe_match 为准）
        n_cpe_products = 0
        for path in cpe_files:
            name = os.path.basename(path)
            started = time.time()
            count = 0
            for product in feed.iter_cpe_products(path):
                count += 1
                if limit and count >= limit:
                    break
            n_cpe_products += count
            if progress:
                progress(name, count, time.time() - started)

        conn.commit()
        conn.executescript(
            "CREATE INDEX IF NOT EXISTS idx_cpe_vendor_product ON cpe_match(vendor, product);"
            "CREATE INDEX IF NOT EXISTS idx_cpe_cve ON cpe_match(cve_id);"
        )
        conn.commit()

        n_kev = _apply_kev(conn, kev_path or "")
        n_epss = _apply_epss(conn, epss_path or "")

        info = {
            "built_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "feeds": [os.path.basename(f) for f in files],
            "cpe_chunks": [os.path.basename(f) for f in cpe_files],
            "cve_count": conn.execute("SELECT COUNT(*) FROM cve").fetchone()[0],
            "cpe_match_count": conn.execute("SELECT COUNT(*) FROM cpe_match").fetchone()[0],
            "kev_count": conn.execute("SELECT COUNT(*) FROM cve WHERE kev=1").fetchone()[0],
            "epss_count": conn.execute("SELECT COUNT(*) FROM cve WHERE epss>0").fetchone()[0],
            "cpe_products_scanned": n_cpe_products,
            "kev_updates": n_kev,
            "epss_updates": n_epss,
            "limit": limit,
        }
        conn.executemany(
            "INSERT OR REPLACE INTO meta(key,value) VALUES(?,?)",
            [(k, json.dumps(v, ensure_ascii=False)) for k, v in info.items()],
        )
        conn.commit()
        return info
    finally:
        conn.close()


class CveStore:
    """只读查询门面；DB 不存在时 ``available`` 为 False，调用方据此降级。"""

    def __init__(self, path: str | None = None):
        self.path = path or DEFAULT_DB_PATH

    @property
    def available(self) -> bool:
        return bool(self.path) and os.path.isfile(self.path)

    def _conn(self) -> sqlite3.Connection:
        if not self.available:
            raise FileNotFoundError(f"CVE database not found: {self.path}")
        return _connect(self.path)

    # -- 元信息 ---------------------------------------------------------
    def stats(self) -> dict:
        if not self.available:
            return {"available": False, "path": self.path}
        with self._conn() as conn:
            out = {"available": True, "path": self.path}
            for row in conn.execute("SELECT key,value FROM meta"):
                try:
                    out[row["key"]] = json.loads(row["value"])
                except (TypeError, ValueError):
                    out[row["key"]] = row["value"]
            return out

    # -- 单条查询 -------------------------------------------------------
    def get(self, cve_id: str) -> dict | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM cve WHERE cve_id=?", (cve_id.upper(),)
            ).fetchone()
            if row is None:
                return None
            out = dict(row)
            matches = conn.execute(
                "SELECT criteria,version_start_including,version_start_excluding,"
                "version_end_including,version_end_excluding,part,vendor,product,version"
                " FROM cpe_match WHERE cve_id=? LIMIT 200",
                (row["cve_id"],),
            ).fetchall()
            out["cpe_matches"] = [dict(m) for m in matches]
            return out

    # -- 指纹查询 -------------------------------------------------------
    def candidates(self, vendor: str, product: str, limit: int = 5000) -> list[dict]:
        v = normalize_name(vendor)
        p = normalize_name(product)
        if not v or not p:
            return []
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT m.cve_id, m.criteria, m.version, m.version_start_including,"
                " m.version_start_excluding, m.version_end_including,"
                " m.version_end_excluding,"
                " c.cvss_score, c.cvss_severity, c.cwe, c.kev, c.epss, c.description"
                " FROM cpe_match m JOIN cve c ON c.cve_id=m.cve_id"
                " WHERE m.vendor=? AND m.product=? LIMIT ?",
                (v, p, limit),
            ).fetchall()
            return [dict(r) for r in rows]

    # -- 关键字检索（无 CPE 时的兜底）-----------------------------------
    def search(self, keyword: str, limit: int = 50) -> list[dict]:
        if not keyword:
            return []
        like = f"%{keyword.lower()}%"
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT cve_id,cvss_score,cvss_severity,cwe,kev,epss,description"
                " FROM cve WHERE lower(description) LIKE ?"
                " ORDER BY kev DESC, cvss_score DESC LIMIT ?",
                (like, limit),
            ).fetchall()
            return [dict(r) for r in rows]

    def kev_only(self, limit: int = 100) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT cve_id,cvss_score,cvss_severity,cwe,epss,description"
                " FROM cve WHERE kev=1 ORDER BY cvss_score DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]
