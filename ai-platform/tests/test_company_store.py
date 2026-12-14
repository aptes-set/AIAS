"""``app.company.store`` 的单测：nkey 唯一、五选一载荷 CHECK、级联、归属重算。

**每个断言都咬着库里的实际行/返回值**，不满足于"调用没抛异常"。这一层最容易出
"看起来对"的 bug：

* ``nkey`` 唯一冲突如果只测返回值，永远不会发现「Acme」和「Acme\\u200b」各存一行；
* 级联删除如果只测 ``delete_company()`` 返回 True，永远不会发现外键没打开
  （``company_scope`` 会留一堆孤儿行，而 ``assets.company_id`` 也不会被置空）；
* ``recompute_attribution`` 如果只数 ``attributed``，就分不清"explicit 被覆盖"和
  "scope 重新推导"——所以用例里专门放一条 explicit 资产，断言它一个字都没变。

资产行由 :func:`_add_asset` 直接插：B1 的 ``assets`` 是 ARTEX 全表的切片，写资产的
服务层不在本子块范围内，测试里直插反而是最诚实的做法（它测的正是 store 对任意存量
行的行为）。
"""

from __future__ import annotations

import sqlite3
import time

import pytest

from app.company.models import ScopeInput
from app.company.scope import ScopeError
from app.company.store import (
    CompanyNameConflict,
    CompanyNotFound,
    CompanyStore,
    company_nkey,
)
from app.db.conn import open_db


@pytest.fixture()
def db() -> sqlite3.Connection:
    conn = open_db(":memory:")
    yield conn
    conn.close()


@pytest.fixture()
def store(db: sqlite3.Connection) -> CompanyStore:
    return CompanyStore(db)


def _add_asset(db: sqlite3.Connection, asset_id: str, name: str,
               company_id: int | None = None, source: str | None = None,
               kind: str = "host") -> None:
    """插一条资产（B1 切片的全部列）。连接是 autocommit，插完立刻可见。"""
    db.execute(
        "INSERT INTO assets(id, kind, name, company_id, company_source, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (asset_id, kind, name, company_id, source, time.time()))


def _assets(db: sqlite3.Connection) -> dict[str, tuple[int | None, str | None]]:
    rows = db.execute("SELECT id, company_id, company_source FROM assets").fetchall()
    return {str(row["id"]): (row["company_id"], row["company_source"]) for row in rows}


# --------------------------------------------------------------------- nkey


def test_company_nkey_folds_case_space_and_zero_width():
    assert company_nkey("  Acme   Corp ") == "acme corp"
    assert company_nkey("ACME CORP") == "acme corp"
    # 零宽字符：从网页/表格复制来的时候最常带上，肉眼一模一样
    assert company_nkey("Acme\u200bCorp") == "acmecorp"
    assert company_nkey("") == ""


def test_create_conflicts_on_normalized_name(store: CompanyStore):
    created = store.create_company_with_scope("Acme Corp", "", [])
    assert created.company.nkey == "acme corp"
    assert created.company.id > 0

    with pytest.raises(CompanyNameConflict):
        store.create_company_with_scope(" acme    corp ", "", [])

    found = store.get_company_by_name("ACME CORP")
    assert found is not None and found.id == created.company.id
    assert store.get_company_by_name("nobody") is None


def test_upsert_company_reports_created_and_keeps_logo(store: CompanyStore):
    company_id, created = store.upsert_company("Acme", logo="http://cdn/logo.png")
    assert created is True
    same_id, created_again = store.upsert_company("acme", logo="")
    assert (same_id, created_again) == (company_id, False)
    # 空串不覆盖旧 logo（等价 ARTEX 的 COALESCE(EXCLUDED.logo, companies.logo)）
    assert store.get_company(company_id).logo == "http://cdn/logo.png"
    assert store.upsert_by_name("Acme") == company_id
    with pytest.raises(Exception):
        store.upsert_company("   ")


# --------------------------------------------------------------------- DDL 契约


def test_scope_payload_check_accepts_exactly_one_column(db: sqlite3.Connection,
                                                        store: CompanyStore):
    """DDL 的五选一 CHECK：载荷列缺一个就炸，多填不算错但语义只认一个。"""
    created = store.create_company_with_scope("Acme", "", [])
    company_id = created.company.id
    now = time.time()
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            "INSERT INTO company_scope(company_id, kind, domain, raw, created_at) "
            "VALUES (?, 'ip', NULL, 'x', ?)", (company_id, now))
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            "INSERT INTO company_scope(company_id, kind, net, raw, created_at) "
            "VALUES (?, 'domain', NULL, 'x', ?)", (company_id, now))
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            "INSERT INTO company_scope(company_id, kind, value, raw, created_at) "
            "VALUES (?, 'cidr', NULL, 'x', ?)", (company_id, now))
    # kind 不在五选一里，CHECK 同样拦下
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            "INSERT INTO company_scope(company_id, kind, value, raw, created_at) "
            "VALUES (?, 'asn', '4200000000', 'x', ?)", (company_id, now))


