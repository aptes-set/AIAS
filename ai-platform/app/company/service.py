"""公司主体服务层：仓储 + （可选）资产图写后同步。

**为什么要这一层**：``CompanyStore`` 只管 sqlite；而"公司"这个概念在运行时同时存在
于两处——库（权威，跨进程可读）和 ``app.runtime.asset_graph.AssetGraph``（进程内的
内存图，agent 侧按它算归属与关系边）。两条路都要更新，但顺序与失败语义必须钉死：

1. **先写库**（权威事实），提交成功后再回写图；
2. **图报错不回滚库**：图是派生视图，它挂了不该把"公司已经建好"这件事撤掉；只
   ``logger.warning``，并在响应体里带 ``"graph": "degraded"``，让调用方知道
   "图这一侧需要重放"（下次 :meth:`CompanyService.reattribute` 会重新登记）；
3. 没有图（``graph=None``，纯库/单测场景）→ ``"graph": "skipped"``。

**为什么不 import AssetGraph**：``app.runtime.asset_graph`` 会反过来依赖资产/公司
语义，直接 import 会把 ``app.company`` 拖进一个环（``app.company.service`` →
``app.runtime.asset_graph`` → …）。这里只按**鸭子类型**调用三个方法
（``upsert_company`` / ``delete_by_company`` / ``resolve_company``），并用 ``hasattr``
保护——协议写在 :data:`GRAPH_PROTOCOL` 里，比 import 更松，也比 import 更难炸。

**图的调用为什么还要 ``try/except TypeError``**：鸭子类型只保证"有这个方法"，不保证
签名一致。``AssetGraph.upsert_company(name, *, icp=..., domains=..., cidrs=...)`` 是
现役实现；如果将来换成一个只吃名字的实现，按关键字调用会直接 TypeError。降级成
"只登记名字"比让整个创建流程 500 划算——少几个归并键，但公司还在。
"""

from __future__ import annotations

import logging
from typing import Any, Iterable, Sequence

from app.company.models import Company, CompanyWithScope, ScopeInput, ScopeRule
from app.company.store import CompanyNotFound, CompanyStore

logger = logging.getLogger(__name__)

__all__ = ["GRAPH_PROTOCOL", "CompanyService"]

#: 服务对图的最小期望（文档用，不参与运行）。任何满足它的对象都能注入。
GRAPH_PROTOCOL = (
    "upsert_company(name, *, icp=..., domains=..., cidrs=...) -> int",
    "delete_by_company(company_id) -> int",
    "resolve_company(root_domain='', ip='', icp='') -> int | None",
)

#: 图侧状态：``ok`` 已同步 / ``degraded`` 图报错（库已提交）/ ``skipped`` 没配图。
GRAPH_OK = "ok"
GRAPH_DEGRADED = "degraded"
GRAPH_SKIPPED = "skipped"


