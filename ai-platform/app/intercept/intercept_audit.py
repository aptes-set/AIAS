"""intercept 决策审计：**append-only**（S5.6-01）。

为什么不用 ``app.security.audit.record``：那个是 jsonl 事件流（按天分文件、只给排查看、
没有结构、没有查询、没有"谁批准了哪一次参数修改"）。人工在环的审计要求是**举证级**的：

    谁（actor） · 何时（at） · 对哪个请求（request_id） · 做了什么决策（action）
    · 改了什么（diff / args_before / args_after） · 结果（result） · 耗时（duration_ms）

两类实现，同一个接口：

    InMemoryAudit     进程内，单测/单机默认
    SqliteAudit       落 ``intercept_audit`` 表，重启不丢，用触发器**从数据库层面**
                      禁止 UPDATE / DELETE（不是"约定不改"，是改就抛错）

**禁止改历史**：两个实现都提供 ``update()`` / ``delete()``，调用即抛
:class:`AuditImmutableError`；记录本体是 ``frozen dataclass``，直接赋值也抛
:class:`dataclasses.FrozenInstanceError`。审计只能追加，纠错靠再追加一条。
"""
from __future__ import annotations

import json
import sqlite3
import threading
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Sequence

#: 允许的决策动作（含挂起/记忆，全部要落库）。
ACTIONS: tuple[str, ...] = (
    "suspend", "approve", "modify", "reject", "timeout", "remember", "forget",
)
#: 决策后的结果态。
RESULTS: tuple[str, ...] = ("pending", "approved", "rejected")


class AuditImmutableError(RuntimeError):
    """审计是 append-only：任何 update/delete 都是错误，不是"没实现"。"""


def _canon(value: Any) -> str:
    """稳定序列化，用于比较两个参数是否真的不同。"""
    try:
        return json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return repr(value)


def diff_args(
    before: Mapping[str, Any] | None,
    after: Mapping[str, Any] | None,
) -> dict[str, dict[str, Any]]:
    """参数差异：``{"added": {...}, "removed": {...}, "changed": {k: {before, after}}}``。

    无差异返回 ``{}``（批准未改参数时 diff 为空，不写噪声）。
    """
    before = dict(before or {})
    after = dict(after or {})
    added = {key: after[key] for key in after if key not in before}
    removed = {key: before[key] for key in before if key not in after}
    changed: dict[str, dict[str, Any]] = {}
    for key in before:
        if key in after and _canon(before[key]) != _canon(after[key]):
            changed[key] = {"before": before[key], "after": after[key]}
    out: dict[str, dict[str, Any]] = {}
    if added:
        out["added"] = added
    if removed:
        out["removed"] = removed
    if changed:
        out["changed"] = changed
    return out


@dataclass(frozen=True)
class AuditRecord:
    """一条不可变的审计行。"""

    seq: int
    at: float
    action: str
    result: str
    request_id: str = ""
    task_id: str = ""
    actor: str = ""
    tool: str = ""
    target: str = ""
    reason: str = ""
    diff: Mapping[str, Any] = field(default_factory=dict)
    args_before: Mapping[str, Any] = field(default_factory=dict)
    args_after: Mapping[str, Any] = field(default_factory=dict)
    duration_ms: float = 0.0
    evidence: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "seq": self.seq,
            "at": self.at,
            "request_id": self.request_id,
            "task_id": self.task_id,
            "actor": self.actor,
            "action": self.action,
            "result": self.result,
            "tool": self.tool,
            "target": self.target,
            "reason": self.reason,
            "diff": dict(self.diff),
            "args_before": dict(self.args_before),
            "args_after": dict(self.args_after),
            "duration_ms": self.duration_ms,
            "evidence": list(self.evidence),
        }

    @property
    def changed(self) -> bool:
        return bool(self.diff)


def _matches(record: AuditRecord, filters: Mapping[str, Any]) -> bool:
    """共用过滤语义（两个实现行为一致，避免"内存能查、库里查不到"）。"""
    for key in ("task_id", "request_id", "actor", "action", "tool", "result"):
        want = filters.get(key)
        if want is not None and want != "" and getattr(record, key) != want:
            return False
    since = filters.get("since")
    if since is not None and record.at < float(since):
        return False
    until = filters.get("until")
    if until is not None and record.at > float(until):
        return False
    return True


