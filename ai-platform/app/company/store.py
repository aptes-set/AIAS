"""公司主体与范围规则的 sqlite 仓储 —— ARTEX ``db/companies.go`` 的 Python 端。

**设计取向：一个方法 = 一个事务，绝不嵌套。**
本模块对外每个写方法都 ``with transaction(self._conn) as cur:`` 包一次，再用
``*_tx(cur)`` 私有助手把"同一事务内的多步"串起来。理由：``app.db.conn.transaction``
用 ``BEGIN IMMEDIATE``，sqlite 不允许事务里再开事务；而 python 的 ``sqlite3`` 在
``isolation_level=None`` 下会**静默**把嵌套 BEGIN 变成"already a transaction"错误，
踩到时错误信息离现场很远（报在 COMMIT 上）。

**归属推导的优先级有两套，都是有意的，别"统一"掉**：

* :meth:`CompanyStore.resolve_company_with_icp`（写资产时的即时归属）按 B1 需求把
  **icp 精确** 放最前，再域名后缀、再网段包含 —— icp 是人工备案号的精确相等，证据
  最硬；
* :meth:`CompanyStore.recompute_attribution`（全量重算）沿用 ARTEX 的
  **域名 → 网段 → icp**：重算面对的是海量存量资产，域名/网段的覆盖率远高于 icp，
  先按覆盖广的规则归类，剩下的再交给 icp，整体改写的行数最少。

**B1 的 ``assets`` 是真正的 ARTEX ``assets`` 的切片**：只有
``id/kind/name/company_id/company_source/created_at``。所以归属推导从 ``name``
取域名与地址；如果将来上了全表（有 ``root_domain`` / ``ip`` / ``icp`` 列），
本模块会自动改用那些列（见 :meth:`_asset_text_tx` 的列探测），不需要改调用方。

**踩过的坑**：

* ``assets.company_id`` 的 FK 是 ``ON DELETE SET NULL``，``company_scope`` 的是
  ``ON DELETE CASCADE``。外键**必须**在连接上显式打开（``conn.connect`` 已开），
  否则删公司只会留下悬空引用，而"级联删除生效"这件事在只测返回值时看不出来。
* ``INSERT ... ON CONFLICT DO NOTHING`` 只吞唯一冲突，不吞 ``CHECK`` 违反——
  正是我们要的：重复规则算 ``skipped``，载荷列填错必须炸出来。用
  ``INSERT OR IGNORE`` 会把两类错误一起吞掉，那样五选一 ``CHECK`` 就白写了。
* 部分唯一索引（``uq_sv2_domain``/``uq_sv2_net``/``uq_sv2_value``）是 DDL 里就写好
  的，所以"同公司同域名"重复提交靠数据库自己拦，不用先 SELECT 再 INSERT
  （那是典型的 check-then-act 竞态）。
"""

from __future__ import annotations

import ipaddress
import logging
import re
import sqlite3
import time
from typing import Any, Iterable, Sequence

from app.company import scope as scope_mod
from app.company.models import (
    AttributionReport,
    Company,
    CompanyWithScope,
    ScopeInput,
    ScopeResult,
    ScopeRule,
)
from app.company.scope import ParsedScope, ScopeError, normalize_icp, parse_scope_input
from app.db.conn import transaction

logger = logging.getLogger(__name__)

__all__ = [
    "ATTRIBUTION_ORDER",
    "RESOLVE_ORDER",
    "CompanyError",
    "CompanyNameConflict",
    "CompanyNotFound",
    "CompanyStore",
    "company_nkey",
]


class CompanyError(Exception):
    """公司层可预期错误基类（名字非法、仓储层语义错误）。"""


class CompanyNotFound(CompanyError):
    """公司不存在（HTTP 面映射 404）。"""


class CompanyNameConflict(CompanyError):
    """公司名归一后已存在（HTTP 面映射 409）。"""


