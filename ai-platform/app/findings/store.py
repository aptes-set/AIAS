"""``findings`` 表的读写层：分页 / 过滤 / 分组 / 统计 / 状态白名单 / 级联删除。

对齐 ARTEX ``db/findings.go``（``listFindings`` / ``findingGroups`` /
``findingStats`` / ``updateFindingStatus`` / ``deleteFinding``）与
``db/finding_assets.go`` 里「按 asset_ids 反查」的那一段。

**为什么单开一个 store 而不是塞进 service**：这一层是纯 SQL + 取值域校验，
没有任何业务判断（「证据该不该成为 finding」在 :mod:`app.findings.service`，
复测写回判据在 :mod:`app.retest.retest_service`）。把 SQL 和判据分开，测试可以
只启一个内存库就把分页/过滤/排序断言清楚，不必构造证据组。

四条硬约束（都来自 DDL，写在这里而不是记住它）：

1. ``status`` 九档白名单：库里有 ``CHECK``，但写入前先按 Python 侧白名单拦一道，
   报错信息才带「允许哪些值」，否则调用方只能看到 ``sqlite3.IntegrityError``；
2. ``(task_id, node_id)`` 部分唯一索引 → 同节点重复落库必须**幂等 upsert**
   （worker 重跑同一节点是常态，插两次会让整条任务链炸在约束上）；
3. ``q`` 走 ``LIKE`` 且转义 ``%`` / ``_``：不转义的话用户搜 ``100%`` 会命中一切，
   而 ``_`` 会变成任意单字符通配——这是搜索框最容易被当成「SQL 通配符」的地方；
4. 分页上限 200 / 默认 20，与 ``app/runtime/asset_service.py`` 同口径
   （``DEFAULT_PAGE_SIZE`` / ``MAX_PAGE_SIZE``），裁剪只有一处：``clamp_pagination``。
"""

from __future__ import annotations

import time
from typing import Any, Iterable, Sequence

from app.db.conn import transaction
from app.findings.models import (
    SEVERITY_ORDER,
    SEVERITY_RANK,
    DBFinding,
    FindingFilter,
    FindingGroup,
    FindingMeta,
    FindingStats,
    asset_ids_to_db,
)
from app.services.finding_rules import SEVERITIES as RULE_SEVERITIES

__all__ = [
    "DEFAULT_PAGE_SIZE",
    "FINDING_STATUSES",
    "MAX_PAGE_SIZE",
    "SORT_ORDERS",
    "FindingStoreError",
    "add_finding",
    "bump_evidence_version",
    "clamp_pagination",
    "deepen_children",
    "delete_finding",
    "delete_findings_by_task",
    "finding_meta_by_node_id",
    "finding_stats",
    "get_finding",
    "list_finding_groups",
    "list_findings_for_export",
    "list_findings_page",
    "set_finding_name",
    "set_finding_report_by_node",
    "set_finding_severity",
    "set_finding_status",
    "set_finding_vulnclass",
    "valid_finding_status",
    "valid_severity",
]

#: 与 ``app/runtime/asset_service.py`` 同口径。改这里 = 改全平台分页语义。
DEFAULT_PAGE_SIZE = 20
MAX_PAGE_SIZE = 200

#: ``findings.status`` 白名单，逐字照 DDL 的 ``CHECK (status IN (...))``。
FINDING_STATUSES: tuple[str, ...] = (
    "open", "triaged", "confirmed", "fixed", "accepted",
    "false_positive", "duplicate", "wontfix", "archived",
)

