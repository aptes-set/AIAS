"""业务规则引擎（BIZ）：在**观察到的请求/响应序列**上检查不变式违反。

与 app/services/business_model.py 的分工：
    business_model  定义"什么算合法"（不变式 + 参考实现 + 预期总价）
    business_rules  只做"看序列 + 判违反 + 出证据"，纯函数、无 I/O、无状态

输入 Step 列表（任何来源：靶场 verify 脚本、真任务里的 HTTP 记录、单测构造），
输出 Hit 列表。每条 Hit 必带：
    invariant（违反的是哪条）+ request（完整请求）+ response（状态码 + 响应体）
    + evidence（一行可读证据：方法 路径 关键字段 -> 状态码）

误报控制的三条硬规则
    ① 只有 2xx 才判违反：4xx/5xx 说明服务端已经挡住，不是缺陷；
    ② 信息不足不猜：拿不到服务端总价/分片价格时跳过该判据（返回 0 条而不是猜一条）；
    ③ 正常序列不产生 Hit：合法下单/合法退款在同一套规则下必须 0 命中（见 verify_biz）。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable
from urllib.parse import urlsplit

from app.services.business_model import (
    DEFAULT_CATALOG,
    INVARIANT_BY_NAME,
    as_int,
    price_matches,
    price_ok,
    qty_ok,
    refund_once_ok,
    refund_within_paid_ok,
    transition_ok,
)

MAX_BODY_CHARS = 600


def _clip(value: Any, limit: int = MAX_BODY_CHARS) -> Any:
    """证据里保留可读的响应体片段，避免把整页 HTML 塞进事件。"""
    if isinstance(value, str):
        return value if len(value) <= limit else value[:limit] + "...(truncated)"
    if isinstance(value, dict):
        return {key: _clip(val, limit) for key, val in value.items()}
    if isinstance(value, list):
        return [_clip(item, limit) for item in value[:20]]
    return value


@dataclass
class Step:
    """一次观察：请求 + 响应。构造时不做校验，方便直接从日志/靶场回放。"""

    method: str
    path: str
    request: dict = field(default_factory=dict)
    status: int = 200
    response: dict = field(default_factory=dict)
    label: str = ""

    def as_dict(self) -> dict:
        return {
            "method": self.method.upper(),
            "path": self.path,
            "request": _clip(self.request),
            "status": self.status,
            "response": _clip(self.response),
            "label": self.label,
        }


@dataclass
class Hit:
    invariant: str
    severity: str
    title: str
    detail: str
    step_index: int
    request: dict
    response: dict
    evidence: str

    def as_dict(self) -> dict:
        return {
            "invariant": self.invariant,
            "severity": self.severity,
            "title": self.title,
            "detail": self.detail,
            "step_index": self.step_index,
            "request": _clip(self.request),
            "response": _clip(self.response),
            "evidence": self.evidence,
        }


# ---------------------------------------------------------------------------
# 路径/字段提取
# ---------------------------------------------------------------------------
def _clean_path(path: str) -> str:
    raw = urlsplit(str(path or "")).path or "/"
    return raw.rstrip("/").lower() or "/"


def _is_add(path: str) -> bool:
    return path.endswith("/cart/add") or ("cart" in path and path.endswith("/add"))


def _is_checkout(path: str) -> bool:
    return "checkout" in path


def _is_refund(path: str) -> bool:
    return "refund" in path


def _cart_total(response: dict) -> int | None:
    """从响应里读服务端算出来的购物车总价（多个常见形状）。"""
    if not isinstance(response, dict):
        return None
    cart = response.get("cart")
    if isinstance(cart, dict):
        total = cart.get("total", cart.get("amount"))
        value = as_int(total)
        if value is not None:
            return value
    if isinstance(response.get("items"), list):
        value = as_int(response.get("total"))
        if value is not None:
            return value
    return None


def _cart_count(response: dict) -> int | None:
    if not isinstance(response, dict):
        return None
    cart = response.get("cart")
    if isinstance(cart, dict):
        value = as_int(cart.get("count"))
        if value is not None:
            return value
        items = cart.get("items")
        if isinstance(items, list):
            return sum(as_int(item.get("qty")) or 0 for item in items)
    if isinstance(response.get("items"), list):
        return sum(as_int(item.get("qty")) or 0 for item in response["items"])
    return None


def _order_blob(response: dict) -> dict:
    if not isinstance(response, dict):
        return {}
    order = response.get("order")
    return order if isinstance(order, dict) else response


def _order_paid(response: dict) -> int | None:
    blob = _order_blob(response)
    return as_int(blob.get("paid", blob.get("amount")))


def _order_refunded(response: dict) -> int | None:
    blob = _order_blob(response)
    return as_int(blob.get("refunded", blob.get("refunded_amount")))


def _order_status(response: dict) -> str | None:
    blob = _order_blob(response)
    status = blob.get("status")
    return str(status) if isinstance(status, str) else None


def _refund_count(response: dict) -> int | None:
    if not isinstance(response, dict):
        return None
    value = as_int(response.get("refund_count"))
    if value is not None:
        return value
    blob = _order_blob(response)
    refunds = blob.get("refunds")
    if isinstance(refunds, list):
        return len(refunds)
    return None


def _request_amount(request: dict) -> Any:
    for key in ("amount", "refund_amount", "value"):
        if key in request:
            return request[key]
    return None


# ---------------------------------------------------------------------------
# 引擎
# ---------------------------------------------------------------------------
class _Context:
    """序列内状态：最近一次观察到的购物车总价/件数 + 每个订单的已知账目。"""

    def __init__(self, catalog: dict[str, dict] | None = None) -> None:
        self.catalog = catalog or DEFAULT_CATALOG
        self.cart_total: int | None = None
        self.cart_count: int | None = None
        self.orders: dict[str, dict] = {}

    def observe_cart(self, response: dict) -> None:
        total = _cart_total(response)
        if total is not None:
            self.cart_total = total
        count = _cart_count(response)
        if count is not None:
            self.cart_count = count

    def order_key(self, path: str, response: dict) -> str:
        if isinstance(response, dict):
            blob = _order_blob(response)
            for candidate in (response.get("order_id"), blob.get("id")):
                if candidate:
                    return str(candidate)
        parts = [part for part in _clean_path(path).split("/") if part]
        for part in reversed(parts):
            if part.isdigit() or part.upper().startswith("ORD"):
                return part.upper()
        return path


def _make_hit(
    invariant: str, step: Step, index: int, evidence: str
) -> Hit:
    meta = INVARIANT_BY_NAME.get(invariant)
    return Hit(
        invariant=invariant,
        severity=meta.severity if meta else "unknown",
        title=meta.title if meta else invariant,
        detail=meta.detail if meta else "",
        step_index=index,
        request=step.as_dict(),
        response={"status": step.status, "body": _clip(step.response)},
        evidence=evidence,
    )


def check_sequence(
    steps: Iterable[Step], catalog: dict[str, dict] | None = None
) -> list[Hit]:
    """检查一条业务序列，返回违反的不变式（按步骤顺序）。"""
    ctx = _Context(catalog)
    hits: list[Hit] = []
    seen: set[tuple[str, int]] = set()

    def add(invariant: str, step: Step, index: int, evidence: str) -> None:
        key = (invariant, index)
        if key in seen:
            return
        seen.add(key)
        hits.append(_make_hit(invariant, step, index, evidence))

    for index, step in enumerate(steps):
        if step is None:
            continue
        ok = 200 <= int(step.status or 0) < 300
        path = _clean_path(step.path)
        request = step.request if isinstance(step.request, dict) else {}
        response = step.response if isinstance(step.response, dict) else {}

        # ---- 1. 加购：数量必须为正 -------------------------------------
        if _is_add(path):
            qty = request.get("qty", request.get("quantity"))
            if ok and not qty_ok(qty):
                add(
                    "qty_positive",
                    step,
                    index,
                    f"{step.method.upper()} {step.path} qty={qty!r} -> {step.status}",
                )
            ctx.observe_cart(response)
            continue

        # ---- 2. 结算：价格必须等于服务端总价 ---------------------------
        if _is_checkout(path):
            price = None
            for key in ("price", "amount", "total", "pay_amount"):
                if key in request:
                    price = request[key]
                    break
            expected = ctx.cart_total
            paid = _order_paid(response)
            if ok:
                if price is not None and not price_ok(price):
                    add(
                        "price_non_negative",
                        step,
                        index,
                        f"{step.method.upper()} {step.path} price={price!r} -> {step.status}",
                    )
                if expected is not None and paid is not None:
                    if not price_matches(paid, expected):
                        add(
                            "price_matches_cart_total",
                            step,
                            index,
                            (
                                f"{step.method.upper()} {step.path} paid={paid} "
                                f"server_total={expected} -> {step.status}"
                            ),
                        )
                    elif price is not None and not price_matches(price, expected):
                        add(
                            "price_matches_cart_total",
                            step,
                            index,
                            (
                                f"{step.method.upper()} {step.path} requested={price} "
                                f"server_total={expected} -> {step.status}"
                            ),
                        )
                if ctx.cart_count is not None and ctx.cart_count <= 0:
                    add(
                        "state_transition_legal",
                        step,
                        index,
                        (
                            f"{step.method.upper()} {step.path} with empty cart "
                            f"(count={ctx.cart_count}) -> {step.status}"
                        ),
                    )
            key = ctx.order_key(step.path, response)
            ctx.orders[key] = {
                "paid": paid if paid is not None else expected,
                "refunded": _order_refunded(response) or 0,
                "status": _order_status(response) or "paid",
                "refunds": 0,
            }
            if ok:
                # 结算成功后服务端购物车已清空，后续再结算算是"空车下单"
                ctx.cart_total = 0
                ctx.cart_count = 0
            continue

        # ---- 3. 退款：幂等 + 不超过实付 -------------------------------
        if _is_refund(path):
            key = ctx.order_key(step.path, response)
            known = ctx.orders.get(key, {})
            count = _refund_count(response)
            if count is None:
                count = int(known.get("refunds") or 0) + (1 if ok else 0)
            refunded = _order_refunded(response)
            paid = _order_paid(response)
            if paid is None:
                paid = known.get("paid")
            if ok:
                if not refund_once_ok(count):
                    add(
                        "refund_once_per_order",
                        step,
                        index,
                        (
                            f"{step.method.upper()} {step.path} refund_count={count} "
                            f"order={key} -> {step.status}"
                        ),
                    )
                if refunded is not None and paid is not None:
                    if not refund_within_paid_ok(refunded, paid):
                        add(
                            "refund_within_paid",
                            step,
                            index,
                            (
                                f"{step.method.upper()} {step.path} refunded={refunded} "
                                f"paid={paid} order={key} -> {step.status}"
                            ),
                        )
                previous = str(known.get("status") or "")
                current = _order_status(response)
                if previous and current and previous != current:
                    if not transition_ok(previous, current):
                        add(
                            "state_transition_legal",
                            step,
                            index,
                            (
                                f"{step.method.upper()} {step.path} {previous}->{current} "
                                f"order={key} -> {step.status}"
                            ),
                        )
            ctx.orders[key] = {
                "paid": paid,
                "refunded": refunded if refunded is not None else known.get("refunded"),
                "status": _order_status(response) or known.get("status"),
                "refunds": count,
            }
            continue

        # ---- 其它步骤：只更新观察到的状态 -----------------------------
        ctx.observe_cart(response)

    return hits


def summarize(hits: Iterable[Hit]) -> dict:
    """给验收/事件用的汇总：总数 + 按不变式分组 + 命中的不变式名。"""
    rows = list(hits)
    by_invariant: dict[str, int] = {}
    for hit in rows:
        by_invariant[hit.invariant] = by_invariant.get(hit.invariant, 0) + 1
    return {
        "total": len(rows),
        "by_invariant": by_invariant,
        "invariants": sorted(by_invariant),
        "severities": sorted({hit.severity for hit in rows}),
    }


def to_events(hits: Iterable[Hit]) -> list[dict]:
    """转成 task_event 形状（type=business_rule_hit），便于落事件流。"""
    return [
        {"type": "business_rule_hit", "payload": hit.as_dict()} for hit in hits
    ]