class InterceptAudit:
    """审计接口。子类只实现 :meth:`append` / :meth:`records`。"""

    def __init__(self) -> None:
        self._lock = threading.RLock()

    # -- 写 --------------------------------------------------------------
    def append(
        self,
        *,
        action: str,
        actor: str = "",
        request_id: str = "",
        task_id: str = "",
        result: str = "",
        tool: str = "",
        target: str = "",
        reason: str = "",
        at: float = 0.0,
        diff: Mapping[str, Any] | None = None,
        args_before: Mapping[str, Any] | None = None,
        args_after: Mapping[str, Any] | None = None,
        duration_ms: float = 0.0,
        evidence: Sequence[str] | None = None,
    ) -> AuditRecord:
        raise NotImplementedError

    def record_decision(self, **fields: Any) -> AuditRecord:
        """:meth:`append` 的语义别名（决策落库的唯一入口）。"""
        return self.append(**fields)

    # -- 读 --------------------------------------------------------------
    def records(self) -> list[AuditRecord]:
        raise NotImplementedError

    def query(
        self,
        *,
        task_id: str | None = None,
        request_id: str | None = None,
        actor: str | None = None,
        action: str | None = None,
        tool: str | None = None,
        result: str | None = None,
        since: float | None = None,
        until: float | None = None,
        limit: int | None = None,
        newest_first: bool = False,
    ) -> list[AuditRecord]:
        """按任务/请求/决策人/动作/时间窗查询。"""
        filters = {
            "task_id": task_id, "request_id": request_id, "actor": actor,
            "action": action, "tool": tool, "result": result,
            "since": since, "until": until,
        }
        rows = [row for row in self.records() if _matches(row, filters)]
        if newest_first:
            rows = list(reversed(rows))
        if limit is not None:
            rows = rows[: max(0, int(limit))]
        return rows

    def count(self, **filters: Any) -> int:
        return len(self.query(**filters))

    def last(self, **filters: Any) -> AuditRecord | None:
        rows = self.query(newest_first=True, limit=1, **filters)
        return rows[0] if rows else None

    # -- 明确禁止 --------------------------------------------------------
    def update(self, *args: Any, **kwargs: Any) -> None:
        raise AuditImmutableError(
            "intercept 审计是 append-only：不允许 update 历史决策（请追加一条更正记录）"
        )

    def delete(self, *args: Any, **kwargs: Any) -> None:
        raise AuditImmutableError(
            "intercept 审计是 append-only：不允许 delete 历史决策（请追加一条更正记录）"
        )

    def truncate(self, *args: Any, **kwargs: Any) -> None:
        raise AuditImmutableError("intercept 审计是 append-only：不允许清空")

    def close(self) -> None:  # pragma: no cover - 子类按需覆盖
        return None


class InMemoryAudit(InterceptAudit):
    """进程内实现（单测/单机默认）。"""

    def __init__(self) -> None:
        super().__init__()
        self._rows: list[AuditRecord] = []

    def append(self, **fields: Any) -> AuditRecord:
        with self._lock:
            seq = len(self._rows) + 1
            record = AuditRecord(
                seq=seq,
                at=float(fields.get("at") or 0.0),
                action=str(fields.get("action") or ""),
                result=str(fields.get("result") or ""),
                request_id=str(fields.get("request_id") or ""),
                task_id=str(fields.get("task_id") or ""),
                actor=str(fields.get("actor") or ""),
                tool=str(fields.get("tool") or ""),
                target=str(fields.get("target") or ""),
                reason=str(fields.get("reason") or ""),
                diff=dict(fields.get("diff") or {}),
                args_before=dict(fields.get("args_before") or {}),
                args_after=dict(fields.get("args_after") or {}),
                duration_ms=float(fields.get("duration_ms") or 0.0),
                evidence=tuple(fields.get("evidence") or ()),
            )
            self._rows.append(record)
            return record

    def records(self) -> list[AuditRecord]:
        with self._lock:
            return list(self._rows)

    def __len__(self) -> int:
        with self._lock:
            return len(self._rows)