#: 允许的排序键。白名单而非拼字符串：``sort`` 直接从 query string 来，
#: 拼进 ``ORDER BY`` 就是注入面（ORDER BY 不能参数化）。
SORT_ORDERS: dict[str, str] = {
    "created_at_desc": "f.created_at DESC, f.id DESC",
    "created_at_asc": "f.created_at ASC, f.id ASC",
    "id_desc": "f.id DESC",
    "id_asc": "f.id ASC",
    "severity_desc": (
        "CASE f.severity WHEN 'critical' THEN 0 WHEN 'high' THEN 1 "
        "WHEN 'medium' THEN 2 WHEN 'low' THEN 3 ELSE 4 END ASC, f.created_at DESC"
    ),
    "severity_asc": (
        "CASE f.severity WHEN 'critical' THEN 0 WHEN 'high' THEN 1 "
        "WHEN 'medium' THEN 2 WHEN 'low' THEN 3 ELSE 4 END DESC, f.created_at DESC"
    ),
    "status_asc": "f.status ASC, f.id DESC",
}

#: LIKE 转义字符。``q`` 里的 ``%`` / ``_`` / ``\`` 一律加前缀，见 ``_like_escape``。
_LIKE_ESCAPE = "\\"


class FindingStoreError(ValueError):
    """findings 存储层的**业务**错误：带 ``code``，HTTP 层按码给状态码。"""

    TASK_REQUIRED = "task_required"
    NOT_FOUND = "finding_not_found"
    INVALID_STATUS = "invalid_status"
    INVALID_SEVERITY = "invalid_severity"
    INVALID_NAME = "invalid_name"
    INVALID_SORT = "invalid_sort"

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"[{code}] {message}")
        self.code = str(code)
        self.message = str(message)

    def as_dict(self) -> dict[str, str]:
        return {"code": self.code, "message": self.message}


# ------------------------------------------------------------------ 取值域


def valid_finding_status() -> tuple[str, ...]:
    """``findings.status`` 的合法取值（DDL 的九档，顺序即文档顺序）。"""
    return FINDING_STATUSES


def valid_severity() -> tuple[str, ...]:
    """``findings.severity`` 的合法取值。

    口径直接取 ``app/services/finding_rules.py::SEVERITIES``——那是 finding 生成
    规则层写死并冻结的等级集（critical/high/medium/low/info）。这里**不另立一套**：
    两套等级集一旦分叉，「规则层产出的 critical 落库时被判非法」就是必然结局。
    """
    return tuple(RULE_SEVERITIES)


def clamp_pagination(page: Any, page_size: Any) -> tuple[int, int]:
    """页码/页长收敛：``(>=1, 1..MAX_PAGE_SIZE)``，非法值退回默认。

    唯一的裁剪点（见模块头注释第 4 条）。``bool`` 被排除：``page_size=True``
    在 Python 里等于 1，那是个静默的错。
    """
    page_no = 1
    if isinstance(page, int) and not isinstance(page, bool) and page >= 1:
        page_no = min(int(page), 10 ** 9)
    size = DEFAULT_PAGE_SIZE
    if isinstance(page_size, int) and not isinstance(page_size, bool) and page_size >= 1:
        size = min(int(page_size), MAX_PAGE_SIZE)
    return page_no, size


def _require_status(status: str) -> str:
    value = str(status or "").strip()
    if value not in FINDING_STATUSES:
        raise FindingStoreError(
            FindingStoreError.INVALID_STATUS,
            f"status={status!r} 非法；允许 {list(FINDING_STATUSES)}",
        )
    return value


def _require_severity(severity: str) -> str:
    value = str(severity or "").strip() or "info"
    if value not in valid_severity():
        raise FindingStoreError(
            FindingStoreError.INVALID_SEVERITY,
            f"severity={severity!r} 非法；允许 {list(valid_severity())}",
        )
    return value


def _like_escape(text: str) -> str:
    """转义 ``LIKE`` 的通配符，让 ``q`` 按「字面量」匹配。

    顺序要紧：先转义反斜杠本身，再转 ``%`` / ``_``——反过来会把刚加进去的
    转义反斜杠再转一遍，``\\%`` 就变成「字面反斜杠 + 通配符」。
    """
    return (
        str(text or "")
        .replace(_LIKE_ESCAPE, _LIKE_ESCAPE * 2)
        .replace("%", _LIKE_ESCAPE + "%")
        .replace("_", _LIKE_ESCAPE + "_")
    )


