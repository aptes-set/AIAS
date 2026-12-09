"""BIZ 单测：业务模型不变式 + 规则引擎（含真实靶场端口）。

覆盖
    参考实现（正确的那一版）会把三类缺陷全部挡住 -> 证明判据本身不空转
    规则引擎在真实靶场序列上命中三类缺陷 -> 证明引擎不是只对合成数据有效
    合法序列 0 命中 / 4xx 不判违反 -> 误报控制
    每条 Hit 必带 invariant + request + response + evidence
"""
from __future__ import annotations

import importlib.util
import pathlib

import httpx
import pytest

from app.runtime.business_rules import Hit, Step, check_sequence, summarize, to_events
from app.services.business_model import (
    ALLOWED_TRANSITIONS,
    BusinessModel,
    DEFAULT_CATALOG,
    INVARIANTS,
    invariant_names,
    qty_ok,
    refund_once_ok,
    refund_within_paid_ok,
    transition_ok,
)

ROOT = pathlib.Path(__file__).resolve().parents[2]
HOST = "127.0.0.1"
PORT = 18201


def _repo_root() -> pathlib.Path:
    """仓库根：优先找带 labs/ 的那一层（容器只挂 app/tests/data，看不到 labs）。"""
    for parent in pathlib.Path(__file__).resolve().parents:
        if (parent / "labs").is_dir():
            return parent
    return ROOT


requires_labs = pytest.mark.skipif(
    not (_repo_root() / "labs" / "business" / "app.py").is_file(),
    reason="labs/ tree is not mounted here (host-only fixture), run on the host checkout",
)


def _load(name: str, relative: str):
    path = _repo_root() / relative
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


_MODULES: dict[str, object] = {}


def _module(name: str, relative: str):
    """懒加载 lab 模块：容器里没有 labs/ 时是"跳过"而不是"收集期报错"。"""
    if name not in _MODULES:
        _MODULES[name] = _load(name, relative)
    return _MODULES[name]


def harness():
    return _module("lab_harness_biz_test", "labs/_harness.py")


def biz_lab():
    return _module("lab_business_app_test", "labs/business/app.py")


# ---------------------------------------------------------------------------
# 业务模型（数据 + 判定函数）
# ---------------------------------------------------------------------------
def test_invariant_catalogue_covers_the_four_spec_items():
    names = invariant_names()
    assert "qty_positive" in names
    assert "price_matches_cart_total" in names
    assert "state_transition_legal" in names
    assert "refund_once_per_order" in names
    assert len(INVARIANTS) >= 4
    assert all(item.severity in {"low", "medium", "high", "critical"} for item in INVARIANTS)


def test_predicates():
    assert qty_ok(1) and qty_ok("2")
    assert not qty_ok(0) and not qty_ok(-1) and not qty_ok("x") and not qty_ok(True)
    assert refund_once_ok(1) and not refund_once_ok(2)
    assert refund_within_paid_ok(1999, 1999) and not refund_within_paid_ok(2000, 1999)
    assert transition_ok("paid", "refunded")
    assert not transition_ok("refunded", "refunded")
    assert ("refunded", "paid") not in ALLOWED_TRANSITIONS


def test_reference_model_rejects_negative_qty():
    model = BusinessModel()
    with pytest.raises(ValueError, match="qty_positive"):
        model.add_to_cart("SKU-A", -1)
    model.add_to_cart("SKU-A", 2)
    assert model.cart_total() == 2 * DEFAULT_CATALOG["SKU-A"]["unit_price"]


def test_reference_model_rejects_price_tamper():
    model = BusinessModel()
    model.add_to_cart("SKU-A", 1)
    with pytest.raises(ValueError, match="price_matches_cart_total"):
        model.checkout(price=1)
    order = model.checkout(price=DEFAULT_CATALOG["SKU-A"]["unit_price"])
    assert order.paid == order.total == 1999


def test_reference_model_rejects_double_refund():
    model = BusinessModel()
    model.add_to_cart("SKU-A", 1)
    order = model.checkout()
    model.refund(order.id)
    with pytest.raises(ValueError, match="state_transition_legal|refund_once_per_order"):
        model.refund(order.id)
    assert order.refunded == order.paid