_SCHEMA = (
    """
    CREATE TABLE IF NOT EXISTS intercept_audit (
        seq          INTEGER PRIMARY KEY AUTOINCREMENT,
        at           REAL    NOT NULL DEFAULT 0,
        request_id   TEXT    NOT NULL DEFAULT '',
        task_id      TEXT    NOT NULL DEFAULT '',
        actor        TEXT    NOT NULL DEFAULT '',
        action       TEXT    NOT NULL,
        tool         TEXT    NOT NULL DEFAULT '',
        target       TEXT    NOT NULL DEFAULT '',
        result       TEXT    NOT NULL DEFAULT '',
        reason       TEXT    NOT NULL DEFAULT '',
        diff_json    TEXT    NOT NULL DEFAULT '{}',
        before_json  TEXT    NOT NULL DEFAULT '{}',
        after_json   TEXT    NOT NULL DEFAULT '{}',
        duration_ms  REAL    NOT NULL DEFAULT 0,
        evidence_json TEXT   NOT NULL DEFAULT '[]'
    )
    """,
    """
    CREATE TRIGGER IF NOT EXISTS intercept_audit_no_update
    BEFORE UPDATE ON intercept_audit
    BEGIN SELECT RAISE(ABORT, 'intercept audit is append-only'); END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS intercept_audit_no_delete
    BEFORE DELETE ON intercept_audit
    BEGIN SELECT RAISE(ABORT, 'intercept audit is append-only'); END
    """,
)


class SqliteAudit(InterceptAudit):
    """sqlite3 实现：重启不丢，UPDATE/DELETE 被触发器拒绝。"""

    def __init__(self, path: str = ":memory:") -> None:
        super().__init__()
        self.path = path
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            for statement in _SCHEMA:
                self._conn.execute(statement)
            self._conn.commit()

    def append(self, **fields: Any) -> AuditRecord:
        params = (
            float(fields.get("at") or 0.0),
            str(fields.get("request_id") or ""),
            str(fields.get("task_id") or ""),
            str(fields.get("actor") or ""),
            str(fields.get("action") or ""),
            str(fields.get("tool") or ""),
            str(fields.get("target") or ""),
            str(fields.get("result") or ""),
            str(fields.get("reason") or ""),
            _canon(fields.get("diff") or {}),
            _canon(fields.get("args_before") or {}),
            _canon(fields.get("args_after") or {}),
            float(fields.get("duration_ms") or 0.0),
            _canon(list(fields.get("evidence") or ())),
        )
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO intercept_audit (at, request_id, task_id, actor, action,"
                " tool, target, result, reason, diff_json, before_json, after_json,"
                " duration_ms, evidence_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                params,
            )
            self._conn.commit()
            seq = int(cur.lastrowid or 0)
        return AuditRecord(
            seq=seq,
            at=params[0],
            action=params[4],
            result=params[7],
            request_id=params[1],
            task_id=params[2],
            actor=params[3],
            tool=params[5],
            target=params[6],
            reason=params[8],
            diff=dict(fields.get("diff") or {}),
            args_before=dict(fields.get("args_before") or {}),
            args_after=dict(fields.get("args_after") or {}),
            duration_ms=params[12],
            evidence=tuple(fields.get("evidence") or ()),
        )

    def records(self) -> list[AuditRecord]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM intercept_audit ORDER BY seq ASC"
            ).fetchall()
        out: list[AuditRecord] = []
        for row in rows:
            out.append(AuditRecord(
                seq=int(row["seq"]),
                at=float(row["at"]),
                action=str(row["action"]),
                result=str(row["result"]),
                request_id=str(row["request_id"]),
                task_id=str(row["task_id"]),
                actor=str(row["actor"]),
                tool=str(row["tool"]),
                target=str(row["target"]),
                reason=str(row["reason"]),
                diff=json.loads(row["diff_json"] or "{}"),
                args_before=json.loads(row["before_json"] or "{}"),
                args_after=json.loads(row["after_json"] or "{}"),
                duration_ms=float(row["duration_ms"]),
                evidence=tuple(json.loads(row["evidence_json"] or "[]")),
            ))
        return out

    def raw_execute(self, sql: str, params: Iterable[Any] = ()) -> None:
        """直连 SQL（只给测试证明触发器真的拦得住，不给业务用）。"""
        with self._lock:
            self._conn.execute(sql, tuple(params))
            self._conn.commit()

    def close(self) -> None:
        try:
            self._conn.close()
        except sqlite3.Error:  # pragma: no cover - 已关闭
            pass

    def __len__(self) -> int:
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) AS n FROM intercept_audit").fetchone()
        return int(row["n"] if row is not None else 0)


def make_audit(path: str | None = None) -> InterceptAudit:
    """``path`` 为空 → 内存实现；给了路径（含 ``:memory:``）→ sqlite 实现。"""
    if not path:
        return InMemoryAudit()
    return SqliteAudit(path)


__all__ = [
    "ACTIONS",
    "AuditImmutableError",
    "AuditRecord",
    "InMemoryAudit",
    "InterceptAudit",
    "RESULTS",
    "SqliteAudit",
    "diff_args",
    "make_audit",
]