# ------------------------------------------------------------------ 过滤/排序


def _filter_clauses(f: FindingFilter) -> tuple[list[str], list[Any]]:
    """把 :class:`FindingFilter` 编成 ``WHERE`` 片段 + 参数（全部参数化）。"""
    where: list[str] = []
    params: list[Any] = []
    if f.task_id:
        where.append("f.task_id = ?")
        params.append(str(f.task_id))
    if f.vulnclass:
        where.append("f.vulnclass = ?")
        params.append(str(f.vulnclass))
    if f.severity:
        where.append("f.severity = ?")
        params.append(str(f.severity))
    if f.status:
        where.append("f.status = ?")
        params.append(str(f.status))
    if f.q:
        pattern = f"%{_like_escape(str(f.q))}%"
        where.append(
            "(f.name LIKE ? ESCAPE '\\' OR f.summary LIKE ? ESCAPE '\\' "
            "OR f.evidence LIKE ? ESCAPE '\\' OR f.vulnclass LIKE ? ESCAPE '\\')"
        )
        params.extend([pattern] * 4)
    if f.asset_ids:
        # 任一资产命中即算（「这些资产上有什么问题」是 OR 语义）。
        # json_each 把 findings.asset_ids 这列 JSON 文本展开成表，无需额外索引：
        # 单任务内量级小，PG 侧的 JSONB+GIN 在 sqlite 没有等价物。
        ids = [str(item) for item in f.asset_ids if str(item)]
        if ids:
            placeholders = ",".join("?" for _ in ids)
            where.append(
                "EXISTS (SELECT 1 FROM json_each(f.asset_ids) je "
                f"WHERE je.value IN ({placeholders}))"
            )
            params.extend(ids)
    if f.company_id is not None:
        where.append(
            "EXISTS (SELECT 1 FROM json_each(f.asset_ids) je "
            "JOIN assets a ON a.id = je.value WHERE a.company_id = ?)"
        )
        params.append(int(f.company_id))
    return where, params


def _where_sql(where: Sequence[str]) -> str:
    return (" WHERE " + " AND ".join(where)) if where else ""


def _order_sql(sort: str) -> str:
    key = str(sort or "created_at_desc").strip() or "created_at_desc"
    if key not in SORT_ORDERS:
        raise FindingStoreError(
            FindingStoreError.INVALID_SORT,
            f"sort={sort!r} 非法；允许 {sorted(SORT_ORDERS)}",
        )
    return SORT_ORDERS[key]


# ---------------------------------------------------------------------- 写入