def test_store_writes_exactly_one_payload_column(store: CompanyStore):
    created = store.create_company_with_scope("Acme", "", [
        ScopeInput("", "a.com"),
        ScopeInput("", "10.0.0.0/24"),
        ScopeInput("", "1.2.3.4"),
        ScopeInput("", "京ICP备1234号-1"),
        ScopeInput("", "acme"),
    ])
    rules = created.rules
    assert [rule.kind for rule in rules] == ["domain", "cidr", "ip", "icp", "keyword"]
    for rule in rules:
        column, value = rule.payload()
        filled = [name for name in ("domain", "net", "value")
                  if str(getattr(rule, name) or "").strip()]
        assert filled == [column], rule.to_dict()
        assert value


# --------------------------------------------------------------------- 创建 / 追加


def test_create_reports_invalid_without_blocking_valid_rules(store: CompanyStore):
    created = store.create_company_with_scope("Acme", "logo", [
        ScopeInput("", "a.com"),
        ScopeInput("", "acme"),
        ScopeInput("", "10.0.0.0/24"),
        ScopeInput("", "999.1.1.1"),       # 无效 IP
        ScopeInput("", "10.0.0.0/8"),      # 网段过宽
        ScopeInput("", "b.com"),
        ScopeInput("", "b.com"),           # 批内重复
    ], reason="初次导入")

    assert created.result is not None
    # 5 条合法里 b.com 重复了一次：added=4、skipped=1；另两条是非法
    assert (created.result.added, created.result.skipped) == (4, 1)
    assert created.result.invalid == 2
    assert len(created.result.errors) == 2
    assert all("999.1.1.1" in err or "/8" in err for err in created.result.errors)
    assert len(created.rules) == 4
    assert {rule.reason for rule in created.rules} == {"初次导入"}
    assert created.company.logo == "logo"


def test_add_scope_inputs_skips_duplicates_and_requires_company(store: CompanyStore):
    company_id = store.create_company_with_scope("Acme", "", []).company.id

    first = store.add_scope_inputs(company_id, [ScopeInput("", "a.com"),
                                                ScopeInput("", "sub.a.com")])
    assert (first.added, first.skipped, first.invalid) == (2, 0, 0)

    again = store.add_scope_inputs(company_id, [
        ScopeInput("", "a.com"),
        ScopeInput("domain", "sub.a.com"),
        ScopeInput("", "bad host name"),   # 带空格的裸值 → 关键词，仍算合法
    ])
    assert (again.added, again.skipped, again.invalid) == (1, 2, 0)
    assert len(store.get_scope(company_id)) == 3

    with pytest.raises(CompanyNotFound):
        store.add_scope_inputs(999, [ScopeInput("", "a.com")])


def test_add_scope_inputs_keeps_per_input_reason(store: CompanyStore):
    company_id = store.create_company_with_scope("Acme", "", []).company.id
    store.add_scope_inputs(company_id, [
        ScopeInput("", "a.com", reason="客户提供"),
        ScopeInput("", "b.com"),
    ], reason="批次理由")
    reasons = {rule.domain: rule.reason for rule in store.get_scope(company_id)}
    assert reasons == {"a.com": "客户提供", "b.com": "批次理由"}


# --------------------------------------------------------------------- 替换


def test_update_scope_inputs_replaces_rules(store: CompanyStore):
    company_id = store.create_company_with_scope(
        "Acme", "", [ScopeInput("", "a.com"), ScopeInput("", "b.com")]).company.id
    result = store.update_scope_inputs(company_id, [ScopeInput("", "c.com")])
    assert (result.added, result.invalid) == (1, 0)
    assert [rule.domain for rule in store.get_scope(company_id)] == ["c.com"]


def test_update_scope_inputs_rejects_invalid_before_touching_old_rules(store: CompanyStore):
    """替换语义下有非法项必须整批拒绝：先删后存等于把范围削掉一半且没有回滚点。"""
    company_id = store.create_company_with_scope(
        "Acme", "", [ScopeInput("", "a.com")]).company.id
    with pytest.raises(ScopeError) as excinfo:
        store.update_scope_inputs(company_id, [ScopeInput("", "d.com"),
                                              ScopeInput("", "1.2.3.4/8")])
    assert "1 条无效规则" in str(excinfo.value)
    assert [rule.domain for rule in store.get_scope(company_id)] == ["a.com"]