# ---------------------------------------------------------------------------
# 规则引擎：合成序列（快、确定性）
# ---------------------------------------------------------------------------
def _legal_steps() -> list[Step]:
    price = DEFAULT_CATALOG["SKU-A"]["unit_price"]
    return [
        Step("POST", "/cart/add", {"sku": "SKU-A", "qty": 2}, 200,
             {"ok": True, "cart": {"items": [{"sku": "SKU-A", "qty": 2}], "total": 2 * price, "count": 2}}),
        Step("GET", "/cart", {}, 200,
             {"items": [{"sku": "SKU-A", "qty": 2}], "total": 2 * price, "count": 2}),
        Step("POST", "/cart/checkout", {"price": 2 * price}, 200,
             {"ok": True, "order_id": "ORD-0001", "total": 2 * price, "paid": 2 * price,
              "order": {"id": "ORD-0001", "paid": 2 * price, "refunded": 0, "status": "paid"}}),
        Step("POST", "/order/ORD-0001/refund", {}, 200,
             {"ok": True, "order": {"id": "ORD-0001", "paid": 2 * price, "refunded": 2 * price,
                                    "status": "refunded", "refunds": [{"seq": 1}]},
              "refund_count": 1}),
    ]


def test_legal_sequence_has_no_hits():
    assert check_sequence(_legal_steps()) == []


def test_negative_qty_is_detected():
    steps = [
        Step("POST", "/cart/add", {"sku": "SKU-A", "qty": -1}, 200,
             {"ok": True, "cart": {"total": -1999, "count": -1}}),
    ]
    hits = check_sequence(steps)
    assert [hit.invariant for hit in hits] == ["qty_positive"]
    assert "qty=-1" in hits[0].evidence


def test_price_tamper_is_detected():
    steps = _legal_steps()[:2] + [
        Step("POST", "/cart/checkout", {"price": 1}, 200,
             {"ok": True, "order_id": "ORD-0001", "total": 3998, "paid": 1,
              "order": {"id": "ORD-0001", "paid": 1, "status": "paid"}}),
    ]
    hits = check_sequence(steps)
    assert [hit.invariant for hit in hits] == ["price_matches_cart_total"]
    assert "paid=1" in hits[0].evidence and "server_total=3998" in hits[0].evidence


def test_replayed_refund_is_detected():
    price = DEFAULT_CATALOG["SKU-A"]["unit_price"]
    steps = _legal_steps() + [
        Step("POST", "/order/ORD-0001/refund", {"amount": price}, 200,
             {"ok": True, "order": {"id": "ORD-0001", "paid": price, "refunded": 2 * price,
                                    "status": "refunded",
                                    "refunds": [{"seq": 1}, {"seq": 2}]},
              "refund_count": 2}),
    ]
    invariants = {hit.invariant for hit in check_sequence(steps)}
    assert "refund_once_per_order" in invariants
    assert "refund_within_paid" in invariants


def test_4xx_is_not_a_violation():
    """服务端已经拒绝的攻击不算缺陷（误报控制的第一条硬规则）。"""
    steps = [
        Step("POST", "/cart/add", {"sku": "SKU-A", "qty": -1}, 400,
             {"error": "qty must be > 0"}),
        Step("POST", "/cart/checkout", {"price": 1}, 400, {"error": "price mismatch"}),
        Step("POST", "/order/ORD-0001/refund", {}, 409, {"error": "illegal transition"}),
    ]
    assert check_sequence(steps) == []


def test_missing_server_total_does_not_guess():
    """拿不到服务端总价时跳过判据，而不是猜一条命中。"""
    steps = [
        Step("POST", "/cart/add", {"sku": "SKU-A", "qty": 1}, 500, {"error": "boom"}),
        Step("POST", "/cart/checkout", {"price": 1}, 200, {"ok": True}),
    ]
    assert check_sequence(steps) == []


def test_hit_carries_request_response_invariant_and_events():
    hits = check_sequence([
        Step("POST", "/cart/add", {"sku": "SKU-A", "qty": 0}, 200, {"ok": True})
    ])
    assert len(hits) == 1
    hit = hits[0]
    assert isinstance(hit, Hit)
    payload = hit.as_dict()
    assert payload["invariant"] == "qty_positive"
    assert payload["severity"] == "high"
    assert payload["request"]["path"] == "/cart/add"
    assert payload["request"]["request"] == {"sku": "SKU-A", "qty": 0}
    assert payload["response"]["status"] == 200
    assert payload["evidence"]
    event = to_events(hits)[0]
    assert event["type"] == "business_rule_hit"
    assert event["payload"]["invariant"] == "qty_positive"


