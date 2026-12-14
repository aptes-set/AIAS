"""S5-02 单测：攻击矩阵账本（``app.runtime.attack_matrix`` + asset_graph 末尾的桥接）。

断言的是**语义**，不是让正则变绿：

1. **资产驱动**：没有资产就没有 cell；缺 host/port/param/identity 的资产不生成 cell，且
   ``cell_eligible`` 要说清缺哪一条（矩阵绝不盲扫）；
2. **去重**：同一资产同一族只出一个 cell（键 = ``(asset_ref, test_kind)``），资产重复喂不进；
3. **预算 20%**：``matrix_budget`` 就是 20%，``generate_cells(budget=…)`` 真截断——100 个
   资产的 cell 也不会超预算，便宜的能进、贵的放不下；
4. **状态机**：``queued → done`` 需要 ``attempts ≥ 1``；``abandoned`` 必须给 reason；
   ``done`` 之后不许再迁；``blocked`` 可 ``requeue`` 回前沿；
5. **终止判据**：全部 done/blocked/abandoned 之后 ``frontier_empty`` 为 True；
   预算耗尽时 ``next_cell()`` 返回 None，但**没跑过的 cell 仍是 queued，不会变成 done**；
6. **持久化**：``to_dict``/``from_dict`` 与 JSON 往返后状态、attempts、预算、前沿一致；
7. **并发**：两个线程抢同一个 cell，只能有一个成功（claim 是 CAS，attempts/花费只记一次）；
8. **桥接**：``MatrixBridge`` 把 AssetGraph 的资产喂给账本，并把 cell_id 写回
   ``asset.matrix_cell_ids``，资产图往返后 cell 归属不丢。
"""
from __future__ import annotations

import json
import sys
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.runtime.asset_graph import Asset, AssetGraph, MatrixBridge, assets_to_ledger  # noqa: E402
from app.runtime.attack_matrix import (  # noqa: E402
    FALLBACK_MATRIX_BUDGET,
    KIND_COSTS,
    KINDS_ORDER,
    MATRIX_BUDGET_FRACTION,
    CellState,
    IllegalCellTransition,
    MatrixCell,
    MatrixError,
    MatrixLedger,
    cell_eligible,
    fallback_budget,
    generate_cells,
    matrix_budget,
)


# ---------------------------------------------------------------- 测试夹具
def make_endpoint(url: str = "http://app.test/api/orders", method: str = "POST",
                  *, params=(), auth=(), extra=None) -> Asset:
    """一条 endpoint 资产（真字段，不塞假属性）。"""
    return Asset(type="endpoint", url=url, method=method, domain="app.test",
                 root_domain="app.test", port=80,
                 params=[dict(p) for p in params],
                 auth=[dict(a) for a in auth],
                 extra=dict(extra or {}))


def rich_endpoint() -> Asset:
    """注入/认证/授权/状态/基础设施/带外六族全适格的端点（六条前置都真有证据）。"""
    return make_endpoint(
        "http://app.test/api/orders?page=1", "POST",
        params=[{"location": "query", "name": "page", "sink": "sqli"},
                {"location": "body", "name": "owner_id", "precondition_ref": "state:cart"}],
        auth=[{"type": "cookie", "username": "alice", "token": "sid=alice"}],
        extra={"roles": ["user", "admin"], "state_machine": ["cart", "pay", "ship"]},
    )


def bare_endpoint() -> Asset:
    """无参数、无认证、无状态的端点：只配 infra / oob 两族。"""
    return make_endpoint("http://app.test/api/health", "GET")


def service_assets(n: int) -> list[Asset]:
    """n 台 http 服务（每台 infra + 带外两条 cell，成本 1.0 + 1.5）。"""
    return [Asset(type="http_service", url=f"http://h{i}.test:80/", domain=f"h{i}.test",
                  port=80, service_type="http") for i in range(n)]


# ---------------------------------------------------------------- 1 资产驱动
def test_no_assets_no_cells():
    """没有资产 → 一个 cell 都不生成（矩阵不是扫描器）。"""
    assert generate_cells([]) == []
    assert generate_cells(None) == []
    ledger = MatrixLedger.from_assets([], intent_budget=1000)
    assert len(ledger) == 0, "空资产图却长出了 cell = 盲扫"
    assert ledger.next_cell() is None
    assert ledger.frontier_empty is True
    assert ledger.stop_reason == "frontier_empty"