def add_finding(
    conn: Any,
    task_id: str,
    *,
    node_id: int | None = None,
    vulnclass: str = "",
    name: str = "",
    severity: str = "info",
    summary: str = "",
    evidence: str = "",
    worker: str = "",
    asset_ids: Iterable[Any] = (),
) -> int:
    """写一条 finding，返回 id。

    ``node_id`` 非空时按 ``(task_id, node_id)`` **幂等 upsert**（对齐 partial
    unique index ``uq_findings_node``）：同一节点被同一 worker 重跑时更新内容、
    保留 ``id`` 与 ``created_at``，并且**只在 evidence 真变了**才 +1
    ``evidence_version``——版本号乱涨会让「报告是否过期」这个判据彻底失效。

    ``evidence_version`` 初值：有证据记 1、无证据记 0。这样
    ``report_evidence_version=0`` 天然表示「还没写过报告」，不需要额外哨兵值。

    ``asset_ids`` 有一条**刻意的不对称**：更新时传入空集合**不清空**已有归属。
    调用方（例如 ``findings_from_evidence``）常常不知道资产归属，传个空元组只是
    「没意见」，不是「把这些资产摘掉」。要清空请显式调资产侧接口——否则一次
    worker 重跑就会静默抹掉人工补的归属。
    """
    task = str(task_id or "").strip()
    if not task:
        raise FindingStoreError(
            FindingStoreError.TASK_REQUIRED, "finding 必须归属一个 task：task_id 不能为空"
        )
    sev = _require_severity(severity)
    assets_json = asset_ids_to_db(asset_ids)
    text_evidence = str(evidence or "")
    now = time.time()

    with transaction(conn) as cur:
        if node_id is not None:
            existing = cur.execute(
                "SELECT id, evidence, evidence_version, asset_ids FROM findings "
                "WHERE task_id = ? AND node_id = ?",
                (task, int(node_id)),
            ).fetchone()
            if existing is not None:
                finding_id = int(existing["id"])
                old_evidence = str(existing["evidence"] or "")
                version = int(existing["evidence_version"] or 0)
                if text_evidence != old_evidence:
                    version += 1
                merged_assets = assets_json
                if assets_json == "[]":
                    merged_assets = str(existing["asset_ids"] or "[]")
                cur.execute(
                    "UPDATE findings SET vulnclass = ?, name = ?, severity = ?, "
                    "summary = ?, evidence = ?, worker = ?, asset_ids = ?, "
                    "evidence_version = ? WHERE id = ?",
                    (str(vulnclass or ""), str(name or ""), sev, str(summary or ""),
                     text_evidence, str(worker or ""), merged_assets, version, finding_id),
                )
                return finding_id
        version = 1 if text_evidence.strip() else 0
        cur.execute(
            "INSERT INTO findings(task_id, node_id, vulnclass, name, severity, summary, "
            "evidence, worker, asset_ids, status, report, created_at, evidence_version, "
            "report_evidence_version) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'open', '', ?, ?, 0)",
            (task, None if node_id is None else int(node_id), str(vulnclass or ""),
             str(name or ""), sev, str(summary or ""), text_evidence, str(worker or ""),
             assets_json, now, version),
        )
        return int(cur.lastrowid)


def set_finding_status(conn: Any, finding_id: int, status: str) -> int:
    """改状态（白名单校验 + 状态 CAS + 历史一行），返回受影响行数（0/1）。

    B1-05 接线：这条路以前是「直接 UPDATE」，没有并发保护也不留历史。现在交给
    ``app.db.state_machine.transition_finding``：它用**当前状态**当 CAS 期望值
    （``findings`` 没有 version 列），并往 ``finding_status_history`` 写一条——
    「谁在什么时候把哪个 finding 从什么改成了什么」从此查得到。

    三条对外契约保持不变（既有 78 条 findings 用例逐条对过）：
      · 非法状态 → ``FindingStoreError(INVALID_STATUS)``，消息里仍带允许集（先走
        ``_require_status``，不依赖 state_machine 的异常类型）；
      · finding 不存在 → 返回 0（transition_finding 抛 FINDING_NOT_FOUND，这里转成 0）；
      · 同状态重复提交 → 返回 1 且**不写**历史（不是变更）。
    并发下状态被别人改走（StaleFindingStatus）→ 重读重试，最多 3 次；仍输就把冲突
    原样抛出——那是调用方该知道的事实（它的视图过期了），不是这里该吞掉的错。
    """
    value = _require_status(status)
    # 惰性 import：app.db 包初始化时不该把 app.findings 拖进来（反向依赖见 store 顶部）
    from app.db.state_machine import (  # noqa: PLC0415
        StaleFindingStatus,
        TaskStateError,
        transition_finding,
    )

    last: StaleFindingStatus | None = None
    for _attempt in range(3):
        try:
            transition_finding(conn, int(finding_id), value, actor="findings.store")
            return 1
        except StaleFindingStatus as exc:
            last = exc
            continue
        except TaskStateError:
            return 0          # finding 不存在：与改动前 "rowcount 0" 同一语义
    assert last is not None
    raise last