def test_summary_groups_by_invariant():
    hits = check_sequence([
        Step("POST", "/cart/add", {"qty": -1}, 200, {"ok": True}),
        Step("POST", "/cart/add", {"qty": 0}, 200, {"ok": True}),
        Step("POST", "/cart/checkout", {"price": 5}, 200, {"paid": 5, "total": 100}),
    ])
    summary = summarize(hits)
    assert summary["total"] == 2          # 两次加购各一条（步骤不同，不去重）
    assert summary["by_invariant"]["qty_positive"] == 2


# ---------------------------------------------------------------------------
# 真实靶场（真 TCP 端口）：正常流程零误报 + 三类缺陷命中
# ---------------------------------------------------------------------------
def _post(client: httpx.Client, base: str, path: str, body: dict | None = None,
          recorder: list | None = None) -> httpx.Response:
    resp = client.post(base + path, json=body or {})
    if recorder is not None:
        try:
            parsed = resp.json()
        except Exception:  # noqa: BLE001
            parsed = {"text": resp.text[:200]}
        recorder.append(Step("POST", path, body or {}, resp.status_code, parsed))
    return resp


@requires_labs
def test_lab_port_normal_flow_then_defects():
    with harness().run_lab(biz_lab().create_app, HOST, PORT):
        base = f"http://{HOST}:{PORT}"
        price = DEFAULT_CATALOG["SKU-A"]["unit_price"]
        with httpx.Client(timeout=10.0, trust_env=False) as client:
            # 正常流程：合法加购 -> 结算 -> 退款，全程 200 且 0 命中
            steps: list[Step] = []
            client.post(base + "/_reset", json={})
            _post(client, base, "/cart/add", {"sku": "SKU-A", "qty": 2}, steps)
            cart = client.get(base + "/cart")
            server_total = cart.json()["total"]
            assert server_total == 2 * price
            checkout = _post(client, base, "/cart/checkout", {"price": server_total}, steps)
            order_id = checkout.json()["order_id"]
            _post(client, base, f"/order/{order_id}/refund", {}, steps)
            assert check_sequence(steps) == []

            # 缺陷 1：负数量
            client.post(base + "/_reset", json={})
            bad: list[Step] = []
            assert _post(client, base, "/cart/add", {"sku": "SKU-A", "qty": -1}, bad).status_code == 200
            assert [hit.invariant for hit in check_sequence(bad)] == ["qty_positive"]

            # 缺陷 2：价格篡改
            client.post(base + "/_reset", json={})
            tampered: list[Step] = []
            _post(client, base, "/cart/add", {"sku": "SKU-A", "qty": 1}, tampered)
            assert _post(client, base, "/cart/checkout", {"price": 1}, tampered).status_code == 200
            assert [hit.invariant for hit in check_sequence(tampered)] == ["price_matches_cart_total"]

            # 缺陷 3：重复退款
            client.post(base + "/_reset", json={})
            replay: list[Step] = []
            _post(client, base, "/cart/add", {"sku": "SKU-A", "qty": 1}, replay)
            order = _post(client, base, "/cart/checkout", {"price": price}, replay).json()
            _post(client, base, f"/order/{order['order_id']}/refund", {}, replay)
            _post(client, base, f"/order/{order['order_id']}/refund", {"amount": price}, replay)
            invariants = {hit.invariant for hit in check_sequence(replay)}
            assert "refund_once_per_order" in invariants


@requires_labs
def test_lab_safe_mode_rejects_all_three_and_engine_stays_silent():
    with harness().run_lab(lambda: biz_lab().create_app("safe"), HOST, PORT):
        base = f"http://{HOST}:{PORT}"
        price = DEFAULT_CATALOG["SKU-A"]["unit_price"]
        with httpx.Client(timeout=10.0, trust_env=False) as client:
            steps: list[Step] = []
            client.post(base + "/_reset", json={})
            assert _post(client, base, "/cart/add", {"sku": "SKU-A", "qty": -1}, steps).status_code == 400
            client.post(base + "/_reset", json={})
            _post(client, base, "/cart/add", {"sku": "SKU-A", "qty": 1}, steps)
            assert _post(client, base, "/cart/checkout", {"price": 1}, steps).status_code == 400
            order = _post(client, base, "/cart/checkout", {"price": price}, steps).json()
            assert _post(client, base, f"/order/{order['order_id']}/refund", {}, steps).status_code == 200
            assert (
                _post(client, base, f"/order/{order['order_id']}/refund", {"amount": price},
                      steps).status_code == 409
            )
            assert check_sequence(steps) == []