def test_cell_eligible_reports_missing_prereq():
    """缺前置条件 → False 且理由点名缺哪一条。"""
    bare = bare_endpoint()
    ok, reason = cell_eligible(bare, "injection")
    assert ok is False and "param" in reason, reason

    ok, reason = cell_eligible(bare, "auth")
    assert ok is False and "auth_surface" in reason, reason

    ok, reason = cell_eligible(bare, "authz")
    assert ok is False and ("identity" in reason or "param" in reason), reason

    ok, reason = cell_eligible(bare, "state")
    assert ok is False and "state_hint" in reason, reason

    # infra 只要 host + port，这条端点两个都有 → 适格
    ok, reason = cell_eligible(bare, "infra")
    assert ok is True, reason

    # 六族全适格的端点
    rich = rich_endpoint()
    for kind in KINDS_ORDER:
        ok, why = cell_eligible(rich, kind)
        assert ok is True, f"{kind} 应适格：{why}"

    # 没有 host 的资产（只有 bundle_id 的 app）连带外都养不出来
    app = Asset(type="app", app_name="shop")
    assert cell_eligible(app, "oob")[0] is False

    # 未知 kind 是错误，不是"不适格"
    with pytest.raises(MatrixError):
        cell_eligible(rich, "不存在的族")


def test_generate_skips_ineligible_kinds():
    """不生成 ≠ 生成后立刻放弃：不适格的族压根不进账本。"""
    cells = generate_cells([bare_endpoint()])
    kinds = {c.test_kind for c in cells}
    assert kinds == {"infra", "oob"}, kinds
    assert all(c.payload_ref for c in cells), "cell 必须带 payload 引用"


# ---------------------------------------------------------------- 2 去重
def test_generate_dedupes_by_asset_and_kind():
    rich = rich_endpoint()
    # 同一资产喂两次 + 一条自然键相同的副本，都只该出一个 cell
    cells = generate_cells([rich, rich, rich_endpoint()])
    keys = [(c.asset_ref, c.test_kind) for c in cells]
    assert len(keys) == len(set(keys)), keys
    assert {c.test_kind for c in cells} == set(KINDS_ORDER)
    assert len(cells) == len(KINDS_ORDER)

    ledger = MatrixLedger(budget=100)
    first = ledger.add_cells(cells)
    again = ledger.add_cells(generate_cells([rich]))
    assert len(first) == len(KINDS_ORDER)
    assert again == [], "重复登记不该再长 cell"


# ---------------------------------------------------------------- 3 预算 20%
def test_matrix_budget_is_twenty_percent():
    assert MATRIX_BUDGET_FRACTION <= 0.2
    assert matrix_budget(1000) == pytest.approx(200.0)
    assert matrix_budget(50) == pytest.approx(10.0)
    assert matrix_budget(0) == 0.0
    assert fallback_budget(None) == FALLBACK_MATRIX_BUDGET
    assert fallback_budget(1000) == pytest.approx(200.0)
    with pytest.raises(MatrixError):
        matrix_budget(None)
    with pytest.raises(MatrixError):
        matrix_budget("很多预算")


def test_generate_truncates_to_budget():
    """100 个资产真生成不了 100+ cell：预算截断的是钱，不是判据。"""
    assets = service_assets(100)
    full = generate_cells(assets)
    assert len(full) == 200, "每台服务 infra + 带外两条"

    cap = matrix_budget(50)  # = 10.0
    capped = generate_cells(assets, budget=cap)
    assert 0 < len(capped) < len(full)
    assert sum(c.budget_cost for c in capped) <= cap + 1e-9
    # 成本 1.0 + 1.5：4 台服务正好 10.0，第 5 台两种都买不起
    assert len(capped) == 8, [c.budget_cost for c in capped]
    assert {c.budget_cost for c in capped} == {KIND_COSTS["infra"], KIND_COSTS["oob"]}


