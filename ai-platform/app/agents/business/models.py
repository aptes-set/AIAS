"""CP-6 业务安全模型：实体状态机 + 转移 + 业务规则。

与 `app/services/state_machine.py` 的关系：
- 那边是"从 JS/API 推断状态机"的推理层（LLM + 规则兜底）；
- 这里是"可计算、可遍历、可判定"的模型层：状态可达性、转移依赖、规则违反倒推。

模型不直接投递破坏性动作：遍历计划只生成"验证请求"，由判定器对照 before/after。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from typing import Any, Iterable, Optional
from urllib.parse import urljoin, urlsplit

# 业务实体关键词（与 js_extractor.ENTITY_KEYWORDS 对齐，避免两套词表）
ENTITY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "order": ("order", "purchase", "deal", "订单"),
    "payment": ("pay", "payment", "transaction", "charge", "支付", "付款"),
    "refund": ("refund", "return", "退款"),
    "balance": ("balance", "wallet", "deposit", "withdraw", "余额", "提现", "充值"),
    "coupon": ("coupon", "discount", "promo", "voucher", "优惠券"),
    "cart": ("cart", "basket", "购物车"),
    "inventory": ("inventory", "stock", "warehouse", "库存"),
    "user": ("user", "account", "profile", "member", "用户", "账号"),
}

_URL_RE = re.compile(r"https?://[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]+")
_PATH_RE = re.compile(r"(/(?:api|v\d)[A-Za-z0-9_\-/{}.]+)")


@dataclass
class Transition:
    action: str
    from_state: str
    to_state: str
    api: str = ""
    method: str = "POST"
    match: tuple[str, ...] = ()
    preconditions: tuple[str, ...] = ()
    effects: tuple[str, ...] = ()
    params: tuple[str, ...] = ("amount",)

    @property
    def key(self) -> str:
        return f"{self.from_state}->{self.to_state}:{self.action}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "from": self.from_state,
            "to": self.to_state,
            "api": self.api,
            "method": self.method,
            "match": list(self.match),
            "preconditions": list(self.preconditions),
            "effects": list(self.effects),
            "params": list(self.params),
            "key": self.key,
        }


@dataclass
class Rule:
    rule_id: str
    kind: str            # invariant | idempotency | state_guard | bound
    description: str
    severity: str = "high"
    check_field: str = ""  # 被检查的 JSON 字段（balance/quantity/stock/amount/role）
    expect: str = ""       # increase | decrease | non_negative | equal | bound
    params: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule_id": self.rule_id, "kind": self.kind, "description": self.description,
            "severity": self.severity, "field": self.check_field, "expect": self.expect,
            "params": dict(self.params),
        }


@dataclass
class BusinessModel:
    entity: str
    states: tuple[str, ...]
    initial: str
    terminal: tuple[str, ...]
    transitions: list[Transition] = field(default_factory=list)
    rules: list[Rule] = field(default_factory=list)
    bindings: dict[str, str] = field(default_factory=dict)
    unbound: list[str] = field(default_factory=list)

    def transition(self, key: str) -> Optional[Transition]:
        for t in self.transitions:
            if t.key == key or t.action == key:
                return t
        return None

    def from_state(self, state: str) -> list[Transition]:
        return [t for t in self.transitions if t.from_state == state]

    def to_dict(self) -> dict[str, Any]:
        return {
            "entity": self.entity,
            "states": list(self.states),
            "initial": self.initial,
            "terminal": list(self.terminal),
            "transitions": [t.to_dict() for t in self.transitions],
            "rules": [r.to_dict() for r in self.rules],
            "bindings": dict(self.bindings),
            "unbound": list(self.unbound),
        }


def _t(action: str, src: str, dst: str, match: Iterable[str], *,
       method: str = "POST", params: Iterable[str] = ("amount",),
       preconditions: Iterable[str] = (), effects: Iterable[str] = ()) -> Transition:
    return Transition(
        action=action, from_state=src, to_state=dst, match=tuple(match),
        method=method, params=tuple(params), preconditions=tuple(preconditions),
        effects=tuple(effects),
    )


def _default_models() -> dict[str, BusinessModel]:
    order = BusinessModel(
        entity="order",
        states=("created", "paid", "shipped", "completed", "cancelled", "refunded"),
        initial="created",
        terminal=("completed", "cancelled", "refunded"),
        transitions=[
            _t("pay", "created", "paid", ("pay", "checkout", "settle"),
               params=("amount",), effects=("order.paid",)),
            _t("ship", "paid", "shipped", ("ship", "deliver", "dispatch"),
               params=(), effects=("order.shipped",)),
            _t("complete", "shipped", "completed", ("complete", "confirm", "receive"),
               params=(), effects=("order.completed",)),
            _t("cancel", "created", "cancelled", ("cancel",), params=()),
            _t("refund", "paid", "refunded", ("refund", "return"),
               params=("amount",), effects=("order.refunded",)),
        ],
        rules=[
            Rule("order-amount-conservation", "invariant", "支付金额必须等于订单金额",
                 "high", check_field="amount", expect="equal"),
            Rule("order-state-monotonic", "state_guard", "订单状态只能按支付→发货→完成推进",
                 "high"),
            Rule("order-pay-idempotent", "idempotency", "同一订单重复支付只能生效一次",
                 "high"),
        ],
    )
    payment = BusinessModel(
        entity="payment",
        states=("pending", "succeeded", "failed", "refunded"),
        initial="pending",
        terminal=("succeeded", "failed", "refunded"),
        transitions=[
            _t("confirm", "pending", "succeeded",
               ("confirm", "callback", "notify", "pay"), params=("amount",),
               effects=("payment.succeeded",)),
            _t("fail", "pending", "failed", ("fail", "error"), params=()),
            _t("refund", "succeeded", "refunded", ("refund",), params=("amount",)),
        ],
        rules=[
            Rule("payment-negative-amount", "bound", "金额不得为负数或零",
                 "critical", check_field="amount", expect="non_negative"),
            Rule("payment-callback-forgery", "state_guard", "支付回调必须验签，不能伪造 succeeded",
                 "critical"),
            Rule("payment-idempotent", "idempotency", "同一支付单重复回调只入账一次", "high"),
        ],
    )
    refund = BusinessModel(
        entity="refund",
        states=("requested", "approved", "rejected", "refunded"),
        initial="requested",
        terminal=("refunded", "rejected"),
        transitions=[
            _t("approve", "requested", "approved", ("approve", "confirm"), params=("amount",)),
            _t("reject", "requested", "rejected", ("reject", "deny"), params=()),
            _t("execute", "approved", "refunded", ("execute", "done", "refund"),
               params=("amount",)),
        ],
        rules=[
            Rule("refund-le-paid", "invariant", "退款金额不得超过实付金额", "high",
                 check_field="amount", expect="bound"),
            Rule("refund-no-double", "idempotency", "同一退款单只能执行一次", "high"),
        ],
    )
    balance = BusinessModel(
        entity="balance",
        states=("init", "deposited", "withdrawn"),
        initial="init",
        terminal=("withdrawn",),
        transitions=[
            _t("deposit", "init", "deposited", ("deposit", "recharge", "topup"),
               params=("amount",), effects=("balance.deposited",)),
            _t("withdraw", "deposited", "withdrawn", ("withdraw", "cashout"),
               params=("amount",), effects=("balance.withdrawn",)),
        ],
        rules=[
            Rule("balance-non-negative", "bound", "提现后余额不得为负 / 负数提现不得反向充值",
                 "critical", check_field="balance", expect="non_negative"),
            Rule("balance-negative-amount", "bound", "金额不得为负数", "critical",
                 check_field="amount", expect="non_negative"),
        ],
    )
    coupon = BusinessModel(
        entity="coupon",
        states=("issued", "redeemed", "expired"),
        initial="issued",
        terminal=("redeemed", "expired"),
        transitions=[
            _t("redeem", "issued", "redeemed", ("redeem", "use", "apply"),
               params=("amount",), effects=("coupon.redeemed",)),
            _t("expire", "issued", "expired", ("expire",), params=()),
        ],
        rules=[
            Rule("coupon-single-use", "idempotency", "同一优惠券只能核销一次", "high"),
            Rule("coupon-amount-bound", "invariant", "优惠金额不得超过订单金额", "medium",
                 check_field="amount", expect="bound"),
        ],
    )
    cart = BusinessModel(
        entity="cart",
        states=("empty", "filled", "checked_out"),
        initial="empty",
        terminal=("checked_out",),
        transitions=[
            _t("add", "empty", "filled", ("add", "cart"), params=("quantity",)),
            _t("checkout", "filled", "checked_out", ("checkout", "order"), params=("amount",)),
        ],
        rules=[
            Rule("cart-quantity-positive", "bound", "数量必须为正整数", "medium",
                 check_field="quantity", expect="non_negative"),
            Rule("cart-price-tamper", "invariant", "结算金额必须等于商品单价×数量", "high",
                 check_field="amount", expect="equal"),
        ],
    )
    inventory = BusinessModel(
        entity="inventory",
        states=("available", "reserved", "sold"),
        initial="available",
        terminal=("sold",),
        transitions=[
            _t("reserve", "available", "reserved", ("reserve", "lock"),
               params=("quantity",), effects=("inventory.reserved",)),
            _t("sell", "reserved", "sold", ("pay", "confirm", "sell"), params=()),
            _t("release", "reserved", "available", ("release", "cancel"), params=()),
        ],
        rules=[
            Rule("inventory-no-oversell", "invariant", "库存不得为负（超卖）", "critical",
                 check_field="stock", expect="non_negative"),
        ],
    )
    user = BusinessModel(
        entity="user",
        states=("registered", "active", "disabled", "deleted"),
        initial="registered",
        terminal=("deleted",),
        transitions=[
            _t("activate", "registered", "active", ("activate", "verify", "confirm"), params=()),
            _t("disable", "active", "disabled", ("disable", "ban", "lock"), params=()),
            _t("delete", "active", "deleted", ("delete",), params=()),
        ],
        rules=[
            Rule("user-role-bound", "state_guard", "普通用户不得通过资料更新提权", "critical",
                 check_field="role", expect="bound"),
        ],
    )
    return {m.entity: m for m in (order, payment, refund, balance, coupon, cart, inventory, user)}


DEFAULT_MODELS: dict[str, BusinessModel] = _default_models()


def detect_entity(signal: str, explicit: Optional[str] = None) -> str:
    if explicit and explicit in DEFAULT_MODELS:
        return explicit
    low = (signal or "").lower()
    best, score = "order", 0
    for entity, kws in ENTITY_KEYWORDS.items():
        hits = sum(low.count(k) for k in kws)
        if hits > score:
            best, score = entity, hits
    return best


def _extract_targets(signal: str) -> tuple[list[str], Optional[str]]:
    """从信号里提取绝对 URL 与相对路径；返回 (targets, base_url)。"""
    urls = _URL_RE.findall(signal or "")
    paths = [p for p in _PATH_RE.findall(signal or "")]
    base = ""
    if urls:
        parts = urlsplit(urls[0])
        base = f"{parts.scheme}://{parts.netloc}"
    targets: list[str] = []
    for u in urls:
        targets.append(u.split("#")[0])
    for p in paths:
        if base and not any(t.endswith(p) for t in targets):
            targets.append(urljoin(base + "/", p.lstrip("/")))
    return list(dict.fromkeys(targets)), base


def bind_apis(model: BusinessModel, signal: str) -> BusinessModel:
    """把模型转移绑定到信号里出现的 API（不编造路径）。"""
    targets, _ = _extract_targets(signal or "")
    bound: dict[str, str] = {}
    unbound: list[str] = []
    transitions: list[Transition] = []
    for t in model.transitions:
        best, best_score = "", 0
        for url in targets:
            path = urlsplit(url).path.lower()
            score = sum(1 for kw in t.match if kw in path)
            if t.action and t.action.replace("_", "") in path.replace("-", "").replace("_", ""):
                score += 1
            if score > best_score:
                best, best_score = url, score
        if best_score > 0:
            transitions.append(replace(t, api=best))
            bound[t.key] = best
        else:
            transitions.append(t)
            unbound.append(t.key)
    return replace(model, transitions=transitions, bindings=bound, unbound=unbound)


def model_from_dict(data: dict[str, Any]) -> BusinessModel:
    entity = str(data.get("entity") or "custom")
    transitions: list[Transition] = []
    for t in data.get("transitions") or []:
        if not isinstance(t, dict):
            continue
        transitions.append(Transition(
            action=str(t.get("action") or t.get("name") or "action"),
            from_state=str(t.get("from") or t.get("from_state") or ""),
            to_state=str(t.get("to") or t.get("to_state") or ""),
            api=str(t.get("api") or ""),
            method=str(t.get("method") or "POST").upper(),
            match=tuple(t.get("match") or ()),
            preconditions=tuple(t.get("preconditions") or ()),
            effects=tuple(t.get("effects") or ()),
            params=tuple(t.get("params") or ("amount",)),
        ))
    rules = [Rule(**{k: v for k, v in r.items() if k in Rule.__dataclass_fields__})
             for r in (data.get("rules") or []) if isinstance(r, dict)]
    return BusinessModel(
        entity=entity,
        states=tuple(data.get("states") or []),
        initial=str(data.get("initial") or (data.get("states") or ["start"])[0]),
        terminal=tuple(data.get("terminal") or ()),
        transitions=transitions,
        rules=rules,
        bindings=dict(data.get("bindings") or {}),
        unbound=list(data.get("unbound") or []),
    )


def get_model(signal: str = "", *, entity: Optional[str] = None,
              model: Optional[dict[str, Any]] = None) -> BusinessModel:
    """获取模型：显式 dict > 默认实体模板；统一按信号绑定 API。"""
    if isinstance(model, dict) and model.get("transitions"):
        base = model_from_dict(model)
    else:
        base = DEFAULT_MODELS.get(detect_entity(signal, entity), DEFAULT_MODELS["order"])
    return bind_apis(base, signal)
