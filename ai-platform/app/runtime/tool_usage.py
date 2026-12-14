"""工具用量计量（ARTEX A7 ``tool_usage.go`` 的 Python 对等实现 + 分位/按任务聚合）。

ARTEX 只做了一件最小的事：工具被调用的**那一刻**插一行 ``tool_usage``（tool_key /
agent_key / task_id / …），失败也照插——因为它的目的是「回答这个工具到底被谁、在哪个任务
里用了多少次」，而不是「记一次成功执行」。这里保留这条语义（``ok`` / ``error`` 是记账
字段，不是过滤条件），另外补上运营真正会看的四类数字：

1. **调用次数**：``calls``（= 成功 + 失败，一条记录一条调用）；
2. **成功 / 失败数**：``ok`` / ``failed``；
3. **耗时**：``elapsed_ms_total`` / ``elapsed_ms_avg`` 与分位 ``p50/p90/p95/p99``；
4. **最后使用时间**：``last_used_at``（取 ``max(at)``，不是「最后写入的那条」——
   两个实现里内存版按插入顺序、SQLite 按自增 id，都不保证时间单调）。

分位为什么自己算
================
拿 SQL 的 ``PERCENTILE`` 是不行的：SQLite 没有内置分位函数；拿近似算法（t-digest）又
让「两存储结果逐位一致」变成不可能。所以两边都取**原始耗时列表**交给
``_stats_from_rows`` 统一算，最近秩法（nearest-rank）：排序后取
``ceil(q * n) - 1`` 位。慢一点，但内存版和 SQLite 版永远给出同样的数字。

分层
====
``tool_usage_record`` 是唯一的写入口（``at`` 可注入 → 单测不用 sleep 也不用打桩时钟），
``tool_usage_stats`` 是唯一的读入口。所有可能的异常都在这里收敛成空统计，因为
「记账坏了」绝不该让一次已经成功的工具调用变成失败。
"""

from __future__ import annotations

import math
import os
import sqlite3
import threading
import time
from abc import ABC, abstractmethod
from typing import Any, Iterable, Mapping


#: 分位表的键（顺序固定，报告里按这个顺序打印）。
QUANTILES: tuple[tuple[str, float], ...] = (
    ("p50", 0.50), ("p90", 0.90), ("p95", 0.95), ("p99", 0.99),
)

#: 一次调用允许上报的最大耗时（毫秒）。超过基本是时钟跳变/单位写错，
#: 留着会把平均值与分位带偏一整条量级，所以夹紧而不是拒绝（宁可少记不可失真）。
MAX_ELAPSED_MS = 24 * 3600 * 1000.0


def _now(at: float | None) -> float:
    """统一时钟入口：``None`` 取墙钟。注入时钟是为了让「最后使用时间」可断言。"""
    return float(time.time() if at is None else at)