#: 重算归属的优先级（ARTEX 口径，见模块头）。
ATTRIBUTION_ORDER: tuple[str, ...] = ("domain", "ip", "icp")
#: 即时归属的优先级（B1 需求：icp 精确最先，见模块头）。
RESOLVE_ORDER: tuple[str, ...] = ("icp", "domain", "ip")

#: 恶意/坏数据告警里最多点名几条资产（一次点名 300 条没人看得下去）。
MALFORMED_SAMPLE = 5

_SPACE_RE = re.compile(r"\s+")
#: 零宽字符：从网页/表格里复制公司名时常带进来，肉眼不可见却会让 nkey 唯一键失效。
_ZERO_WIDTH_RE = re.compile(r"[\u200b\u200c\u200d\u2060\ufeff]")


def company_nkey(name: str) -> str:
    """公司名归一：小写 + 折叠空白 + 去零宽字符。

    与 ARTEX ``companyNKey``（``strings.Join(strings.Fields(strings.ToLower(name)), " ")``）
    同语义，额外去掉零宽字符：从浏览器/Excel 复制的名字里常夹 ``\\u200b``，
    肉眼一模一样却能让「Acme」和「Acme\\u200b」各存一行——这类重复只能在入库口挡。
    """
    text = _ZERO_WIDTH_RE.sub("", str(name or ""))
    return _SPACE_RE.sub(" ", text).strip().lower()


def _domain_key(host: str) -> str:
    """域名比较键：小写 + 去首尾空白 + 去尾点。"""
    return str(host or "").strip().lower().rstrip(".")


def _parse_inputs(
    inputs: Sequence[ScopeInput], reason: str = "",
) -> tuple[list[tuple[ParsedScope, str]], int, list[str]]:
    """逐条解析，非法项聚合成 ``(rules, invalid, errors)``，不抛异常。

    返回的 ``rules`` 里每条都带自己的 ``reason``（单条覆盖批次默认值），
    这样"为什么收这条规则"能精确到行，而不是整批一个理由。
    """
    parsed: list[tuple[ParsedScope, str]] = []
    errors: list[str] = []
    for item in inputs:
        rule = parse_scope_input(item)
        if not rule.ok:
            shown = rule.raw or str(getattr(item, "value", "") or "")
            errors.append(f"{shown}: {rule.error}")
            continue
        item_reason = str(getattr(item, "reason", "") or "").strip() or str(reason or "")
        parsed.append((rule, item_reason))
    return parsed, len(errors), errors


# --------------------------------------------------------------------- 归属匹配


def _match_domain(rules: Sequence[ScopeRule], root_domain: str) -> int | None:
    """域名后缀匹配，最长后缀优先，同长取小 company_id（结果确定，可断言）。"""
    key = _domain_key(root_domain)
    if not key:
        return None
    hits: list[tuple[int, int]] = []
    for rule in rules:
        if rule.kind != "domain":
            continue
        target = _domain_key(rule.domain)
        if not target:
            continue
        if key == target or key.endswith("." + target):
            hits.append((len(target), int(rule.company_id)))
    if not hits:
        return None
    hits.sort(key=lambda item: (-item[0], item[1]))
    return hits[0][1]


def _match_net(rules: Sequence[ScopeRule], ip_text: str) -> int | None:
    """网段包含匹配，最长掩码优先，同长取小 company_id。

    ``ip`` 类型的规则在库里存成 ``x.x.x.x/32``（见 ``scope._host_net``），所以
    "单 IP 规则"与"网段规则"在这里是同一条代码路径：前缀长的自然赢。
    """
    try:
        addr = ipaddress.ip_address(str(ip_text or "").strip())
    except ValueError:
        return None
    hits: list[tuple[int, int]] = []
    for rule in rules:
        if rule.kind not in ("ip", "cidr") or not rule.net:
            continue
        try:
            net = ipaddress.ip_network(rule.net, strict=False)
        except ValueError:  # pragma: no cover - 库里不该有坏 net（DDL 兜不住字符串语义）
            continue
        if addr.version != net.version:
            continue
        if addr in net:
            hits.append((net.prefixlen, int(rule.company_id)))
    if not hits:
        return None
    hits.sort(key=lambda item: (-item[0], item[1]))
    return hits[0][1]


