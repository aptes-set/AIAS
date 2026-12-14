"""B1 company 子块的数据模型 —— 行结构逐字对齐 ARTEX ``db/companies.go``。

**为什么用 dataclass 而不是 pydantic**：这一层是**存储行**（``created_at`` 是
``REAL`` epoch、``nkey`` 是库里的唯一键、``ScopeRule`` 有三个互斥载荷列），不是
HTTP 入参。pydantic 只出现在 ``app/routers/company_api.py``：两层分开以后，store
的单测不用先拼一份合法请求体，API 的字段改名也不会牵动 SQL 的列名。

**为什么每个类都带 ``to_dict()``**：HTTP 面、agent 侧工具、报告导出都要把同样的行
序列化成 JSON。让行自己负责序列化，就不会出现三处手写字段清单、改一处忘两处的
经典事故（漏字段的表现是前端静默丢数据，最难查）。

写代码时踩到的三件事，记在这里省得后人再踩：

* ``companies.logo`` 在 PG 侧是 ``*string``（NULL ≠ ""），sqlite 侧是
  ``NOT NULL DEFAULT ''``。所以 ``Company.logo`` 恒为 ``str``，**不要**再判
  ``None``——判了也只会在 sqlite 上走到死分支。
* ``created_at``/``updated_at`` 在 PG 是 timestamptz（Go 侧 ``::text`` 读字符串），
  sqlite 存 ``REAL``。``to_dict()`` 两种都给：``*_iso`` 给人看，原始 epoch 给排序
  和 diff 用。只给一种，总有一边要自己再转一次（然后转错时区）。
* ``company_scope`` 的载荷是**五选一 CHECK**（domain / net / value）。``ScopeRule``
  三个字段都留着，因为「这条规则到底靠哪一列匹配」是仓储与归属推导都要问的问题，
  用 :meth:`ScopeRule.payload` 回答，别在调用点再写一遍 ``if kind in (...)``。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

__all__ = [
    "AttributionReport",
    "Company",
    "CompanyWithScope",
    "ScopeInput",
    "ScopeResult",
    "ScopeRule",
]


def _iso(ts: float | None) -> str:
    """epoch 秒 → UTC ISO 串；空/坏值返回 ``""``（不抛，报告里缺一个时间不该炸）。"""
    if not ts:
        return ""
    try:
        return datetime.fromtimestamp(float(ts), tz=timezone.utc).isoformat()
    except (OverflowError, OSError, ValueError):  # pragma: no cover - 手改坏的时间戳
        return ""


# --------------------------------------------------------------------- 公司


@dataclass
class Company:
    """``companies`` 一行。``nkey`` 是名字归一化后的唯一键（见 ``company_nkey``）。"""

    id: int = 0
    name: str = ""
    nkey: str = ""
    logo: str = ""
    created_at: float = 0.0
    updated_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": int(self.id),
            "name": self.name,
            "nkey": self.nkey,
            "logo": self.logo or "",
            "created_at": float(self.created_at or 0.0),
            "updated_at": float(self.updated_at or 0.0),
            "created_at_iso": _iso(self.created_at),
            "updated_at_iso": _iso(self.updated_at),
        }


# --------------------------------------------------------------------- 范围规则


@dataclass
class ScopeRule:
    """``company_scope`` 一行。

    ``kind`` 五选一：``domain`` / ``ip`` / ``cidr`` / ``icp`` / ``keyword``。
    ``raw`` 保留用户原样输入（审计用），``value``/``domain``/``net`` 是归一化后的
    比较值；三者按 kind 只有一个是"活的"，见 :meth:`payload`。
    """

    id: int = 0
    company_id: int = 0
    kind: str = ""
    domain: str = ""
    net: str = ""
    value: str = ""
    raw: str = ""
    reason: str = ""
    created_at: float = 0.0

    def payload(self) -> tuple[str, str]:
        """返回 ``(列名, 值)`` —— 这条规则真正参与匹配的那一列。

        DDL 的 ``CHECK`` 要求恰好填一列，所以这里**必须**给出唯一答案；
        未知 kind 返回 ``("", "")``，调用方据此把它当坏行跳过（而不是写库撞 CHECK）。
        """
        if self.kind == "domain":
            return "domain", self.domain
        if self.kind in ("ip", "cidr"):
            return "net", self.net
        if self.kind in ("icp", "keyword"):
            return "value", self.value
        return "", ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": int(self.id),
            "company_id": int(self.company_id),
            "kind": self.kind,
            "domain": self.domain or "",
            "net": self.net or "",
            "value": self.value or "",
            "raw": self.raw or "",
            "reason": self.reason or "",
            "created_at": float(self.created_at or 0.0),
            "created_at_iso": _iso(self.created_at),
        }


@dataclass
class CompanyWithScope:
    """公司 + 它的全部范围规则（+ 资产数，列表页要用，单独查一次太浪费）。

    ``result`` 只在「刚写完」的对象上有值（创建时的 ``added/skipped/invalid`` 账）；
    单纯读取时是 ``None``。加这个字段而不是让调用方再查一次，是因为「创建成功但
    有 2 条非法输入」必须能在一份响应里说清，否则前端只能猜。
    """

    company: Company = field(default_factory=Company)
    rules: list[ScopeRule] = field(default_factory=list)
    asset_count: int = 0
    result: ScopeResult | None = None

    @property
    def scope(self) -> list[ScopeRule]:
        """别名：ARTEX 的 JSON 里这个字段叫 ``scope``，代码里叫 ``rules`` 更准确。"""
        return self.rules

    def to_dict(self) -> dict[str, Any]:
        return {
            "company": self.company.to_dict(),
            "scope": [rule.to_dict() for rule in self.rules],
            "asset_count": int(self.asset_count or 0),
            "result": None if self.result is None else self.result.to_dict(),
        }


@dataclass
class ScopeInput:
    """一条待解析的范围输入。``kind`` 留空即走自动判定（单文本域与结构化 API 共用）。"""

    kind: str = ""
    value: str = ""
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "value": self.value, "reason": self.reason}


# --------------------------------------------------------------------- 结果对象


@dataclass
class ScopeResult:
    """一次范围写入的账：加了几条、重复几条、非法几条、非法原因。

    为什么非法**不**抛异常：一批 20 条里错 3 条时，剩下 17 条必须照常入库，
    3 条要原样报回去（ARTEX 的 ``added/skipped/invalid/errors`` 契约）。
    """

    added: int = 0
    skipped: int = 0
    invalid: int = 0
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "added": int(self.added),
            "skipped": int(self.skipped),
            "invalid": int(self.invalid),
            "errors": list(self.errors),
        }


@dataclass
class AttributionReport:
    """``recompute_attribution`` 的产出。

    ``skipped`` 的口径是 ``scanned - attributed``：既包含"被 explicit 占着不能改"的
    资产，也包含"规则没命中"的资产。两者要分开看就查 ``warning`` 与
    ``assets.company_source``——这里合并计数是因为运维真正关心的是"有没有漏"。
    """

    scanned: int = 0
    attributed: int = 0
    skipped: int = 0
    warning: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "scanned": int(self.scanned),
            "attributed": int(self.attributed),
            "skipped": int(self.skipped),
            "warning": self.warning,
        }
