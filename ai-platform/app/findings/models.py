"""B1「扫描结果」子块的数据形状：finding / 复测 / 证据绑定 / 资产树 / 统计。

对齐 ARTEX ``db/findings.go`` / ``finding_retests.go`` / ``finding_assets.go`` /
``finding_traffic.go`` 的结构体，但**只保留 DDL 认的列**：``app/db/schema_b1.sql``
是唯一来源，Python 侧另加字段就等于「接口返回了库里没有的东西」，报告层与导出层
迟早会读到一份不存在的值。

四条口径：

1. **列名逐字照抄 DDL**（``findings`` 表实际 15 列：``id`` / ``task_id`` /
   ``node_id`` / ``vulnclass`` / ``name`` / ``severity`` / ``summary`` /
   ``evidence`` / ``worker`` / ``asset_ids`` / ``status`` / ``report`` /
   ``created_at`` / ``evidence_version`` / ``report_evidence_version``，一个不多
   一个不少）。``DBFinding.from_row`` 只认 ``sqlite3.Row`` 的键名，
   于是 store / asset_tree / 路由三层共用同一个形状，不必各写一套映射。
2. ``asset_ids`` 在库里是 JSON 文本，在 :class:`DBFinding` 上是 ``list[str]``。
   解析只发生在 ``from_row`` 一处；坏 JSON 退化成空列表——宁可少一个资产归属，
   也不让一条脏数据把整页 findings 打死。
3. 全部 dataclass + ``to_dict()``，不引 pydantic。取值域校验放在 store
   （认不出的状态/等级必须炸在写入之前），这里只负责「形状」和「搬运」。
4. ``to_dict()`` 一律返回**浅拷副本**（list/dict 字段新建），调用方改返回值
   改不到 dataclass 内部——HTTP 层会把返回值直接塞进 JSON 响应，共享可变对象
   迟早变成「A 请求改了 B 请求的字段」。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

__all__ = [
    "ActiveRetest",
    "DBFinding",
    "FindingAssetNode",
    "FindingAssetTree",
    "FindingFilter",
    "FindingGroup",
    "FindingMeta",
    "FindingStats",
    "Retest",
    "SEVERITY_ORDER",
    "asset_ids_from_db",
    "asset_ids_to_db",
]

#: 严重度从高到低。与 ``app/services/finding_rules.py::SEVERITIES`` 同口径，
#: 但这里不 import 它：models 是最底层，不该为了一个元组把 pydantic 拉进来。
#: 两处一致性由 ``tests/test_findings_store.py`` 里的断言钉住。
SEVERITY_ORDER: tuple[str, ...] = ("critical", "high", "medium", "low", "info")

#: 严重度权重（越大越严重），分组时取「组内最重的一条」用。
SEVERITY_RANK: dict[str, int] = {
    name: index for index, name in enumerate(reversed(SEVERITY_ORDER))
}


# --------------------------------------------------------------------- JSON 列


def asset_ids_from_db(raw: Any) -> list[str]:
    """``findings.asset_ids``（JSON 文本）→ ``list[str]``。

    只接受 JSON 数组；任何异常都退化成空列表。理由：这一列是「归属提示」，
    读坏了最多少一条资产关联，而抛异常会让整页 findings 500。
    """
    if isinstance(raw, (list, tuple)):
        return [str(item) for item in raw if str(item)]
    text = "" if raw is None else str(raw).strip()
    if not text:
        return []
    try:
        parsed = json.loads(text)
    except (TypeError, ValueError):
        return []
    if not isinstance(parsed, list):
        return []
    out: list[str] = []
    for item in parsed:
        if isinstance(item, (str, int)):
            value = str(item)
            if value and value not in out:
                out.append(value)
    return out


def asset_ids_to_db(values: Iterable[Any] | None) -> str:
    """``Iterable`` → JSON 文本（去重、保序、一律字符串化）。

    去重是为了 ``UNIQUE`` 语义：同一资产在一个 finding 里出现两次，绑定/资产树
    都会算重。保序是为了「谁先被登记」这件事在导出里可读。
    """
    out: list[str] = []
    for item in values or ():
        value = str(item).strip() if item is not None else ""
        if value and value not in out:
            out.append(value)
    return json.dumps(out, ensure_ascii=False)


# ------------------------------------------------------------------------ 实体


@dataclass
class DBFinding:
    """一行 ``findings``。

    列与 DDL 逐字对应（``id`` … ``report_evidence_version``）。两个版本列的含义是
    「证据/报告各自基于第几版证据」：报告写完后证据又变了，
    ``evidence_version > report_evidence_version`` 就说明**这份报告已过期**，
    正是 ARTEX 用它做「报告是否需要重生成」的判据，所以这里不许压成一个字段。
    """

    id: int = 0
    task_id: str = ""
    node_id: int | None = None
    vulnclass: str = ""
    name: str = ""
    severity: str = "info"
    summary: str = ""
    evidence: str = ""
    worker: str = ""
    asset_ids: list[str] = field(default_factory=list)
    status: str = "open"
    report: str = ""
    created_at: float = 0.0
    evidence_version: int = 0
    report_evidence_version: int = 0

    @classmethod
    def from_row(cls, row: Mapping[str, Any] | Any) -> "DBFinding":
        """``sqlite3.Row``（或任何按键取值的映射）→ :class:`DBFinding`。

        缺列时退回 dataclass 默认值而不是抛错：``SELECT f.*`` 之外的投影查询
        （例如资产树只取 asset_ids）也能复用同一个构造函数。
        """
        get = row.get if hasattr(row, "get") else (lambda key, default=None: _rowget(row, key, default))
        node_id = get("node_id", None)
        return cls(
            id=int(get("id", 0) or 0),
            task_id=str(get("task_id", "") or ""),
            node_id=None if node_id is None else int(node_id),
            vulnclass=str(get("vulnclass", "") or ""),
            name=str(get("name", "") or ""),
            severity=str(get("severity", "info") or "info"),
            summary=str(get("summary", "") or ""),
            evidence=str(get("evidence", "") or ""),
            worker=str(get("worker", "") or ""),
            asset_ids=asset_ids_from_db(get("asset_ids", "[]")),
            status=str(get("status", "open") or "open"),
            report=str(get("report", "") or ""),
            created_at=float(get("created_at", 0.0) or 0.0),
            evidence_version=int(get("evidence_version", 0) or 0),
            report_evidence_version=int(get("report_evidence_version", 0) or 0),
        )

    @property
    def report_stale(self) -> bool:
        """报告是否落后于当前证据版本（导出/详情页据此提示重生成）。"""
        return bool(self.report) and self.evidence_version > self.report_evidence_version

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "task_id": self.task_id,
            "node_id": self.node_id,
            "vulnclass": self.vulnclass,
            "name": self.name,
            "severity": self.severity,
            "summary": self.summary,
            "evidence": self.evidence,
            "worker": self.worker,
            "asset_ids": list(self.asset_ids),
            "status": self.status,
            "report": self.report,
            "created_at": self.created_at,
            "evidence_version": self.evidence_version,
            "report_evidence_version": self.report_evidence_version,
            "report_stale": self.report_stale,
        }


def _rowget(row: Any, key: str, default: Any = None) -> Any:
    """``sqlite3.Row`` 没有 ``.get``，缺列时抛 ``IndexError``——这里吃掉它。"""
    try:
        return row[key]
    except (IndexError, KeyError):
        return default


# ---------------------------------------------------------------------- 过滤


@dataclass
class FindingFilter:
    """``GET /findings`` 的过滤条件（对齐 ARTEX ``normFilter``）。

    ``page`` / ``page_size`` 在这里**不裁剪**：裁剪与默认值只有一处（``store``
    的 ``clamp_pagination``），否则「路由裁剪一次、store 再裁剪一次」就会出现
    两套上限，测试断言谁都不算数。
    """

    task_id: str | None = None
    vulnclass: str | None = None
    severity: str | None = None
    status: str | None = None
    q: str | None = None
    sort: str = "created_at_desc"
    page: int = 1
    page_size: int = 20
    asset_ids: list[str] | None = None
    company_id: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "vulnclass": self.vulnclass,
            "severity": self.severity,
            "status": self.status,
            "q": self.q,
            "sort": self.sort,
            "page": self.page,
            "page_size": self.page_size,
            "asset_ids": list(self.asset_ids or ()),
            "company_id": self.company_id,
        }


# ---------------------------------------------------------------------- 分组


@dataclass
class FindingGroup:
    """一组 findings（默认按 ``task_id`` 分桶，可切 ``vulnclass`` / ``severity`` /
    ``status``）。

    ``finding_ids`` 只放 id 不放整行：分组接口的用途是「先给导航再取详情」，
    把整行塞进分组里会让一次 100 组的响应变成几兆。
    """

    key: str = ""
    group_by: str = "task"
    count: int = 0
    max_severity: str = "info"
    statuses: dict[str, int] = field(default_factory=dict)
    finding_ids: list[int] = field(default_factory=list)
    first_created_at: float = 0.0
    last_created_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "group_by": self.group_by,
            "count": self.count,
            "max_severity": self.max_severity,
            "statuses": dict(self.statuses),
            "finding_ids": list(self.finding_ids),
            "first_created_at": self.first_created_at,
            "last_created_at": self.last_created_at,
        }


@dataclass
class FindingStats:
    """全局统计（``GET /findings/stats``）。

    每个桶都**显式给出零值**：前端画饼图时不想要「缺 key 就当 0」的隐式约定，
    少一个 key 会让「这一档真的没有」和「后端忘了返回」看起来一样。
    """

    total: int = 0
    by_status: dict[str, int] = field(default_factory=dict)
    by_severity: dict[str, int] = field(default_factory=dict)
    by_vulnclass: dict[str, int] = field(default_factory=dict)
    tasks: int = 0
    with_evidence: int = 0
    with_report: int = 0
    stale_reports: int = 0
    asset_refs: int = 0
    last_created_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "total": self.total,
            "by_status": dict(self.by_status),
            "by_severity": dict(self.by_severity),
            "by_vulnclass": dict(self.by_vulnclass),
            "tasks": self.tasks,
            "with_evidence": self.with_evidence,
            "with_report": self.with_report,
            "stale_reports": self.stale_reports,
            "asset_refs": self.asset_refs,
            "last_created_at": self.last_created_at,
        }


# -------------------------------------------------------------------- 资产树


@dataclass
class FindingAssetNode:
    """资产树的一级节点：一台/一个资产 + 挂在它下面的 findings。"""

    asset_id: str = ""
    kind: str = "unknown"
    name: str = ""
    company_id: int | None = None
    company_name: str = ""
    count: int = 0
    findings: list[DBFinding] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "asset_id": self.asset_id,
            "kind": self.kind,
            "name": self.name,
            "company_id": self.company_id,
            "company_name": self.company_name,
            "count": self.count,
            "findings": [item.to_dict() for item in self.findings],
        }


@dataclass
class FindingAssetTree:
    """两级树：``asset -> findings[]``。

    ``total_assets`` / ``total_findings`` 是**截断前**的真实总量，``truncated``
    说明 ``nodes`` 被 ``max_nodes`` 砍过。三者必须分开给：只给截断后的数量，
    前端会以为「一共就这么多资产」。
    """

    nodes: list[FindingAssetNode] = field(default_factory=list)
    total_assets: int = 0
    total_findings: int = 0
    max_nodes: int = 500
    truncated: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "nodes": [node.to_dict() for node in self.nodes],
            "total_assets": self.total_assets,
            "total_findings": self.total_findings,
            "max_nodes": self.max_nodes,
            "truncated": self.truncated,
        }


# ---------------------------------------------------------------------- 复测


@dataclass
class Retest:
    """一行 ``finding_retests``。

    ``status`` 是 DDL 的五档（pending/running/completed/failed/stopped），
    与 ``app/retest/retest_service.py`` 的状态机（queued/running/done/error）
    不是同一套枚举——映射集中在 ``retest_store``，这里只存库里的原值，
    避免「库里有 stopped、内存里没有」这种两边都说不清的情况。
    """

    id: int = 0
    finding_id: int = 0
    conversation_id: str = ""
    status: str = "pending"
    verdict: str = ""
    notes: str = ""
    snapshot: dict[str, Any] = field(default_factory=dict)
    summary: str = ""
    evidence: str = ""
    error: str = ""
    created_at: float = 0.0
    started_at: float | None = None
    finished_at: float | None = None

    @classmethod
    def from_row(cls, row: Mapping[str, Any] | Any) -> "Retest":
        get = row.get if hasattr(row, "get") else (lambda key, default=None: _rowget(row, key, default))
        raw_snapshot = get("snapshot", "{}")
        snapshot: dict[str, Any] = {}
        if isinstance(raw_snapshot, Mapping):
            snapshot = dict(raw_snapshot)
        else:
            try:
                parsed = json.loads(str(raw_snapshot or "{}"))
            except (TypeError, ValueError):
                parsed = {}
            snapshot = dict(parsed) if isinstance(parsed, dict) else {}
        started = get("started_at", None)
        finished = get("finished_at", None)
        return cls(
            id=int(get("id", 0) or 0),
            finding_id=int(get("finding_id", 0) or 0),
            conversation_id=str(get("conversation_id", "") or ""),
            status=str(get("status", "pending") or "pending"),
            verdict=str(get("verdict", "") or ""),
            notes=str(get("notes", "") or ""),
            snapshot=snapshot,
            summary=str(get("summary", "") or ""),
            evidence=str(get("evidence", "") or ""),
            error=str(get("error", "") or ""),
            created_at=float(get("created_at", 0.0) or 0.0),
            started_at=None if started is None else float(started),
            finished_at=None if finished is None else float(finished),
        )

    @property
    def active(self) -> bool:
        """是否占着「该 finding 唯一活跃复测」的名额（对应部分唯一索引）。"""
        return self.status in ("pending", "running")

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "finding_id": self.finding_id,
            "conversation_id": self.conversation_id,
            "status": self.status,
            "verdict": self.verdict,
            "notes": self.notes,
            "snapshot": dict(self.snapshot),
            "summary": self.summary,
            "evidence": self.evidence,
            "error": self.error,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "active": self.active,
        }


@dataclass
class ActiveRetest:
    """活跃复测的**瘦身视图**（``GET /findings/retests/active``）。

    列表页不需要 ``snapshot`` / ``evidence`` 这种大字段，带上它们会让「每 5 秒
    轮询一次活跃列表」变成拉全量复测记录。
    """

    id: int = 0
    finding_id: int = 0
    conversation_id: str = ""
    status: str = "pending"
    notes: str = ""
    created_at: float = 0.0
    started_at: float | None = None

    @classmethod
    def from_retest(cls, retest: Retest) -> "ActiveRetest":
        return cls(
            id=retest.id,
            finding_id=retest.finding_id,
            conversation_id=retest.conversation_id,
            status=retest.status,
            notes=retest.notes,
            created_at=retest.created_at,
            started_at=retest.started_at,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "finding_id": self.finding_id,
            "conversation_id": self.conversation_id,
            "status": self.status,
            "notes": self.notes,
            "created_at": self.created_at,
            "started_at": self.started_at,
        }


# ------------------------------------------------------------------ 节点元信息


@dataclass
class FindingMeta:
    """按 ``node_id`` 索引的轻量元信息（``finding_meta_by_node_id``）。

    worker 拿到的是「这个节点下有没有 finding、写没写报告、报告是不是过期」，
    不需要整行 evidence（那可能是几 MB 的报文）。所以这里只放元信息。
    """

    finding_id: int = 0
    node_id: int | None = None
    status: str = "open"
    evidence_version: int = 0
    report_evidence_version: int = 0
    report: str = ""
    has_report: bool = False

    @classmethod
    def from_row(cls, row: Mapping[str, Any] | Any) -> "FindingMeta":
        get = row.get if hasattr(row, "get") else (lambda key, default=None: _rowget(row, key, default))
        node_id = get("node_id", None)
        report = str(get("report", "") or "")
        return cls(
            finding_id=int(get("id", 0) or 0),
            node_id=None if node_id is None else int(node_id),
            status=str(get("status", "open") or "open"),
            evidence_version=int(get("evidence_version", 0) or 0),
            report_evidence_version=int(get("report_evidence_version", 0) or 0),
            report=report,
            has_report=bool(report.strip()),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "finding_id": self.finding_id,
            "node_id": self.node_id,
            "status": self.status,
            "evidence_version": self.evidence_version,
            "report_evidence_version": self.report_evidence_version,
            "report": self.report,
            "has_report": self.has_report,
        }
