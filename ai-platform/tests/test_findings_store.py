"""``app/findings/store.py`` 验收：分页 / 过滤 / 状态白名单 / 幂等 upsert / 级联删除 / 统计。

断言全部是**数值与条数**，不是「返回 200 就过」：

- 分页断言页内条数 + ``total`` + 具体 id 顺序（``created_at_desc`` → 新的在前）；
- ``q`` 断言 ``%`` / ``_`` 被当字面量（分别插一条「100%」与「100x」，只有一条命中）；
- 状态/等级白名单断言**抛** ``FindingStoreError`` 且带 ``code``（写进库前拦，不是靠
  ``sqlite3.IntegrityError`` 事后炸）；
- ``(task_id, node_id)`` 幂等 upsert 断言同一个 id、只有一行、``evidence_version``
  只在证据真变时才 +1；
- 级联删除断言 ``finding_retests`` / ``finding_traffic_bindings`` 一起清空（外键，
  不是应用层手动删）；
- 统计断言每个桶的精确值（含「显式零值」这条约定）。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_AI_PLATFORM = Path(__file__).resolve().parents[1]
if str(_AI_PLATFORM) not in sys.path:
    sys.path.insert(0, str(_AI_PLATFORM))

from services.evidence_schema import (  # noqa: E402
    DeltaCriterion,
    DeltaJudge,
    EvidenceGroup,
    EvidenceRef,
    EvidenceType,
    ExpectedDelta,
    IdentityPair,
    IdentityRef,
    IdentityRole,
    RefKind,
)

from app.db import open_db, transaction  # noqa: E402
from app.findings import store  # noqa: E402
from app.findings.models import FindingFilter  # noqa: E402
from app.findings.service import deepen, findings_from_evidence  # noqa: E402
from app.services.finding_rules import SEVERITIES  # noqa: E402


@pytest.fixture()
def db():
    conn = open_db(":memory:")
    yield conn
    conn.close()


def _seed(db, *, task="t1", node_ids=(1, 2, 3), severity="info", evidence="", assets=()):
    """按 node_id 批量插几条，返回 id 列表。"""
    return [
        store.add_finding(
            db, task, node_id=node, vulnclass="cwe-test", name=f"f{node}",
            severity=severity, summary=f"s{node}", evidence=evidence, asset_ids=assets,
        )
        for node in node_ids
    ]


# ------------------------------------------------------------------ 取值域


def test_valid_severity_is_the_rule_layer_set():
    """等级集必须是 finding_rules 那一套：两套分叉必然导致「合法值被判非法」。"""
    assert store.valid_severity() == tuple(SEVERITIES)
    assert store.valid_severity() == ("critical", "high", "medium", "low", "info")


def test_valid_finding_status_is_the_ddl_whitelist():
    statuses = store.valid_finding_status()
    assert len(statuses) == 9
    for name in ("open", "triaged", "confirmed", "fixed", "accepted",
                 "false_positive", "duplicate", "wontfix", "archived"):
        assert name in statuses


# ------------------------------------------------------------------ 写入/读取


def test_add_finding_roundtrip(db):
    finding_id = store.add_finding(
        db, "task-1", node_id=7, vulnclass="CWE-639", name="越权读取订单",
        severity="high", summary="甲看到乙的订单", evidence="GET /api/orders/9001",
        worker="w1", asset_ids=["asset-a", "asset-b", "asset-a"],
    )
    got = store.get_finding(db, finding_id)
    assert got is not None
    assert got.id == finding_id
    assert got.task_id == "task-1"
    assert got.node_id == 7
    assert got.severity == "high"
    assert got.status == "open"
    # asset_ids 落 JSON，读回来是去重保序的 list。
    assert got.asset_ids == ["asset-a", "asset-b"]
    assert got.evidence_version == 1, "有证据的 finding 初版就是 1"
    assert got.report_evidence_version == 0
    assert got.report_stale is False
    raw = db.execute("SELECT asset_ids FROM findings WHERE id = ?", (finding_id,)).fetchone()
    assert raw["asset_ids"] == '["asset-a", "asset-b"]'


def test_add_finding_rejects_empty_task_and_bad_severity(db):
    with pytest.raises(store.FindingStoreError) as exc:
        store.add_finding(db, "  ", name="x")
    assert exc.value.code == store.FindingStoreError.TASK_REQUIRED

    with pytest.raises(store.FindingStoreError) as exc:
        store.add_finding(db, "t1", severity="urgent")
    assert exc.value.code == store.FindingStoreError.INVALID_SEVERITY
    assert "critical" in str(exc.value)


def test_node_upsert_is_idempotent_and_versioned(db):
    first = store.add_finding(db, "t1", node_id=1, name="a", evidence="e1")
    second = store.add_finding(db, "t1", node_id=1, name="a2", evidence="e1")
    assert second == first, "(task_id,node_id) 相同 → 同一个 id"
    assert db.execute("SELECT COUNT(*) AS n FROM findings").fetchone()["n"] == 1
    row = store.get_finding(db, first)
    assert row.name == "a2"
    assert row.evidence_version == 1, "证据没变，版本不动"

    store.add_finding(db, "t1", node_id=1, name="a2", evidence="e2")
    assert store.get_finding(db, first).evidence_version == 2, "证据变了才 +1"

    # 不同 task 的同号 node 是新行（唯一索引带 task_id）。
    other = store.add_finding(db, "t2", node_id=1, name="a")
    assert other != first
    assert db.execute("SELECT COUNT(*) AS n FROM findings").fetchone()["n"] == 2


def test_upsert_keeps_asset_ids_when_caller_has_no_opinion(db):
    finding_id = store.add_finding(db, "t1", node_id=1, name="a", asset_ids=["asset-x"])
    store.add_finding(db, "t1", node_id=1, name="a", asset_ids=())
    assert store.get_finding(db, finding_id).asset_ids == ["asset-x"], (
        "空集合 = 「没意见」，不是「清空归属」"
    )


# -------------------------------------------------------------------- 分页


def test_clamp_pagination_defaults_and_caps():
    assert store.clamp_pagination(1, 20) == (1, 20)
    assert store.clamp_pagination(0, 0) == (1, store.DEFAULT_PAGE_SIZE)
    assert store.clamp_pagination(-3, None) == (1, store.DEFAULT_PAGE_SIZE)
    assert store.clamp_pagination(2, 10 ** 6) == (2, store.MAX_PAGE_SIZE)
    assert store.MAX_PAGE_SIZE == 200
    assert store.clamp_pagination(True, True) == (1, store.DEFAULT_PAGE_SIZE), "bool 不算页码"


def test_pagination_windows_and_total(db):
    ids = _seed(db, node_ids=(1, 2, 3, 4, 5))
    rows, total = store.list_findings_page(db, FindingFilter(page=1, page_size=2))
    assert total == 5
    assert [row.id for row in rows] == [ids[4], ids[3]], "created_at_desc + id 兜底 → 新的在前"

    rows2, total2 = store.list_findings_page(db, FindingFilter(page=2, page_size=2))
    assert total2 == 5
    assert [row.id for row in rows2] == [ids[2], ids[1]]

    rows3, _ = store.list_findings_page(db, FindingFilter(page=3, page_size=2))
    assert [row.id for row in rows3] == [ids[0]]

    rows4, _ = store.list_findings_page(db, FindingFilter(page=9, page_size=2))
    assert rows4 == []


def test_page_size_over_cap_is_clamped(db):
    _seed(db, node_ids=tuple(range(1, 4)))
    rows, total = store.list_findings_page(db, FindingFilter(page_size=10 ** 6))
    assert total == 3
    assert len(rows) == 3
    # 上限本身由 clamp 保证（上面已断言 200），这里只需确认没有按百万条去取。


# -------------------------------------------------------------------- 过滤


def test_q_matches_literally_and_escapes_wildcards(db):
    store.add_finding(db, "t1", node_id=1, name="100% coverage")
    store.add_finding(db, "t1", node_id=2, name="100x coverage")
    store.add_finding(db, "t1", node_id=3, name="a_b thing")
    store.add_finding(db, "t1", node_id=4, name="aXb thing")

    percent, total = store.list_findings_page(db, FindingFilter(q="100%"))
    assert total == 1
    assert percent[0].name == "100% coverage", "% 必须按字面量匹配"

    underscore, total_u = store.list_findings_page(db, FindingFilter(q="a_b"))
    assert total_u == 1
    assert underscore[0].name == "a_b thing", "_ 必须按字面量匹配，不能当单字符通配"

    both, total_b = store.list_findings_page(db, FindingFilter(q="coverage"))
    assert total_b == 2


def test_filters_by_task_vulnclass_severity_status(db):
    store.add_finding(db, "t1", node_id=1, vulnclass="CWE-639", name="a", severity="high")
    store.add_finding(db, "t1", node_id=2, vulnclass="CWE-79", name="b", severity="low")
    store.add_finding(db, "t2", node_id=1, vulnclass="CWE-639", name="c", severity="high")
    store.set_finding_status(db, 2, "confirmed")

    assert store.list_findings_page(db, FindingFilter(task_id="t1"))[1] == 2
    assert store.list_findings_page(db, FindingFilter(vulnclass="CWE-639"))[1] == 2
    assert store.list_findings_page(db, FindingFilter(severity="high"))[1] == 2
    rows, total = store.list_findings_page(db, FindingFilter(status="confirmed"))
    assert total == 1 and rows[0].name == "b"
    assert store.list_findings_page(
        db, FindingFilter(task_id="t1", severity="high"))[1] == 1


def test_asset_ids_filter_is_any_of(db):
    store.add_finding(db, "t1", node_id=1, name="a", asset_ids=["asset-a", "asset-b"])
    store.add_finding(db, "t1", node_id=2, name="b", asset_ids=["asset-c"])

    rows, total = store.list_findings_page(db, FindingFilter(asset_ids=["asset-b"]))
    assert total == 1 and rows[0].name == "a"

    _, total_any = store.list_findings_page(db, FindingFilter(asset_ids=["asset-a", "asset-c"]))
    assert total_any == 2, "多个资产 id 是 OR 语义"

    _, total_none = store.list_findings_page(db, FindingFilter(asset_ids=["asset-zzz"]))
    assert total_none == 0


def test_company_filter_joins_assets(db):
    with transaction(db) as cur:
        cur.execute("INSERT INTO companies(name, nkey, created_at, updated_at) "
                    "VALUES ('Acme', 'acme', 1, 1)")
        acme = cur.lastrowid
        cur.execute("INSERT INTO assets(id, kind, name, company_id, created_at) "
                    "VALUES ('asset-a', 'host', 'a.example', ?, 1)", (acme,))
        cur.execute("INSERT INTO assets(id, kind, name, created_at) "
                    "VALUES ('asset-b', 'host', 'b.example', 1)")
    store.add_finding(db, "t1", node_id=1, name="a", asset_ids=["asset-a"])
    store.add_finding(db, "t1", node_id=2, name="b", asset_ids=["asset-b"])

    rows, total = store.list_findings_page(db, FindingFilter(company_id=acme))
    assert total == 1 and rows[0].name == "a"


def test_sort_severity_desc_and_invalid_sort(db):
    store.add_finding(db, "t1", node_id=1, name="low", severity="low")
    store.add_finding(db, "t1", node_id=2, name="crit", severity="critical")
    store.add_finding(db, "t1", node_id=3, name="med", severity="medium")

    rows, _ = store.list_findings_page(db, FindingFilter(sort="severity_desc"))
    assert [row.severity for row in rows] == ["critical", "medium", "low"]

    with pytest.raises(store.FindingStoreError) as exc:
        store.list_findings_page(db, FindingFilter(sort="evidence DESC"))
    assert exc.value.code == store.FindingStoreError.INVALID_SORT


# --------------------------------------------------------------- 更新/白名单


def test_setters_validate_whitelists(db):
    finding_id = store.add_finding(db, "t1", node_id=1, name="a")

    assert store.set_finding_status(db, finding_id, "triaged") == 1
    assert store.get_finding(db, finding_id).status == "triaged"
    with pytest.raises(store.FindingStoreError) as exc:
        store.set_finding_status(db, finding_id, "done")
    assert exc.value.code == store.FindingStoreError.INVALID_STATUS
    assert "archived" in str(exc.value)

    assert store.set_finding_severity(db, finding_id, "critical") == 1
    assert store.get_finding(db, finding_id).severity == "critical"
    with pytest.raises(store.FindingStoreError):
        store.set_finding_severity(db, finding_id, "severe")

    assert store.set_finding_name(db, finding_id, "新标题") == 1
    with pytest.raises(store.FindingStoreError) as exc:
        store.set_finding_name(db, finding_id, "   ")
    assert exc.value.code == store.FindingStoreError.INVALID_NAME

    assert store.set_finding_vulnclass(db, finding_id, "CWE-89") == 1
    assert store.set_finding_vulnclass(db, finding_id, "") == 1, "分类允许置空"
    assert store.get_finding(db, finding_id).vulnclass == ""


def test_set_status_on_missing_row_returns_zero(db):
    assert store.set_finding_status(db, 999, "triaged") == 0
    assert store.delete_finding(db, 999) == 0


def test_report_by_node_aligns_version_and_meta(db):
    finding_id = store.add_finding(db, "t1", node_id=5, name="a", evidence="e1")
    assert store.set_finding_report_by_node(db, "t1", 5, "# 报告") == 1
    row = store.get_finding(db, finding_id)
    assert row.report == "# 报告"
    assert row.report_evidence_version == row.evidence_version == 1
    assert row.report_stale is False

    store.bump_evidence_version(db, finding_id)
    assert store.get_finding(db, finding_id).report_stale is True

    meta = store.finding_meta_by_node_id(db, "t1")
    assert set(meta) == {5}
    assert meta[5].finding_id == finding_id
    assert meta[5].has_report is True
    assert meta[5].evidence_version == 2
    assert meta[5].report_evidence_version == 1

    assert store.set_finding_report_by_node(db, "t1", 999, "x") == 0
    assert store.finding_meta_by_node_id(db, "nope") == {}


def test_bump_evidence_version(db):
    finding_id = store.add_finding(db, "t1", node_id=1, name="a", evidence="e")
    assert store.bump_evidence_version(db, finding_id) == 2
    assert store.bump_evidence_version(db, finding_id) == 3
    assert store.bump_evidence_version(db, 999) == 0


# ------------------------------------------------------------------ 删除级联


def test_delete_cascades_retests_and_bindings(db):
    finding_id = store.add_finding(db, "t1", node_id=1, name="a")
    with transaction(db) as cur:
        cur.execute("INSERT INTO finding_retests(finding_id, conversation_id, status, "
                    "created_at) VALUES (?, 'cv_1', 'pending', 1)", (finding_id,))
        cur.execute("INSERT INTO traffic_evidence_snapshots(id, captured_at) VALUES ('s1', 1)")
        cur.execute("INSERT INTO finding_traffic_bindings(finding_id, snapshot_id, "
                    "position, created_at) VALUES (?, 's1', 0, 1)", (finding_id,))

    assert store.delete_finding(db, finding_id) == 1
    assert db.execute("SELECT COUNT(*) AS n FROM finding_retests").fetchone()["n"] == 0
    assert db.execute(
        "SELECT COUNT(*) AS n FROM finding_traffic_bindings").fetchone()["n"] == 0
    # 快照不跟着 finding 走（可能还被别的 finding 引用），回收交给 sweep。
    assert db.execute(
        "SELECT COUNT(*) AS n FROM traffic_evidence_snapshots").fetchone()["n"] == 1


def test_delete_findings_by_task(db):
    _seed(db, task="t1", node_ids=(1, 2))
    _seed(db, task="t2", node_ids=(1,))
    assert store.delete_findings_by_task(db, "t1") == 2
    assert db.execute("SELECT COUNT(*) AS n FROM findings").fetchone()["n"] == 1
    assert store.delete_findings_by_task(db, "nobody") == 0


# -------------------------------------------------------------------- 统计


def test_stats_exact_numbers(db):
    a = store.add_finding(db, "t1", node_id=1, vulnclass="CWE-639", name="a",
                          severity="critical", evidence="e1", asset_ids=["asset-a"])
    store.add_finding(db, "t1", node_id=2, vulnclass="CWE-639", name="b", severity="low")
    store.add_finding(db, "t2", node_id=1, vulnclass="CWE-79", name="c", severity="low",
                      evidence="e2", asset_ids=["asset-b"])
    store.set_finding_status(db, a, "confirmed")

    stats = store.finding_stats(db)
    assert stats.total == 3
    assert stats.tasks == 2
    assert stats.by_status["open"] == 2
    assert stats.by_status["confirmed"] == 1
    assert stats.by_status["fixed"] == 0, "零值桶必须显式给出来"
    assert stats.by_severity == {"critical": 1, "high": 0, "medium": 0, "low": 2, "info": 0}
    assert stats.by_vulnclass == {"CWE-639": 2, "CWE-79": 1}
    assert stats.with_evidence == 2
    assert stats.with_report == 0
    assert stats.stale_reports == 0
    assert stats.asset_refs == 2

    store.set_finding_report_by_node(db, "t1", 1, "# r")
    assert store.finding_stats(db).with_report == 1
    store.bump_evidence_version(db, a)
    assert store.finding_stats(db).stale_reports == 1


def test_stats_on_empty_db(db):
    stats = store.finding_stats(db)
    assert stats.total == 0
    assert stats.tasks == 0
    assert sum(stats.by_status.values()) == 0
    assert sum(stats.by_severity.values()) == 0


# ---------------------------------------------------------------- 分组/导出


def test_groups_by_task_with_counts(db):
    store.add_finding(db, "t1", node_id=1, name="a", severity="low")
    store.add_finding(db, "t1", node_id=2, name="b", severity="critical")
    store.add_finding(db, "t2", node_id=1, name="c", severity="medium")

    groups, total_groups, total_findings = store.list_finding_groups(db, FindingFilter())
    assert total_groups == 2
    assert total_findings == 3
    by_key = {group.key: group for group in groups}
    assert by_key["t1"].count == 2
    assert by_key["t1"].max_severity == "critical"
    assert by_key["t1"].statuses == {"open": 2}
    assert by_key["t2"].count == 1
    assert len(by_key["t1"].finding_ids) == 2

    by_vuln, n_vuln, m_vuln = store.list_finding_groups(db, FindingFilter(), group_by="vulnclass")
    assert n_vuln == 1 and m_vuln == 3  # 三条都没设 vulnclass → 一个空 key 桶

    with pytest.raises(store.FindingStoreError):
        store.list_finding_groups(db, FindingFilter(), group_by="worker")


def test_export_respects_filter_and_ids(db):
    ids = _seed(db, task="t1", node_ids=(1, 2, 3), evidence="e")
    _seed(db, task="t2", node_ids=(1,))
    rows = store.list_findings_for_export(db, FindingFilter())
    assert len(rows) == 4
    narrowed = store.list_findings_for_export(db, FindingFilter(), [ids[0], ids[2]])
    assert {row.id for row in narrowed} == {ids[0], ids[2]}
    limited = store.list_findings_for_export(db, FindingFilter(), limit=1)
    assert len(limited) == 1


# ------------------------------------------------ service：证据落库 + 深化


def _confirmed_group() -> dict:
    """一条判据一定成立的证据组（越权 + 跨租户），观测平铺在同一个 dict 里。"""
    group = EvidenceGroup(
        group_id="evg_store_0001",
        evidence_type=EvidenceType.HTTP_EXCHANGE,
        baseline_ref=EvidenceRef(ref_id="ev_b", kind=RefKind.HTTP_REQUEST, locator="req://b"),
        payload_ref=EvidenceRef(ref_id="ev_p", kind=RefKind.HTTP_REQUEST, locator="req://p"),
        expected_delta=ExpectedDelta(
            criteria=(DeltaCriterion(field="authz.branch", judge=DeltaJudge.CHANGED),)
        ),
        identity_pair=IdentityPair(
            primary=IdentityRef(identity_id="acct_a", role=IdentityRole.ROLE_A,
                                session_ref="sess_a_01"),
            secondary=IdentityRef(identity_id="acct_b", role=IdentityRole.ROLE_B,
                                  session_ref="sess_b_01"),
        ),
    )
    payload = group.to_dict()
    payload["baseline"] = {"authz": {"branch": "owner"}}
    payload["payload"] = {"authz": {"branch": "cross_tenant"}}
    return payload


def test_findings_from_evidence_is_idempotent_and_maps_rule_layer(db):
    groups = [_confirmed_group()]
    first = findings_from_evidence(groups, task_id="t1", conn=db, worker="w1")
    assert len(first) == 1
    row = store.get_finding(db, first[0])
    assert row.status == "confirmed", "规则层 confirmed → 工作流 confirmed"
    assert row.vulnclass == "CWE-639", "vulnclass 取规则层的 cwe"
    assert row.worker == "w1"
    assert row.node_id is not None
    assert '"status": "confirmed"' in row.evidence, "整份 as_dict 必须留在 evidence 里"

    second = findings_from_evidence(groups, task_id="t1", conn=db, worker="w1")
    assert second == first, "同证据再跑一遍 → 同一批 id"
    assert db.execute("SELECT COUNT(*) AS n FROM findings").fetchone()["n"] == 1


def test_deepen_creates_followup_and_is_idempotent(db):
    parent_id = store.add_finding(db, "t1", node_id=3, vulnclass="CWE-639",
                                  name="父条目", severity="high", evidence="原始证据")
    child_id = deepen(db, parent_id, "换成 admin 身份再试一次")
    assert child_id != parent_id

    parent = store.get_finding(db, parent_id)
    child = store.get_finding(db, child_id)
    assert child.node_id is not None and parent.node_id is not None
    assert child.node_id > parent.node_id, "node_id 递增"
    assert child.severity == "high", "严重度继承父条目"
    assert child.name.endswith("（深化）")
    assert f"[deepen_of:{parent_id}]" in child.evidence
    assert "换成 admin 身份再试一次" in child.evidence
    assert child.status == "open"

    assert deepen(db, parent_id, "再点一次") == child_id, "重复深化返回已有 id"
    assert db.execute("SELECT COUNT(*) AS n FROM findings").fetchone()["n"] == 2

    with pytest.raises(store.FindingStoreError) as exc:
        deepen(db, 999)
    assert exc.value.code == store.FindingStoreError.NOT_FOUND


def test_deepen_children_lookup(db):
    parent_id = store.add_finding(db, "t1", node_id=1, name="a", evidence="e")
    assert store.deepen_children(db, parent_id) == []
    child_id = deepen(db, parent_id)
    children = store.deepen_children(db, parent_id)
    assert [item.id for item in children] == [child_id]
