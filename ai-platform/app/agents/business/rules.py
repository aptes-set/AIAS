"""规则违反倒推（CP-6 · 6.3）：从业务不变量倒推出"最小验证动作序列"。

输入：业务模型 + 已绑定的 API。
输出：假设列表（假设 = 规则 + 动作步骤 + 判定规格），供 planner 转成 Branch。

原则：
- 只生成"验证动作"，不追求真实利用：负数金额、重复提交、跳过前置状态三类为主；
- 需要前置对象 id 时用 `{{s1.json.id}}` 占位，由执行器从前一步响应里解析；
- 找不到对应 API 的假设标记 `missing`，不进入执行（避免编造路径）。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Optional

from app.agents.business import state_space
from app.agents.business.models import BusinessModel, Rule

SEVERITY_RANK = {"critical": 4, "high": 3, "medium": 2, "low": 1}


@dataclass
class Hypothesis:
    rule_id: str
    kind: str
    entity: str
    description: str
    severity: str = "high"
    prior: float = 0.5
    steps: list[dict[str, Any]] = field(default_factory=list)
    judge: dict[str, Any] = field(default_factory=dict)
    missing: list[str] = field(default_factory=list)
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule_id": self.rule_id, "kind": self.kind, "entity": self.entity,
            "description": self.description, "severity": self.severity,
            "prior": self.prior, "steps": self.steps, "judge": self.judge,
            "missing": list(self.missing), "notes": self.notes,
        }


def _json_step(label: str, method: str, url: str, body: Optional[dict] = None,
               *, note: str = "") -> dict[str, Any]:
    step: dict[str, Any] = {
        "label": label, "method": method.upper(), "url": url,
        "headers": {"Content-Type": "application/json", "Accept": "application/json"},
    }
    if body is not None:
        step["body"] = json.dumps(body, ensure_ascii=False)
        step["bodyEncoding"] = "raw"
    if note:
        step["note"] = note
    return step


def _find(targets: list[str], *keywords: str, exclude: tuple[str, ...] = ()) -> Optional[str]:
    for kw in keywords:
        for url in targets:
            low = url.lower()
            if kw in low and not any(ex in low for ex in exclude):
                return url
    return None


def _create_like(targets: list[str]) -> Optional[str]:
    return _find(targets, "create", "new", "submit", "add", "place")


def _target_transition(model: BusinessModel, *keywords: str) -> Optional[Any]:
    # 动作名优先，避免 "/api/refund/*" 这类路径把 approve 误当成 refund
    for kw in keywords:
        for t in model.transitions:
            if kw in t.action.lower():
                return t
    for kw in keywords:
        for t in model.transitions:
            if kw in t.api.lower():
                return t
    return None


def reason(model: BusinessModel, targets: Optional[list[str]] = None) -> list[Hypothesis]:
    targets = targets or list(model.bindings.values())
    out: list[Hypothesis] = []
    create_api = _create_like(targets)

    # 1) 状态绕过：跳过前置状态直接调用后置动作
    seen_skip: set[str] = set()
    for jump in state_space.illegal_jumps(model):
        key = jump["transition"]
        if key in seen_skip:
            continue
        seen_skip.add(key)
        steps: list[dict[str, Any]] = []
        missing: list[str] = []
        if create_api:
            steps.append(_json_step("biz:create", "POST", create_api, {},
                                    note="先创建对象"))
            body = {"id": "{{s1.json.id}}"}
            steps.append(_json_step(f"biz:skip:{jump['action']}", "POST",
                                    jump["api"], body,
                                    note=f"从 {jump['from_state']} 直接调用 {jump['action']}"))
        else:
            steps.append(_json_step(f"biz:skip:{jump['action']}", "POST",
                                    jump["api"], {},
                                    note="未发现创建接口，直接调用后置动作"))
            missing.append("create_api")
        out.append(Hypothesis(
            rule_id="state-bypass", kind="state_skip", entity=model.entity,
            description=(f"{jump['from_state']} 状态下直接调用 {jump['action']}，"
                         f"跳过 {'→'.join(jump['skip_steps']) or '前置状态'}"),
            severity="high", prior=0.6, steps=steps,
            judge={"kind": "state_skip", "transition": key,
                   "required_state": jump["required_state"]},
            missing=missing, notes="状态机前置校验缺失",
        ))

    # 2) 逐条规则倒推
    for rule in model.rules:
        rid = rule.rule_id
        if ("idempotent" in rid or "double" in rid or "single-use" in rid
                or rule.kind == "idempotency"):
            t = _target_transition(model, "pay", "redeem", "refund", "execute", "confirm")
            if not t or not t.api:
                out.append(_missing_hypothesis(rule, model, "idempotency_api"))
                continue
            body = {"id": "{{s1.json.id}}", "idempotencyKey": "sntl-fixed-key"}
            steps = [
                _json_step("biz:dup:first", t.method, t.api, body, note="第一次提交"),
                _json_step("biz:dup:second", t.method, t.api, body, note="原样重放"),
            ]
            out.append(Hypothesis(
                rule_id=rid, kind="duplicate", entity=model.entity,
                description=rule.description, severity=rule.severity, prior=0.55,
                steps=steps, judge={"kind": "duplicate", "action": t.action},
                notes="固定幂等键 + 原样重放，验证是否重复生效",
            ))
            # CP-6 补强：真并发（同一请求 N 路并发）验证竞态
            race_body = {"id": "{{s1.json.id}}", "idempotencyKey": "sntl-race-key"}
            race_steps = []
            for n in range(1, 6):
                step = _json_step(f"biz:race:{n}", t.method, t.api, race_body,
                                  note="并发请求")
                step["group"] = "race"
                race_steps.append(step)
            out.append(Hypothesis(
                rule_id=rid, entity=model.entity, kind="race",
                description=f"{rule.description}（并发竞态）",
                severity=rule.severity, prior=0.5, steps=race_steps,
                judge={"kind": "concurrent", "action": t.action, "attempts": 5},
                notes="5 路并发同一动作，统计被接受次数",
            ))
            continue

        if rule.check_field == "amount" and rule.expect in ("equal", "bound"):
            t = _target_transition(model, "pay", "checkout", "settle")
            if not t or not t.api:
                out.append(_missing_hypothesis(rule, model, "pay_api"))
                continue
            steps = [_json_step("biz:amount:pay", t.method, t.api,
                                {"id": "{{s1.json.id}}", "amount": 0.01},
                                note="金额篡改为 0.01")]
            if create_api:
                steps.insert(0, _json_step("biz:create", "POST", create_api,
                                           {"amount": 100}, note="正常创建订单"))
            out.append(Hypothesis(
                rule_id=rid, kind="amount_tamper", entity=model.entity,
                description=rule.description, severity=rule.severity, prior=0.5,
                steps=steps,
                judge={"kind": "amount_mismatch", "tampered_ratio": 0.01},
                notes="对比订单金额与实付金额",
            ))
            continue

        if rule.check_field == "amount" and rule.expect == "non_negative":
            t = _target_transition(model, "withdraw", "pay", "deposit", "recharge",
                                   "approve", "execute")
            if not t or not t.api:
                out.append(_missing_hypothesis(rule, model, "amount_api"))
                continue
            steps = [_json_step("biz:negative", t.method, t.api,
                                {"id": "{{s1.json.id}}", "amount": -100},
                                note="负数金额")]
            out.append(Hypothesis(
                rule_id=rid, kind="negative_amount", entity=model.entity,
                description=rule.description, severity=rule.severity, prior=0.6,
                steps=steps, judge={"kind": "negative_amount", "field": "amount"},
                notes="负数金额是否被接受",
            ))
            continue

        if rule.check_field in ("quantity", "stock") or "oversell" in rid:
            t = _target_transition(model, "add", "reserve", "lock", "stock")
            if not t or not t.api:
                out.append(_missing_hypothesis(rule, model, "quantity_api"))
                continue
            check_field = "stock" if rule.check_field == "stock" else "quantity"
            body = ({"quantity": 9999} if check_field == "stock"
                    else {check_field: -1, "quantity": -1})
            steps = [_json_step("biz:quantity", t.method, t.api, body,
                                note="负数/超量")]
            out.append(Hypothesis(
                rule_id=rid, kind="quantity", entity=model.entity,
                description=rule.description, severity=rule.severity, prior=0.5,
                steps=steps,
                judge={"kind": "quantity", "field": check_field, "expect": "non_negative"},
                notes="数量/库存边界",
            ))
            if check_field == "stock":
                race_steps = []
                for n in range(1, 6):
                    step = _json_step(f"biz:race:{n}", t.method, t.api,
                                      {"quantity": 1}, note="并发占库存")
                    step["group"] = "race"
                    race_steps.append(step)
                out.append(Hypothesis(
                    rule_id=rid, entity=model.entity, kind="race",
                    description=f"{rule.description}（并发超卖）",
                    severity=rule.severity, prior=0.55, steps=race_steps,
                    judge={"kind": "concurrent", "attempts": 5},
                    notes="5 路并发各占 1 件，检查是否超卖",
                ))
            continue

        if rule.check_field == "balance":
            withdraw = _target_transition(model, "withdraw", "cashout")
            balance_get = _find(targets, "balance", "wallet", "account")
            if not withdraw or not withdraw.api:
                out.append(_missing_hypothesis(rule, model, "withdraw_api"))
                continue
            steps: list[dict[str, Any]] = []
            if balance_get:
                steps.append(_json_step("biz:balance:before", "GET", balance_get))
            steps.append(_json_step("biz:balance:withdraw", withdraw.method,
                                    withdraw.api, {"id": "{{s1.json.id}}", "amount": -100},
                                    note="负数提现"))
            if balance_get:
                steps.append(_json_step("biz:balance:after", "GET", balance_get))
            out.append(Hypothesis(
                rule_id=rid, kind="balance_invariant", entity=model.entity,
                description=rule.description, severity=rule.severity, prior=0.6,
                steps=steps,
                judge={"kind": "invariant", "field": "balance", "expect": "non_negative"},
                notes="负数提现后余额是否反向增加",
            ))
            continue

        if rule.check_field == "role":
            update = _find(targets, "profile", "user", "account",
                           exclude=("login", "logout"))
            if not update:
                out.append(_missing_hypothesis(rule, model, "profile_api"))
                continue
            steps = [
                _json_step("biz:role:update", "POST", update, {"role": "admin"}),
                _json_step("biz:role:check", "GET", update),
            ]
            out.append(Hypothesis(
                rule_id=rid, kind="role_bound", entity=model.entity,
                description=rule.description, severity=rule.severity, prior=0.5,
                steps=steps,
                judge={"kind": "role_bound", "field": "role",
                       "forbidden": ["admin", "superadmin", "root"]},
                notes="资料更新越权绑定 role",
            ))
            continue

        if "callback" in rid:
            t = _target_transition(model, "callback", "notify", "confirm")
            if not t or not t.api:
                out.append(_missing_hypothesis(rule, model, "callback_api"))
                continue
            steps = [_json_step("biz:callback", t.method, t.api,
                                {"status": "succeeded", "sign": "sntl-forged"},
                                note="伪造回调状态")]
            out.append(Hypothesis(
                rule_id=rid, kind="callback_forgery", entity=model.entity,
                description=rule.description, severity=rule.severity, prior=0.55,
                steps=steps, judge={"kind": "state_skip", "transition": t.key},
                notes="回调未验签则状态可被伪造",
            ))
            continue

    out.sort(key=lambda h: (-SEVERITY_RANK.get(h.severity, 0), -h.prior))
    return out


def _missing_hypothesis(rule: Rule, model: BusinessModel, missing: str) -> Hypothesis:
    return Hypothesis(
        rule_id=rule.rule_id, kind="missing", entity=model.entity,
        description=rule.description, severity=rule.severity, prior=0.0,
        steps=[], judge={}, missing=[missing],
        notes="信号中未绑定对应 API，无法生成验证动作",
    )


def summary(hypotheses: list[Hypothesis]) -> dict[str, Any]:
    executable = [h for h in hypotheses if h.steps]
    return {
        "total": len(hypotheses),
        "executable": len(executable),
        "missing": len([h for h in hypotheses if h.missing]),
        "by_kind": {
            kind: len([h for h in hypotheses if h.kind == kind])
            for kind in sorted({h.kind for h in hypotheses})
        },
        "top": [h.rule_id for h in executable[:5]],
    }