def test_update_scope_inputs_with_empty_list_detaches_scope_assets(
        store: CompanyStore, db: sqlite3.Connection):
    company_id = store.create_company_with_scope(
        "Acme", "", [ScopeInput("", "a.com")]).company.id
    _add_asset(db, "a1", "www.a.com")
    report = store.recompute_attribution()
    assert (report.attributed, _assets(db)["a1"]) == (1, (company_id, "scope"))

    store.update_scope_inputs(company_id, [])
    # 规则没了，旧归属必须脱钩；company_source 保持 'scope'（它记录的正是"这条归属
    # 是推导出来的"，重算时被清空的就是这一批）
    assert _assets(db)["a1"] == (None, "scope")


# --------------------------------------------------------------------- 删除


def test_delete_cascades_scope_rows_and_detaches_assets(store: CompanyStore,
                                                        db: sqlite3.Connection):
    company_id = store.create_company_with_scope(
        "Acme", "", [ScopeInput("", "a.com"), ScopeInput("", "10.0.0.0/24")]).company.id
    _add_asset(db, "a1", "www.a.com", company_id=company_id, source="scope")
    _add_asset(db, "a2", "10.0.0.9", company_id=company_id, source="scope")

    deleted = store.delete_company_with_assets(company_id, delete_assets=False)
    assert deleted == 0                                   # 没要求删资产
    assert store.get_company(company_id) is None
    assert store.get_scope(company_id) == []              # company_scope 外键级联
    assert db.execute("SELECT COUNT(*) AS n FROM assets").fetchone()["n"] == 2
    # ON DELETE SET NULL 生效：资产还在，归属被清空
    assert _assets(db) == {"a1": (None, "scope"), "a2": (None, "scope")}


def test_delete_with_assets_purges_them(store: CompanyStore, db: sqlite3.Connection):
    company_id = store.create_company_with_scope(
        "Acme", "", [ScopeInput("", "a.com")]).company.id
    _add_asset(db, "a1", "www.a.com", company_id=company_id, source="scope")
    _add_asset(db, "a2", "api.a.com", company_id=company_id, source="scope")
    assert store.delete_company_with_assets(company_id, delete_assets=True) == 2
    assert _assets(db) == {}


def test_delete_unknown_company(store: CompanyStore):
    assert store.delete_company(999) is False
    with pytest.raises(CompanyNotFound):
        store.delete_company_with_assets(999, delete_assets=False)


def test_delete_then_remaining_company_takes_over(store: CompanyStore,
                                                  db: sqlite3.Connection):
    """同一条规则落在两家公司上时取小 id（确定），删掉那家之后由另一家接手。"""
    a = store.create_company_with_scope("A", "", [ScopeInput("", "a.com")]).company.id
    b = store.create_company_with_scope("B", "", [ScopeInput("", "b.com")]).company.id
    _add_asset(db, "x", "www.a.com", company_id=a, source="scope")
    store.add_scope_inputs(b, [ScopeInput("", "a.com")])
    # 两家都能匹配到 a.com：同长后缀按 company_id 升序，A 赢（ARTEX 同口径）
    assert _assets(db)["x"] == (a, "scope")
    store.delete_company_with_assets(a, delete_assets=False)
    # A 的规则随级联消失，重算把 x 判给 B —— 删除事务里必须重算，否则 x 会无家可归
    assert _assets(db)["x"] == (b, "scope")


# --------------------------------------------------------------------- 归属解析


def test_resolve_prefers_icp_then_domain_then_network(store: CompanyStore):
    icp_company = store.create_company_with_scope(
        "京示例", "", [ScopeInput("icp", "京ICP备1234号-1")]).company.id
    domain_company = store.create_company_with_scope(
        "示例科技", "", [ScopeInput("", "example.com")]).company.id
    sub_company = store.create_company_with_scope(
        "示例子域", "", [ScopeInput("", "sub.example.com")]).company.id
    net_company = store.create_company_with_scope(
        "网段主体", "", [ScopeInput("", "10.0.0.0/24")]).company.id
    host_company = store.create_company_with_scope(
        "单机主体", "", [ScopeInput("", "10.0.0.7")]).company.id
    similar_company = store.create_company_with_scope(
        "相似域名", "", [ScopeInput("", "ample.com")]).company.id

    # icp 精确最先（写法不同也算同一个号：空白与大小写被归一）
    assert store.resolve_company_with_icp(
        "a.example.com", icp=" 京 icp 备 1234 号-1 ") == icp_company
    # 域名后缀，最长优先
    assert store.resolve_company_with_icp("a.example.com") == domain_company
    assert store.resolve_company_with_icp("x.sub.example.com") == sub_company
    # 后缀必须在标签边界上：ample.com 不能吃掉 example.com
    assert store.resolve_company_with_icp("example.com") == domain_company
    assert similar_company not in (
        store.resolve_company_with_icp("example.com"),
        store.resolve_company_with_icp("a.example.com"),
    )
    # 网段包含，最长掩码优先
    assert store.resolve_company_with_icp("", ip="10.0.0.9") == net_company
    assert store.resolve_company_with_icp("", ip="10.0.0.7") == host_company
    assert store.resolve_company_with_icp("", ip="10.0.1.9") is None
    assert store.resolve_company_with_icp("") is None
    assert store.resolve_company_with_icp("", icp="粤ICP备9999号-1") is None


