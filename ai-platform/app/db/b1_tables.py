"""B1-02：sqlite scan_result / asset_snapshot（对齐 backend V39 的两张 B1 表）。

两张表在 MySQL V39 已有，但 sqlite ``schema_b1.sql`` 之前没有；这里补齐 DDL 后的
读写原语：任务内的扫描结果追加/按时间倒序列出，以及资产快照（JSON 原样存、读时解码）。
只做本任务隔离的简单读写，不引入新索引策略或跨任务查询。
"""
from __future__ import annotations

import json
import time
from typing import Any, Mapping


def add_scan_result(conn: Any, task_id: str, *, target: str = "", tool: str = "",
                    status: str = "", summary: str | None = None,
                    created_at: float | None = None) -> int:
    stamp = float(time.time() if created_at is None else created_at)
    with conn:
        cur = conn.execute(
            "INSERT INTO scan_result(task_id, target, tool, status, summary, created_at) "
            "VALUES (?,?,?,?,?,?)",
            (str(task_id), str(target or ""), str(tool or ""), str(status or ""),
             summary, stamp))
        return int(cur.lastrowid)


def list_scan_results(conn: Any, task_id: str, *, limit: int = 100,
                      offset: int = 0) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT id, task_id, target, tool, status, summary, created_at "
        "FROM scan_result WHERE task_id = ? ORDER BY id DESC LIMIT ? OFFSET ?",
        (str(task_id), max(1, min(500, int(limit))), max(0, int(offset)))).fetchall()
    return [dict(row) for row in rows]


def add_asset_snapshot(conn: Any, task_id: str, asset_id: str,
                       data: Mapping[str, Any] | Any, *,
                       created_at: float | None = None) -> int:
    if not isinstance(data, Mapping):
        raise ValueError("asset snapshot data must be an object")
    stamp = float(time.time() if created_at is None else created_at)
    payload = json.dumps(dict(data), ensure_ascii=False, sort_keys=True)
    with conn:
        cur = conn.execute(
            "INSERT INTO asset_snapshot(task_id, asset_id, data, created_at) "
            "VALUES (?,?,?,?)",
            (str(task_id), str(asset_id), payload, stamp))
        return int(cur.lastrowid)


def list_asset_snapshots(conn: Any, task_id: str, *, asset_id: str | None = None,
                         limit: int = 100) -> list[dict[str, Any]]:
    sql = ("SELECT id, task_id, asset_id, data, created_at FROM asset_snapshot "
           "WHERE task_id = ?")
    params: list[Any] = [str(task_id)]
    if asset_id:
        sql += " AND asset_id = ?"
        params.append(str(asset_id))
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(max(1, min(500, int(limit))))
    rows = conn.execute(sql, params).fetchall()
    out: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        raw = item.get("data")
        try:
            item["data"] = json.loads(raw) if isinstance(raw, str) else raw
        except (TypeError, ValueError):
            item["data"] = {}
        out.append(item)
    return out


__all__ = ["add_asset_snapshot", "add_scan_result", "list_asset_snapshots",
           "list_scan_results"]