def test_ledger_budget_defaults_to_fallback():
    ledger = MatrixLedger()
    assert ledger.budget_total == FALLBACK_MATRIX_BUDGET
    ledger20 = MatrixLedger(intent_budget=1000)
    assert ledger20.budget_total == pytest.approx(200.0)


# ---------------------------------------------------------------- 4 状态机
def test_queued_to_done_needs_attempt():
    ledger = MatrixLedger(budget=100)
    (cell,) = ledger.add_cells([MatrixCell(cell_id=1, asset_ref="endpoint:GET /x",
                                           test_kind="injection")])
    with pytest.raises(IllegalCellTransition):
        ledger.mark_done(cell.cell_id)  # 没领过就 done = 伪造结论
    assert ledger.get(cell.cell_id).state is CellState.QUEUED

    claimed = ledger.next_cell()
    assert claimed is not None and claimed.cell_id == cell.cell_id
    assert claimed.attempts == 1, "领 cell 就是一次真尝试"
    ledger.mark_done(cell.cell_id, evidence_ids=[42])
    done = ledger.get(cell.cell_id)
    assert done.state is CellState.DONE
    assert 42 in done.evidence_ids
    assert done.reason == ""


def test_abandoned_requires_reason():
    ledger = MatrixLedger(budget=100)
    (cell,) = ledger.add_cells([MatrixCell(cell_id=1, asset_ref="endpoint:GET /x",
                                           test_kind="injection")])
    ledger.claim(cell.cell_id)
    with pytest.raises(IllegalCellTransition):
        ledger.mark_abandoned(cell.cell_id, "   ")
    assert ledger.get(cell.cell_id).state is CellState.QUEUED, "没理由的放弃不该生效"

    ledger.mark_abandoned(cell.cell_id, "该参数已证明是服务端常量，注入判据不成立")
    abandoned = ledger.get(cell.cell_id)
    assert abandoned.state is CellState.ABANDONED
    assert "判据不成立" in abandoned.reason


def test_illegal_transitions_raise():
    ledger = MatrixLedger(budget=100)
    cells = ledger.add_cells([
        MatrixCell(cell_id=1, asset_ref="endpoint:GET /a", test_kind="injection"),
        MatrixCell(cell_id=2, asset_ref="endpoint:GET /b", test_kind="injection"),
    ])
    first, second = cells
    ledger.claim(first.cell_id)
    ledger.mark_done(first.cell_id)
    with pytest.raises(IllegalCellTransition):
        ledger.mark_done(first.cell_id)          # done → done
    with pytest.raises(IllegalCellTransition):
        ledger.mark_blocked(first.cell_id, "x")  # done → blocked
    with pytest.raises(IllegalCellTransition):
        ledger.mark_abandoned(first.cell_id, "y")  # done → abandoned
    with pytest.raises(IllegalCellTransition):
        ledger.requeue(first.cell_id)            # 只有 blocked 能回队列

    ledger.claim(second.cell_id)
    ledger.mark_blocked(second.cell_id, "429 限流")
    with pytest.raises(IllegalCellTransition):
        ledger.mark_done(second.cell_id)         # blocked → done 也不行

    with pytest.raises(MatrixError):
        ledger.mark_done(999)                    # 未登记的 cell


def test_blocked_can_be_requeued():
    ledger = MatrixLedger(budget=100)
    (cell,) = ledger.add_cells([MatrixCell(cell_id=1, asset_ref="endpoint:GET /x",
                                           test_kind="oob")])
    ledger.claim(cell.cell_id)
    ledger.mark_blocked(cell.cell_id, "回连通道未就绪")
    assert ledger.frontier_empty is True
    ledger.requeue(cell.cell_id, "回连通道已就绪")
    requeued = ledger.get(cell.cell_id)
    assert requeued.state is CellState.QUEUED
    assert requeued.attempts == 1, "requeue 不该洗掉尝试历史"
    assert ledger.frontier_empty is False
    assert ledger.next_cell() is not None