def _match_icp(rules: Sequence[ScopeRule], icp: str) -> int | None:
    """ICP 精确相等（归一化后）。不做模糊匹配——见 ``scope.normalize_icp`` 的注释。"""
    norm = normalize_icp(icp)
    if not norm:
        return None
    hits = [int(rule.company_id) for rule in rules
            if rule.kind == "icp" and rule.value == norm]
    return min(hits) if hits else None


def _best_match(
    rules: Sequence[ScopeRule], *,
    root_domain: str = "", ip: str = "", icp: str = "",
    order: Sequence[str] = ATTRIBUTION_ORDER,
) -> int | None:
    """按 ``order`` 依次尝试，第一个命中即返回。``order`` 就是优先级声明本身。"""
    matchers = {
        "domain": lambda: _match_domain(rules, root_domain),
        "ip": lambda: _match_net(rules, ip),
        "icp": lambda: _match_icp(rules, icp),
    }
    for kind in order:
        matcher = matchers.get(kind)
        if matcher is None:  # pragma: no cover - 常量写错才会走到
            continue
        hit = matcher()
        if hit is not None:
            return hit
    return None


def _unparseable_ip(text: str) -> bool:
    """「像 IP 却解析不了」——能被网段规则跳过的那类坏数据。"""
    value = str(text or "").strip()
    if not value:
        return False
    try:
        ipaddress.ip_address(value)
        return False
    except ValueError:
        pass
    try:
        ipaddress.ip_network(value, strict=False)
        return False
    except ValueError:
        pass
    return scope_mod.looks_like_ip(value)


# --------------------------------------------------------------------- 仓储