def _clamp_elapsed(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    if math.isnan(number) or number < 0:
        return 0.0
    return min(number, MAX_ELAPSED_MS)


def _percentile(sorted_values: list[float], q: float) -> float:
    """最近秩法分位（不含插值，两存储结果必然一致）。空列表返回 0.0。"""
    if not sorted_values:
        return 0.0
    rank = max(1, math.ceil(q * len(sorted_values)))
    index = min(len(sorted_values) - 1, rank - 1)
    return round(float(sorted_values[index]), 3)


# --------------------------------------------------------------------- 存储层

class ToolUsageStore(ABC):
    """用量记录的存储契约。写一条 = 一条调用，读写都返回纯 dict。"""

    @abstractmethod
    def record(self, row: Mapping[str, Any]) -> None:
        """插入一条用量记录（append-only，不做去重）。"""

    @abstractmethod
    def rows(self, *, tool: str | None = None, task_id: str | None = None,
             limit: int | None = None) -> list[dict[str, Any]]:
        """按工具/任务过滤读记录，按 at 升序。"""

    @abstractmethod
    def tools(self) -> list[str]:
        """出现过的工具名（按 name 升序）。"""

    def close(self) -> None:  # pragma: no cover - 内存版无需清理
        """释放资源。"""


class MemoryToolUsageStore(ToolUsageStore):
    """进程内实现：单测/单进程 worker 用，进程一死账本归零。"""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._rows: list[dict[str, Any]] = []

    def record(self, row: Mapping[str, Any]) -> None:
        with self._lock:
            self._rows.append(dict(row))

    def rows(self, *, tool: str | None = None, task_id: str | None = None,
             limit: int | None = None) -> list[dict[str, Any]]:
        with self._lock:
            selected = [
                dict(row) for row in self._rows
                if (tool is None or row.get("tool") == tool)
                and (task_id is None or row.get("task_id") == task_id)
            ]
        # 与 SQLite 的 "ORDER BY at, id" 对齐：同毫秒的记录按写入顺序
        if limit is not None:
            selected = selected[: max(0, int(limit))]
        return selected

    def tools(self) -> list[str]:
        with self._lock:
            return sorted({str(row.get("tool") or "") for row in self._rows} - {""})

    def close(self) -> None:
        with self._lock:
            self._rows.clear()


_SQLITE_DDL = """
CREATE TABLE IF NOT EXISTS tool_usage (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    tool       TEXT NOT NULL,
    task_id    TEXT NOT NULL DEFAULT '',
    ok         INTEGER NOT NULL DEFAULT 0,
    elapsed_ms REAL NOT NULL DEFAULT 0,
    error      TEXT NOT NULL DEFAULT '',
    kind       TEXT NOT NULL DEFAULT '',
    at         REAL NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_tool_usage_tool ON tool_usage(tool, at);
CREATE INDEX IF NOT EXISTS idx_tool_usage_task ON tool_usage(task_id, at);
"""

_COLUMNS = ("tool", "task_id", "ok", "elapsed_ms", "error", "kind", "at")


class SQLiteToolUsageStore(ToolUsageStore):
    """SQLite 实现：跨进程共享账本（worker 与 API 进程看到同一份数字）。

    写入用单条 ``INSERT``（不需要 BEGIN IMMEDIATE：append-only 没有「先读后写」的判定），
    读取按 ``(at, id)`` 排序——``id`` 是第二排序键，这样同一毫秒内的两条记录在两种存储
    里顺序一致，否则按任务聚合的用例会偶发分叉。
    """

    def __init__(self, path: str = ":memory:", *, timeout: float = 10.0) -> None:
        self.path = path
        self._lock = threading.RLock()
        if path != ":memory:":
            directory = os.path.dirname(os.path.abspath(path))
            if directory:
                os.makedirs(directory, exist_ok=True)
        self._conn = sqlite3.connect(path, timeout=timeout, check_same_thread=False,
                                     isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.executescript(_SQLITE_DDL)

    def record(self, row: Mapping[str, Any]) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO tool_usage(tool, task_id, ok, elapsed_ms, error, kind, at) "
                "VALUES (?,?,?,?,?,?,?)",
                (str(row.get("tool") or ""), str(row.get("task_id") or ""),
                 1 if row.get("ok") else 0, float(row.get("elapsed_ms") or 0.0),
                 str(row.get("error") or ""), str(row.get("kind") or ""),
                 float(row.get("at") or 0.0)),
            )

    def rows(self, *, tool: str | None = None, task_id: str | None = None,
             limit: int | None = None) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if tool is not None:
            clauses.append("tool = ?")
            params.append(str(tool))
        if task_id is not None:
            clauses.append("task_id = ?")
            params.append(str(task_id))
        where = f"WHERE {' AND '.join(clauses)} " if clauses else ""
        sql = (f"SELECT tool, task_id, ok, elapsed_ms, error, kind, at FROM tool_usage {where}"
               f"ORDER BY at, id")
        if limit is not None:
            sql += " LIMIT ?"
            params.append(max(0, int(limit)))
        with self._lock:
            rows = self._conn.execute(sql, tuple(params)).fetchall()
        return [{"tool": row["tool"], "task_id": row["task_id"], "ok": bool(row["ok"]),
                 "elapsed_ms": float(row["elapsed_ms"]), "error": row["error"],
                 "kind": row["kind"], "at": float(row["at"])} for row in rows]

    def tools(self) -> list[str]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT DISTINCT tool FROM tool_usage ORDER BY tool").fetchall()
        return [str(row["tool"]) for row in rows if str(row["tool"] or "")]

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except sqlite3.Error:  # pragma: no cover
                pass


def open_tool_usage_store(path: str | None = None) -> ToolUsageStore:
    """按路径开账本：``None`` / ``":memory:"`` → 内存版，否则 SQLite。"""
    if not path or path == ":memory:":
        return MemoryToolUsageStore()
    return SQLiteToolUsageStore(path)


# --------------------------------------------------------------------- 模块级入口

_LOCK = threading.RLock()
_STORE: ToolUsageStore | None = None


def get_store() -> ToolUsageStore:
    """取当前账本（惰性建；``AIAS_TOOL_USAGE_DB`` 有值走 SQLite，否则内存）。"""
    global _STORE
    with _LOCK:
        if _STORE is None:
            path = (os.getenv("AIAS_TOOL_USAGE_DB") or "").strip()
            _STORE = open_tool_usage_store(path or None)
        return _STORE


def configure(*, store: ToolUsageStore | None = None,
              path: str | None = None) -> ToolUsageStore:
    """替换账本（测试/灰度）。"""
    global _STORE
    with _LOCK:
        if _STORE is not None:
            _STORE.close()
        _STORE = store if store is not None else open_tool_usage_store(path)
        return _STORE


def reset_usage() -> ToolUsageStore:
    """丢弃当前账本并换成空的内存版（测试清理用）。"""
    return configure(store=MemoryToolUsageStore())


def tool_usage_record(tool: str, *, ok: bool, elapsed_ms: float = 0.0,
                      task_id: str = "", error: str = "", kind: str = "",
                      at: float | None = None,
                      store: ToolUsageStore | None = None) -> dict[str, Any]:
    """记一条用量。返回写入的行（便于调用方/测试立刻断言）。

    **记账失败不影响调用**：``execute_tool`` 在工具已经执行完之后才调它，此时让它抛异常
    等于把一次成功的探测变成失败。所以写库异常在这里被吞掉并返回 ``written=False``。
    """
    row = {
        "tool": str(tool or "").strip(),
        "task_id": str(task_id or ""),
        "ok": bool(ok),
        "elapsed_ms": _clamp_elapsed(elapsed_ms),
        "error": str(error or "")[:500],
        "kind": str(kind or ""),
        "at": _now(at),
    }
    if not row["tool"]:
        return {**row, "written": False}
    try:
        (store or get_store()).record(row)
    except Exception:  # noqa: BLE001 - 记账是旁路，绝不让工具调用失败
        return {**row, "written": False}
    return {**row, "written": True}


def _stats_from_rows(name: str, rows: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """单工具统计（两种存储共用，保证数字逐位一致）。"""
    items = list(rows)
    latencies = sorted(float(row.get("elapsed_ms") or 0.0) for row in items)
    total = float(sum(latencies))
    ok_count = sum(1 for row in items if row.get("ok"))
    by_task: dict[str, dict[str, Any]] = {}
    for row in items:
        task = str(row.get("task_id") or "")
        bucket = by_task.setdefault(task, {"calls": 0, "ok": 0, "failed": 0,
                                          "elapsed_ms_total": 0.0, "last_used_at": 0.0})
        bucket["calls"] += 1
        if row.get("ok"):
            bucket["ok"] += 1
        else:
            bucket["failed"] += 1
        bucket["elapsed_ms_total"] += float(row.get("elapsed_ms") or 0.0)
        bucket["last_used_at"] = max(bucket["last_used_at"], float(row.get("at") or 0.0))
    for bucket in by_task.values():
        bucket["elapsed_ms_total"] = round(bucket["elapsed_ms_total"], 3)
        calls = bucket["calls"]
        bucket["elapsed_ms_avg"] = round(bucket["elapsed_ms_total"] / calls, 3) if calls else 0.0
    calls = len(items)
    stats = {
        "tool": name,
        "found": bool(calls),
        "calls": calls,
        "ok": ok_count,
        "failed": calls - ok_count,
        "ok_rate": round(ok_count / calls, 4) if calls else 0.0,
        "elapsed_ms_total": round(total, 3),
        "elapsed_ms_avg": round(total / calls, 3) if calls else 0.0,
        "last_used_at": max((float(row.get("at") or 0.0) for row in items), default=0.0),
        "first_used_at": min((float(row.get("at") or 0.0) for row in items), default=0.0),
        "by_task": dict(sorted(by_task.items())),
    }
    stats["latency_ms"] = {label: _percentile(latencies, q) for label, q in QUANTILES}
    stats["latency_ms"]["min"] = round(latencies[0], 3) if latencies else 0.0
    stats["latency_ms"]["max"] = round(latencies[-1], 3) if latencies else 0.0
    return stats


def tool_usage_stats(tool: str | None = None, *, task_limit: int = 100,
                     store: ToolUsageStore | None = None) -> dict[str, Any]:
    """读用量统计。

    * ``tool`` 给定 → 单工具统计（``calls/ok/failed/耗时合计与分位/last_used_at/by_task``）；
    * ``tool`` 为空 → 全工具汇总 ``{"tools": [...], "count": n, "total_calls": n}``。

    ``task_limit`` 只截断 ``by_task`` 的明细条数（按调用次数倒序、再按任务名升序，
    保证两种存储给出同样的前 N 个任务），不影响任何合计数字。
    """
    target = store or get_store()
    if tool is not None:
        name = str(tool).strip()
        try:
            rows = target.rows(tool=name)
        except Exception:  # noqa: BLE001 - 读账本失败返回空统计，不打断调用方
            rows = []
        stats = _stats_from_rows(name, rows)
        if len(stats["by_task"]) > max(0, int(task_limit)):
            ranked = sorted(stats["by_task"].items(), key=lambda pair: (-pair[1]["calls"],
                                                                       pair[0]))
            stats["by_task"] = dict(ranked[: max(0, int(task_limit))])
        return stats

    try:
        names = target.tools()
    except Exception:  # noqa: BLE001
        names = []
    entries = []
    for name in names:
        try:
            rows = target.rows(tool=name)
        except Exception:  # noqa: BLE001
            rows = []
        entries.append(_stats_from_rows(name, rows))
    entries.sort(key=lambda item: (-item["calls"], item["tool"]))
    return {
        "tools": entries,
        "count": len(entries),
        "total_calls": sum(item["calls"] for item in entries),
        "total_failed": sum(item["failed"] for item in entries),
        "elapsed_ms_total": round(sum(item["elapsed_ms_total"] for item in entries), 3),
    }


def tool_usage_rows(*, tool: str | None = None, task_id: str | None = None,
                    limit: int | None = 200,
                    store: ToolUsageStore | None = None) -> list[dict[str, Any]]:
    """原始用量记录（审计/排障用；默认只给最近 200 条，避免一次拉全表）。"""
    try:
        return (store or get_store()).rows(tool=tool, task_id=task_id, limit=limit)
    except Exception:  # noqa: BLE001
        return []


__all__ = [
    "MemoryToolUsageStore",
    "QUANTILES",
    "SQLiteToolUsageStore",
    "ToolUsageStore",
    "configure",
    "get_store",
    "open_tool_usage_store",
    "reset_usage",
    "tool_usage_record",
    "tool_usage_rows",
    "tool_usage_stats",
]