# ---------------------------------------------------------------- 5 终止判据
def test_frontier_empty_after_all_closed():
    ledger = MatrixLedger(budget=100)
    cells = ledger.add_cells(generate_cells([rich_endpoint(), bare_endpoint()]))
    assert len(cells) >= 4
    assert ledger.frontier_empty is False

    # 前两条 done / 第三条 abandoned / 其余 blocked
    for index, cell in enumerate(cells):
        ledger.claim(cell.cell_id)
        if index == 0:
            ledger.mark_done(cell.cell_id)
        elif index == 1:
            ledger.mark_abandoned(cell.cell_id, "判据不成立：响应恒定，无差异")
        else:
            ledger.mark_blocked(cell.cell_id, "环境未就绪")
    counts = ledger.counts()
    assert counts["queued"] == 0
    assert ledger.frontier_empty is True
    assert ledger.stop_reason == "frontier_empty"
    assert ledger.next_cell() is None


def test_budget_exhaustion_does_not_fake_done():
    """预算耗尽：next_cell() 返回 None，剩下的 cell 仍是 queued（不是 done）。"""
    ledger = MatrixLedger(budget=2.0)
    ledger.add_cells([
        MatrixCell(cell_id=i, asset_ref=f"endpoint:GET /p{i}", test_kind="injection")
        for i in (1, 2, 3)
    ])
    one = ledger.next_cell()
    assert one is not None and one.cell_id == 1
    ledger.mark_done(one.cell_id)
    two = ledger.next_cell()
    assert two is not None and two.cell_id == 2
    ledger.mark_done(two.cell_id)

    assert ledger.next_cell() is None, "预算买不起第三条，就该老实返回 None"
    third = ledger.get(3)
    assert third.state is CellState.QUEUED, "没跑过的 cell 不许被记成 done"
    assert third.attempts == 0
    assert ledger.spent == pytest.approx(2.0)
    assert ledger.budget_exhausted is True
    assert ledger.frontier_empty is False
    assert ledger.stop_reason == "budget_exhausted"


# ---------------------------------------------------------------- 6 持久化
def test_json_roundtrip_keeps_state_and_budget():
    ledger = MatrixLedger(intent_budget=50)  # 10.0
    cells = ledger.add_cells(generate_cells([rich_endpoint(), bare_endpoint()]))
    assert len(cells) >= 5

    ledger.claim(cells[0].cell_id)
    ledger.mark_done(cells[0].cell_id, evidence_ids=[11, 12])
    ledger.claim(cells[1].cell_id)
    ledger.mark_abandoned(cells[1].cell_id, "该族在本资产上无判据")
    ledger.claim(cells[2].cell_id)
    ledger.mark_blocked(cells[2].cell_id, "限流")

    payload = ledger.to_dict()
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    restored = MatrixLedger.from_json(text)

    assert restored.to_dict() == payload, "往返后账本必须逐字段一致"
    assert restored.spent == pytest.approx(ledger.spent)
    assert restored.budget_total == pytest.approx(ledger.budget_total)
    for original in ledger.cells():
        clone = restored.get(original.cell_id)
        assert clone is not None
        assert clone.state is original.state
        assert clone.attempts == original.attempts
        assert clone.reason == original.reason
        assert clone.evidence_ids == original.evidence_ids
        assert clone.budget_cost == pytest.approx(original.budget_cost)

    queued_before = [c.cell_id for c in restored.cells() if c.state is CellState.QUEUED]
    assert queued_before, "要留一条 queued 才测得出前沿"
    nxt = restored.next_cell()
    assert nxt is not None and nxt.cell_id == queued_before[0]
    assert restored.spent > ledger.spent


# ---------------------------------------------------------------- 7 并发
def test_concurrent_claim_has_single_winner():
    ledger = MatrixLedger(budget=100)
    (cell,) = ledger.add_cells([MatrixCell(cell_id=1, asset_ref="endpoint:GET /x",
                                           test_kind="injection")])
    results: list[bool] = []
    barrier = threading.Barrier(2)

    def worker() -> None:
        barrier.wait()
        results.append(ledger.claim(cell.cell_id))

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)

    assert len(results) == 2
    assert results.count(True) == 1, f"同一 cell 被抢成功多次：{results}"
    assert results.count(False) == 1
    target = ledger.get(cell.cell_id)
    assert target.attempts == 1, "CAS 失败方不许把 attempts 加一"
    assert ledger.spent == pytest.approx(cell.budget_cost)