def set_finding_severity(conn: Any, finding_id: int, severity: str) -> int:
    value = _require_severity(severity)
    with transaction(conn) as cur:
        cur.execute("UPDATE findings SET severity = ? WHERE id = ?", (value, int(finding_id)))
        return int(cur.rowcount or 0)


def set_finding_name(conn: Any, finding_id: int, name: str) -> int:
    """改标题。空标题直接拒：报告目录靠 name 认条目，空串等于把条目藏了。"""
    value = str(name or "").strip()
    if not value:
        raise FindingStoreError(FindingStoreError.INVALID_NAME, "name 不能为空")
    with transaction(conn) as cur:
        cur.execute("UPDATE findings SET name = ? WHERE id = ?", (value, int(finding_id)))
        return int(cur.rowcount or 0)


def set_finding_vulnclass(conn: Any, finding_id: int, vulnclass: str) -> int:
    """改漏洞分类。允许置空（分类不确定时宁可留空，也不留一个错的分类）。"""
    with transaction(conn) as cur:
        cur.execute(
            "UPDATE findings SET vulnclass = ? WHERE id = ?",
            (str(vulnclass or "").strip(), int(finding_id)),
        )
        return int(cur.rowcount or 0)


def bump_evidence_version(conn: Any, finding_id: int) -> int:
    """``evidence_version + 1``，返回新版本号；finding 不存在返回 0。

    单独开一个函数而不是让调用方自己 UPDATE：版本号只有一个递增入口，
    才能保证它严格单调，报告过期判定（``evidence_version > report_evidence_version``）
    才站得住。
    """
    with transaction(conn) as cur:
        cur.execute(
            "UPDATE findings SET evidence_version = evidence_version + 1 WHERE id = ?",
            (int(finding_id),),
        )
        if not cur.rowcount:
            return 0
        row = cur.execute(
            "SELECT evidence_version FROM findings WHERE id = ?", (int(finding_id),)
        ).fetchone()
    return int(row["evidence_version"]) if row is not None else 0


def set_finding_report_by_node(conn: Any, task_id: str, node_id: int, report: str) -> int:
    """按 ``(task_id, node_id)`` 写报告，并把 ``report_evidence_version`` 对齐当前证据版本。

    为什么要同时写版本：报告是「基于第 N 版证据」的产物，写完不对齐就等于
    报告永远显示「已过期」或者永远显示「最新」，两种都不对。返回受影响行数
    （0 = 该节点下还没有 finding，调用方据此决定要不要先 add_finding）。
    """
    with transaction(conn) as cur:
        cur.execute(
            "UPDATE findings SET report = ?, report_evidence_version = evidence_version "
            "WHERE task_id = ? AND node_id = ?",
            (str(report or ""), str(task_id or "").strip(), int(node_id)),
        )
        return int(cur.rowcount or 0)


def delete_finding(conn: Any, finding_id: int) -> int:
    """删一条 finding。复测与证据绑定靠 ``ON DELETE CASCADE`` 一起走。"""
    with transaction(conn) as cur:
        cur.execute("DELETE FROM findings WHERE id = ?", (int(finding_id),))
        return int(cur.rowcount or 0)


def delete_findings_by_task(conn: Any, task_id: str) -> int:
    """按 task 级联删（``DeleteTaskOptions.DeleteFindings`` 的落点）。"""
    with transaction(conn) as cur:
        cur.execute("DELETE FROM findings WHERE task_id = ?", (str(task_id or "").strip(),))
        return int(cur.rowcount or 0)


# ---------------------------------------------------------------------- 读取


def get_finding(conn: Any, finding_id: int) -> DBFinding | None:
    row = conn.execute("SELECT * FROM findings WHERE id = ?", (int(finding_id),)).fetchone()
    return None if row is None else DBFinding.from_row(row)