class CompanyStore:
    """``companies`` / ``company_scope`` 的读写。连接从外面给，本类不 connect。"""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    @property
    def conn(self) -> sqlite3.Connection:
        """底层连接（测试要直接插 assets 行时用；生产代码别拿它绕开事务）。"""
        return self._conn

    # ----------------------------------------------------------- 行映射

    @staticmethod
    def _company_from_row(row: sqlite3.Row) -> Company:
        return Company(
            id=int(row["id"]),
            name=str(row["name"] or ""),
            nkey=str(row["nkey"] or ""),
            logo=str(row["logo"] or ""),
            created_at=float(row["created_at"] or 0.0),
            updated_at=float(row["updated_at"] or 0.0),
        )

    @staticmethod
    def _rule_from_row(row: sqlite3.Row) -> ScopeRule:
        return ScopeRule(
            id=int(row["id"]),
            company_id=int(row["company_id"]),
            kind=str(row["kind"] or ""),
            domain=str(row["domain"] or ""),
            net=str(row["net"] or ""),
            value=str(row["value"] or ""),
            raw=str(row["raw"] or ""),
            reason=str(row["reason"] or ""),
            created_at=float(row["created_at"] or 0.0),
        )

    # ----------------------------------------------------------- 事务内助手

    def _company_tx(self, cur: sqlite3.Cursor, company_id: int) -> Company | None:
        cur.execute(
            "SELECT id, name, nkey, logo, created_at, updated_at FROM companies WHERE id = ?",
            (int(company_id),))
        row = cur.fetchone()
        return None if row is None else self._company_from_row(row)

    def _ensure_company_tx(self, cur: sqlite3.Cursor, company_id: int) -> Company:
        company = self._company_tx(cur, company_id)
        if company is None:
            raise CompanyNotFound(f"公司不存在: id={company_id}")
        return company

    def _insert_company_tx(self, cur: sqlite3.Cursor, name: str, logo: str) -> int:
        """插入新公司；名字归一后已存在则抛 :class:`CompanyNameConflict`。

        「创建」语义要的是**不更新**已存在的行（ARTEX 用 ``ON CONFLICT DO NOTHING``
        再判 ``ErrNoRows``）。这里是同一事务内的先查后插：``BEGIN IMMEDIATE`` 已经
        拿了写锁，不会有两个写者同时穿过这条检查。
        """
        clean = _SPACE_RE.sub(" ", _ZERO_WIDTH_RE.sub("", str(name or ""))).strip()
        nkey = company_nkey(clean)
        if not nkey:
            raise CompanyError("公司名不能为空")
        cur.execute("SELECT id FROM companies WHERE nkey = ?", (nkey,))
        if cur.fetchone() is not None:
            raise CompanyNameConflict(f"公司已存在: {clean!r}（nkey={nkey}）")
        now = time.time()
        cur.execute(
            "INSERT INTO companies(name, nkey, logo, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (clean, nkey, str(logo or ""), now, now))
        return int(cur.lastrowid)

    def _scope_rows_tx(self, cur: sqlite3.Cursor,
                       company_id: int | None = None) -> list[ScopeRule]:
        sql = ("SELECT id, company_id, kind, domain, net, value, raw, reason, created_at "
               "FROM company_scope")
        params: tuple[Any, ...] = ()
        if company_id is None:
            sql += " ORDER BY id"
        else:
            sql += " WHERE company_id = ? ORDER BY id"
            params = (int(company_id),)
        cur.execute(sql, params)
        return [self._rule_from_row(row) for row in cur.fetchall()]

    def _asset_count_tx(self, cur: sqlite3.Cursor, company_id: int) -> int:
        cur.execute("SELECT COUNT(*) AS n FROM assets WHERE company_id = ?",
                    (int(company_id),))
        row = cur.fetchone()
        return int((row["n"] if row is not None else 0) or 0)

    def _insert_rules_tx(
        self, cur: sqlite3.Cursor, company_id: int,
        rules: Sequence[tuple[ParsedScope, str]],
    ) -> tuple[int, int, set[str]]:
        """逐条插入，返回 ``(added, skipped, 成功写入的 kind 集合)``。

        重复（同公司同载荷）由部分唯一索引拦下，``ON CONFLICT DO NOTHING`` 后
        ``rowcount == 0`` 即视为 ``skipped``——batch 内自身重复也是同样路径。
        """
        now = time.time()
        added = skipped = 0
        kinds: set[str] = set()
        for rule, reason in rules:
            column, payload = rule.payload()
            if not column or not payload:  # pragma: no cover - 解析器已保证
                skipped += 1
                continue
            cur.execute(
                f"INSERT INTO company_scope(company_id, kind, {column}, raw, reason, created_at) "
                f"VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
                (int(company_id), rule.kind, payload, rule.raw, reason, now))
            if int(cur.rowcount or 0) > 0:
                added += 1
                kinds.add(rule.kind)
            else:
                skipped += 1
        return added, skipped, kinds

    def _asset_columns_tx(self, cur: sqlite3.Cursor) -> set[str]:
        """``assets`` 的实际列（B1 切片 vs 全表，见模块头）。"""
        cur.execute("PRAGMA table_info(assets)")
        return {str(row[1]) for row in cur.fetchall()}

    def _malformed_warning_tx(self, cur: sqlite3.Cursor) -> str | None:
        """把"ip 解析不了"的资产生成一条人话告警（没有则 ``None``）。"""
        columns = self._asset_columns_tx(cur)
        ip_column = "ip" if "ip" in columns else "name"
        cur.execute(f"SELECT id, {ip_column} AS ip FROM assets ORDER BY id")
        bad: list[tuple[Any, str]] = []
        for row in cur.fetchall():
            value = str(row["ip"] or "").strip()
            if _unparseable_ip(value):
                bad.append((row["id"], value))
        if not bad:
            return None
        samples = "、".join(f"#{aid} {value}" for aid, value in bad[:MALFORMED_SAMPLE])
        warning = (f"{len(bad)} 条资产的 ip 字段不是合法 IP，已跳过 IP/CIDR 范围匹配"
                   f"（这些资产不会被网段规则归属到企业）：{samples}")
        if len(bad) > MALFORMED_SAMPLE:
            warning += f" 等 {len(bad)} 条"
        return warning

    def _recompute_tx(self, cur: sqlite3.Cursor) -> AttributionReport:
        """事务内的全量归属重算（对外入口是 :meth:`recompute_attribution`）。

        步骤与理由：

        1. 先算 ``scanned``（全表行数）——重算前后的量纲要一致；
        2. 只清 ``company_source='scope'`` 的行：``explicit`` 是人工结论，
           规则改动不该推翻人工判断（ARTEX 同一取舍）；
        3. 遍历 ``company_id IS NULL`` 的行推导归属。注意这里**包括**因删除公司而
           被 FK 置空的 ``explicit`` 行——那个公司已经不存在了，让剩下的规则接手比
           留着一条指向空气的归属更有用（ARTEX ``DeleteCompanyWithAssets`` 注释同义）；
        4. 最后附带坏 ip 告警：``try_inet`` 类跳过是静默的，不给告警的话，运维只会
           看见"网段规则好像不生效"。
        """
        rules = self._scope_rows_tx(cur)
        cur.execute("SELECT COUNT(*) AS n FROM assets")
        row = cur.fetchone()
        scanned = int((row["n"] if row is not None else 0) or 0)

        cur.execute("UPDATE assets SET company_id = NULL WHERE company_source = 'scope'")

        columns = self._asset_columns_tx(cur)
        cur.execute("SELECT * FROM assets WHERE company_id IS NULL ORDER BY id")
        attributed = 0
        for asset in cur.fetchall():
            keys = set(asset.keys())
            domain_text = str(asset["root_domain"] if "root_domain" in keys
                              else asset["name"] or "")
            ip_text = str(asset["ip"] if "ip" in keys else asset["name"] or "")
            icp_text = ""
            for column in ("icp", "app_icp"):
                if column in keys and str(asset[column] or "").strip():
                    icp_text = str(asset[column] or "")
                    break
            company_id = _best_match(rules, root_domain=domain_text, ip=ip_text,
                                     icp=icp_text, order=ATTRIBUTION_ORDER)
            if company_id is None:
                continue
            cur.execute(
                "UPDATE assets SET company_id = ?, company_source = 'scope' WHERE id = ?",
                (int(company_id), asset["id"]))
            attributed += 1

        warning = self._malformed_warning_tx(cur)
        return AttributionReport(scanned=scanned, attributed=attributed,
                                 skipped=max(scanned - attributed, 0), warning=warning)

    # ----------------------------------------------------------- companies

    def upsert_company(self, name: str, logo: str = "") -> tuple[int, bool]:
        """按名字创建/更新，返回 ``(id, created)``。``logo`` 空串不覆盖旧值。

        为什么空串不覆盖：ARTEX 的 ``COALESCE(EXCLUDED.logo, companies.logo)`` 就是
        这个语义（PG 侧空串不存在，只有 NULL/值）。sqlite 没有 NULL logo，所以用
        ``CASE WHEN ? <> ''`` 等价表达——否则一次"只改名"的调用会把 logo 清掉。
        """
        clean = _SPACE_RE.sub(" ", _ZERO_WIDTH_RE.sub("", str(name or ""))).strip()
        nkey = company_nkey(clean)
        if not nkey:
            raise CompanyError("公司名不能为空")
        now = time.time()
        with transaction(self._conn) as cur:
            cur.execute("SELECT id FROM companies WHERE nkey = ?", (nkey,))
            row = cur.fetchone()
            if row is not None:
                company_id = int(row["id"])
                cur.execute(
                    "UPDATE companies SET name = ?, "
                    "logo = CASE WHEN ? <> '' THEN ? ELSE logo END, updated_at = ? "
                    "WHERE id = ?",
                    (clean, str(logo or ""), str(logo or ""), now, company_id))
                return company_id, False
            cur.execute(
                "INSERT INTO companies(name, nkey, logo, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (clean, nkey, str(logo or ""), now, now))
            return int(cur.lastrowid), True

    def upsert_by_name(self, name: str) -> int:
        """只要 id 的场景（资产写入时挂归属）。"""
        return self.upsert_company(name)[0]

    def create_company_with_scope(
        self, name: str, logo: str, inputs: Iterable[ScopeInput], reason: str = "",
    ) -> CompanyWithScope:
        """建公司 + 首批范围，**同一事务**提交（ARTEX ``CreateCompanyWithScope``）。

        非法输入不阻断合法输入（``ScopeResult.invalid`` 记账）；只有整批越界
        （条数/长度）才由 :func:`scope.validate_input_bounds` 抛 ``ScopeError``。
        同名冲突抛 :class:`CompanyNameConflict`——"创建"走 upsert 会静默把两家公司
        合并成一家，比报错危险得多。
        """
        items = list(inputs or ())
        scope_mod.validate_input_bounds(items)
        rules, invalid, errors = _parse_inputs(items, reason)
        with transaction(self._conn) as cur:
            company_id = self._insert_company_tx(cur, name, logo)
            added, skipped, kinds = self._insert_rules_tx(cur, company_id, rules)
            if any(kind != "keyword" for kind in kinds):
                self._recompute_tx(cur)
            company = self._ensure_company_tx(cur, company_id)
            return CompanyWithScope(
                company=company,
                rules=self._scope_rows_tx(cur, company_id),
                asset_count=self._asset_count_tx(cur, company_id),
                result=ScopeResult(added=added, skipped=skipped, invalid=invalid,
                                   errors=errors),
            )

    def get_company(self, company_id: int) -> Company | None:
        with transaction(self._conn, immediate=False) as cur:
            return self._company_tx(cur, company_id)

    def get_company_by_name(self, name: str) -> Company | None:
        nkey = company_nkey(name)
        if not nkey:
            return None
        with transaction(self._conn, immediate=False) as cur:
            cur.execute(
                "SELECT id, name, nkey, logo, created_at, updated_at "
                "FROM companies WHERE nkey = ?", (nkey,))
            row = cur.fetchone()
            return None if row is None else self._company_from_row(row)

    def list_companies(self) -> list[CompanyWithScope]:
        """全部公司 + 各自范围 + 资产数（资产数用子查询，避免 JOIN 后 GROUP BY 去重）。"""
        with transaction(self._conn, immediate=False) as cur:
            cur.execute(
                "SELECT c.id, c.name, c.nkey, c.logo, c.created_at, c.updated_at, "
                "(SELECT COUNT(*) FROM assets a WHERE a.company_id = c.id) AS asset_count "
                "FROM companies c ORDER BY c.name COLLATE NOCASE, c.id")
            rows = cur.fetchall()
            out: list[CompanyWithScope] = []
            for row in rows:
                company = self._company_from_row(row)
                out.append(CompanyWithScope(
                    company=company,
                    rules=self._scope_rows_tx(cur, company.id),
                    asset_count=int(row["asset_count"] or 0),
                ))
            return out

    def delete_company(self, company_id: int) -> bool:
        """删公司（资产保留并脱钩）。返回是否真的删掉了。"""
        try:
            self.delete_company_with_assets(company_id, False)
        except CompanyNotFound:
            return False
        return True

    def delete_company_with_assets(self, company_id: int,
                                   delete_assets: bool = False) -> int:
        """删公司，可选连资产一起删；返回被删除的资产行数。

        ``delete_assets=False`` 时资产**保留**，``assets.company_id`` 由外键
        ``ON DELETE SET NULL`` 置空（范围规则随 ``company_scope`` 的 CASCADE 一起消失，
        所以这些资产不会被原公司"抢回来"）。删除后必须重算：剩下的公司可能按自己的
        规则接手这些资产，重算让"删完还剩谁"立刻是确定的。
        """
        company_id = int(company_id)
        with transaction(self._conn) as cur:
            self._ensure_company_tx(cur, company_id)
            assets_deleted = 0
            if delete_assets:
                cur.execute("DELETE FROM assets WHERE company_id = ?", (company_id,))
                assets_deleted = int(cur.rowcount or 0)
            cur.execute("DELETE FROM companies WHERE id = ?", (company_id,))
            self._recompute_tx(cur)
            return assets_deleted

    # ----------------------------------------------------------- scope

    def get_scope(self, company_id: int) -> list[ScopeRule]:
        with transaction(self._conn, immediate=False) as cur:
            return self._scope_rows_tx(cur, company_id)

    def asset_count(self, company_id: int) -> int:
        """该公司名下资产数（详情页/列表页共用，走同一段 SQL）。"""
        with transaction(self._conn, immediate=False) as cur:
            return self._asset_count_tx(cur, int(company_id))

    def add_scope_inputs(self, company_id: int, inputs: Iterable[ScopeInput],
                         reason: str = "") -> ScopeResult:
        """追加范围规则并重算归属（ARTEX ``AddScopeInputs``）。

        重算条件：只要写进去的规则里有**非关键词**，就重算——关键词不参与归属，
        为它扫一遍全表纯属浪费（ARTEX ``needsAttribution`` 同语义）。
        """
        items = list(inputs or ())
        scope_mod.validate_input_bounds(items)
        rules, invalid, errors = _parse_inputs(items, reason)
        company_id = int(company_id)
        with transaction(self._conn) as cur:
            self._ensure_company_tx(cur, company_id)
            added, skipped, kinds = self._insert_rules_tx(cur, company_id, rules)
            if any(kind != "keyword" for kind in kinds):
                self._recompute_tx(cur)
            return ScopeResult(added=added, skipped=skipped, invalid=invalid, errors=errors)

    def update_scope_inputs(self, company_id: int, inputs: Iterable[ScopeInput],
                            reason: str = "") -> ScopeResult:
        """**替换**全部范围规则并重算（ARTEX ``UpdateScopeInputs``）。

        有非法项就整批拒绝（抛 :class:`ScopeError`）而不是"存合法的那些"：
        替换语义下先删旧规则、再存半套，等于把公司范围削掉一半而没有回滚点。
        校验在 DELETE 之前完成，正是为了让失败时库还是原样。
        """
        items = list(inputs or ())
        scope_mod.validate_input_bounds(items)
        rules, invalid, errors = _parse_inputs(items, reason)
        if invalid:
            raise ScopeError(
                f"企业范围包含 {invalid} 条无效规则，未覆盖原有范围："
                + "; ".join(errors[:MALFORMED_SAMPLE]))
        company_id = int(company_id)
        with transaction(self._conn) as cur:
            self._ensure_company_tx(cur, company_id)
            cur.execute("DELETE FROM company_scope WHERE company_id = ?", (company_id,))
            added, skipped, _kinds = self._insert_rules_tx(cur, company_id, rules)
            # 空集合也要重算：删掉旧规则以后，原来靠它归属的资产要脱钩，
            # 或者退回到优先级更低的公司。
            self._recompute_tx(cur)
            return ScopeResult(added=added, skipped=skipped, invalid=0, errors=[])

    # ----------------------------------------------------------- 归属

    def resolve_company_with_icp(self, root_domain: str, ip: str = "",
                                 icp: str = "") -> int | None:
        """即时归属查询：icp 精确 → 域名后缀（最长优先）→ 网段包含（最长掩码优先）。

        B1 把 icp 放在最前（见模块头两套优先级的说明）。三个入参都可空；都没有
        命中返回 ``None``——"没归属"是一等结果，别拿 0 当哨兵。
        """
        with transaction(self._conn, immediate=False) as cur:
            rules = self._scope_rows_tx(cur)
        return _best_match(rules, root_domain=str(root_domain or ""),
                           ip=str(ip or ""), icp=str(icp or ""), order=RESOLVE_ORDER)

    def recompute_attribution(self) -> AttributionReport:
        """全量重算 scope 来源的归属，返回账目（``AttributionReport``）。"""
        with transaction(self._conn) as cur:
            return self._recompute_tx(cur)

    def malformed_ip_asset_warning(self) -> str | None:
        """独立读取坏 ip 告警（不触发重算，给"读范围"这类只读接口顺手带出去）。"""
        with transaction(self._conn, immediate=False) as cur:
            return self._malformed_warning_tx(cur)
