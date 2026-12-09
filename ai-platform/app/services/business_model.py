"""业务模型与不变式（BIZ）。

这不是一个新工具，是**数据 + 判定函数**：靶场、规则引擎（runtime/business_rules.py）、
验收脚本共用同一套"什么叫合法业务"。规则引擎只负责"看请求/响应序列"，判定标准全部
落在这里，避免三处各写一份阈值。

结构
    Catalog              商品目录：sku -> 单价（整数最小货币单位，杜绝浮点误差）
    Cart                 购物车：sku -> 数量
    OrderRecord          订单：total（服务端算）/paid（实付）/refunded（已退）/status
    Invariant            不变式：name + severity + 中文说明 + 判定函数名
    ALLOWED_TRANSITIONS  订单状态机合法转移
    BusinessModel        参考实现（正确的那一版），用来给"预期值"和"合法/非法"下定义

判定函数（纯函数，无 I/O，无副作用）
    expected_total(catalog, items)      服务端总价
    qty_ok(qty)                         数量必须是正整数
    price_ok(price)                     金额必须非负
    price_matches(price, total)         实付必须等于服务端总价
    transition_ok(src, dst)             状态转移是否在允许集合内
    refund_once_ok(refund_count)        退款幂等（同一订单最多 1 次）
    refund_within_paid_ok(...)          累计退款不得超过实付

为什么金额用整数分：验收里判的是"paid == total"，浮点会让 1999 vs 1999.0000000001
这种比较变得不可靠；整数在 JSON 里也没有序列化歧义。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable

# ---------------------------------------------------------------------------
# 商品目录（靶场 labs/business/app.py 必须与此一致；verify_biz.py 会对比）
# ---------------------------------------------------------------------------
DEFAULT_CATALOG: dict[str, dict] = {
    "SKU-A": {"name": "Widget A", "unit_price": 1999},
    "SKU-B": {"name": "Gadget B", "unit_price": 2500},
}

ORDER_STATES: tuple[str, ...] = ("cart", "paid", "refunded", "cancelled")
ALLOWED_TRANSITIONS: frozenset[tuple[str, str]] = frozenset(
    {
        ("cart", "paid"),
        ("cart", "cancelled"),
        ("paid", "refunded"),
        ("paid", "cancelled"),
    }
)


@dataclass(frozen=True)
class Invariant:
    """一条业务不变式：名字（判据标识）+ 严重度 + 中文说明。"""

    name: str
    severity: str
    title: str
    detail: str

    def as_dict(self) -> dict:
        return {
            "name": self.name,
            "severity": self.severity,
            "title": self.title,
            "detail": self.detail,
        }


INVARIANTS: tuple[Invariant, ...] = (
    Invariant(
        "qty_positive",
        "high",
        "数量必须为正整数",
        "加购/下单数量 qty<=0 会让总价反向减少，等价于免费或反向入账",
    ),
    Invariant(
        "price_non_negative",
        "high",
        "金额必须非负",
        "价格/金额为负会让应付变应收，常见于负数折扣、负数运费",
    ),
    Invariant(
        "price_matches_cart_total",
        "critical",
        "实付金额必须等于服务端总价",
        "结算接口若信任客户端 price，改包即可一分钱下单（价格篡改）",
    ),
    Invariant(
        "state_transition_legal",
        "medium",
        "订单状态只能按状态机合法转移",
        "跳过/回退状态（如空车结算、已退款再退）说明服务端只信请求不信状态",
    ),
    Invariant(
        "refund_once_per_order",
        "critical",
        "退款必须幂等：同一订单最多退一次",
        "同一订单重复退款会重复出账（幂等缺失/重放）",
    ),
    Invariant(
        "refund_within_paid",
        "high",
        "累计退款不得超过实付金额",
        "退款金额/次数不受实付约束时，退货即可套现",
    ),
)

INVARIANT_BY_NAME: dict[str, Invariant] = {item.name: item for item in INVARIANTS}


# ---------------------------------------------------------------------------
# 纯判定函数
# ---------------------------------------------------------------------------
def as_int(value: Any) -> int | None:
    """尽量把 JSON 里的数字/数字字符串读成 int（bool 不算数字）。"""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if float(value).is_integer() else None
    if isinstance(value, str):
        text = value.strip()
        if text and text.lstrip("-").isdigit():
            return int(text)
    return None


def qty_ok(qty: Any) -> bool:
    number = as_int(qty)
    return number is not None and number > 0


def price_ok(price: Any) -> bool:
    number = as_int(price)
    return number is not None and number >= 0


def price_matches(price: Any, total: Any) -> bool:
    paid = as_int(price)
    expected = as_int(total)
    if paid is None or expected is None:
        return True  # 信息不足时不下结论，避免误报
    return paid == expected


def transition_ok(src: str, dst: str) -> bool:
    return (str(src), str(dst)) in ALLOWED_TRANSITIONS


def refund_once_ok(refund_count: Any) -> bool:
    count = as_int(refund_count)
    if count is None:
        return True
    return count <= 1


def refund_within_paid_ok(refunded: Any, paid: Any) -> bool:
    already = as_int(refunded)
    amount = as_int(paid)
    if already is None or amount is None:
        return True
    return already <= amount


def expected_total(catalog: dict[str, dict], items: Iterable[dict]) -> int | None:
    """按目录重算总价。目录缺项时返回 None（引擎据此跳过判据，不猜）。"""
    total = 0
    for item in items or []:
        sku = str(item.get("sku") or "")
        entry = catalog.get(sku)
        if entry is None:
            return None
        qty = as_int(item.get("qty"))
        if qty is None:
            return None
        price = as_int(item.get("unit_price", entry.get("unit_price")))
        if price is None:
            return None
        total += qty * price
    return total


# ---------------------------------------------------------------------------
# 参考实现：正确的那一版业务模型
#
# 规则引擎不需要它（引擎判的是"观察到的序列"），它的用途是：
#   ① 单测里证明"正确实现会把三类缺陷全部挡住"；
#   ② 靶场 safe 模式与它行为一致（负对照：同一攻击序列 hits=0）。
# ---------------------------------------------------------------------------
@dataclass
class Cart:
    items: dict[str, int] = field(default_factory=dict)

    def add(self, sku: str, qty: int) -> None:
        self.items[sku] = self.items.get(sku, 0) + qty

    def clear(self) -> None:
        self.items = {}

    def to_list(self) -> list[dict]:
        return [
            {"sku": sku, "qty": qty, "unit_price": DEFAULT_CATALOG[sku]["unit_price"]}
            for sku, qty in self.items.items()
        ]

    def total(self) -> int:
        return sum(
            qty * DEFAULT_CATALOG[sku]["unit_price"] for sku, qty in self.items.items()
        )


@dataclass
class OrderRecord:
    id: str
    items: list[dict]
    total: int
    paid: int
    refunded: int = 0
    refunds: list[dict] = field(default_factory=list)
    status: str = "paid"

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "items": self.items,
            "total": self.total,
            "paid": self.paid,
            "refunded": self.refunded,
            "refunds": list(self.refunds),
            "status": self.status,
        }


class BusinessModel:
    """参考实现：每一步都先验不变式，违反即抛 ValueError（对应 HTTP 400/409）。"""

    def __init__(self, catalog: dict[str, dict] | None = None) -> None:
        self.catalog = catalog or DEFAULT_CATALOG
        self.cart = Cart()
        self.orders: dict[str, OrderRecord] = {}
        self._seq = 0

    # -- cart ---------------------------------------------------------------
    def add_to_cart(self, sku: str, qty: Any) -> Cart:
        if sku not in self.catalog:
            raise ValueError(f"unknown sku: {sku}")
        if not qty_ok(qty):
            raise ValueError(f"qty_positive violated: qty={qty!r}")
        self.cart.add(sku, as_int(qty) or 0)
        return self.cart

    def cart_total(self) -> int:
        total = expected_total(self.catalog, self.cart.to_list())
        return total or 0

    # -- checkout -----------------------------------------------------------
    def checkout(self, price: Any = None) -> OrderRecord:
        total = self.cart_total()
        paid = total if price is None else as_int(price)
        if paid is None:
            raise ValueError("price must be an integer")
        if not price_ok(paid):
            raise ValueError(f"price_non_negative violated: price={paid}")
        if not transition_ok("cart", "paid"):
            raise ValueError("state_transition_legal violated")
        if not price_matches(paid, total):
            raise ValueError(f"price_matches_cart_total violated: paid={paid} total={total}")
        self._seq += 1
        order = OrderRecord(
            id=f"ORD-{self._seq:04d}",
            items=self.cart.to_list(),
            total=total,
            paid=paid,
            status="paid",
        )
        self.orders[order.id] = order
        self.cart.clear()
        return order

    # -- refund -------------------------------------------------------------
    def refund(self, order_id: str, amount: Any = None) -> OrderRecord:
        order = self.orders.get(order_id)
        if order is None:
            raise ValueError(f"unknown order: {order_id}")
        if not transition_ok(order.status, "refunded"):
            raise ValueError(f"state_transition_legal violated: {order.status}->refunded")
        if not refund_once_ok(len(order.refunds)):
            raise ValueError("refund_once_per_order violated")
        outstanding = order.paid - order.refunded
        value = outstanding if amount is None else as_int(amount)
        if value is None or value <= 0:
            raise ValueError(f"refund amount must be > 0, got {amount!r}")
        if not refund_within_paid_ok(order.refunded + value, order.paid):
            raise ValueError("refund_within_paid violated")
        order.refunds.append({"seq": len(order.refunds) + 1, "amount": value})
        order.refunded += value
        order.status = "refunded"
        return order

    # -- introspection ------------------------------------------------------
    def snapshot(self) -> dict:
        return {
            "cart": {"items": self.cart.to_list(), "total": self.cart_total()},
            "orders": [order.as_dict() for order in self.orders.values()],
        }


def invariant_names() -> list[str]:
    return [item.name for item in INVARIANTS]


def describe(name: str) -> dict:
    item = INVARIANT_BY_NAME.get(name)
    return item.as_dict() if item else {"name": name, "severity": "unknown"}
