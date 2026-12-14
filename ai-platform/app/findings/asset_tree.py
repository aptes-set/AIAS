"""资产视角的 findings 闭环：``asset -> findings[]`` 两级树。

对齐 ARTEX ``db/finding_assets.go``（``resolveFindingAssets`` /
``resolveAssetIDs`` / ``findingAssetTree``）。

方向很重要：这不是「资产图里挂几个漏洞」，而是**从 findings 出发反查资产**
（``findings.asset_ids`` 是 JSON 文本，逐个 id 去 ``assets`` 取 kind/name）。
理由：B1 的 ``assets`` 只有归属四列，资产细节在 ``app/runtime/asset_graph.py``；
在这里重画一张资产图会立刻和 runtime 那份分叉。反查则永远跟着 findings 走，
「这条问题落在哪台机器上」只有一个答案来源。

两处必须显式交代的事：

1. **找不到的资产 id 也要出节点**（``kind="unknown"``）。理由是数据完整性：
   ``asset_ids`` 里登记了一个 id 却查不到行，说明资产还没入库或者被删了——
   静默丢掉会让「问题总数」与「树里的问题数」对不上，报表从此不可信。
2. **截断要说出来**：``max_nodes`` 是给 UI 的一个上限（默认 500），超了就把
   ``truncated`` 置真并保留**截断前**的总量。只返回被砍过的树而不标记，
   前端会以为「一共就这么多资产」。
"""

from __future__ import annotations

from typing import Any

from app.findings.models import (
    DBFinding,
    FindingAssetNode,
    FindingAssetTree,
    FindingFilter,
)
from app.findings.store import list_findings_for_export

__all__ = ["DEFAULT_MAX_NODES", "attach_company_nodes", "build_finding_asset_tree"]

#: 默认节点上限。500 是「一屏能滚完 + 响应体还能接受」的经验值，
#: 不是硬限制——调用方可以按需调大。
DEFAULT_MAX_NODES = 500


def build_finding_asset_tree(
    conn: Any, f: FindingFilter, max_nodes: int = DEFAULT_MAX_NODES
) -> FindingAssetTree:
    """按过滤条件建 ``asset -> findings[]`` 两级树。

    步骤（顺序即语义）：

    1. 用同一套过滤取 findings（不分页：树要的是全貌，翻页会得出残缺的树）；
    2. 按 findings 的**出现顺序**收集资产 id（首次出现的顺序决定节点顺序，
       ``created_at_desc`` 排序于是自然变成「最近有问题的资产在最上面」）；
    3. 超过 ``max_nodes`` 就不再建新节点，但 ``total_assets`` / ``total_findings``
       仍按全量统计（见模块头注释第 2 条）；
    4. 查 ``assets`` 补 kind/name，查不到的留 ``unknown``。
    """
    limit = int(max_nodes) if int(max_nodes or 0) > 0 else DEFAULT_MAX_NODES
    findings = list_findings_for_export(conn, f)

    ordered: list[str] = []
    by_asset: dict[str, list[DBFinding]] = {}
    for finding in findings:
        for asset_id in finding.asset_ids:
            if asset_id not in by_asset:
                by_asset[asset_id] = []
                ordered.append(asset_id)
            by_asset[asset_id].append(finding)

    total_assets = len(ordered)
    total_findings = len(findings)
    selected = ordered[:limit]
    truncated = total_assets > len(selected)

    assets: dict[str, Any] = {}
    if selected:
        placeholders = ",".join("?" for _ in selected)
        rows = conn.execute(
            f"SELECT id, kind, name, company_id FROM assets WHERE id IN ({placeholders})",
            selected,
        ).fetchall()
        assets = {str(row["id"]): row for row in rows}

    nodes: list[FindingAssetNode] = []
    for asset_id in selected:
        row = assets.get(asset_id)
        node = FindingAssetNode(
            asset_id=asset_id,
            kind=str(row["kind"] or "unknown") if row is not None else "unknown",
            name=str(row["name"] or asset_id) if row is not None else asset_id,
            company_id=(int(row["company_id"]) if row is not None
                        and row["company_id"] is not None else None),
            count=len(by_asset[asset_id]),
            findings=list(by_asset[asset_id]),
        )
        nodes.append(node)
    return FindingAssetTree(
        nodes=nodes,
        total_assets=total_assets,
        total_findings=total_findings,
        max_nodes=limit,
        truncated=truncated,
    )


def attach_company_nodes(conn: Any, tree: FindingAssetTree) -> FindingAssetTree:
    """把 ``companies.name`` 挂到资产节点上（原地 + 返回同一个对象）。

    公司名单独查一次而不是 JOIN 进主查询：``assets.company_id`` 大部分是 NULL
    （scope 推导出来的归属只写了 id），JOIN 会把「没有归属的资产」整行丢掉；
    分开查则是有就填、没有就留空串。

    返回 tree 是为了让调用点能写成 ``tree = attach_company_nodes(conn, tree)``，
    不至于因为「这个函数不返回值」而写出两行才通顺的代码。
    """
    company_ids = sorted({node.company_id for node in tree.nodes if node.company_id is not None})
    names: dict[int, str] = {}
    if company_ids:
        placeholders = ",".join("?" for _ in company_ids)
        rows = conn.execute(
            f"SELECT id, name FROM companies WHERE id IN ({placeholders})", company_ids
        ).fetchall()
        names = {int(row["id"]): str(row["name"] or "") for row in rows}
    for node in tree.nodes:
        node.company_name = (
            "" if node.company_id is None else names.get(int(node.company_id), "")
        )
    return tree