def test_concurrent_next_cell_returns_each_once():
    ledger = MatrixLedger(budget=100)
    ledger.add_cells([MatrixCell(cell_id=1, asset_ref="endpoint:GET /x",
                                 test_kind="injection")])
    got: list[MatrixCell | None] = []
    barrier = threading.Barrier(3)

    def worker() -> None:
        barrier.wait()
        got.append(ledger.next_cell())

    threads = [threading.Thread(target=worker) for _ in range(3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)

    winners = [cell for cell in got if cell is not None]
    assert len(winners) == 1, f"前沿被同一格出队多次：{got}"
    assert len(got) == 3
    assert ledger.spent == pytest.approx(1.0)


# ---------------------------------------------------------------- 8 桥接
def test_bridge_feeds_asset_graph_and_writes_back():
    graph = AssetGraph()
    service_id = graph.upsert_http_service(
        "http://shop.test:8080/login?next=/home",
        auth=[{"type": "cookie", "username": "alice", "token": "sid=1"}],
        technologies=["nginx"])
    endpoint_id = graph.upsert_endpoint(
        "http://shop.test:8080/api/orders", "GET",
        params=[{"location": "query", "name": "id", "sink": "sqli"}])

    bridge = MatrixBridge(graph, intent_budget=1000)
    assert len(bridge.ledger) > 0, "建桥就该把现有资产喂进账本"
    assert bridge.budget == pytest.approx(200.0), "预算 = intent 预算的 20%"
    assert bridge.ledger.budget_total == pytest.approx(matrix_budget(1000))
    assert bridge.sync() == [], "同一批资产重复 sync 不该再长 cell（幂等）"

    known_refs = {asset.ref() for asset in graph.iter_assets()}
    for cell in bridge.ledger.cells():
        assert cell.asset_ref in known_refs, "凭空出现的 cell = 盲扫"

    # 新发现的资产 → 增量 sync → 新 cell 并且写回该资产
    late_id = graph.upsert_endpoint(
        "http://shop.test:8080/api/refund", "POST",
        params=[{"location": "body", "name": "amount", "sink": "sqli"}])
    fresh = bridge.sync()
    assert fresh, "新资产必须能增量长出 cell"
    late_asset = graph.get(late_id)
    assert late_asset.matrix_cell_ids, "新 cell 的 id 必须写回资产"

    endpoint_asset = graph.get(endpoint_id)
    service_asset = graph.get(service_id)
    assert endpoint_asset.matrix_cell_ids, "cell_id 必须写回资产"
    assert service_asset.matrix_cell_ids
    endpoint_kinds = {bridge.ledger.get(cid).test_kind
                      for cid in endpoint_asset.matrix_cell_ids}
    assert "injection" in endpoint_kinds
    assert bridge.cells_for(endpoint_asset) == endpoint_asset.matrix_cell_ids

    # 资产图往返后 cell 归属仍在（跨进程靠这个）
    clone = AssetGraph.from_dict(graph.to_dict())
    assert clone.get(endpoint_id).matrix_cell_ids == endpoint_asset.matrix_cell_ids

    # 桥接出队 → 落结论：账本状态真的动
    cell = bridge.next_cell()
    assert cell is not None and cell.attempts == 1
    bridge.ledger.mark_done(cell.cell_id)
    assert bridge.state_counts()["done"] == 1

    # 便捷函数：资产图 → 账本，预算同样是 20% 或兜底
    ledger = assets_to_ledger(graph, intent_budget=1000)
    assert ledger.budget_total == pytest.approx(200.0)
    assert len(ledger) > 0
    fallback_ledger = assets_to_ledger(graph)
    assert fallback_ledger.budget_total == FALLBACK_MATRIX_BUDGET


def test_cell_rejects_non_positive_cost():
    with pytest.raises(MatrixError):
        MatrixCell(cell_id=1, asset_ref="endpoint:GET /x", test_kind="injection",
                   budget_cost=0)
    with pytest.raises(MatrixError):
        MatrixCell(cell_id=1, asset_ref="endpoint:GET /x", test_kind="不存在的族")