def list_findings_page(conn: Any, f: FindingFilter) -> tuple[list[DBFinding], int]:
    """分页查询，返回 ``(rows, total)``。``total`` 是**过滤后**的总数（不是页内条数）。"""
    page, page_size = clamp_pagination(f.page, f.page_size)
    where, params = _filter_clauses(f)
    sql_where = _where_sql(where)
    total = int(conn.execute(
        f"SELECT COUNT(*) AS n FROM findings f{sql_where}", params
    ).fetchone()["n"])
    rows = conn.execute(
        f"SELECT f.* FROM findings f{sql_where} ORDER BY {_order_sql(f.sort)} LIMIT ? OFFSET ?",
        [*params, page_size, (page - 1) * page_size],
    ).fetchall()
    return [DBFinding.from_row(row) for row in rows], total


def list_findings_for_export(
    conn: Any,
    f: FindingFilter,
    ids: Sequence[int] | None = None,
    *,
    limit: int | None = None,
) -> list[DBFinding]:
    """导出用：不分页，按同一套过滤+排序取全量（可再按 ``ids`` 收窄）。

    ``limit`` 存在是为了资产树/打包这类「只需要前 N 条就够画」的调用方——
    导出接口本身不传它，因为「导出少了几条」比「导出慢」严重得多。
    """
    where, params = _filter_clauses(f)
    if ids:
        clean = [int(item) for item in ids]
        placeholders = ",".join("?" for _ in clean)
        where.append(f"f.id IN ({placeholders})")
        params.extend(clean)
    sql = f"SELECT f.* FROM findings f{_where_sql(where)} ORDER BY {_order_sql(f.sort)}"
    if limit is not None and int(limit) > 0:
        sql += " LIMIT ?"
        params.append(int(limit))
    return [DBFinding.from_row(row) for row in conn.execute(sql, params).fetchall()]


def list_finding_groups(
    conn: Any, f: FindingFilter, *, group_by: str = "task"
) -> tuple[list[FindingGroup], int, int]:
    """按某维度分桶，返回 ``(groups, total_groups, total_findings)``。

    后两个数不相等是常态：``total_groups`` 是桶数、``total_findings`` 是桶内
    findings 总数。它们分开返回是为了让「3 个任务里有 17 条问题」这种句子
    有地方落，而不是让调用方拿 ``len(groups)`` 当总数。
    """
    dimension = str(group_by or "task").strip() or "task"
    columns = {"task": "f.task_id", "vulnclass": "f.vulnclass",
               "severity": "f.severity", "status": "f.status"}
    column = columns.get(dimension)
    if column is None:
        raise FindingStoreError(
            FindingStoreError.INVALID_SORT,
            f"group_by={group_by!r} 非法；允许 {sorted(columns)}",
        )
    where, params = _filter_clauses(f)
    rows = conn.execute(
        f"SELECT {column} AS gkey, f.id, f.severity, f.status, f.created_at "
        f"FROM findings f{_where_sql(where)} ORDER BY {_order_sql(f.sort)}",
        params,
    ).fetchall()

    buckets: dict[str, FindingGroup] = {}
    for row in rows:
        key = str(row["gkey"] or "")
        group = buckets.get(key)
        if group is None:
            group = FindingGroup(key=key, group_by=dimension,
                                 first_created_at=float(row["created_at"] or 0.0),
                                 last_created_at=float(row["created_at"] or 0.0))
            buckets[key] = group
        group.count += 1
        group.finding_ids.append(int(row["id"]))
        status = str(row["status"] or "open")
        group.statuses[status] = group.statuses.get(status, 0) + 1
        severity = str(row["severity"] or "info")
        if SEVERITY_RANK.get(severity, 0) > SEVERITY_RANK.get(group.max_severity, 0):
            group.max_severity = severity
        stamp = float(row["created_at"] or 0.0)
        group.first_created_at = min(group.first_created_at, stamp)
        group.last_created_at = max(group.last_created_at, stamp)

    groups = sorted(buckets.values(), key=lambda g: (-g.count, g.key))
    total_findings = sum(g.count for g in groups)
    return groups, len(groups), total_findings


