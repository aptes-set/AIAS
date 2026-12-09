#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""AIAS table archive exporter (C3 / DB legacy-table fusion).

Why this script exists
----------------------
Before a table is dropped or renamed we want a self-contained, machine
checkable archive next to the migration that does it:

  <out>/<table>.json          one JSON array, UTF-8 without BOM, json.load-able
  <out>/<table>.schema.sql    SHOW CREATE TABLE output, verbatim
  <out>/<table>.data.sql      mysqldump --no-create-info (re-importable)
  <out>/<table>.csv.gz        flat text copy (gzip, UTF-8, header row)
  <out>/<table>.rows.txt      row count + sha256 of the JSON array

Design notes
------------
* ASCII-only source: no BOM, no encoding surprises under PowerShell 5.1.
* Reading is done over PyMySQL against the published host port, so values
  (longtext / json / blob) come back decoded instead of being mangled by
  `mysql --batch` escaping.
* datetime -> ISO string, Decimal -> float, bytes -> base64 object, so the
  JSON stays plain and diffable.
* Validation is part of the run: COUNT(*) must equal len(rows) and the file
  re-read must load to the same length, otherwise exit code is non-zero.

Usage
-----
  python scripts/export-db-archive.py \
      --tables legacy_finding_20261209,finding \
      --out docs/evidence/db-archive/20261209_173859

  The connection defaults to 127.0.0.1:3307 / root / local_root_123 / aias;
  override with --host --port --user --password --database or the matching
  MYSQL_* environment variables.