class CompanyService:
    """公司主体的用例层。所有方法返回可直接 JSON 化的 dict。"""

    def __init__(self, store: CompanyStore, graph: Any | None = None) -> None:
        self._store = store
        self._graph = graph

    # ----------------------------------------------------------- 内省

    @property
    def store(self) -> CompanyStore:
        return self._store

    @property
    def graph(self) -> Any | None:
        return self._graph

    # ----------------------------------------------------------- 图同步

    def _graph_state(self, action: str, *, call: Any) -> str:
        """执行一次图操作并按"库已提交"的前提给出状态字符串（不抛）。"""
        if self._graph is None:
            return GRAPH_SKIPPED
        try:
            call()
        except Exception as exc:  # noqa: BLE001 - 图是派生视图，任何异常都不该回滚库
            logger.warning("company graph %s failed (db already committed): %s", action, exc)
            return GRAPH_DEGRADED
        return GRAPH_OK

    def _graph_upsert(self, company: Company,
                      rules: Sequence[ScopeRule]) -> str:
        """把公司的身份键登记进图（ICP / 域名 / 网段），返回图状态。"""
        if self._graph is None:
            return GRAPH_SKIPPED
        if not hasattr(self._graph, "upsert_company"):
            logger.warning("company graph lacks upsert_company; treated as degraded")
            return GRAPH_DEGRADED
        icps = [rule.value for rule in rules if rule.kind == "icp"]
        domains = [rule.domain for rule in rules if rule.kind == "domain"]
        cidrs = [rule.net for rule in rules if rule.kind in ("ip", "cidr")]

        def call() -> None:
            try:
                self._graph.upsert_company(company.name, icp=icps, domains=domains,
                                           cidrs=cidrs)
            except TypeError:  # 签名不一致：降级成只登记名字，别丢整个公司
                logger.warning("company graph upsert_company has a different signature; "
                               "falling back to name only")
                self._graph.upsert_company(company.name)

        return self._graph_state("upsert_company", call=call)

    def _graph_delete(self, company_id: int) -> str:
        if self._graph is None:
            return GRAPH_SKIPPED
        if not hasattr(self._graph, "delete_by_company"):
            logger.warning("company graph lacks delete_by_company; treated as degraded")
            return GRAPH_DEGRADED
        return self._graph_state(
            "delete_by_company",
            call=lambda: self._graph.delete_by_company(int(company_id)))

    # ----------------------------------------------------------- 用例

    def create(self, name: str, logo: str = "", inputs: Iterable[ScopeInput] = (),
               reason: str = "") -> dict[str, Any]:
        """建公司 + 首批范围；库提交后把身份键登记进图。"""
        created: CompanyWithScope = self._store.create_company_with_scope(
            name, logo, list(inputs or ()), reason)
        payload = created.to_dict()
        payload["graph"] = self._graph_upsert(created.company, created.rules)
        return payload

    def delete(self, company_id: int, delete_assets: bool = False) -> dict[str, Any]:
        """删公司；``delete_assets`` 决定资产是"跟着删"还是"脱钩保留"。"""
        assets_deleted = self._store.delete_company_with_assets(
            int(company_id), bool(delete_assets))
        return {
            "deleted": True,
            "company_id": int(company_id),
            "assets_deleted": int(assets_deleted),
            "graph": self._graph_delete(int(company_id)),
        }

    def reattribute(self) -> dict[str, Any]:
        """全量重算归属，并把每家公司重新登记进图（图状态取最差值）。

        为什么重算后还要登记图：重算只改 ``assets.company_id``；图里的公司索引
        （icp/域名/网段 → company_id）如果不跟着刷新，下一次 ``resolve_company``
        还会给出旧答案。这里重放一遍是最便宜的一致性动作。
        """
        report = self._store.recompute_attribution()
        payload = report.to_dict()
        state = GRAPH_SKIPPED
        if self._graph is not None:
            states = []
            for item in self._store.list_companies():
                states.append(self._graph_upsert(item.company, item.rules))
            state = GRAPH_DEGRADED if GRAPH_DEGRADED in states else GRAPH_OK
        payload["graph"] = state
        return payload

    def list(self) -> list[dict[str, Any]]:
        return [item.to_dict() for item in self._store.list_companies()]

    def get(self, company_id: int) -> dict[str, Any]:
        """公司详情（含范围与资产数）；不存在抛 :class:`CompanyNotFound`。"""
        company = self._store.get_company(int(company_id))
        if company is None:
            raise CompanyNotFound(f"公司不存在: id={company_id}")
        return {
            "company": company.to_dict(),
            "scope": [rule.to_dict() for rule in self._store.get_scope(company.id)],
            "asset_count": self._store.asset_count(company.id),
            "warning": self._store.malformed_ip_asset_warning(),
        }

    def add_scope(self, company_id: int, inputs: Iterable[ScopeInput],
                  reason: str = "") -> dict[str, Any]:
        """追加范围规则（重复算 ``skipped``），随后重登记图。"""
        result = self._store.add_scope_inputs(int(company_id), list(inputs or ()), reason)
        payload = result.to_dict()
        company = self._store.get_company(int(company_id))
        if company is None:  # pragma: no cover - 事务里已校验存在
            raise CompanyNotFound(f"公司不存在: id={company_id}")
        payload["graph"] = self._graph_upsert(company, self._store.get_scope(company.id))
        payload["warning"] = self._store.malformed_ip_asset_warning()
        return payload

    def update_scope(self, company_id: int, inputs: Iterable[ScopeInput],
                     reason: str = "") -> dict[str, Any]:
        """替换全部范围规则（有非法项整批拒绝），随后重登记图。"""
        result = self._store.update_scope_inputs(int(company_id), list(inputs or ()), reason)
        payload = result.to_dict()
        company = self._store.get_company(int(company_id))
        if company is None:  # pragma: no cover - 事务里已校验存在
            raise CompanyNotFound(f"公司不存在: id={company_id}")
        payload["graph"] = self._graph_upsert(company, self._store.get_scope(company.id))
        payload["warning"] = self._store.malformed_ip_asset_warning()
        return payload

    def resolve(self, root_domain: str = "", ip: str = "", icp: str = "") -> dict[str, Any]:
        """归属查询：**库优先**，库里没有再看图（图可能比库新，比如刚 upsert 未落库）。

        返回 ``{"company_id": int|None, "source": "store"|"graph"|"none"}``。
        ``source`` 必须给出来：排查"为什么这条资产归到了这家公司"时，第一个要问的
        就是"依据来自哪一层"。

        三个入参全空时直接返回 ``none``、**不去问图**：图的 ``resolve_company`` 在
        空输入下可能给出兜底归属（同 C 段、默认主体之类），那种答案对调用方是误导。
        """
        if not (str(root_domain or "").strip() or str(ip or "").strip()
                or str(icp or "").strip()):
            return {"company_id": None, "source": "none"}
        company_id = self._store.resolve_company_with_icp(root_domain, ip, icp)
        if company_id is not None:
            return {"company_id": int(company_id), "source": "store"}
        if self._graph is not None and hasattr(self._graph, "resolve_company"):
            try:
                hit = self._graph.resolve_company(root_domain=root_domain, ip=ip, icp=icp)
            except Exception as exc:  # noqa: BLE001 - 图查询失败只降级，不影响库结论
                logger.warning("company graph resolve_company failed: %s", exc)
            else:
                if hit is not None:
                    return {"company_id": int(hit), "source": "graph"}
        return {"company_id": None, "source": "none"}
