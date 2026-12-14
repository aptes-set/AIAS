"""skill 使用计量：次数 / 累计耗时 / 最后使用时间 / 按 skill 聚合。

ARTEX 的计量表（db/skill_usage.go）每次调用插一行明细，统计靠 SQL 聚合
（``SkillStats``）。这里保留同样的「明细 + 聚合」结构，但把聚合逻辑写进模块，
理由有两条：

1. **两种存储要能给出同一份数字**。聚合写在 SQL 里，内存版就得另写一遍
   Python 版，两边迟早分叉（``avg_ms`` 四舍五入到几位？miss 算不算进 calls？）。
   写在 Python 里，两种存储只负责「存一行/取回所有行」这一件事。
2. **聚合口径要能解释**。``calls`` 只数成功的调用（``found=True``），
   ``misses`` 单独数「agent 要了这个 skill 但它不存在」——这正是 ARTEX
   ``fsMissingSkills`` 想回答的问题：**下一个 skill 该写什么**。
   把 miss 混进 calls 会让「装了但没人用」的 skill 看起来有流量。

**时间来源统一注入**：``record(..., at=...)``。测试要验「最后使用时间」与
「按天聚合」时不能靠 sleep，也不能靠系统时钟漂移。ARTEX 那边的做法是 DB 的
``now()``，Python 这边换成显式参数，语义一致（写入时刻），可控性更好。

耗时用 ``duration_ms`` 累加而不是自己算：调用方知道什么时候开始/结束，
计量层只做加法。``avg_ms`` 是派生的（total / calls），不单独存——存了就会
出现「改了 total 忘了改 avg」的脏数据。
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

#: 单个 skill 名在明细里的长度上限（名字来自模型输出，可能很长）。
MAX_SKILL_NAME_LEN = 128

#: 内存版保留的明细行数上限（磁盘版不设上限，靠查询 limit 控制）。
MAX_MEMORY_ROWS = 5000


def now_or(now: float | None) -> float:
    """统一时钟入口（测试注入，不 sleep）。"""
    return float(time.time() if now is None else now)


def normalize_skill_name(name: str) -> str:
    """清洗 skill 名：去空白、截断到上限。空名在调用处被拒。"""
    text = str(name or "").strip()
    return text[:MAX_SKILL_NAME_LEN]


@dataclass
class UsageRow:
    """一条调用明细。"""

    skill: str
    at: float
    duration_ms: float = 0.0
    task_id: str = ""
    agent_key: str = ""
    found: bool = True
    args_len: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "skill": self.skill,
            "at": float(self.at),
            "duration_ms": float(self.duration_ms),
            "task_id": self.task_id,
            "agent_key": self.agent_key,
            "found": bool(self.found),
            "args_len": int(self.args_len),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "UsageRow":
        return cls(
            skill=str(data.get("skill") or ""),
            at=float(data.get("at") or 0.0),
            duration_ms=float(data.get("duration_ms") or 0.0),
            task_id=str(data.get("task_id") or ""),
            agent_key=str(data.get("agent_key") or ""),
            found=bool(data.get("found", True)),
            args_len=int(data.get("args_len") or 0),
        )


@dataclass
class SkillStat:
    """一个 skill 的聚合。字段与 ARTEX 的 ``SkillStat`` 对齐并多两个。"""

    skill: str
    calls: int = 0
    misses: int = 0
    total_ms: float = 0.0
    first_used_at: float | None = None
    last_used_at: float | None = None
    tasks: set[str] = field(default_factory=set)
    agents: set[str] = field(default_factory=set)

    @property
    def avg_ms(self) -> float:
        return (self.total_ms / self.calls) if self.calls else 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "skill": self.skill,
            "calls": int(self.calls),
            "misses": int(self.misses),
            "total_ms": round(float(self.total_ms), 3),
            "avg_ms": round(self.avg_ms, 3),
            "tasks": len(self.tasks),
            "agents": sorted(self.agents),
            "first_used_at": self.first_used_at,
            "last_used_at": self.last_used_at,
        }


def aggregate(rows: Iterable[UsageRow]) -> dict[str, SkillStat]:
    """把明细聚合成分 skill 的统计。**两种存储共用这一份**。

    口径说明：
    * ``calls``：``found=True`` 的调用次数；
    * ``misses``：``found=False`` 的次数（agent 要了不存在的 skill）；
    * ``tasks``：调用过的去重任务数（空 task_id 不计）；
    * ``agents``：调用过的 agent key 集合；
    * ``total_ms``：只累加成功调用（miss 通常没有耗时，混进来会拉低均值）。
    """
    stats: dict[str, SkillStat] = {}
    for row in rows:
        key = row.skill
        if not key:
            continue
        stat = stats.get(key)
        if stat is None:
            stat = SkillStat(skill=key)
            stats[key] = stat
        if row.found:
            stat.calls += 1
            stat.total_ms += float(row.duration_ms)
            if row.task_id:
                stat.tasks.add(row.task_id)
            if row.agent_key:
                stat.agents.add(row.agent_key)
        else:
            stat.misses += 1
        if stat.first_used_at is None or row.at < stat.first_used_at:
            stat.first_used_at = float(row.at)
        if stat.last_used_at is None or row.at > stat.last_used_at:
            stat.last_used_at = float(row.at)
    return stats


def merge_stats(base: Iterable[SkillStat], extra: Iterable[SkillStat]) -> dict[str, SkillStat]:
    """把「已安装但零调用」的 skill（``base``）与真实统计（``extra``）合并。

    skill 列表页要显示「一次都没被调用过」的 skill（calls=0），
    而计量库里没有它的行——不合并就会「装过的 skill 在列表里消失」。
    """
    out: dict[str, SkillStat] = {item.skill: item for item in base}
    for item in extra:
        existing = out.get(item.skill)
        if existing is None:
            out[item.skill] = item
            continue
        existing.calls += item.calls
        existing.misses += item.misses
        existing.total_ms += item.total_ms
        existing.tasks |= item.tasks
        existing.agents |= item.agents
        if item.first_used_at is not None:
            existing.first_used_at = (
                item.first_used_at if existing.first_used_at is None
                else min(existing.first_used_at, item.first_used_at))
        if item.last_used_at is not None:
            existing.last_used_at = (
                item.last_used_at if existing.last_used_at is None
                else max(existing.last_used_at, item.last_used_at))
    return out


class SkillUsageStore(ABC):
    """使用计量存储接口。公开方法在基类，子类只实现「追加/取回/清空」。"""

    @abstractmethod
    def _append(self, row: UsageRow) -> None:
        """追加一条明细。"""

    @abstractmethod
    def _all_rows(self, limit: int = 0) -> list[UsageRow]:
        """取回明细（新的在前；``limit=0`` 表示全量）。"""

    @abstractmethod
    def _clear(self, skill: str | None) -> int:
        """清空明细（全部或某个 skill），返回删除条数。"""

    # ------------------------------------------------------------ 写

    def record(
        self,
        skill: str,
        *,
        duration_ms: float = 0.0,
        at: float | None = None,
        task_id: str = "",
        agent_key: str = "",
        found: bool = True,
        args_len: int = 0,
    ) -> UsageRow:
        """记一次调用。``found=False`` 表示「要了这个 skill，但它不存在」。"""
        name = normalize_skill_name(skill)
        if not name:
            raise ValueError("skill 名不能为空")
        row = UsageRow(
            skill=name,
            at=now_or(at),
            duration_ms=max(0.0, float(duration_ms or 0.0)),
            task_id=str(task_id or ""),
            agent_key=str(agent_key or ""),
            found=bool(found),
            args_len=max(0, int(args_len or 0)),
        )
        self._append(row)
        return row

    def clear(self, skill: str | None = None) -> int:
        """清空计量（卸载 skill 时调用）。"""
        return self._clear(normalize_skill_name(skill) if skill else None)

    # ------------------------------------------------------------ 读

    def rows(self, *, limit: int = 200, skill: str | None = None,
             found: bool | None = None) -> list[UsageRow]:
        """明细（新的在前），可按 skill / found 过滤。"""
        rows = self._all_rows(max(0, int(limit)))
        out = []
        target = normalize_skill_name(skill) if skill else None
        for row in rows:
            if target is not None and row.skill != target:
                continue
            if found is not None and bool(row.found) != bool(found):
                continue
            out.append(row)
            if limit and len(out) >= int(limit):
                break
        return out

    def stats(self) -> dict[str, SkillStat]:
        """按 skill 聚合（零调用的 skill 不在里面——那是 merge_stats 的事）。"""
        return aggregate(self._all_rows(0))

    def stat(self, skill: str) -> SkillStat:
        """单个 skill 的统计（没有记录时返回零值对象，不报错）。"""
        name = normalize_skill_name(skill)
        return self.stats().get(name, SkillStat(skill=name))

    def summary(self, *, limit: int = 20) -> dict[str, Any]:
        """总览：top N + 总数 + miss 列表（给「用量」面板用）。"""
        stats = self.stats()
        ordered = sorted(stats.values(),
                         key=lambda item: (item.calls, item.last_used_at or 0),
                         reverse=True)
        missing = sorted((item for item in stats.values() if item.misses),
                         key=lambda item: item.misses, reverse=True)
        return {
            "skills": len(stats),
            "total_calls": sum(item.calls for item in stats.values()),
            "total_ms": round(sum(item.total_ms for item in stats.values()), 3),
            "top": [item.to_dict() for item in ordered[: max(0, int(limit))]],
            "missing": [{"skill": item.skill, "misses": item.misses}
                        for item in missing[: max(0, int(limit))]],
        }

    def close(self) -> None:  # pragma: no cover - 内存版无需清理
        """释放资源。"""


# ------------------------------------------------------------------ 内存实现


class MemorySkillUsageStore(SkillUsageStore):
    """进程内计量（单测/单进程）。"""

    def __init__(self) -> None:
        self._rows: list[UsageRow] = []
        self._mutex = threading.RLock()

    def _append(self, row: UsageRow) -> None:
        with self._mutex:
            self._rows.append(row)
            if len(self._rows) > MAX_MEMORY_ROWS:
                self._rows = self._rows[-MAX_MEMORY_ROWS:]

    def _all_rows(self, limit: int = 0) -> list[UsageRow]:
        with self._mutex:
            rows = list(reversed(self._rows))
        return rows[:limit] if limit else rows

    def _clear(self, skill: str | None) -> int:
        with self._mutex:
            if skill is None:
                removed = len(self._rows)
                self._rows.clear()
                return removed
            keep = [row for row in self._rows if row.skill != skill]
            removed = len(self._rows) - len(keep)
            self._rows = keep
            return removed


# ------------------------------------------------------------------ SQLite 实现

_SQLITE_DDL = """
CREATE TABLE IF NOT EXISTS skill_usage (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    skill       TEXT NOT NULL,
    at          REAL NOT NULL,
    duration_ms REAL NOT NULL DEFAULT 0,
    task_id     TEXT NOT NULL DEFAULT '',
    agent_key   TEXT NOT NULL DEFAULT '',
    found       INTEGER NOT NULL DEFAULT 1,
    args_len    INTEGER NOT NULL DEFAULT 0
);
-- 明细查询几乎总是「某个 skill 的最近 N 条」或「最近 N 条」，两条索引各覆盖一种。
CREATE INDEX IF NOT EXISTS idx_usage_skill ON skill_usage(skill, at);
CREATE INDEX IF NOT EXISTS idx_usage_at ON skill_usage(at);
"""


class SQLiteSkillUsageStore(SkillUsageStore):
    """SQLite 计量：跨进程共享，重启后统计不丢。"""

    def __init__(self, path: str = ":memory:", *, timeout: float = 10.0) -> None:
        self.path = path
        if path != ":memory:":
            directory = os.path.dirname(os.path.abspath(path))
            if directory:
                os.makedirs(directory, exist_ok=True)
        self._mutex = threading.RLock()
        self._conn = sqlite3.connect(path, timeout=timeout, check_same_thread=False,
                                     isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.execute("PRAGMA busy_timeout=5000")
        self._conn.executescript(_SQLITE_DDL)

    def _append(self, row: UsageRow) -> None:
        with self._mutex:
            self._conn.execute(
                "INSERT INTO skill_usage(skill, at, duration_ms, task_id, agent_key, "
                "found, args_len) VALUES (?,?,?,?,?,?,?)",
                (row.skill, row.at, row.duration_ms, row.task_id, row.agent_key,
                 1 if row.found else 0, row.args_len))

    def _all_rows(self, limit: int = 0) -> list[UsageRow]:
        sql = ("SELECT skill, at, duration_ms, task_id, agent_key, found, args_len "
               "FROM skill_usage ORDER BY at DESC, id DESC")
        args: list[Any] = []
        if limit:
            sql += " LIMIT ?"
            args.append(int(limit))
        with self._mutex:
            rows = self._conn.execute(sql, args).fetchall()
        return [UsageRow.from_dict(dict(row)) for row in rows]

    def _clear(self, skill: str | None) -> int:
        with self._mutex:
            cursor = self._conn.cursor()
            if skill is None:
                cursor.execute("DELETE FROM skill_usage")
            else:
                cursor.execute("DELETE FROM skill_usage WHERE skill=?", (skill,))
            removed = cursor.rowcount
            cursor.close()
        return int(removed or 0)

    def close(self) -> None:
        with self._mutex:
            try:
                self._conn.close()
            except sqlite3.Error:  # pragma: no cover
                pass

    # 额外的运维能力：按天导出（报表/成本分析用）

    def daily(self, *, days: int = 30) -> list[dict[str, Any]]:
        """按天聚合的调用量与耗时（SQLite 的 ``date()`` 按 UTC 切天）。"""
        with self._mutex:
            rows = self._conn.execute(
                "SELECT date(at, 'unixepoch') AS day, COUNT(*) AS calls, "
                "SUM(duration_ms) AS total_ms FROM skill_usage "
                "WHERE found=1 GROUP BY day ORDER BY day DESC LIMIT ?",
                (max(1, int(days)),)).fetchall()
        return [{"day": row["day"], "calls": int(row["calls"] or 0),
                 "total_ms": round(float(row["total_ms"] or 0), 3)} for row in rows]


# ------------------------------------------------------------------ 工厂


def open_usage_store(path: str | None = None) -> SkillUsageStore:
    """``None``/``":memory:"`` → 内存实现；其余路径 → SQLite 实现。"""
    if path is None:
        return MemorySkillUsageStore()
    text = str(path).strip()
    if text in ("", ":memory:"):
        return MemorySkillUsageStore()
    return SQLiteSkillUsageStore(text)


def row_to_json(row: UsageRow) -> str:
    """明细行序列化（路由层返回前做一次，保证字节稳定）。"""
    return json.dumps(row.to_dict(), ensure_ascii=False, sort_keys=True)


__all__ = [
    "MAX_MEMORY_ROWS",
    "MAX_SKILL_NAME_LEN",
    "MemorySkillUsageStore",
    "SQLiteSkillUsageStore",
    "SkillStat",
    "SkillUsageStore",
    "UsageRow",
    "aggregate",
    "merge_stats",
    "normalize_skill_name",
    "now_or",
    "open_usage_store",
    "row_to_json",
]