# --------------------------------------------------------------------- 归属重算


def test_recompute_attribution_only_rewrites_scope_rows(store: CompanyStore,
                                                        db: sqlite3.Connection):
    domain_company = store.create_company_with_scope(
        "示例科技", "", [ScopeInput("", "example.com")]).company.id
    net_company = store.create_company_with_scope(
        "网段主体", "", [ScopeInput("", "10.0.0.0/24")]).company.id

    _add_asset(db, "scope_domain", "www.example.com")                       # 应被推导
    _add_asset(db, "scope_ip", "10.0.0.9")                                 # 应被推导
    _add_asset(db, "explicit", "www.example.com",
               company_id=net_company, source="explicit")                  # 人工结论，不许动
    _add_asset(db, "unmatched", "other.test")                              # 规则未命中

    report = store.recompute_attribution()
    assert (report.scanned, report.attributed, report.skipped) == (4, 2, 2)
    assert report.warning is None

    rows = _assets(db)
    assert rows["scope_domain"] == (domain_company, "scope")
    assert rows["scope_ip"] == (net_company, "scope")
    assert rows["explicit"] == (net_company, "explicit")   # source 与 company 都没变
    assert rows["unmatched"] == (None, None)

    # 补一条规则后，原来的"未命中"应被推导出来，且总量不变
    store.add_scope_inputs(domain_company, [ScopeInput("", "other.test")])
    assert _assets(db)["unmatched"] == (domain_company, "scope")


def test_recompute_attribution_is_idempotent(store: CompanyStore, db: sqlite3.Connection):
    company_id = store.create_company_with_scope(
        "Acme", "", [ScopeInput("", "a.com")]).company.id
    _add_asset(db, "a1", "www.a.com")
    first = store.recompute_attribution()
    second = store.recompute_attribution()
    assert (first.attributed, second.attributed) == (1, 1)
    assert _assets(db)["a1"] == (company_id, "scope")


# --------------------------------------------------------------------- 坏数据告警


def test_malformed_ip_asset_warning(store: CompanyStore, db: sqlite3.Connection):
    assert store.malformed_ip_asset_warning() is None

    _add_asset(db, "good", "10.0.0.1")
    _add_asset(db, "bad", "999.1.1.1")
    warning = store.malformed_ip_asset_warning()
    assert warning is not None
    assert "1 条资产" in warning
    assert "#bad 999.1.1.1" in warning

    for index in range(6):
        _add_asset(db, f"bad{index}", f"300.1.1.{index}")
    warning = store.malformed_ip_asset_warning()
    assert "7 条资产" in warning
    assert "等 7 条" in warning
    # 只点名前 5 条，避免告警本体变成一屏垃圾
    assert warning.count("#") == 5


def test_recompute_carries_the_same_warning(store: CompanyStore, db: sqlite3.Connection):
    store.create_company_with_scope("Acme", "", [ScopeInput("", "10.0.0.0/24")])
    _add_asset(db, "bad", "999.1.1.1")
    report = store.recompute_attribution()
    assert report.warning == store.malformed_ip_asset_warning()
    assert report.attributed == 0        # 坏 ip 不会被网段规则吃到


# --------------------------------------------------------------------- 列表


def test_list_companies_orders_by_name_and_counts_assets(store: CompanyStore,
                                                         db: sqlite3.Connection):
    beta = store.create_company_with_scope(
        "beta", "", [ScopeInput("", "b.com")]).company.id
    alpha = store.create_company_with_scope(
        "Alpha", "", [ScopeInput("", "a.com")]).company.id
    _add_asset(db, "b1", "www.b.com", company_id=beta, source="explicit")

    items = store.list_companies()
    assert [item.company.name for item in items] == ["Alpha", "beta"]
    counts = {item.company.name: item.asset_count for item in items}
    assert counts == {"Alpha": 0, "beta": 1}
    scopes = {item.company.name: [rule.domain for rule in item.rules] for item in items}
    assert scopes == {"Alpha": ["a.com"], "beta": ["b.com"]}
    assert items[1].company.id == beta and items[0].company.id == alpha