def finding_stats(conn: Any) -> FindingStats:
    """全局统计。零值桶显式补齐（见 :class:`FindingStats` 的 docstring）。"""
    by_status = {name: 0 for name in FINDING_STATUSES}
    for row in conn.execute("SELECT status, COUNT(*) AS n FROM findings GROUP BY status"):
        by_status[str(row["status"])] = int(row["n"])
    by_severity = {name: 0 for name in SEVERITY_ORDER}
    for row in conn.execute("SELECT severity, COUNT(*) AS n FROM findings GROUP BY severity"):
        by_severity[str(row["severity"])] = int(row["n"])
    by_vulnclass: dict[str, int] = {}
    for row in conn.execute(
        "SELECT vulnclass, COUNT(*) AS n FROM findings GROUP BY vulnclass ORDER BY n DESC"
    ):
        by_vulnclass[str(row["vulnclass"] or "")] = int(row["n"])
    agg = conn.execute(
        "SELECT COUNT(*) AS total, COUNT(DISTINCT task_id) AS tasks, "
        "SUM(CASE WHEN TRIM(evidence) <> '' THEN 1 ELSE 0 END) AS with_evidence, "
        "SUM(CASE WHEN TRIM(report) <> '' THEN 1 ELSE 0 END) AS with_report, "
        "SUM(CASE WHEN TRIM(report) <> '' AND evidence_version > report_evidence_version "
        "    THEN 1 ELSE 0 END) AS stale_reports, "
        "MAX(created_at) AS last_created_at FROM findings"
    ).fetchone()
    asset_total = 0
    for row in conn.execute("SELECT asset_ids FROM findings"):
        asset_total += len(DBFinding.from_row({"asset_ids": row["asset_ids"]}).asset_ids)
    return FindingStats(
        total=int(agg["total"] or 0),
        by_status=by_status,
        by_severity=by_severity,
        by_vulnclass=by_vulnclass,
        tasks=int(agg["tasks"] or 0),
        with_evidence=int(agg["with_evidence"] or 0),
        with_report=int(agg["with_report"] or 0),
        stale_reports=int(agg["stale_reports"] or 0),
        asset_refs=asset_total,
        last_created_at=float(agg["last_created_at"] or 0.0),
    )


def finding_meta_by_node_id(conn: Any, task_id: str) -> dict[int, FindingMeta]:
    """``{node_id: FindingMeta}``——worker 按节点查「有没有 finding / 报告过没过期」。

    只收 ``node_id IS NOT NULL`` 的行：``NULL`` 节点没有键可索引，混进来会让
    调用方拿到一个 ``None`` 键的字典项，落进 ``KeyError`` 或者被静默跳过。
    """
    rows = conn.execute(
        "SELECT id, node_id, status, evidence_version, report_evidence_version, report "
        "FROM findings WHERE task_id = ? AND node_id IS NOT NULL",
        (str(task_id or "").strip(),),
    ).fetchall()
    out: dict[int, FindingMeta] = {}
    for row in rows:
        meta = FindingMeta.from_row(row)
        if meta.node_id is None:  # pragma: no cover - SQL 已经排掉，双保险
            continue
        out[int(meta.node_id)] = meta
    return out


def deepen_children(conn: Any, finding_id: int) -> list[DBFinding]:
    """某 finding 的深化子条目（靠 evidence 里的 ``[deepen_of:<id>]`` 标记反查）。

    为什么用文本标记而不是新增列：DDL 已定稿（九张表、列名照抄），加列会破坏
    「DDL 是唯一来源」这条约束。标记写在 evidence 末尾，用 LIKE 反查，
    量级是单任务内，全表扫描可以接受。
    """
    marker = f"[deepen_of:{int(finding_id)}]"
    escaped = _like_escape(marker)
    rows = conn.execute(
        "SELECT * FROM findings WHERE evidence LIKE ? ESCAPE '\\' ORDER BY id ASC",
        (f"%{escaped}%",),
    ).fetchall()
    return [DBFinding.from_row(row) for row in rows]