"""

from __future__ import annotations

import argparse
import base64
import csv
import datetime as _dt
import decimal
import gzip
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

try:
    import pymysql
except ImportError:  # pragma: no cover - PyMySQL ships with the dev image
    sys.stderr.write("PyMySQL is required (python -m pip install PyMySQL)\n")
    raise SystemExit(2)


def log(msg: str) -> None:
    print("[export] " + msg, flush=True)


def _json_default(value):
    if isinstance(value, (_dt.datetime, _dt.date, _dt.time)):
        return value.isoformat(sep=" ")
    if isinstance(value, decimal.Decimal):
        return float(value)
    if isinstance(value, (bytes, bytearray)):
        return {"__bytes_base64__": base64.b64encode(bytes(value)).decode("ascii")}
    if isinstance(value, _dt.timedelta):
        return str(value)
    raise TypeError("not JSON serialisable: %r" % (type(value),))


def connect(args):
    return pymysql.connect(
        host=args.host,
        port=args.port,
        user=args.user,
        password=args.password,
        database=args.database,
        charset="utf8mb4",
        cursorclass=pymysql.cursors.DictCursor,
        autocommit=True,
    )


def dump_with_mysqldump(args, table: str, target: Path) -> str:
    """Re-importable INSERT stream, produced inside the container."""
    if not args.mysql_container:
        return "skipped (no --mysql-container)"
    if not shutil.which("docker"):
        return "skipped (docker CLI not on PATH)"
    cmd = [
        "docker", "exec", "-e", "MYSQL_PWD=" + args.password, args.mysql_container,
        "mysqldump", "-u" + args.user,
        "--no-create-info", "--complete-insert", "--skip-triggers",
        "--skip-add-locks", "--default-character-set=utf8mb4",
        "--single-transaction", args.database, table,
    ]
    # the password is handed to `docker exec -e`, not to the host process env:
    # docker does not forward host env into the container on its own.
    proc = subprocess.run(cmd, capture_output=True)
    if proc.returncode != 0:
        return "FAILED rc=%d %s" % (proc.returncode, proc.stderr.decode("utf-8", "replace").strip())
    target.write_bytes(proc.stdout)
    return "ok %d bytes" % len(proc.stdout)


def export_table(conn, args, table: str, out_dir: Path) -> dict:
    info = {"table": table, "out": str(out_dir)}
    with conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) AS n FROM `%s`" % table)
        total = int(cur.fetchone()["n"])

        cur.execute("SHOW CREATE TABLE `%s`" % table)
        row = cur.fetchone()
        ddl = row["Create Table"]

        cur.execute("SELECT * FROM `%s` ORDER BY 1" % table)
        rows = list(cur.fetchall())
        cur.execute("SHOW FULL COLUMNS FROM `%s`" % table)
        columns = [dict(c) for c in cur.fetchall()]

    info["count_sql"] = total
    info["count_rows"] = len(rows)
    info["columns"] = len(columns)

    schema_path = out_dir / (table + ".schema.sql")
    schema_text = (
        "-- SHOW CREATE TABLE `%s` verbatim capture\n"
        "-- database: %s   exported_at: %s\n"
        "DROP TABLE IF EXISTS `%s`;\n"
        "%s;\n"
    ) % (
        table, args.database,
        _dt.datetime.now().isoformat(sep=" ", timespec="seconds"),
        table, ddl,
    )
    schema_path.write_text(schema_text, encoding="utf-8", newline="\n")

    json_path = out_dir / (table + ".json")
    payload = json.dumps(rows, ensure_ascii=False, indent=1, default=_json_default)
    json_path.write_text(payload + "\n", encoding="utf-8", newline="\n")
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    info["json_sha256"] = digest
    info["json_bytes"] = json_path.stat().st_size

    re_read = json.loads(json_path.read_text(encoding="utf-8"))
    info["json_len"] = len(re_read)
    info["json_matches"] = len(re_read) == total

    csv_path = out_dir / (table + ".csv.gz")
    names = [c["Field"] for c in columns]
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(names)
    for item in rows:
        writer.writerow([
            "" if item[n] is None else _json_default(item[n]) if not isinstance(item[n], (str, int, float)) else item[n]
            for n in names
        ])
    with gzip.open(csv_path, "wb") as gz:
        gz.write(buf.getvalue().encode("utf-8"))
    info["csv_gz_bytes"] = csv_path.stat().st_size

    data_path = out_dir / (table + ".data.sql")
    info["data_sql"] = dump_with_mysqldump(args, table, data_path)

    (out_dir / (table + ".rows.txt")).write_text(
        "table=%s\ncount_sql=%d\ncount_json=%d\njson_sha256=%s\nexported_at=%s\n"
        % (table, total, len(re_read), digest,
           _dt.datetime.now().isoformat(sep=" ", timespec="seconds")),
        encoding="utf-8", newline="\n",
    )
    return info


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Export AIAS tables to a JSON/schema/data archive")
    ap.add_argument("--tables", required=True, help="comma separated table names")
    ap.add_argument("--out", required=True, help="output directory")
    ap.add_argument("--host", default=os.environ.get("MYSQL_HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("MYSQL_PORT", "3307")))
    ap.add_argument("--user", default=os.environ.get("MYSQL_USER", "root"))
    ap.add_argument("--password", default=os.environ.get("MYSQL_ROOT_PASSWORD", "local_root_123"))
    ap.add_argument("--database", default=os.environ.get("MYSQL_DATABASE", "aias"))
    ap.add_argument("--mysql-container", default=os.environ.get("MYSQL_CONTAINER", "aias-mysql"))
    args = ap.parse_args(argv)

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    tables = [t.strip() for t in args.tables.split(",") if t.strip()]
    conn = connect(args)
    results = []
    try:
        for table in tables:
            log("exporting %s" % table)
            try:
                info = export_table(conn, args, table, out_dir)
            except pymysql.err.ProgrammingError as exc:
                log("MISSING %s (%s)" % (table, exc))
                results.append({"table": table, "error": str(exc)})
                continue
            results.append(info)
            log(
                "  %s rows=%d json=%d match=%s data.sql=%s"
                % (table, info["count_sql"], info["json_len"], info["json_matches"], info["data_sql"])
            )
    finally:
        conn.close()

    summary = out_dir / "export-summary.json"
    summary.write_text(
        json.dumps(
            {"database": args.database,
             "exported_at": _dt.datetime.now().isoformat(sep=" ", timespec="seconds"),
             "tables": results},
            ensure_ascii=False, indent=2,
        ) + "\n",
        encoding="utf-8", newline="\n",
    )
    log("summary -> %s" % summary)

    bad = [
        r for r in results
        if r.get("error")
        or not r.get("json_matches")
        or not str(r.get("data_sql", "")).startswith(("ok", "skipped"))
    ]
    if bad:
        log("FAILED: " + json.dumps(bad, ensure_ascii=False))
        return 1
    log("all %d table(s) exported and verified" % len(results))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
